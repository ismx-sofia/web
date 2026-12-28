"""The legal documents' history: /documents, one page per version, the frozen originals and the
manifest that core ingests (plan 02-running/plans/261022-documentos-legales.md).

The registry is src/data/documents.json. A version's frozen file is the exact page that was in force:
its bytes never change and its sha256 is the proof of what a person was shown. Everything that
describes a version (its date, whether it asks for acceptance, what changes) lives outside those
bytes, in the version's own page, which frames the original instead of rewriting it.

    /documents/                          every document, a link to its version in force
    /documents/<doc>/                    opens the version in force, or the announced one if there is one
    /documents/<doc>/<YYMMDD>            one version: date, label, what changes, and the original framed
    /documents/<doc>/original/<YYMMDD>   the frozen bytes (also under /<lang>/ when translated)
    /documents.json (+ .sig)             the manifest, signed with Ed25519 by the release build

What is in force depends on today's date, and the site is static and built deterministically, so the
pages carry the dates and site.js decides the state in the browser; without JavaScript they still say
since when each version applies.
"""
from __future__ import annotations

import base64
import hashlib
import html
import json
import os
import re
import shutil
import subprocess
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

MADRID = ZoneInfo("Europe/Madrid")
MONTHS = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre",
          "octubre", "noviembre", "diciembre"]
# The Ed25519 key that signs the manifest, encrypted with SOPS for Israel's age key only (.sops.yaml).
SIGNING_KEY = "secrets/documents-signing.sops.pem"
# Tests sign with a throwaway plaintext key instead of decrypting the real one.
SIGNING_KEY_ENV = "SOFIA_DOCUMENTS_TEST_KEY"
# The kind of each document, as its eyebrow says it («Legal · Contrato»): `kind` in the registry, as in
# user_legal_document_type.
KINDS = {"contract": "Contrato", "consent": "Consentimiento", "information": "Información"}
# The icon of each document in the index (symbols of templates/icons.html).
# Documents renamed in the manifest (new id → the id it was published with): their versions are the same ones.
RENAMES = {"guidelines": "normas", "ai": "ia"}
# The routes of documents removed from the registry (`removed`) → the route that carries what they said: links of the
# frozen versions that cite them point there (plan 261123 D18: the permission for Explorar is part of Acompañar).
REMOVED_ROUTES = {"consent-social": "guardian"}
# A withdrawal, or a new version, must reach core before its instant: a pass (an hour) and the Pages deployment.
WITHDRAW_MARGIN = timedelta(hours=3)
ICONS = {"terms": "i-book", "privacy": "i-lock", "ai": "i-sparkles", "journal": "i-pencil",
         "health": "i-heart", "subscription": "i-star", "guidelines": "i-users", "cookies": "i-world",
         "legal": "i-flag", "guardian": "i-heart-users", "crisis": "i-bell",
         "social": "i-users"}
# The index of /documents groups the documents by what they rule, in this order (the footer does the same).
GROUPS = (("Condiciones", ("terms", "subscription", "guidelines", "legal")),
          ("Tus datos", ("privacy", "cookies", "journal", "health", "ai")),
          ("Protección", ("guardian", "crisis")))


class DocumentsError(Exception):
    pass


def madrid(ts: str) -> datetime:
    return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(MADRID)


def long_date(ts: str) -> str:
    d = madrid(ts)
    return f"{d.day} de {MONTHS[d.month - 1]} de {d.year}"


