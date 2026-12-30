#!/usr/bin/env python3
"""Contract of the SofIA website build. Run: python3 tools/test_build.py

Black-box: builds into a temporary directory and asserts on the generated files, the way GitHub Pages
will serve them. Set SOFIA_MONOREPO=/path/to/03-code to also check the deep-link snapshot against
the app's DeeplinkBusiness.ts.
"""
from __future__ import annotations

import base64
import hashlib
import html.parser
import json
import io
import contextlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import build  # noqa: E402
import documents  # noqa: E402

SRC = ROOT / "src"
HOST = build.HOST
LOC = json.loads((SRC / "data" / "locales.json").read_text(encoding="utf-8"))
PUBLISHED = [LOC["locales"][c]["file"] for c in LOC["order"]] + [LOC["locales"]["pt"]["variant"]["file"]]
TOKENS = re.compile(r"\{\{(?:url):[^}]+\}\}|\{(?:path|label):[^}]+\}|<[^>]+>")
APP_URLS = ["/privacy", "/terms", "/help", "/ai", "/legal"]  # opened by the app (LegalSettingsScreen, SettingsScreen, IntelligenceSettingsScreen)
AASA_PATTERNS = [r"^/user/", r"^/entry/", r"^/reader", r"^/journal", r"^/settings/", r"^/activity", r"^/notifications", r"^/search", r"^/chat"]


class Links(html.parser.HTMLParser):
    def __init__(self):
        super().__init__()
        self.refs: list[tuple[str, str, str]] = []  # (tag, attr, value)
        self.ids: set[str] = set()

    def handle_starttag(self, tag, attrs):
        for k, v in attrs:
            if k in ("href", "src") and v is not None:
                self.refs.append((tag, k, v))
            if k == "id":
                self.ids.add(v)


def parse(text: str) -> Links:
    p = Links()
    p.feed(text)
    return p


def resolve(out: Path, url: str) -> Path | None:
    path = url.split("#")[0].split("?")[0]
    if path in ("", "/"):
        return out / "index.html"
    target = out / path.lstrip("/")
    if path.endswith("/"):
        return target / "index.html" if (target / "index.html").is_file() else None
    if target.is_file():
        return target
    if Path(str(target) + ".html").is_file():
        return Path(str(target) + ".html")
    return None



def live(text: str) -> str:
    """A page without the frozen original it frames (/documents/<doc>/<YYMMDD>): that text is a record of what was
    published, with the links and words of its day, like the frozen files themselves."""
    start = text.find('<div class="orig-frame">')
    return text if start < 0 else text[:start] + text[text.index("</main>", start):]


class BuildTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.out = Path(cls.tmp.name) / "docs"
        site = build.Site(release=False)
        cls.info = site.build(cls.out)
        cls.site = site
        cls.pages = {p.relative_to(cls.out).as_posix(): p.read_text(encoding="utf-8") for p in cls.out.rglob("*.html")}

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    # 1. every key a template uses exists in every published dictionary, and none is left over
    def test_keys_complete_and_no_leftovers(self):
        used = set()
        for f in list((SRC / "pages").glob("*.html")) + list((SRC / "templates").glob("*.html")):
            used |= set(re.findall(r"\{\{[ta]:([^}]+)\}\}", f.read_text(encoding="utf-8")))
        used |= {f"aud.{n}.{k}" for n in range(4) for k in ("chip", "who", "text", "more")}
        cards = json.loads((SRC / "data" / "cards.json").read_text(encoding="utf-8"))["cards"]
        used |= {k for c in cards for v in c.values() for k in (v if isinstance(v, list) else [v]) if isinstance(k, str) and re.fullmatch(r"[a-z]\w*(\.\w+)+", k)}
        used |= {"suggest.text", "suggest.go", "suggest.close", "legal.langnote", "legal.translated"}
        used |= {f"legal.{k}" for k in build.Site.LEGAL_WORDS}  # the frame of a translated legal text
        for f in (SRC / "pages").glob("*.html"):
            meta, _ = build.page_meta(f.read_text(encoding="utf-8"))
            used |= {meta["title-key"], meta["description-key"]}
        for name in PUBLISHED:
            d = json.loads((SRC / "i18n" / f"{name}.json").read_text(encoding="utf-8"))
            self.assertEqual(sorted(used - set(d)), [], f"{name}: missing keys")
            self.assertEqual(sorted(set(d) - used), [], f"{name}: keys no template uses")

    # 1c. what the check of the live site looks for is in the site this repository builds
    def test_check_live_asks_for_what_is_built(self):
        script = (build.ROOT / "tools" / "check_live.sh").read_text(encoding="utf-8")
        checks = re.findall(r"^check (\S+) +(\d+)(?: +'([^']*)')?", script, re.M)
        self.assertGreater(len(checks), 30)
        for url, status, text in checks:
            path = url.split("?")[0].strip("/")
            page = next((f for f in (self.out / path, self.out / f"{path}.html", self.out / path / "index.html") if f.is_file()), None)
            if status == "404":
                self.assertIsNone(page, url)
                page = self.out / "404.html"
            elif status == "200":
                self.assertIsNotNone(page, url)
            if text:
                self.assertIn(text, page.read_text(encoding="utf-8"), url)

    # 1b. every photo of an example entry says where it comes from, and the originals are not published
    def test_example_photos_have_an_origin(self):
        cards = json.loads((SRC / "data" / "cards.json").read_text(encoding="utf-8"))["cards"]
        origin = json.loads((SRC / "data" / "photos" / "photos.json").read_text(encoding="utf-8"))["photos"]
        named = {n for c in cards for n in c.get("photos", []) + ([c["poster"]] if "poster" in c else [])}
        self.assertEqual(named, set(origin)); self.assertEqual({f.stem for f in (SRC / "data" / "photos").glob("*.jpg")}, named)
        for o in origin.values():
            self.assertTrue(o["by"] and o["source"].startswith("https://"))
        self.assertEqual([f for f in self.out.rglob("*.jpg") if f.stem in named], [])

    # 2. markup and tokens survive translation
    def test_translations_keep_markup_and_tokens(self):
        es = json.loads((SRC / "i18n" / "es.json").read_text(encoding="utf-8"))
        for name in PUBLISHED:
            d = json.loads((SRC / "i18n" / f"{name}.json").read_text(encoding="utf-8"))
            for k, v in es.items():
                self.assertEqual(sorted(TOKENS.findall(v)), sorted(TOKENS.findall(d[k])), f"{name} {k}")
                self.assertTrue(d[k].strip(), f"{name} {k} empty")

    # 3. every app path names labels that exist
    def test_app_paths_known(self):
        labels = json.loads((SRC / "data" / "app-labels.json").read_text(encoding="utf-8"))["labels"]
        blob = "".join(f.read_text(encoding="utf-8") for f in (SRC / "i18n").glob("*.json"))
        blob += "".join(f.read_text(encoding="utf-8") for f in (SRC / "pages").glob("*.html"))
        ids = set()
        for m in re.findall(r"\{path:([^}]+)\}|\{label:([^}]+)\}|\{\{steps:([^}]+)\}\}", blob):
            for g in m:
                ids |= set(filter(None, g.split(",")))
        self.assertTrue(ids)
        self.assertEqual(sorted(ids - set(labels)), [])
        for page, text in self.pages.items():
            self.assertNotRegex(text, r"\{path:|\{label:|\{\{[a-z]+:", page)

    # 4. internal links and assets resolve to a generated file
    def test_internal_links_resolve(self):
        # A frozen version keeps what it linked then: its links are a record, not the live site
        # (/sensitive left the site when each consent got its own page, 2026-10-18).
        frozen = set()
        for doc in json.loads((SRC / "data" / "documents.json").read_text(encoding="utf-8"))["documents"]:
            for v in doc["versions"]:
                for code, f in v["files"].items():
                    d = LOC["locales"][code]["dir"]
                    frozen.add((f"{d}/" if d else "") + f"documents/{doc['web']}/original/{v['version']}.html")
                    if f.get("legacy"):
                        frozen.add(f["legacy"])
        for page, text in self.pages.items():
            if page in frozen:
                continue
            for tag, attr, url in parse(live(text)).refs:
                if url.startswith(HOST):
                    url = url[len(HOST):] or "/"
                if url.startswith("/") and not url.startswith("//"):
                    self.assertIsNotNone(resolve(self.out, url), f"{page}: {tag} {attr}={url}")

    # 4b. in-page anchors exist (TOC, FAQ, #features…)
    def test_anchors_resolve(self):
        frozen = set()
        for doc in json.loads((SRC / "data" / "documents.json").read_text(encoding="utf-8"))["documents"]:
            for v in doc["versions"]:
                for code, f in v["files"].items():
                    d = LOC["locales"][code]["dir"]
                    frozen.add((f"{d}/" if d else "") + f"documents/{doc['web']}/original/{v['version']}.html")
                    if f.get("legacy"):
                        frozen.add(f["legacy"])
        for page, text in self.pages.items():
            if page in frozen:
                continue
            p = parse(live(text))
            for tag, attr, url in p.refs:
                if tag == "a" and "#" in url and not url.startswith(("http", "mailto")):
                    base, frag = url.split("#", 1)
                    if not frag:
                        continue
                    target = page if not base else resolve(self.out, base).relative_to(self.out).as_posix()
                    self.assertIn(frag, parse(self.pages[target]).ids, f"{page}: {url}")

    # 5. hreflang reciprocal with x-default, canonical to itself
    def test_hreflang_and_canonical(self):
        expected = {LOC["locales"][c]["hreflang"] for c in LOC["order"]} | {"x-default"}
        for page in build.LOCALIZED_PAGES:
            for c in LOC["order"]:
                rel = self.site.out_path(page, c)
                text = self.pages[rel]
                alts = dict(re.findall(r'<link rel="alternate" hreflang="([^"]+)" href="([^"]+)">', text))
                self.assertEqual(set(alts), expected, rel)
                canon = re.search(r'<link rel="canonical" href="([^"]+)">', text).group(1)
                self.assertEqual(canon, HOST + self.site.url(page, c), rel)
                self.assertEqual(alts[LOC["locales"][c]["hreflang"]], canon, rel)

    # 5b. the pt-PT switch covers every translatable node of /pt/
    def test_variant_dict_complete(self):
        for page in build.LOCALIZED_PAGES:
            text = self.pages[self.site.out_path(page, "pt")]
            data = json.loads(re.search(r"window\.SOFIA=(.*?);</script>", text).group(1))
            keys = set(re.findall(r'data-i18n(?:-aria|-title)?="([^"]+)"', text))
            self.assertEqual(sorted(keys - set(data["variant"]["dict"])), [], page)

    # 6. the 404 router is DeeplinkBusiness.routes minus webless
    def test_router_matches_app_routes(self):
        snap = json.loads((SRC / "data" / "routes.json").read_text(encoding="utf-8"))
        data = json.loads(re.search(r"window\.SOFIA=(.*?);</script>", self.pages["404.html"]).group(1))
        self.assertEqual([r["path"] for r in data["router"]], [r["path"] for r in snap["routes"]], "order matters")
        self.assertEqual([r["path"] for r in data["router"] if not r["web"]], [r["path"] for r in snap["routes"] if r["path"] in snap["webless"]])
        def known(path, query=""):
            # mirror of site.js: drop empty segments, first matching route wins
            path = re.sub(r"/{2,}", "/", path).rstrip("/")
            q = dict(x.split("=") for x in query.split("&") if x)
            for r in data["router"]:
                m = re.match(r["re"].replace("(?<", "(?P<"), path)
                if m:
                    return r["web"] and (all(m.groupdict().get(n) or q.get(n) for n in r["requires"])
                                         or bool(r.get("code") and q.get("code")))
            return False
        self.assertTrue(known("/entry", "code=K7Q2M9X"))    # a shared link: only its code
        self.assertTrue(known("/user", "code=K7Q2M9X"))
        self.assertTrue(known("/entry/abc"))
        self.assertTrue(known("/entry", "id=abc"))          # links handed out before the path form
        self.assertTrue(known("/entry/create/call"))
        self.assertTrue(known("/settings/activity/target/create"))
        self.assertFalse(known("/entry"))                   # entry needs an id or a code
        self.assertTrue(known("/recovery", "id=abc"))       # the mail's recovery link: the bridge opens the app
        self.assertFalse(known("/recovery"))                # without its id it is no link
        self.assertFalse(known("/privacy-old"))
        self.assertFalse(known("/entry/quick"))             # the Quick Journal, not the entry «quick»
        self.assertFalse(known("/entry/inbox/x"))           # webless
        self.assertTrue(known("/entry//abc"))               # the app drops empty segments too

    def test_routes_snapshot_matches_app(self):
        mono = os.environ.get("SOFIA_MONOREPO")
        if not mono:
            self.skipTest("SOFIA_MONOREPO not set")
        s = Path(mono, "apps/mobile/src/business/device/os/DeeplinkBusiness.ts").read_text(encoding="utf-8")
        app = re.findall(r"\{\s*path:\s*'([^']+)'", s)
        snap = [r["path"] for r in json.loads((SRC / "data" / "routes.json").read_text(encoding="utf-8"))["routes"]]
        self.assertEqual(app, snap, "DeeplinkBusiness.routes changed: update src/data/routes.json")

    # 7. what the audit found false never comes back
    def test_no_false_or_placeholder_claims(self):
        # «suscripci» left this list with SofIA Plus, Pro and Max (Condiciones de la suscripción, 13-10).
        bad = ["Lorem", "[RELLENAR", "Gemini", "AWS", "Legado Seguro", "Asistente Conversacional",
               "funciones de pago", "no te cobra nada", "Algunas pantallas de la app anuncian"]
        frozen = set()
        for doc in json.loads((SRC / "data" / "documents.json").read_text(encoding="utf-8"))["documents"]:
            for v in doc["versions"]:
                for code, f in v["files"].items():
                    d = LOC["locales"][code]["dir"]
                    frozen.add((f"{d}/" if d else "") + f"documents/{doc['web']}/original/{v['version']}.html")
                    if f.get("legacy"):
                        frozen.add(f["legacy"])
        for page, text in self.pages.items():
            if page in frozen:  # a frozen version keeps what it said then
                continue
            text = live(text)
            for b in bad:
                # Gemini is a provider of others since the AI policy 261201: only its page and history name it.
                if b == "Gemini" and (page.endswith("ai.html") or "documents/ai/" in page):
                    continue
                self.assertNotIn(b, text, f"{page}: {b}")
            for m in re.finditer(r"extremo a extremo", text):
                self.assertIn("no es", text[max(0, m.start() - 40):m.start()].lower(), f"{page}: end-to-end claim")

    # 8. the URLs the app opens exist, and the anchors the questions had at /faq are in /help
    def test_app_urls_exist(self):
        for u in APP_URLS:
            self.assertIsNotNone(resolve(self.out, u), u)
        for c in LOC["order"]:
            page = self.pages[self.site.out_path("help", c)]
            self.assertLessEqual({"price", "privacy", "security", "ai", "languages", "delete"}, parse(page).ids, c)
            groups = re.findall(r'<details id="[a-z]+"[^>]* data-group="([a-z]+)"', page)
            self.assertEqual(len(groups), 16, c)
            self.assertEqual({g: groups.count(g) for g in groups}, {"start": 5, "privacy": 4, "app": 7}, c)
            self.assertEqual(set(re.findall(r'data-filter="([a-z]*)"', page)), {""} | set(groups), c)

    # 8b. the questions live in /help: /faq is not built, listed or linked by a page of today
    def test_faq_is_gone(self):
        self.assertEqual([p for p in self.pages if p.endswith("faq.html")], [])
        self.assertNotIn("/faq", (self.out / "sitemap.xml").read_text(encoding="utf-8"))
        for page, text in self.pages.items():
            if "/original/" not in page:
                self.assertNotRegex(live(text), r'href="[^"]*/faq["#]', page)

    # 8c. the QR code of a shared link: the same modules as an independent encoder at every version it draws and
    #     with every mask, nothing when the text does not fit, and no address inside the script
    def test_qr(self):
        source = (self.out / "assets" / "qr.js").read_text(encoding="utf-8")
        self.assertNotRegex(source, r"https?:|fetch|XMLHttpRequest|import")
        self.assertIn('src="/assets/qr.js"', self.pages["404.html"])
        self.assertNotIn("qr.js", self.pages["index.html"])
        if not shutil.which("node"):
            self.skipTest("node not installed")
        ref = json.loads((ROOT / "tools" / "qr_reference.json").read_text(encoding="utf-8"))
        js = ("require(process.argv[1]);const t=JSON.parse(process.argv[2]),h=require('crypto');"
              "const d=m=>h.createHash('sha256').update(m.map(r=>r.join('')).join('\\n')).digest('hex').slice(0,16);"
              "console.log(JSON.stringify({m:t.map(s=>[0,1,2,3,4,5,6,7].map(k=>d(SofiaQR.matrix(s,k)))),a:t.map(s=>d(SofiaQR.matrix(s))),over:SofiaQR.path('x'.repeat(214))}))")
        got = json.loads(subprocess.run(["node", "-e", js, str(self.out / "assets" / "qr.js"), json.dumps(ref["texts"])],
                                        capture_output=True, text=True, check=True).stdout)
        self.assertEqual(got["m"], ref["masks"]); self.assertEqual(got["a"], ref["auto"]); self.assertIsNone(got["over"])

    # 9. no third parties: every script, stylesheet, font and image is ours
    def test_no_third_party_resources(self):
        for page, text in self.pages.items():
            for tag, attr, url in parse(text).refs:
                if tag in ("script", "img", "link", "source", "iframe") and url.startswith(("http:", "https:", "//")):
                    self.assertTrue(url.startswith(HOST), f"{page}: {tag} {url}")
        css = (self.out / "assets" / "site.css").read_text(encoding="utf-8")
        self.assertNotRegex(css, r"url\(\s*['\"]?(https?:)?//")

    # 10. a page never shares its name with a folder (Pages behaviour for /x is undefined then)
    def test_no_file_and_folder_with_same_name(self):
        for p in self.out.rglob("*.html"):
            self.assertFalse(p.with_suffix("").is_dir(), p)

    # 11. static files are copied byte for byte
    def test_static_files_untouched(self):
        for f in (SRC / "static").rglob("*"):
            if f.is_file():
                rel = f.relative_to(SRC / "static")
                self.assertEqual((self.out / rel).read_bytes(), f.read_bytes(), rel)
        for must in ("CNAME", ".nojekyll", ".well-known/apple-app-site-association", ".well-known/assetlinks.json", "app-ads.txt"):
            self.assertTrue((self.out / must).is_file(), must)

    # 12. /documents: every frozen original is served byte for byte at its /documents URL and, if it was
    # published before /documents, at its old URL too; its sha256 is the one the registry (and the database) holds
    def test_documents_originals_are_frozen(self):
        registry = json.loads((SRC / "data" / "documents.json").read_text(encoding="utf-8"))["documents"]
        self.assertTrue(registry)
        for doc in registry:
            for v in doc["versions"]:
                for code, f in v["files"].items():
                    d = LOC["locales"][code]["dir"]
                    served = self.out / (f"{d}/" if d else "") / "documents" / doc["web"] / "original" / f"{v['version']}.html"
                    self.assertEqual(hashlib.sha256(served.read_bytes()).hexdigest(), f["sha256"], served)
                    if f.get("legacy"):
                        self.assertEqual((self.out / f["legacy"]).read_bytes(), served.read_bytes(), f["legacy"])

    # 12a. a legal page in force says since when it applies, never a version number: the number is the URL's
    # (Israel, 22-10-2026: «no es necesario poner el código interno de la versión»); the frozen originals keep theirs
    def test_legal_pages_show_no_version(self):
        registry = json.loads((SRC / "data" / "documents.json").read_text(encoding="utf-8"))["documents"]
        frozen = {f["legacy"] for d in registry for v in d["versions"] for f in v["files"].values() if f.get("legacy")}
        for name, page in self.pages.items():
            if 'class="meta-pills"' in page and "documents/" not in name and name not in frozen:
                self.assertNotRegex(page, r'class="meta-pills"><span>[^<]*\d', name)
                self.assertIn('<div class="meta-pills"><span>', page, name)

    # 12b. one page per version, as prototyped (DocTerms, DocTermsNext, DocPrivacyOld): the document's kind in the
    # eyebrow, its «what changes», and the original framed as published (its own title, date line, contents and text,
    # read from the frozen bytes: never the whole site embedded). No «Requiere aceptación» / «Cambio menor» labels
    # anywhere (Israel, 23-10-2026), nor the code of the version (22-10-2026)
    def test_documents_pages(self):
        registry = json.loads((SRC / "data" / "documents.json").read_text(encoding="utf-8"))["documents"]
        index = self.pages["documents/index.html"]
        self.assertNotIn("<iframe", index)
        for label in ("Requiere aceptación", "Cambio menor"):
            self.assertNotIn(label, index)
        # No timeline in the index (Israel, 04-11-2026): each card is a link to its version in force.
        self.assertNotIn('<ol class="tl">', index)
        self.assertNotIn('<details class="doc"', index)
        for doc in registry:
            v = self.site.documents.in_force(doc, self.site.now) or doc["versions"][0]
            self.assertIn(f'<a class="doc" id="{doc["web"]}" href="/documents/{doc["web"]}/{v["version"]}" data-doc-link="current"', index, doc["id"])
            self.assertIn(html.escape(doc["summary"]), index, doc["id"])
            opener = self.pages[f"documents/{doc['web']}/index.html"]
            self.assertIn(f'data-doc-open="{doc["web"]}"', opener)
            for i, v in enumerate(doc["versions"]):
                page = self.pages[f"documents/{doc['web']}/{v['version']}.html"]
                self.assertNotIn("<iframe", page)
                for label in ("Requiere aceptación", "Cambio menor"):
                    self.assertNotIn(label, page, f"{doc['id']} {v['version']}")
                self.assertIn(f'Legal · {documents.KINDS[doc["kind"]]}', page)
                self.assertNotIn(f">{v['version']}<", page)
                # The frozen body is inside the page, once, and the site's own header is not.
                frozen = (SRC / "documents" / v["files"]["es"]["path"]).read_text(encoding="utf-8")
                first = re.search(r'<section id="[^"]+"(?: data-was="[^"]*")?>\s*<h2>.*?</h2>', frozen, re.S).group(0)
                self.assertEqual(page.count(first), 1, f"{doc['id']} {v['version']}: the original's text, framed once")
                self.assertEqual(page.count('class="site-head"'), 1, f"{doc['id']} {v['version']}: one site header")
                # One header (Israel, 04-11-2026): the title once, no date line nor version number of the original,
                # no bar and no link to the copy at /original/ (still served: the proof core keeps).
                self.assertEqual(page.count("<h1>"), 1, f"{doc['id']} {v['version']}: one title")
                self.assertNotRegex(page, r"Versión \d+ ·|Versão \d+|orig-bar|orig-title|Abrir aparte|/original/", f"{doc['id']} {v['version']}")
                self.assertEqual(len(re.findall(r"Vigente desde el <b>", page)), 1, f"{doc['id']} {v['version']}: the date said once")
                self.assertIn(f'<a href="/documents/#{doc["web"]}">', page)  # the crumb opens its entry of the index
                # The lede is the original's, never the draft's.
                lede = re.search(r'<p class="lede">(.*?)</p>', frozen, re.S).group(1)
                self.assertIn(f'<p class="lede">{documents.Documents.renamed(lede)}</p>', page)
                if i == 0:
                    self.assertNotIn("Qué cambia en esta versión", page, f"{doc['id']} {v['version']}: a first version has none")
                else:
                    self.assertIn("Qué cambia en esta versión", page)
                    prev = doc["versions"][i - 1]
                    self.assertIn(f'href="/documents/{doc["web"]}/{prev["version"]}">Versión anterior: ', page)
                self.assertNotIn("róxima", page, f"{doc['id']} {v['version']}: a future version is «Anunciada»")
                # A document with a single version has nothing to pick.
                if len(doc["versions"]) == 1:
                    self.assertNotIn('<details class="ver">', page)
                # Its state and date, once: no chip beside a pill that already says it, no list of dates below.
                self.assertNotIn('<span class="chip" data-when="current" hidden>Vigente</span>', page)
                self.assertNotIn("<dt>Entró en vigor</dt>", page)
                self.assertNotIn(" · Versión anterior</span>", page)

    # 12b'. with a history (Israel, 04-11-2026): the card goes to the version in force, on the reader's day too, and
    # the version's page picks any other from its dropdown, this one marked
    def test_documents_version_picker(self):
        t = tempfile.mkdtemp()
        src = Path(t)
        shutil.copytree(SRC / "documents", src / "documents")
        shutil.copytree(SRC / "legal", src / "legal")
        (src / "data").mkdir()
        reg = json.loads((SRC / "data" / "documents.json").read_text(encoding="utf-8"))
        terms = next(d for d in reg["documents"] if d["id"] == "terms")
        # The history is made here, on the frozen file of the first version: the registry's own later ones stay out.
        first = terms["versions"][0]
        terms["versions"] = [first]
        for version, effective in ((261110, "2026-11-09T23:00:00Z"), (261201, "2026-11-30T23:00:00Z")):
            terms["versions"].append({**first, "version": version, "effective": effective, "changes": {"es": f"Cambio {version}"}})
        (src / "data" / "documents.json").write_text(json.dumps(reg), encoding="utf-8")
        os.environ["SOFIA_NOW"] = "2026-11-15T12:00:00Z"
        try:
            site = build.Site(release=False)
        finally:
            del os.environ["SOFIA_NOW"]
        docs = documents.Documents(site, src=src, root=ROOT, release=False, host=HOST, page_meta=build.page_meta)
        index = docs.build_index()
        card = index[index.index('<a class="doc" id="terms"'):]
        card = card[:card.index("</a>")]
        self.assertIn('href="/documents/terms/261110" data-doc-link="current"', card, "the card goes to the one in force")
        self.assertNotIn("261104", card)
        self.assertNotIn("261201", card)
        self.assertNotIn('<ol class="tl">', index)
        for i, v in enumerate(terms["versions"]):
            page = docs.build_version(terms, i, v)
            picker = page[page.index('<details class="ver">'):]
            picker = picker[:picker.index("</details>")]
            self.assertIn(f"<summary>Versión del <b>{documents.short_date(v['effective'])}</b></summary>", picker)
            links = re.findall(r'<a href="/documents/terms/(\d+)"', picker)
            self.assertEqual(links, ["261201", "261110", "261104"], "every version, newest first")
            self.assertEqual(re.findall(r'<a href="/documents/terms/(\d+)" aria-current="page"', picker), [str(v["version"])])
            for word in ("vigente", "anunciada", "sustituida"):
                self.assertIn(f">{word}</span>", picker)

    # 12c. the manifest core ingests: every version, its originals with their sha256, and «what changes»
    def test_documents_manifest(self):
        registry = json.loads((SRC / "data" / "documents.json").read_text(encoding="utf-8"))["documents"]
        m = json.loads((self.out / "documents.json").read_text(encoding="utf-8"))
        self.assertEqual(m["origin"], HOST)
        self.assertEqual([d["id"] for d in m["documents"]], [d["id"] for d in registry])
        for doc, md in zip(registry, m["documents"]):
            self.assertEqual([v["version"] for v in md["versions"]], [v["version"] for v in doc["versions"]])
            for v, mv in zip(doc["versions"], md["versions"]):
                self.assertEqual(sorted(mv["locales"]), sorted(PUBLISHED), "one entry per i18n file")
                es = mv["locales"]["es"]
                self.assertEqual(es["sha256"], v["files"]["es"]["sha256"])
                self.assertEqual(hashlib.sha256(resolve(self.out, es["url"]).read_bytes()).hexdigest(), es["sha256"])
                self.assertIsNotNone(resolve(self.out, mv["url"]), mv["url"])
                self.assertEqual(mv["locales"]["pt-BR"]["sha256"], mv["locales"]["pt-PT"]["sha256"], "one /pt/ page, both texts")
                self.assertEqual(int(datetime.fromisoformat(mv["effective"]).strftime("%y%m%d")), mv["version"])
        self.assertFalse((self.out / "documents.json.sig").exists(), "only the release build signs")
        # From serial 1, core requires the kind of each document; it is the registry's.
        self.assertEqual(m["serial"], json.loads((SRC / "data" / "documents.json").read_text(encoding="utf-8"))["serial"])
        self.assertGreaterEqual(m["serial"], 1)
        self.assertEqual([d["kind"] for d in m["documents"]], [d["kind"] for d in registry])

    # 12g. what may be signed against the published manifest (plan 261103-cierre-legales D2, rutas-en-ingles R7): a
    # change with a serial not above, a published version missing or withdrawn too late, a new version already in
    # force or before published ones that do not include it, a document gone, a renamed one that changed
    def test_documents_signable(self):
        def docs_with(mutate=lambda reg: None):
            t = tempfile.mkdtemp()
            src = Path(t)
            shutil.copytree(SRC / "documents", src / "documents")
            shutil.copytree(SRC / "legal", src / "legal")
            (src / "data").mkdir()
            reg = json.loads((SRC / "data" / "documents.json").read_text(encoding="utf-8"))
            reg.pop("reset", None)  # the rules of continuity; the restart has its own case below
            for d in reg["documents"]:
                d.pop("withdrawn", None)  # what was withdrawn for real is not of this history: each case sets its own
            # The rules need a history: three more versions of the terms, announced, on the frozen file of the first.
            terms = next(d for d in reg["documents"] if d["id"] == "terms")
            first = terms["versions"][0]
            terms["versions"] = [first]
            for version, effective in ((261122, "2026-11-21T23:00:00Z"), (261123, "2026-11-22T23:00:00Z"), (261124, "2026-11-23T23:00:00Z")):
                terms["versions"].append({**first, "version": version, "effective": effective,
                                          "changes": {"es": f"Cambio {version}"}})
            mutate(reg)
            (src / "data" / "documents.json").write_text(json.dumps(reg), encoding="utf-8")
            return documents.Documents(build.Site(release=False), src=src, root=ROOT, release=False, host=HOST, page_meta=build.page_meta)
        now = datetime.fromisoformat("2026-11-04T12:00:00+00:00")
        here = docs_with()
        current = json.loads(here.manifest())
        terms = next(d for d in current["documents"] if d["id"] == "terms")
        def published(change):
            m = json.loads(json.dumps(current))
            change(m)
            return json.dumps(m)
        doc = lambda m, i: next(d for d in m["documents"] if d["id"] == i)
        def older(m):
            m["serial"] -= 1
        # The restart (registry `reset`): against a manifest of a lower serial, nothing of it needs to stay but its
        # documents; at the serial of the restart or above, the rules hold again.
        restarted = docs_with(lambda reg: reg.update(reset=reg["serial"]))
        def history(m):
            m["serial"] -= 1
            for d in m["documents"]:
                d["versions"] = [{**d["versions"][0], "version": 261001, "effective": "2026-10-01T00:00:00Z"}]
        self.assertEqual(restarted.signable(published(history), now), [])
        def history_and_gone(m):
            history(m)
            m["documents"].append({**m["documents"][0], "id": "gone"})
        self.assertIn("the document gone was published", " ".join(restarted.signable(published(history_and_gone), now)))
        def history_same_serial(m):
            for d in m["documents"]:
                d["versions"] = [{**d["versions"][0], "version": 261001, "effective": "2026-10-01T00:00:00Z"}]
        self.assertNotEqual(restarted.signable(published(history_same_serial), now), [])
        self.assertIn("no published manifest", " ".join(here.signable(None, now)))
        self.assertEqual(here.signable(here.manifest(), now), [])
        self.assertEqual(here.signable(published(older), now), [])
        # A lower serial than the published, even with the same content (core refuses it).
        def newer(m):
            m["serial"] += 1
        self.assertIn("below the published", " ".join(here.signable(published(newer), now)))
        # A published version that changed; one that only gains a language it did not list is fine.
        def changed(m):
            older(m)
            doc(m, "privacy")["versions"][0]["material"] = not doc(m, "privacy")["versions"][0]["material"]
        self.assertIn("was published and has changed", " ".join(here.signable(published(changed), now)))
        def fewer_languages(m):
            older(m)
            doc(m, "privacy")["versions"][0]["locales"].pop("it")
        self.assertEqual(here.signable(published(fewer_languages), now), [])
        # The same serial with other content.
        def same_serial(m):
            doc(m, "terms")["versions"][-1]["locales"]["es"]["changes"] = "other"
        self.assertIn("or the same with other content", " ".join(here.signable(published(same_serial), now)))
        # The rename: the published manifest has normas and ia with the same versions under their old paths.
        def before_rename(m):
            older(m)
            for d in m["documents"]:
                old = documents.RENAMES.get(d["id"])
                if old:
                    raw = json.dumps(d).replace(f"/documents/{d['id']}/", f"/documents/{old}/")
                    d.clear(); d.update(json.loads(raw)); d["id"] = old
        self.assertEqual(here.signable(published(before_rename), now), [])
        def renamed_and_changed(m):
            before_rename(m)
            doc(m, "normas")["versions"][0]["material"] = True
        self.assertIn("a renamed document keeps its versions", " ".join(here.signable(published(renamed_and_changed), now)))
        # A new version: in force before it is signed; or before published ones that do not include it.
        last, middle = terms["versions"][-1]["version"], terms["versions"][-3]["version"]
        def without(version):
            def change(m):
                older(m)
                doc(m, "terms")["versions"] = [v for v in doc(m, "terms")["versions"] if v["version"] != version]
            return change
        self.assertEqual(here.signable(published(without(last)), now), [])
        late = datetime.fromisoformat(terms["versions"][-1]["effective"]) + timedelta(days=1)
        self.assertIn("comes into force before core can see it", " ".join(here.signable(published(without(last)), late)))
        soon = datetime.fromisoformat(terms["versions"][-1]["effective"]) - timedelta(hours=1)
        self.assertIn("comes into force before core can see it", " ".join(here.signable(published(without(last)), soon)))
        self.assertIn(f"comes before {last}", " ".join(here.signable(published(without(middle)), now)))
        includes = docs_with(lambda reg: [v.setdefault("includes", []).append(middle) for d in reg["documents"] if d["id"] == "terms"
                                          for v in d["versions"] if v["version"] > middle])
        self.assertEqual(includes.signable(published(without(middle)), now), [])
        # A published version missing, or withdrawn within the margin; a document gone.
        extra = dict(terms["versions"][-1], version=261201, effective="2026-12-01T00:00:00+01:00", url="/documents/terms/261201")
        def with_extra(m):
            older(m)
            doc(m, "terms")["versions"].append(extra)
        self.assertIn("261201 was published and is neither listed nor withdrawn", " ".join(here.signable(published(with_extra), now)))
        withdrawing = docs_with(lambda reg: [d.update(withdrawn=[261201]) for d in reg["documents"] if d["id"] == "terms"])
        self.assertEqual(withdrawing.signable(published(with_extra), now), [])
        self.assertIn("withdrawn less than", " ".join(withdrawing.signable(published(with_extra), datetime.fromisoformat("2026-11-30T22:00:00+00:00"))))
        # A new version before a withdrawn one needs no `includes` from it.
        def with_extra_without_last(m):
            with_extra(m)
            doc(m, "terms")["versions"] = [v for v in doc(m, "terms")["versions"] if v["version"] != last]
        replacing = docs_with(lambda reg: [d.update(withdrawn=[261201]) for d in reg["documents"] if d["id"] == "terms"])
        self.assertEqual(replacing.signable(published(with_extra_without_last), now), [])
        def gone(m):
            older(m)
            m["documents"].append({"id": "extra", "kind": "information", "versions": []})
        self.assertIn("the document extra was published", " ".join(here.signable(published(gone), now)))
        # A document removed on purpose (`removed`, plan 261123 D18) may leave; one removed and still listed may not.
        removing = docs_with(lambda reg: reg.update(removed=["extra"]))
        self.assertEqual(removing.signable(published(gone), now), [])
        listed = docs_with(lambda reg: reg.update(removed=["terms"]))
        self.assertIn("the document terms is removed and still in the manifest", " ".join(listed.signable(here.manifest(), now)))

    # 12d. the registry's contract: the build refuses a frozen file that changed, a version that is not the
    # Madrid date of its effective time, two versions of a document on one day, and a release without every
    # «what changes»
    def test_documents_registry_refuses(self):
        def attempt(mutate, release=False):
            with tempfile.TemporaryDirectory() as t:
                src = Path(t)
                shutil.copytree(SRC / "documents", src / "documents")
                shutil.copytree(SRC / "legal", src / "legal")
                (src / "data").mkdir()
                reg = json.loads((SRC / "data" / "documents.json").read_text(encoding="utf-8"))
                mutate(reg, src)
                (src / "data" / "documents.json").write_text(json.dumps(reg), encoding="utf-8")
                site = build.Site(release=False)
                return documents.Documents(site, src=src, root=ROOT, release=release, host=HOST, page_meta=build.page_meta)

        attempt(lambda reg, src: None)  # the registry as it is passes

        def tamper(reg, src):
            f = src / "documents" / reg["documents"][0]["versions"][0]["files"]["es"]["path"]
            f.write_bytes(f.read_bytes() + b" ")
        def wrong_date(reg, src):
            reg["documents"][0]["versions"][-1]["version"] += 1
        def same_day(reg, src):
            vs = reg["documents"][0]["versions"]
            vs.append(dict(vs[-1]))
        def changes_on_first(reg, src):
            reg["documents"][0]["versions"][0]["changes"] = {"es": "x"}
        def withdrawn_and_listed(reg, src):
            reg["documents"][0]["withdrawn"] = [reg["documents"][0]["versions"][-1]["version"]]
        def includes_later(reg, src):
            vs = reg["documents"][0]["versions"]
            vs[0]["includes"] = [vs[-1]["version"]]
        def bad_serial(reg, src):
            reg["serial"] = -1
        for name, mutate in (("tampered", tamper), ("date", wrong_date), ("same day", same_day), ("first", changes_on_first),
                             ("withdrawn and listed", withdrawn_and_listed), ("includes a later one", includes_later),
                             ("serial", bad_serial)):
            with self.subTest(name), self.assertRaises(documents.DocumentsError):
                attempt(mutate)
        incomplete = any(v["changes"] and len(v["changes"]) < len(PUBLISHED)
                         for d in json.loads((SRC / "data" / "documents.json").read_text(encoding="utf-8"))["documents"]
                         for v in d["versions"][1:])
        if incomplete:
            with self.assertRaises(documents.DocumentsError):
                attempt(lambda reg, src: None, release=True)

    # 12e. the release signs the manifest with Ed25519, and the signature verifies with the public key
    def test_documents_manifest_signature(self):
        if not shutil.which("openssl"):
            self.skipTest("openssl not installed")
        with tempfile.TemporaryDirectory() as t:
            key, pub, sig = Path(t) / "k.pem", Path(t) / "k.pub", Path(t) / "m.sig"
            subprocess.run(["openssl", "genpkey", "-algorithm", "ed25519", "-out", str(key)], check=True, capture_output=True)
            subprocess.run(["openssl", "pkey", "-in", str(key), "-pubout", "-out", str(pub)], check=True, capture_output=True)
            os.environ[documents.SIGNING_KEY_ENV] = str(key)
            try:
                site = build.Site(release=False)
                docs = documents.Documents(site, src=SRC, root=ROOT, release=False, host=HOST, page_meta=build.page_meta)
                signature = docs.sign(self.out / "documents.json")
            finally:
                del os.environ[documents.SIGNING_KEY_ENV]
            sig.write_bytes(base64.b64decode(signature))
            ok = subprocess.run(["openssl", "pkeyutl", "-verify", "-pubin", "-inkey", str(pub), "-rawin",
                                 "-in", str(self.out / "documents.json"), "-sigfile", str(sig)], capture_output=True)
            self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
            tampered = Path(t) / "m.json"
            tampered.write_bytes((self.out / "documents.json").read_bytes().replace(b'"material":false', b'"material":true', 1))
            bad = subprocess.run(["openssl", "pkeyutl", "-verify", "-pubin", "-inkey", str(pub), "-rawin",
                                  "-in", str(tampered), "-sigfile", str(sig)], capture_output=True)
            self.assertNotEqual(bad.returncode, 0, "a changed manifest must not verify")
        # The real public key ships beside the encrypted private one.
        self.assertTrue((ROOT / "secrets" / "documents-signing.pub.pem").is_file())

    # 13. deterministic, and docs/ is up to date with src/
    def test_deterministic_and_committed_output_current(self):
        with tempfile.TemporaryDirectory() as t:
            build.Site(release=False).build(Path(t) / "again")
            a = {p.relative_to(Path(t) / "again"): p.read_bytes() for p in (Path(t) / "again").rglob("*") if p.is_file()}
        b = {p.relative_to(self.out): p.read_bytes() for p in self.out.rglob("*") if p.is_file()}
        self.assertEqual(a.keys(), b.keys())
        self.assertTrue(all(a[k] == b[k] for k in a), "build is not deterministic")
        docs = ROOT / "docs"
        if docs.exists():
            # The signature is written by the signed build only (the key is Israel's); it is checked against the
            # manifest it signs, not against a draft build that has none. Finder's .DS_Store is ignored by git.
            c = {p.relative_to(docs): p.read_bytes() for p in docs.rglob("*")
                 if p.is_file() and p.name not in ("documents.json.sig", ".DS_Store")}
            stale = sorted(str(k) for k in set(b) | set(c) if b.get(k) != c.get(k))
            self.assertEqual(stale, [], "docs/ is stale: run python3 tools/build.py")
            sig = docs / "documents.json.sig"
            if sig.exists() and shutil.which("openssl"):
                with tempfile.TemporaryDirectory() as t:
                    raw = Path(t) / "m.sig"
                    raw.write_bytes(base64.b64decode(sig.read_text()))
                    ok = subprocess.run(["openssl", "pkeyutl", "-verify", "-pubin", "-inkey", str(ROOT / "secrets" / "documents-signing.pub.pem"),
                                         "-rawin", "-in", str(docs / "documents.json"), "-sigfile", str(raw)], capture_output=True)
                    self.assertEqual(ok.returncode, 0, "docs/documents.json.sig does not sign docs/documents.json: sign again")

    # 14. what the stores and the LSSI ask the site to show
    def test_store_and_lssi_requirements(self):
        for page, text in self.pages.items():
            self.assertRegex(text, r'href="/legal"', f"{page}: LSSI art. 10 link")
            self.assertIn("PROGRAMSAN, S.L.", text, page)
        for c in LOC["order"]:
            delete = self.pages[self.site.out_path("delete-account", c)]
            self.assertIn("SofIA", delete)
            self.assertIn("hello@sofia.ismx.app", delete, f"{c}: a way to ask without the app")
            self.assertRegex(delete, r"3\s?(años|years|anys|ans|anos|Jahre|anni|年)", f"{c}: retention")
            self.assertIn("hello@sofia.ismx.app", self.pages[self.site.out_path("help", c)])
            privacy = self.site.url(build.PRIVACY_BASIC, c)
            self.assertIn(f'href="{privacy}"', self.pages[self.site.out_path("index", c)], f"{c}: privacy in the footer")
            if c != "es":
                summary = self.pages[self.site.out_path(build.PRIVACY_BASIC, c)]
                self.assertIn('href="/privacy" hreflang="es"', summary, f"{c}: the summary leads to the binding text")
                self.assertIn("legal@sofia.ismx.app", summary, f"{c}: privacy contact")
                self.assertIn("B40623829", summary, f"{c}: controller")
                # No data protection officer is designated (02-running/audit/261217-dpo-no-designacion.md): no text names one.
                self.assertNotIn("dpo@", summary, f"{c}: a data protection officer that does not exist")
        # The drafts of every legal text, in every language: the published versions follow when they come into force.
        for draft in sorted((build.SRC / "legal").rglob("*.html")):
            self.assertNotIn("dpo@", draft.read_text(encoding="utf-8"), f"{draft}: a data protection officer that does not exist")

    # 14b. the Spanish policy and its summaries point at each other, and legal tables read on a phone
    def test_privacy_summaries_and_legal_tables(self):
        full = self.pages["privacy.html"]
        for c in LOC["order"]:
            self.assertIn(f'hreflang="{LOC["locales"][c]["hreflang"]}" href="{build.HOST}{self.site.url(build.PRIVACY_BASIC, c)}"', full, c)
        self.assertFalse(Path(self.out, "privacy-basic.html").exists())
        for page in build.LEGAL_PAGES:
            text = self.pages[f"{page}.html"]
            self.assertNotIn("<td>", text, f"{page}: a cell without its column label")

    # 14c. every versioned legal text says since when it is in force, and the LSSI data are complete
    def test_legal_dates_and_lssi_data(self):
        for page in build.LEGAL_PAGES:
            path = build.SRC / "legal" / f"{page}.html"
            if not path.exists():
                continue
            meta, _ = build.page_meta(path.read_text(encoding="utf-8"))
            text = self.pages[f"{page}.html"]
            if "version" in meta and "since" not in meta:
                # A version announced but not yet dated: the draft shows it pending, the release refuses it.
                self.assertIn('Vigente desde el <b><span class="pending">', text, page)
                continue
            self.assertRegex(text, r"Vigente desde el(?:</span>)?\s*<b>\d{1,2} de [a-z]+ de \d{4}</b>", page)
            if "version" in meta:
                self.assertRegex(meta.get("since", ""), r"^\d{1,2} de [a-z]+ de \d{4}$", f"{page}: since")
        legal = self.pages["legal.html"]
        for fact in ("B40623829", "Monte Carmelo, 6, BO", "46019 Valencia", "tomo 10772", "libro 8051",
                     "folio 14", "hoja V-191053", "hello@sofia.ismx.app"):
            self.assertIn(fact, legal)

    # 14d. a translated legal text: same sections, tables and figures as the Spanish one, its own
    # language in the frame, reciprocal hreflang, and a footer link from every page in every language
    def test_translated_legal(self):
        for page, codes in build.TRANSLATED_LEGAL.items():
            es = self.pages[f"{page}.html"]
            es_ids = re.findall(r'<section id="([^"]+)">\n<h2>', es)
            def figures(text):
                tables = re.findall(r"<table>.*?</table>", text, flags=re.S)
                return [re.sub(r"[.,\s\u202f]", "", n) for tb in tables for n in re.findall(r"\d[\d.,\s\u202f]*\d|\d", re.sub(r"<[^>]+>", " ", tb))]
            def prose(text):
                # deadlines, prices and counts said in the running text: the same multiset in every language
                body = re.sub(r"<table>.*?</table>|<[^>]+>|B40623829|\{path:[^}]*\}", " ", text.split('<article class="prose">', 1)[1].split("</article>", 1)[0], flags=re.S)
                return sorted(re.sub(r"[.,\s]", "", n) for n in re.findall(r"\d{1,3}(?:[.,\u00a0\u202f]\d{3})+(?!\d)|\d+(?:[.,]\d+)?", body))
            es_src = build.page_meta((build.SRC / "legal" / f"{page}.html").read_text(encoding="utf-8"))[0]
            expected = {(LOC["locales"][c]["hreflang"], self.site.url(page, c)) for c in ["es", *codes]} | {("x-default", f"/{page}")}
            for c in codes:
                cfg = LOC["locales"][c]
                rel = f"{cfg['dir']}/{page}.html"
                text = self.pages[rel]
                self.assertIn(f'<html lang="{cfg["lang"]}">', text, rel)
                articles = re.findall(r'<div data-v="[^"]+"[^>]*>(.*?)</div>\n(?=<div data-v|</main>)', text, flags=re.S) or [text]
                self.assertEqual(len(articles), 2 if "variant" in cfg else 1, rel)
                for art in articles:
                    self.assertEqual(re.findall(r'<section (?:data-)?id="([^"]+)">\n<h2>', art), es_ids, rel)
                    self.assertEqual(figures(art), figures(es), rel)
                    self.assertEqual(prose(art), prose(es), rel)
                    self.assertNotIn("Vigente desde", art, rel)
                    self.assertNotIn("En esta página", art, rel)
                alts = set(re.findall(r'<link rel="alternate" hreflang="([^"]+)" href="https://www\.sofia\.ismx\.app([^"]+)">', text))
                self.assertEqual(alts, expected, rel)
                self.assertIn(f'<link rel="canonical" href="{HOST}/{cfg["dir"]}/{page}">', text, rel)
                self.assertIn('data-i18n="legal.translated"', text, rel)
                for f in {cfg["file"], cfg.get("variant", {}).get("file", cfg["file"])}:
                    meta = build.page_meta((build.SRC / "legal" / f / f"{page}.html").read_text(encoding="utf-8"))[0]
                    self.assertEqual(meta["version"], es_src["version"], f)
            self.assertEqual(set(re.findall(r'<link rel="alternate" hreflang="([^"]+)" href="https://www\.sofia\.ismx\.app([^"]+)">', es)), expected)
            for c in LOC["order"]:
                index = self.pages[self.site.out_path("index", c)]
                href = f"/{page}" if c == "es" else f"/{LOC['locales'][c if c in codes else build.FALLBACK_LEGAL]['dir']}/{page}"
                self.assertIn(f'data-i18n="foot.{page}" href="{href}"', index, c)
                self.assertNotIn('data-i18n="legal.translated"', index, c)

    # 14e. the /pt/ legal text switches with the rest of the page, and the switch covers its chrome
    def test_translated_legal_portuguese_variant(self):
        for page, codes in build.TRANSLATED_LEGAL.items():
            if "pt" not in codes:
                continue
            text = self.pages[f"pt/{page}.html"]
            self.assertIn('<div data-v="pt-BR">', text)
            self.assertIn('<div data-v="pt-PT" lang="pt-PT" hidden>', text)
            data = json.loads(re.search(r"window\.SOFIA=(.*?);</script>", text).group(1))
            keys = set(re.findall(r'data-i18n(?:-aria|-title)?="([^"]+)"', text))
            self.assertEqual(sorted(keys - set(data["variant"]["dict"])), [])
            js = (self.out / "assets" / "site.js").read_text(encoding="utf-8")
            self.assertIn("querySelectorAll('[data-v]')", js)

    # 14g. no page repeats an id (the hidden Portuguese text keeps its own in data-id)
    def test_no_duplicate_ids(self):
        for rel, text in self.pages.items():
            ids = re.findall(r'<[a-zA-Z][^>]*?\sid="([^"]+)"', text)
            self.assertEqual(sorted({i for i in ids if ids.count(i) > 1}), [], rel)

    # 14f. a note left for whoever publishes (⟨chat⟩, ⟨PENDIENTE…⟩) never reaches the release build
    def test_release_refuses_notes(self):
        with tempfile.TemporaryDirectory() as t:
            f = Path(t) / "x.html"
            f.write_text("<p>a <!--⟨chat⟩-->b</p>", encoding="utf-8")
            draft, release = build.Site(release=False), build.Site(release=True)
            old, build.SRC = build.SRC, Path(t)
            try:
                self.assertIn("⟨chat⟩", draft.source(f))
                with self.assertRaises(build.BuildError):
                    release.source(f)
                f.write_text("<p>a <!-- comentario --> b</p>", encoding="utf-8")
                release.source(f)
            finally:
                build.SRC = old
        for rel, text in self.pages.items():
            self.assertNotIn("⟨", re.sub(r"<!--⟨[^>]*-->", "", text), rel)
        with tempfile.TemporaryDirectory() as t:
            f = Path(t) / "y.json"
            f.write_text('{"k": "a <!-- ver ⟨chat⟩\n con el plan --> b"}', encoding="utf-8")
            old, build.SRC = build.SRC, Path(t)
            try:
                with self.assertRaises(build.BuildError):
                    release.source(f)
            finally:
                build.SRC = old

    # 15. no generated page falls under a universal-link pattern of the AASA
    def test_pages_outside_universal_links(self):
        aasa = json.loads((SRC / "static" / ".well-known" / "apple-app-site-association").read_text(encoding="utf-8"))
        comps = [c["/"] for c in aasa["applinks"]["details"][0]["components"]]
        rx = [re.compile("^" + re.escape(c).replace(r"\*", ".*") + "$") for c in comps]
        urls = {self.site.url(p, c) for p in build.LOCALIZED_PAGES for c in LOC["order"]} | {f"/{p}" for p in build.LEGAL_PAGES}
        for u in urls:
            for r in rx:
                self.assertIsNone(r.match(u), f"{u} would open the app ({r.pattern})")

    # 21. /licenses: the credits the data licenses ask for, and where the app keeps its open-source notices. Its
    #     address answers for good: the footer of every frozen legal document links it.
    def test_licenses_page(self):
        page = self.pages[f"{build.LICENSES_PAGE}.html"]
        for href in ("https://www.openstreetmap.org/copyright", "https://db-ip.com",
                     "https://creativecommons.org/licenses/by/4.0/", "mailto:legal@sofia.ismx.app"):
            self.assertIn(f'href="{href}"', page)
        self.assertIn("IP Geolocation by", page)
        self.assertIn("Licencias de código abierto", page.split('id="licenses-app"')[1].split("</section>")[0])
        self.assertIn(f'href="/{build.LICENSES_PAGE}"', self.pages["index.html"], "the footer links /licenses")
        aasa = json.loads((SRC / "static" / ".well-known" / "apple-app-site-association").read_text(encoding="utf-8"))
        for c in aasa["applinks"]["details"][0]["components"]:
            self.assertIsNone(re.match("^" + re.escape(c["/"]).replace(r"\*", ".*") + "$", f"/{build.LICENSES_PAGE}"))

    # 21b. /authorities and /en/authorities (plan 261124-autoridades A11): numbered sections with their table of
    #      contents and the date it was updated, each language pointing at the other; every footer links the
    #      visitor's language or the English page; the sitemap lists both; no universal link swallows it.
    def test_authorities_page(self):
        es, en = self.pages["authorities.html"], self.pages["en/authorities.html"]
        for page, lang, since in ((es, "es", "Actualizada el"), (en, "en", "Updated on")):
            self.assertIn(f'<html lang="{lang}"', page)
            self.assertIn(since, page)
            self.assertIn('<span class="n grad-text">1</span>', page)
            self.assertIn('class="toc"', page)
            self.assertIn("legal@sofia.ismx.app", page)
            for hl, href in (("es", "/authorities"), ("en", "/en/authorities"), ("x-default", "/authorities")):
                self.assertIn(f'<link rel="alternate" hreflang="{hl}" href="{HOST}{href}">', page)
        self.assertIn(f'<link rel="canonical" href="{HOST}/en/authorities">', en)
        self.assertIn('href="/authorities"', self.pages["index.html"], "the Spanish footer links the Spanish guide")
        for page in ("en/index.html", "fr/index.html", "de/help.html"):
            self.assertIn('href="/en/authorities"', self.pages[page], f"{page}: a language without the guide links the English one")
        sitemap = (self.out / "sitemap.xml").read_text(encoding="utf-8")
        self.assertIn(f"<loc>{HOST}/authorities</loc>", sitemap)
        self.assertIn(f"<loc>{HOST}/en/authorities</loc>", sitemap)
        aasa = json.loads((SRC / "static" / ".well-known" / "apple-app-site-association").read_text(encoding="utf-8"))
        for c in aasa["applinks"]["details"][0]["components"]:
            for path in ("/authorities", "/en/authorities"):
                self.assertIsNone(re.match("^" + re.escape(c["/"]).replace(r"\*", ".*") + "$", path), path)

    # 16. 404 is served at any depth: nothing relative, no index
    def test_404_works_at_any_depth(self):
        text = self.pages["404.html"]
        self.assertIn('<meta name="robots" content="noindex">', text)
        self.assertNotIn('rel="canonical"', text)
        for tag, attr, url in parse(text).refs:
            self.assertTrue(url.startswith(("/", "#", "mailto:", "https://")), f"relative {tag} {attr}={url}")

    # 16b. `hidden` wins over any `display` of the stylesheet: what the build ships hidden stays out of sight until
    #      site.js shows it (the friend's code and «Open in SofIA» of a shared link, the views of 404.html).
    def test_hidden_attribute_wins(self):
        css = (self.out / "assets" / "site.css").read_text(encoding="utf-8")
        self.assertRegex(css, r"(?m)^\[hidden\]\s*\{\s*display:\s*none\s*!important;?\s*\}")

    # 16c. a frozen original is drawn by today's stylesheet and script, which it loads: every class it uses has a
    #      rule, what its layout and its Portuguese variant hang from is still there, and every asset it names exists.
    def test_frozen_originals_are_still_drawn(self):
        css = (self.out / "assets" / "site.css").read_text(encoding="utf-8")
        js = (self.out / "assets" / "site.js").read_text(encoding="utf-8")
        classes, assets = set(), set()
        for path in (SRC / "documents").rglob("*.html"):
            text = path.read_text(encoding="utf-8")
            classes |= {c for m in re.findall(r'class="([^"]+)"', text) for c in m.split()}
            assets |= set(re.findall(r'="(?:%s)?(/assets/[^"?#]+)' % re.escape(HOST), text))
        self.assertGreater(len(classes), 30); self.assertGreater(len(assets), 5)
        for c in sorted(classes):
            self.assertTrue(re.search(r"\.%s(?![\w-])" % re.escape(c), css), f"no rule for .{c}")
        for needle in ("td[data-label]::before", "html.pt-swap body", "scroll-margin-top: 110px", "[hidden] { display: none !important; }"):
            self.assertTrue(needle in css, f"site.css lost {needle}")
        for needle in ("[data-v]", "[data-was~=", "pt-swap", "[data-i18n]"):
            self.assertTrue(needle in js, f"site.js lost {needle}")
        # The preview image of the versions frozen before each language had its own card: its file left the site.
        for a in sorted(assets - {"/assets/img/og.jpg"}):
            self.assertTrue((self.out / a.lstrip("/")).is_file(), f"{a} is gone")

    # 13b. same output under another hash seed, in another process
    def test_deterministic_across_processes(self):
        import subprocess
        with tempfile.TemporaryDirectory() as t:
            env = dict(os.environ, PYTHONHASHSEED="12345")
            subprocess.run([sys.executable, str(ROOT / "tools" / "build.py"), "--out", f"{t}/o"], check=True, env=env, capture_output=True)
            a = {p.relative_to(Path(t) / "o"): p.read_bytes() for p in (Path(t) / "o").rglob("*") if p.is_file()}
        b = {p.relative_to(self.out): p.read_bytes() for p in self.out.rglob("*") if p.is_file()}
        self.assertEqual(sorted(k for k in set(a) | set(b) if a.get(k) != b.get(k)), [])

    # 17. the release build refuses pending fields, and a failed build keeps the previous output
    def test_release_refuses_pending_and_keeps_output(self):
        with tempfile.TemporaryDirectory() as t:
            out = Path(t) / "docs"
            build.Site(release=False).build(out)
            before = sorted(p.relative_to(out) for p in out.rglob("*"))
            site = build.Site(release=True)
            site.tpl["footer"] += "{{pending:probe}}"
            with self.assertRaises(build.BuildError):
                site.build(out)
            self.assertEqual(sorted(p.relative_to(out) for p in out.rglob("*")), before)
            self.assertEqual([p.name for p in Path(t).iterdir()], ["docs"], "temporary build left behind")

    # 18. merge gate: with SOFIA_RELEASE=1 the committed docs/ must be the release build
    def test_committed_docs_are_release(self):
        if os.environ.get("SOFIA_RELEASE") != "1":
            self.skipTest("SOFIA_RELEASE not set (run before merging to main)")
        with tempfile.TemporaryDirectory() as t:
            build.Site(release=True).build(Path(t) / "rel")
            docs = ROOT / "docs"
            stale = [str(p.relative_to(Path(t) / "rel")) for p in (Path(t) / "rel").rglob("*") if p.is_file()
                     and (docs / p.relative_to(Path(t) / "rel")).read_bytes() != p.read_bytes()]
            self.assertEqual(stale, [])
        for p in (ROOT / "docs").rglob("*.html"):
            self.assertNotIn('class="pending"', p.read_text(encoding="utf-8"), p)