def short_date(ts: str) -> str:
    d = madrid(ts)
    return f"{d.day} {MONTHS[d.month - 1][:3]} {d.year}"  # «19 oct 2026», as the prototype and the index chips say it


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class Documents:
    """Built by composition from the Site: it borrows the chrome, the head and the page frame."""

    def __init__(self, site, *, src: Path, root: Path, release: bool, host: str, page_meta):
        self.site, self.src, self.root, self.release = site, src, root, release
        self.host, self.page_meta = host, page_meta
        self.store = src / "documents"
        registry = json.loads((src / "data" / "documents.json").read_text(encoding="utf-8"))
        self.docs = registry["documents"]
        # What core keeps as the highest accepted: it refuses a lower one, or the same one with other bytes.
        self.serial = registry.get("serial", 0)
        self.registry_reset = registry.get("reset")
        # Documents taken out of the history on purpose (`removed`, by id): the one place a published document may leave
        # the manifest, in the same window as core's script that deletes it (plan 261123 D18).
        self.registry_removed = set(registry.get("removed", []))
        # «What changes» is written per i18n file: the app picks the one of its language.
        self.change_locales = site.change_locales()
        self.web_dirs = {c: site.locales[c]["dir"] for c in site.order}
        self.check()

    # ---------- the registry's contract ----------
    def check(self) -> None:
        if not isinstance(self.serial, int) or isinstance(self.serial, bool) or self.serial < 0:
            raise DocumentsError(f"serial {self.serial!r} is not a whole number >= 0")
        seen_ids, seen_web = set(), set()
        for doc in self.docs:
            if doc["id"] in seen_ids or doc["web"] in seen_web:
                raise DocumentsError(f"document {doc['id']!r} registered twice")
            seen_ids.add(doc["id"]); seen_web.add(doc["web"])
            if not doc["versions"]:
                raise DocumentsError(f"{doc['id']}: no versions")
            if doc.get("kind") not in KINDS or not doc.get("summary"):
                raise DocumentsError(f"{doc['id']}: no kind ({', '.join(KINDS)}) or summary")
            listed = [v["version"] for v in doc["versions"]]
            withdrawn = doc.get("withdrawn", [])
            if not isinstance(withdrawn, list) or any(not isinstance(w, int) or w in listed for w in withdrawn):
                raise DocumentsError(f"{doc['id']}: withdrawn must list versions that are no longer in versions")
            previous = None
            for i, v in enumerate(doc["versions"]):
                includes = v.get("includes", [])
                if not isinstance(includes, list) or any(w not in listed or w >= v["version"] for w in includes):
                    raise DocumentsError(f"{doc['id']} {v['version']}: includes must list earlier versions of the document")
                where = f"{doc['id']} {v['version']}"
                if int(madrid(v["effective"]).strftime("%y%m%d")) != v["version"]:
                    raise DocumentsError(f"{where}: the version is not the Madrid date of its effective time")
                if previous is not None and v["version"] <= previous:
                    raise DocumentsError(f"{where}: versions must grow, one per document and day")
                previous = v["version"]
                if "es" not in v["files"]:
                    raise DocumentsError(f"{where}: no Spanish original")
                for code, f in v["files"].items():
                    if code not in self.web_dirs:
                        raise DocumentsError(f"{where}: unknown web language {code!r}")
                    path = self.store / f["path"]
                    if not path.is_file():
                        raise DocumentsError(f"{where}: missing src/documents/{f['path']}")
                    if sha256(path) != f["sha256"]:
                        raise DocumentsError(f"{where}: src/documents/{f['path']} changed; a frozen version never does")
                unknown = set(v["changes"]) - set(self.change_locales)
                if unknown:
                    raise DocumentsError(f"{where}: «what changes» in unknown languages {sorted(unknown)}")
                if i == 0 and v["changes"]:
                    raise DocumentsError(f"{where}: a first version has no «what changes»")
                if i > 0:
                    missing = [c for c in self.change_locales if not v["changes"].get(c)]
                    if missing:
                        if self.release:
                            raise DocumentsError(f"{where}: «what changes» missing in {', '.join(missing)}")
                        self.site.pending.append(f"qué cambia de {doc['id']} {v['version']} en {', '.join(missing)}")

    # ---------- urls ----------
    @staticmethod
    def page_url(doc, v) -> str:
        return f"/documents/{doc['web']}/{v['version']}"

    def original_url(self, doc, v, code="es") -> str:
        d = self.web_dirs[code]
        return (f"/{d}" if d else "") + f"/documents/{doc['web']}/original/{v['version']}"

    # ---------- shared pieces ----------
    def browser_data(self) -> list:
        """What site.js needs to tell the version in force from the announced and the old ones."""
        return [{"doc": d["web"], "versions": [{"v": v["version"], "at": int(madrid(v["effective"]).timestamp() * 1000),
                                                 "url": self.page_url(d, v)} for v in d["versions"]]} for d in self.docs]

    def description(self, doc) -> str:
        path = self.src / "legal" / f"{doc['web']}.html"
        if path.exists():
            meta, _ = self.page_meta(path.read_text(encoding="utf-8"))
            return meta.get("description", doc["title"])
        return doc["title"]

    @staticmethod
    def state_chips(versions: dict | None = None) -> str:
        """The state of a version, decided by site.js from today's date; without JavaScript they stay hidden. Only the
        version in force and the announced one are marked (prototype A); an old one carries nothing."""
        words = versions or {"current": "Vigente", "next": "Anunciada"}
        return "".join(f'<span class="chip{"" if w == "current" else " " + w}" data-when="{w}" hidden>{t}</span>'
                       for w, t in words.items())

    def original(self, doc, v) -> tuple[str, str, str]:
        """The frozen original's own title, its «Versión N · Vigente desde …» line and its body (table of contents and
        text), read from the frozen bytes: the version's page shows the document as it was published, without the
        site around it. The bytes themselves are served untouched at /original/."""
        page = (self.src / "documents" / v["files"]["es"]["path"]).read_text(encoding="utf-8")
        title = re.search(r'<h1><span class="grad-text">(.*?)</span></h1>', page, re.S)
        pills = re.search(r'<div class="meta-pills">(.*?)</div>', page, re.S)
        start = page.find('<div class="wrap doc-layout">')
        end = page.rfind("</div>", start, page.find("</main>"))
        if not title or not pills or start < 0 or end < 0:
            raise DocumentsError(f"{v['files']['es']['path']}: the frozen original has no title, date line or body")
        meta = re.sub(r"<a\b.*?</a>", "", pills.group(1), flags=re.S).replace("</span><span", "</span> · <span")
        meta = " ".join(re.sub(r"<[^>]+>", "", meta).split())
        body = page[start:end + len("</div>")].replace('<div class="wrap doc-layout">', '<div class="doc-layout">', 1)
        return title.group(1), meta, self.renamed(body)

    # ---------- the version in force (plan 261103-cierre-legales D1) ----------
    def by_web(self, web: str):
        return next((doc for doc in self.docs if doc["web"] == web), None)

    @staticmethod
    def in_force(doc, now: datetime):
        """The version whose `effective` is the latest one not after `now`, or None before the first."""
        at = lambda v: datetime.fromisoformat(v["effective"].replace("Z", "+00:00"))
        passed = [v for v in doc["versions"] if at(v) <= now]
        return max(passed, key=at) if passed else None

    @staticmethod
    def renamed(text: str) -> str:
        """Links of a frozen original to a route renamed later, pointed at its new name: the page around an original
        is today's, the original's bytes are not (they stay untouched at /original/)."""
        for new, old in RENAMES.items():
            text = re.sub(rf'href="/{old}(?=["#])', f'href="/{new}', text)
            text = re.sub(rf'href="((?:/[a-z-]+)?)/documents/{old}/', rf'href="\1/documents/{new}/', text)
        for old, new in REMOVED_ROUTES.items():
            text = re.sub(rf'href="((?:/[a-z-]+)?)/{old}(?=["#])', rf'href="\1/{new}', text)
            text = re.sub(rf'href="((?:/[a-z-]+)?)/documents/{old}/[^"]*"', rf'href="\1/{new}"', text)
        return text

    def frozen_page(self, doc, v, code="es") -> dict:
        """What a root page takes from the frozen original in force: its <main>, title and description, and the
        page data it carried (the second Portuguese text's title lives there)."""
        f = v["files"].get(code)
        if not f:
            return {}
        page = (self.store / f["path"]).read_text(encoding="utf-8")
        start, end = page.find("<main>\n"), page.rfind("</main>")
        title = re.search(r"<title>(.*?) · SofIA</title>", page, re.S)
        description = re.search(r'<meta name="description" content="(.*?)">', page, re.S)
        data = re.search(r"<script>window\.SOFIA=(.*?);</script>", page, re.S)
        if start < 0 or end < 0 or not title or not description:
            raise DocumentsError(f"{f['path']}: the frozen original has no <main>, title or description")
        main = self.renamed(page[start + len("<main>\n"):end])
        # A page in force says since when, never which version (Israel, 22-10-2026): the number is its URL's.
        main = re.sub(r'(<div class="meta-pills">)<span>[^<]*\d[^<]*</span>(?=<span>)', r"\1", main)
        return {"main": main, "title": html.unescape(title.group(1)),
                "description": html.unescape(description.group(1)), "data": json.loads(data.group(1)) if data else {}}

    def original_lede(self, doc, v) -> str | None:
        """The lede of a version's frozen original, links pointed at renamed routes."""
        page = (self.src / "documents" / v["files"]["es"]["path"]).read_text(encoding="utf-8")
        m = re.search(r'<p class="lede">(.*?)</p>', page, re.S)
        return self.renamed(m.group(1)) if m else None

    @staticmethod
    def period(start: str, end: str) -> str:
        """«6 al 13 de octubre de 2026», «28 de octubre al 2 de noviembre de 2026»…"""
        a, b = madrid(start), madrid(end)
        if (a.year, a.month) == (b.year, b.month):
            return f"{a.day} al {long_date(end)}"
        if a.year == b.year:
            return f"{a.day} de {MONTHS[a.month - 1]} al {long_date(end)}"
        return f"{long_date(start)} al {long_date(end)}"

    def page(self, *, path_key: str, title: str, description: str, canonical: str, main: str, data: dict) -> str:
        s = self.site
        header = s.chrome("header", path_key, "es", "es", "es_es")
        footer = s.chrome("footer", path_key, "es", "es", "es_es")
        head = s.head(code="es", title=f"{title} · SofIA", description=description, canonical=canonical, alternates=[])
        data = {"words": {"carousel": "carrusel", "card": "Ir a la tarjeta"}, **data}
        return s.document(code="es", head=head, body=f"{header}\n<main>\n{main}\n</main>\n{footer}", data=data)

    # ---------- /documents/ ----------
    def build_index(self) -> str:
        """One row per document, grouped by what it rules (GROUPS), the whole row a link to its version in force
        (Israel, 04-11-2026: no timeline here; the other versions are chosen on the version's page). The link is the
        one in force on the day of the build, and site.js points it at the one in force on the reader's day; before
        the first, the announced one. A document outside every group stops the build."""
        e = html.escape
        grouped = [i for _, ids in GROUPS for i in ids]
        stray = sorted({d["id"] for d in self.docs} ^ set(grouped))
        if stray or len(grouped) != len(set(grouped)):
            raise DocumentsError(f"GROUPS and the registry name different documents: {', '.join(stray) or 'a repeated id'}")
        by_id = {d["id"]: d for d in self.docs}
        items = []
        for title, ids in GROUPS:
            items.append(f'<section class="doc-group">\n<h2>{e(title)}</h2>')
            for doc in (by_id[i] for i in ids):
                v = self.in_force(doc, self.site.now) or doc["versions"][0]
                icon = ICONS.get(doc["id"], "i-text")
                items.append(
                    f'<a class="doc" id="{doc["web"]}" href="{self.page_url(doc, v)}" data-doc-link="current" data-doc="{doc["web"]}">'
                    f'<span class="ic" aria-hidden="true"><svg class="ico"><use href="#{icon}"></use></svg></span>'
                    f'<span class="dt"><b>{e(doc["title"])}</b><small>{e(doc["summary"])}</small></span>'
                    f'<span class="st"><span class="chip" data-doc-chip="current" data-doc="{doc["web"]}" hidden></span>'
                    f'<span class="chip next" data-doc-chip="next" data-doc="{doc["web"]}" hidden></span></span>'
                    f'<span class="go" aria-hidden="true"></span></a>')
            items.append("</section>")
        main = ('<section class="page-hero" id="documents">\n<div aria-hidden="true" class="mesh"><i></i><i></i><i></i></div>\n'
                '<div class="wrap">\n<span class="eyebrow">Legal</span>\n<h1><span class="grad-text">Documentos legales</span></h1>\n'
                '<p class="lede">Todo lo que rige SofIA, con cada versión que ha tenido: qué cambió y desde cuándo vale. '
                'Abre un documento para leer la versión vigente; desde ella puedes elegir cualquier otra.</p>\n'
                f'<div class="meta-pills"><span>{len(self.docs)} documentos</span>'
                '<span data-docs-date="last" hidden>Último cambio: <b></b></span>'
                '<span data-docs-date="next" hidden>Próximo cambio: <b></b></span></div>\n</div>\n</section>\n'
                '<div class="wrap">\n<div class="docs">\n' + "\n".join(items) + "\n</div>\n</div>\n")
        return self.page(path_key="documents", title="Documentos legales",
                         description="Los documentos legales de SofIA y todas sus versiones: qué cambió y desde cuándo vale.",
                         canonical="/documents/", main=main, data={"documents": self.browser_data()})

    # ---------- /documents/<doc>/ ----------
    def build_open(self, doc) -> str:
        """Opens the version in force or the announced one (site.js). Without JavaScript: the list."""
        links = "".join(f'<li><a href="{self.page_url(doc, v)}">{long_date(v["effective"])}</a></li>'
                        for v in reversed(doc["versions"]))
        main = (f'<section class="page-hero" data-doc-open="{doc["web"]}">\n<div class="wrap">\n'
                f'<nav class="crumbs" aria-label="Ruta"><a href="/documents/">Documentos legales</a></nav>\n'
                f'<h1><span class="grad-text">{html.escape(doc["title"])}</span></h1>\n'
                f'<p class="lede">Sus versiones:</p>\n<ul class="doc-list">{links}</ul>\n</div>\n</section>\n')
        return self.page(path_key="documents", title=doc["title"], description=self.description(doc),
                         canonical=f"/documents/{doc['web']}/", main=main, data={"documents": self.browser_data()})

    # ---------- /documents/<doc>/<YYMMDD> ----------
    def build_version(self, doc, i, v) -> str:
        e = html.escape
        versions = doc["versions"]
        prev = versions[i - 1] if i > 0 else None
        nxt = versions[i + 1] if i + 1 < len(versions) else None
        changes = v["changes"].get("es")
        when, date = long_date(v["effective"]), short_date(v["effective"])
        # The lede of this version's own original: the source in src/legal/ is the draft of the next one.
        lede = self.original_lede(doc, v) or self.description(doc)
        # The versions to choose from (Israel, 04-11-2026: the index links the one in force; the others are picked
        # here): every one, newest first, its state from today's date (site.js), this one marked.
        others = "".join(
            f'<li data-doc="{doc["web"]}" data-version="{o["version"]}"><a href="{self.page_url(doc, o)}"'
            + (' aria-current="page"' if o is v else "")
            + f'><span>{"<b>" + short_date(o["effective"]) + "</b>" if o is v else short_date(o["effective"])}</span>'
            + '<small><span data-when="current" hidden>vigente</span><span data-when="next" hidden>anunciada</span>'
            + '<span data-when="old" hidden>sustituida</span></small></a></li>'
            for o in reversed(versions))
        # The state and its date, said once (Israel, 04-11-2026): one pill per state, shown by site.js from today's
        # date; without JavaScript, «Desde el …».
        dates = (f'<span data-when-default>Desde el <b>{when}</b></span>'
                 f'<span class="chip" data-when="current" hidden>Vigente desde el <b>{when}</b></span>'
                 f'<span class="chip next" data-when="next" hidden>Anunciada · entra en vigor el <b>{when}</b></span>'
                 + (f'<span class="chip old" data-when="old" hidden>Sustituida · en vigor del <b>{self.period(v["effective"], nxt["effective"])}</b></span>'
                    if nxt else ""))
        compare = (f'<a class="vs" href="{self.page_url(doc, prev)}">Versión anterior: {short_date(prev["effective"])}</a>'
                   if prev else "")
        change = ("" if i == 0 else
                  '<section class="change" aria-label="Qué cambia">\n'
                  '<h2><span data-when-default>Qué cambia en esta versión</span>'
                  '<span data-when="current next" hidden>Qué cambia en esta versión</span>'
                  '<span data-when="old" hidden>Qué cambió en esta versión</span></h2>\n'
                  f'<p>{e(changes) if changes else "{{pending:qué cambia en esta versión}}"}</p>\n'
                  + f'{compare}\n</section>\n')
        announced = ("" if not nxt else
                     f'<div class="doc-next" data-when="current" hidden><p><b>Hay una versión nueva anunciada.</b> Entra en vigor '
                     f'el {long_date(nxt["effective"])}; hasta entonces rige esta.</p>'
                     f'<a href="{self.page_url(doc, nxt)}">Ver qué cambia</a></div>\n')
        crumbs = (f'<nav class="crumbs" aria-label="Ruta"><a href="/documents/">Documentos legales</a><span aria-hidden="true">›</span>'
                  f'<a href="/documents/#{doc["web"]}">{e(doc["title"])}</a>'
                  f'<span data-when="old" hidden><span aria-hidden="true">›</span> Versión del {date}</span>'
                  f'<span data-when="next" hidden><span aria-hidden="true">›</span> Versión anunciada del {date}</span></nav>\n')
        _, _, body = self.original(doc, v)
        main = (f'<section class="page-hero doc-version" data-doc="{doc["web"]}" data-version="{v["version"]}">\n'
                '<div aria-hidden="true" class="mesh"><i></i><i></i><i></i></div>\n<div class="wrap">\n'
                f'{crumbs}<span class="eyebrow"><span>Legal · {KINDS[doc["kind"]]}</span></span>\n'
                f'<h1><span class="grad-text">{e(doc["title"])}</span></h1>\n<p class="lede">{lede}</p>\n'
                '<div class="meta-pills">'
                + dates
                # The version picker, only when there is another to pick.
                + (f'<details class="ver"><summary>Versión del <b>{date}</b></summary><ul aria-label="Versiones">{others}</ul></details>'
                   if len(versions) > 1 else "")
                + '</div>\n'
                f'{change}{announced}</div>\n</section>\n'
                # The text of this version, once: its title and its date are the page's, above (Israel, 04-11-2026).
                # The exact bytes stay served at /original/, the proof core keeps, unlinked.
                f'<section class="wrap orig" aria-label="Texto de esta versión">\n'
                f'<div class="orig-frame">\n{body}\n</div>\n</section>\n')
        main = self.site.fill(main, "es", "es", "es_es")
        return self.page(path_key="documents", title=f"{doc['title']} · {when}",
                         description=self.description(doc), canonical=self.page_url(doc, v), main=main,
                         data={"documents": self.browser_data()})

    # ---------- the manifest ----------
    def manifest(self) -> str:
        """What core ingests. Deterministic: the same registry gives the same bytes, so the signature
        is reproducible. `locales` are i18n files; the pt page carries both Portuguese texts."""
        by_file = {}
        for c in self.site.order:
            cfg = self.site.locales[c]
            by_file[cfg["file"]] = c
            if "variant" in cfg:
                by_file[cfg["variant"]["file"]] = c
        out = []
        for doc in self.docs:
            versions = []
            for v in doc["versions"]:
                locales = {}
                for loc in self.change_locales:
                    web = by_file[loc]
                    f = v["files"].get(web)
                    locales[loc] = {"url": self.original_url(doc, v, web) if f else None,
                                    "sha256": f["sha256"] if f else None,
                                    "changes": v["changes"].get(loc)}
                versions.append({"version": v["version"], "effective": madrid(v["effective"]).isoformat(),
                                 "material": v["material"], "url": self.page_url(doc, v), "locales": locales})
            entry = {"id": doc["id"], "kind": doc["kind"], "versions": versions}
            if doc.get("withdrawn"):
                entry["withdrawn"] = list(doc["withdrawn"])
            out.append(entry)
        return json.dumps({"origin": self.host, "serial": self.serial, "documents": out},
                          ensure_ascii=False, separators=(",", ":")) + "\n"

    # ---------- what may be signed ----------
    def signable(self, published: str | None, now: datetime) -> list[str]:
        """Why this manifest must not be signed against the one published, or nothing. `published` is the manifest
        served or on origin/main; `now`, the moment of signing (plan 261103-cierre-legales D2, decisions 6, 7 and 10;
        plan 261103-rutas-en-ingles R7)."""
        new = json.loads(self.manifest())
        if not published:
            return ["there is no published manifest to sign against"]
        old = json.loads(published)
        problems: list[str] = []
        same = json.dumps({**new, "serial": None}, sort_keys=True) == json.dumps({**old, "serial": None}, sort_keys=True)
        if new.get("serial", 0) < old.get("serial", 0) or (not same and new.get("serial", 0) == old.get("serial", 0)):
            problems.append(f"the serial {new.get('serial', 0)} is below the published {old.get('serial', 0)}, or the same with other content")
        olds = {d["id"]: d for d in old["documents"]}
        # The history restarted at `reset` (Israel, 04-11-2026, before launch): against a manifest published before it,
        # the old versions need not stay, and the new ones reach core by its script, not by the sweep's timing.
        reset = self.registry_reset
        if reset and new.get("serial", 0) == reset and old.get("serial", 0) < reset:
            return problems + [f"the document {gone} was published and is no longer in the manifest"
                               for gone in sorted(set(olds) - {d["id"] for d in new["documents"]} - set(RENAMES.values())
                                                  - self.registry_removed)]
        renamed = {n: o for n, o in RENAMES.items() if o in olds and n not in olds}
        for doc in new["documents"]:
            before = olds.get(doc["id"]) or olds.get(renamed.get(doc["id"], ""))
            if doc["id"] in renamed:
                # A renamed document is the same document: every version as it was, only its path moves.
                strip = lambda m, slug: json.loads(json.dumps(m).replace(f"/documents/{slug}/", "/documents/@/"))
                if strip(doc["versions"], doc["id"]) != strip(before["versions"], renamed[doc["id"]]) or doc.get("withdrawn"):
                    problems.append(f"{renamed[doc['id']]} → {doc['id']}: a renamed document keeps its versions as they were, and withdraws nothing")
                continue
            had = {v["version"]: v for v in (before or {}).get("versions", [])}
            listed = {v["version"] for v in doc["versions"]}
            withdrawn = set(doc.get("withdrawn", []))
            for v in doc["versions"]:
                # A published version is never changed (core alarms and keeps it as registered); it may only gain a
                # language it did not list.
                was = had.get(v["version"])
                if was is None:
                    continue
                same_core = {k: v[k] for k in v if k != "locales"} == {k: was[k] for k in was if k != "locales"}
                same_locales = all(was["locales"].get(code) in (None, l) for code, l in v["locales"].items()) \
                    and set(was["locales"]) <= set(v["locales"])
                if not same_core or not same_locales:
                    problems.append(f"{doc['id']} {v['version']} was published and has changed: a version is never changed")
            for w in had:
                if w not in listed and w not in doc.get("withdrawn", []):
                    problems.append(f"{doc['id']} {w} was published and is neither listed nor withdrawn")
            for w in doc.get("withdrawn", []):
                if w in had and datetime.fromisoformat(had[w]["effective"]) <= now + WITHDRAW_MARGIN:
                    problems.append(f"{doc['id']} {w} is withdrawn less than {WITHDRAW_MARGIN} before it comes into force")
            registry = next(d for d in self.docs if d["id"] == doc["id"])
            includes = {v["version"]: set(v.get("includes", [])) for v in registry["versions"]}
            for v in doc["versions"]:
                if v["version"] in had:
                    continue
                if datetime.fromisoformat(v["effective"]) < now + WITHDRAW_MARGIN:
                    problems.append(f"{doc['id']} {v['version']} is new and comes into force before core can see it ({WITHDRAW_MARGIN} from signing)")
                for later in had:
                    if later in withdrawn:
                        continue
                    if later > v["version"] and v["version"] not in includes.get(later, set()):
                        problems.append(f"{doc['id']} {v['version']} comes before {later}, already published, which does not list it in includes")
        for gone in set(olds) - {d["id"] for d in new["documents"]} - set(renamed.values()) - self.registry_removed:
            problems.append(f"the document {gone} was published and is no longer in the manifest")
        for kept in self.registry_removed & {d["id"] for d in new["documents"]}:
            problems.append(f"the document {kept} is removed and still in the manifest")
        return problems

    def sign(self, manifest: Path) -> str:
        """Ed25519 over the manifest's bytes, base64. The key is decrypted with sops into a pipe and
        never touches the disk."""
        test_key = os.environ.get(SIGNING_KEY_ENV)
        if test_key:
            key = Path(test_key).read_bytes()
        else:
            sops = shutil.which("sops") or os.environ.get("SOPS")
            if not sops:
                raise DocumentsError("signing the manifest needs sops (and Israel's age key)")
            run = subprocess.run([sops, "--decrypt", "--input-type", "binary", "--output-type", "binary",
                                  str(self.root / SIGNING_KEY)], capture_output=True)
            if run.returncode != 0:
                raise DocumentsError("could not decrypt the signing key: " + run.stderr.decode(errors="replace").strip())
            key = run.stdout
        r, w = os.pipe()
        try:
            os.write(w, key)
            os.close(w)
            run = subprocess.run(["openssl", "pkeyutl", "-sign", "-rawin", "-inkey", f"/dev/fd/{r}",
                                  "-in", str(manifest)], capture_output=True, pass_fds=(r,))
        finally:
            os.close(r)
        if run.returncode != 0 or len(run.stdout) != 64:
            raise DocumentsError("signing the manifest failed: " + run.stderr.decode(errors="replace").strip())
        return base64.b64encode(run.stdout).decode() + "\n"

    # ---------- everything ----------
    def files(self) -> dict[str, str]:
        out = {"documents/index.html": self.build_index()}
        for doc in self.docs:
            out[f"documents/{doc['web']}/index.html"] = self.build_open(doc)
            for i, v in enumerate(doc["versions"]):
                out[f"documents/{doc['web']}/{v['version']}.html"] = self.build_version(doc, i, v)
        return out

    def copies(self) -> dict[str, Path]:
        """Byte-for-byte: each original at its /documents URL and, for the versions published before
        /documents, at the old URL the app and the database still point to."""
        out = {}
        for doc in self.docs:
            for v in doc["versions"]:
                for code, f in v["files"].items():
                    src = self.store / f["path"]
                    out[self.original_url(doc, v, code).lstrip("/") + ".html"] = src
                    if f.get("legacy"):
                        out[f["legacy"]] = src
        return out

    def sitemap_urls(self) -> list[str]:
        urls = ["/documents/"]
        for doc in self.docs:
            urls.append(f"/documents/{doc['web']}/")
            urls += [self.page_url(doc, v) for v in doc["versions"]]
        return urls