class InForceTest(unittest.TestCase):
    """D1 (plan 261103-cierre-legales): a legal root page is the frozen original in force, in today's frame."""

    @staticmethod
    def site(now: str):
        os.environ["SOFIA_NOW"] = now
        try:
            site = build.Site(release=False)
        finally:
            del os.environ["SOFIA_NOW"]
        site.documents = documents.Documents(site, src=SRC, root=ROOT, release=False, host=build.HOST,
                                             page_meta=build.page_meta)
        return site

    @staticmethod
    def main(page: str) -> str:
        return page[page.index("<main>\n") + len("<main>\n"):page.rindex("</main>")]

    # 14a. every root page shows the text of its version in force, and the source (a draft) never reaches it
    def test_root_is_the_original_in_force(self):
        site = self.site("2026-11-04T12:00:00Z")
        for doc in site.documents.docs:
            v = site.documents.in_force(doc, site.now)
            if v is None:  # a document published later than that day: nothing in force yet
                continue
            frozen = (SRC / "documents" / v["files"]["es"]["path"]).read_text(encoding="utf-8")
            root = self.main(site.build_legal(doc["web"]))
            for section in re.findall(r'<section id="[^"]+"[^>]*>\s*<h2>.*?</h2>', frozen, re.S):
                self.assertIn(section, root, f"{doc['web']}: the text of {v['version']}")
            self.assertNotRegex(root, r'class="meta-pills"><span>[^<]*\d', doc["web"])
            for code in v["files"]:
                if code != "es":
                    page = site.build_legal_translated(doc["web"], code)
                    self.assertIn(site.documents.frozen_page(doc, v, code)["main"], page, f"{doc['web']} {code}")

    # 14a'. a language the version in force was not published in keeps the newest version in force that was, never
    # the draft of src/legal/<lang>/
    def test_translation_lags_behind_never_the_draft(self):
        site = self.site("2026-12-01T00:00:00Z")
        doc = site.documents.by_web("guardian")
        # The newest version before that day, translated; the ones registered after it are not part of this story.
        last = next(v for v in reversed(doc["versions"]) if v["version"] < 261130)
        doc["versions"] = [v for v in doc["versions"] if v["version"] <= last["version"]]
        doc["versions"].append({**last, "version": 261130, "effective": "2026-11-29T23:00:00Z",
                                "files": {"es": last["files"]["es"]}})
        page = site.build_legal_translated("guardian", "en")
        self.assertIn(site.documents.frozen_page(doc, last, "en")["main"], page)
        doc["versions"] = [{**last, "files": {"es": last["files"]["es"]}}]
        with self.assertRaises(build.BuildError):
            site.build_legal_translated("guardian", "en")

    # 14b. the root changes version at the instant the next one comes into force, not a second before
    def test_root_changes_at_the_effective_instant(self):
        def with_next(now):
            site = self.site(now)
            doc = site.documents.by_web("crisis")
            first = doc["versions"][0]
            doc["versions"].append({**first, "version": 261201, "effective": "2026-11-30T23:00:00Z",
                                    "files": {"es": {**first["files"]["es"], "path": "guidelines/261104.html"}}})
            return site.build_legal("crisis")
        eve, day = with_next("2026-11-30T22:59:59Z"), with_next("2026-11-30T23:00:00")  # no zone: UTC
        self.assertIn("Protocolo de crisis", eve)
        self.assertNotIn('id="nudity"', eve)
        self.assertIn('id="nudity"', day)

    # 14c. a frozen original's link to a route renamed later points at its new name; its bytes stay at /original/
    def test_renamed_links(self):
        text = '<a href="/normas">a</a> <a href="/normas#acoso">b</a> <a href="/ia">c</a> <a href="/ia#x">d</a> ' \
               '<a href="/documents/ia/">e</a> <a href="/en/documents/normas/261019">f</a> <a href="/iana">g</a>'
        self.assertEqual(documents.Documents.renamed(text),
                         '<a href="/guidelines">a</a> <a href="/guidelines#acoso">b</a> <a href="/ai">c</a> <a href="/ai#x">d</a> '
                         '<a href="/documents/ai/">e</a> <a href="/en/documents/guidelines/261019">f</a> <a href="/iana">g</a>')

    # 14d. a section renamed keeps its old id in data-was (site.js lands a link to it on the section)
    def test_old_anchor_kept(self):
        page = self.site("2026-11-26T12:00:00Z").build_legal("guidelines")
        self.assertIn('<section id="law" data-was="ley">\n<h2>', page)
        self.assertIn('<h3 id="harassment" data-was="acoso">', page)
        self.assertIn('href="#law"', page)
        self.assertIn("data-was~=", (SRC / "assets" / "site.js").read_text(encoding="utf-8"))
        for old in ("acoso", "sexual-explicito", "imagenes-intimas", "diario", "menores"):
            self.assertIn(f'data-was="{old}"', page, old)
        # The frame keeps it when it renders a draft (what --freeze writes).
        draft = self.site("2026-11-04T12:00:00Z").build_legal_source("guidelines")
        self.assertIn('<section id="law" data-was="ley">\n<h2>', draft)

    # 14e. --freeze refuses what it must not write
    def test_freeze_refuses(self):
        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(build.freeze("terms", "26112"), 2)
            self.assertEqual(build.freeze("nothing", "261127"), 2)
            self.assertEqual(build.freeze("terms", "261104"), 1)  # already frozen

    # 14f. a build that does not sign keeps the signature of the same manifest, and drops it for another one
    def test_unsigned_build_keeps_the_signature(self):
        with tempfile.TemporaryDirectory() as t:
            out = Path(t) / "docs"
            build.Site(release=False).build(out)
            (out / "documents.json.sig").write_text("SIG", encoding="utf-8")
            build.Site(release=False).build(out)
            self.assertEqual((out / "documents.json.sig").read_text(encoding="utf-8"), "SIG")
            (out / "documents.json").write_text("{}", encoding="utf-8")
            build.Site(release=False).build(out)
            self.assertFalse((out / "documents.json.sig").exists())


class BrowserTest(unittest.TestCase):
    """Behaviour that only exists in the browser: Portuguese variant, language suggestion, 404 router.
    Served by a tiny server that answers like Pages (extensionless .html, 404.html, folder redirect)."""

    @classmethod
    def setUpClass(cls):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            raise unittest.SkipTest("playwright not installed")
        import http.server, threading
        cls.tmp = tempfile.TemporaryDirectory()
        out = Path(cls.tmp.name) / "docs"
        build.Site(release=False).build(out)

        class Pages(http.server.SimpleHTTPRequestHandler):
            def __init__(self, *a, **k): super().__init__(*a, directory=str(out), **k)
            def log_message(self, *a): pass
            def send_head(self):
                path = self.path.split("?")[0]
                fs = out / path.lstrip("/")
                if fs.is_dir() and not path.endswith("/"):
                    self.send_response(301); self.send_header("Location", path + "/"); self.end_headers(); return None
                if not fs.exists() and Path(str(fs) + ".html").exists():
                    self.path = path + ".html"
                elif not fs.exists() or (fs.is_dir() and not (fs / "index.html").exists()):
                    f = open(out / "404.html", "rb"); self.send_response(404)
                    self.send_header("Content-Type", "text/html; charset=utf-8"); self.end_headers(); return f
                return super().send_head()

        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Pages)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close(); cls.pw.stop(); cls.server.shutdown(); cls.tmp.cleanup()

    def page(self, url, locale="es-ES", ua=None):
        ctx = self.browser.new_context(locale=locale, user_agent=ua) if ua else self.browser.new_context(locale=locale)
        p = ctx.new_page(); errors = []
        p.on("pageerror", lambda e: errors.append(str(e)))
        p.goto(self.base + url); p.wait_for_timeout(250)
        self.addCleanup(ctx.close)
        return p, errors

    def test_old_anchor_lands_on_the_renamed_section(self):
        p, err = self.page("/documents/guidelines/original/261104#acoso")
        self.assertEqual(p.evaluate("location.hash"), "#harassment")
        p.wait_for_function("Math.abs(document.getElementById('harassment').getBoundingClientRect().top - 110) < 40",
                            timeout=3000)
        p2, _ = self.page("/documents/guidelines/original/261104#nothing-here")
        self.assertEqual(p2.evaluate("location.hash"), "#nothing-here")
        self.assertEqual(err, [])

    def test_portuguese_variant(self):
        p, err = self.page("/pt/", "pt-PT")
        self.assertEqual(p.evaluate("document.documentElement.lang"), "pt-PT")
        self.assertIn("A tua história", p.inner_text("h1"))
        self.assertIn("A tua história", p.title())
        p2, _ = self.page("/pt/?v=br", "pt-PT")
        self.assertEqual(p2.evaluate("document.documentElement.lang"), "pt-BR")
        self.assertTrue(p2.is_visible("body"))
        self.assertEqual(err, [])

    def test_language_suggestion_only_for_other_languages(self):
        p, _ = self.page("/help", "en-US")
        self.assertTrue(p.is_visible("#suggest"))
        self.assertEqual(p.get_attribute("#suggest a", "href"), "/en/help")
        p.click("#suggest .x")
        p2 = p.context.new_page(); p2.goto(self.base + "/help"); p2.wait_for_timeout(200)
        self.assertFalse(p2.is_visible("#suggest"), "dismissal is remembered")
        p3, _ = self.page("/", "es-ES")
        self.assertFalse(p3.is_visible("#suggest"))

    def test_shared_link_shows_only_what_applies(self):
        # On a computer there is no app to open and no friend's code to copy: neither shows.
        p, err = self.page("/entry?code=K7Q2M9X")
        self.assertTrue(p.is_visible("#shared"))
        self.assertFalse(p.is_visible("#shared-code")); self.assertFalse(p.is_visible("#open-app"))
        self.assertTrue(p.is_visible("#hint-desktop"))
        p2, _ = self.page("/referral?code=abcd-1234")
        self.assertTrue(p2.is_visible("#shared-code")); self.assertEqual(p2.inner_text("#referral-code"), "ABCD-1234")
        self.assertFalse(p2.is_visible("#open-app"))
        self.assertEqual(err, [])

    def test_language_button_says_the_language_of_the_page(self):
        # 404.html is written in Spanish and site.js puts it in the browser's language: the button follows.
        p, err = self.page("/entry?code=K7Q2M9X", "de-DE")
        self.assertEqual(p.evaluate("document.documentElement.lang"), "de")
        self.assertEqual(p.inner_text(".lang-code"), "DE")
        self.assertEqual([a.inner_text() for a in p.query_selector_all('.foot-lang [aria-current]')], ["Deutsch"])
        p2, _ = self.page("/entry?code=K7Q2M9X", "pt-PT")
        self.assertEqual(p2.inner_text(".lang-code"), "PT")
        p3, _ = self.page("/entry?code=K7Q2M9X", "ja-JP")
        self.assertEqual(p3.inner_text(".lang-code"), "ES")
        self.assertEqual(err, [])

    def test_help_contact_icon_keeps_its_size(self):
        p, err = self.page("/help")
        self.assertLessEqual(p.evaluate("document.querySelector('.contact .ic').getBoundingClientRect().width"), 64)
        self.assertEqual(err, [])

    def test_the_rings_of_a_page_head_stay_behind_it(self):
        box = """(() => { const m = document.querySelector('.page-hero .mesh'), c = getComputedStyle(m), r = m.getBoundingClientRect();
            return [c.position, c.overflow, r.height > 200, m.firstElementChild.getBoundingClientRect().width > 100]; })()"""
        for url in ("/help", "/delete-account", "/documents", "/terms", "/documents/terms/original/261104"):
            p, err = self.page(url)
            self.assertEqual(p.evaluate(box), ["absolute", "hidden", True, True], url)
            self.assertEqual(p.evaluate("document.documentElement.scrollWidth - innerWidth"), 0, url)
            self.assertEqual(err, [])
        p, _ = self.page("/entry?code=K7Q2M9X")
        self.assertEqual(p.evaluate("[...document.querySelectorAll('.star-deco')].map(s => getComputedStyle(s).position)"), ["absolute"] * 2)

    def test_home_audience_and_wall(self):
        for url, everyone in (("/", "y cualquier persona en SofIA"), ("/pt/?v=pt", "e qualquer pessoa na SofIA")):
            p, err = self.page(url)
            self.assertEqual(p.get_attribute("#aud-orbits", "data-n"), "1")
            p.click('[data-aud="3"]')
            self.assertEqual([p.get_attribute(f"#aud-{x}", "data-n") for x in ("orbits", "avatars")], ["3", "3"])
            self.assertEqual(p.inner_text("#aud-more"), everyone)
            self.assertEqual(p.locator('.aud-picker [aria-pressed="true"]').count(), 1)
            # The wall runs doubled; its copy is not read, and a button stops it.
            self.assertEqual(p.locator(".wall-set").count(), 2)
            self.assertEqual(p.locator('.wall-set[aria-hidden="true"]').count(), 1)
            if "pt" in url:
                self.assertEqual(p.locator('.wall img:not([src*="/cards/pt-PT/"])').count(), 0)
            word = p.inner_text("#wall-stop"); p.click("#wall-stop")
            state = "getComputedStyle(document.querySelector('.wall-set')).animationPlayState"
            self.assertEqual(p.evaluate(state), "paused"); self.assertNotEqual(p.inner_text("#wall-stop"), word)
            self.assertEqual(err, [])
        # With less motion the row stays still and scrolls by hand.
        ctx = self.browser.new_context(reduced_motion="reduce"); self.addCleanup(ctx.close)
        still = ctx.new_page(); still.goto(self.base + "/")
        self.assertEqual(still.locator(".wall-set").count(), 1); self.assertFalse(still.is_visible("#wall-stop"))

    def test_help_filters(self):
        p, err = self.page("/help")
        shown = lambda q: q.locator(".faq details:visible").count()
        self.assertEqual(shown(p), 16)
        p.click('[data-filter="privacy"]')
        self.assertEqual(shown(p), 4)
        self.assertEqual(p.get_attribute('[data-filter="privacy"]', "aria-pressed"), "true")
        self.assertEqual(p.get_attribute('[data-filter=""]', "aria-pressed"), "false")
        self.assertEqual(p.inner_text("#filters-status"), "Preguntas a la vista: 4")
        # A link to a question the filter hides brings every question back and opens it.
        p.evaluate("location.hash = 'delete'"); p.wait_for_timeout(150)
        self.assertEqual(shown(p), 16); self.assertTrue(p.evaluate("document.getElementById('delete').open"))
        # The name a question had before still opens it.
        q, _ = self.page("/help#seguridad")
        self.assertTrue(q.evaluate("document.getElementById('security').open"))
        ctx = self.browser.new_context(java_script_enabled=False); self.addCleanup(ctx.close)
        plain = ctx.new_page(); plain.goto(self.base + "/help")
        self.assertEqual(shown(plain), 16); self.assertFalse(plain.is_visible("#filters"))
        self.assertEqual(err, [])

    def test_copy_says_it_is_copied(self):
        for url, button in (("/referral?code=abcd-1234", "#shared-code .copy"), ("/help", ".contact .copy"), ("/delete-account", ".mail-field .copy")):
            p, err = self.page(url)
            p.context.grant_permissions(["clipboard-read", "clipboard-write"])
            p.click(button); p.wait_for_timeout(100); p.click(button); p.wait_for_timeout(100)
            self.assertEqual(p.inner_text(button), "Copiado", url)
            self.assertIn(p.evaluate("navigator.clipboard.readText()"), ("ABCD-1234", "hello@sofia.ismx.app"), url)
            p.wait_for_timeout(2100)
            self.assertEqual(p.inner_text(button), "Copiar", url)
            self.assertEqual(err, [], url)

    def test_qr_only_on_a_computer_and_never_for_recovery(self):
        for url in ("/entry?code=K7Q2M9X", "/user?code=K7Q2M9X", "/referral?code=ABCD-1234"):
            p, err = self.page(url)
            self.assertTrue(p.is_visible("#shared-qr"), url)
            self.assertEqual(p.get_attribute("#shared-qr path", "d"), p.evaluate("SofiaQR.path(location.href).d"))
            self.assertEqual(err, [], url)
        p, _ = self.page("/recovery?id=abc")
        self.assertTrue(p.is_visible("#shared")); self.assertFalse(p.is_visible("#shared-qr"))
        p, err = self.page("/entry?code=K7Q2M9X&x=" + "x" * 220)
        self.assertTrue(p.is_visible("#hint-desktop")); self.assertFalse(p.is_visible("#shared-qr")); self.assertEqual(err, [])
        iphone = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1"
        p, _ = self.page("/entry?code=K7Q2M9X", ua=iphone)
        self.assertFalse(p.is_visible("#shared-qr"))

    def test_contents_mark_the_section_being_read(self):
        p, err = self.page("/documents/subscription/original/261214")
        self.assertEqual(p.get_attribute('.toc a[aria-current]', "href"), p.get_attribute(".toc li:first-child a", "href"))
        target = p.get_attribute(".toc li:nth-child(5) a", "href")
        p.evaluate("id => document.getElementById(id).scrollIntoView()", target[1:])
        p.wait_for_function("href => document.querySelector('.toc a[aria-current]').getAttribute('href') === href", arg=target, timeout=3000)
        self.assertEqual(p.locator(".toc a[aria-current]").count(), 1)
        self.assertEqual(err, [])

    def test_router(self):
        android = "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0 Mobile Safari/537.36"
        # A shared link carries only its code (`/entry?code=`): no id in the URL.
        p, err = self.page("/entry?code=K7Q2M9X", "de-DE", android)
        self.assertTrue(p.is_visible("#shared")); self.assertFalse(p.is_visible("#notfound"))
        self.assertEqual(p.get_attribute("#open-app", "href"), "intent://entry?code=K7Q2M9X#Intent;scheme=sofia;package=com.ismx.sofia;end")
        self.assertEqual(p.evaluate("document.documentElement.lang"), "de")
        p2, _ = self.page("/user?code=K7Q2M9X", "es-ES", android)
        self.assertIn("diario", p2.inner_text("#shared-title"))
        p3, _ = self.page("/entry/abc", "es-ES", android)
        self.assertTrue(p3.is_visible("#shared"))
        for url in ("/entry/quick", "/entry/inbox/x", "/entry", "/nada/que/ver"):
            q, _ = self.page(url)
            self.assertTrue(q.is_visible("#notfound"), url); self.assertFalse(q.is_visible("#shared"), url)
        self.assertEqual(err, [])


if __name__ == "__main__":
    unittest.main(verbosity=1)
