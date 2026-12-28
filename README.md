# www.sofia.ismx.app

The SofIA website. SofIA is a brand of PROGRAMSAN, S.L.

- `src/` is the source: page templates (`pages/`), shared parts (`templates/`), texts per language
  (`i18n/`), legal documents in Spanish (`legal/`), data snapshots (`data/`), assets and the files
  served as they are (`static/`: `CNAME`, `.well-known/`, `app-ads.txt`).
- `docs/` is generated and is what GitHub Pages serves (Settings › Pages › Branch `main`, folder `/docs`).
  Never edit it by hand.

```
python3 tools/build.py            # draft build into docs/ (pending fields highlighted)
python3 tools/build.py --release  # what gets published: fails if anything is pending
python3 tools/build.py --release --sign  # …and signs /documents.json (sops + Israel's age key)
python3 tools/test_build.py       # contract of the build (SOFIA_MONOREPO=…/03-code to check the app routes too)
tools/check_live.sh               # after a deployment, against the live site
```

Languages: Spanish at the root; `/en/ /ca/ /fr/ /pt/ /de/ /it/` (ja and zh left on 03-11-2026, with the launch in the stores' 9 languages). `/pt/` is prerendered in
Brazilian Portuguese and switches to European Portuguese in the browser. Translations are adapted,
not literal: see the brand guide in the project knowledge base (`07-identidad-y-comunicacion.md`).

## Example entries: `tools/cards.mts`

The seven entries of the home page's wall and the social image (`og.jpg`, from the card `write`) are images drawn by
the share card renderer of the app (`server/share/src/business/utils/card`), so they look like it. What each card shows is `src/data/cards.json`; its texts are keys of `src/i18n`, which the page also
puts in a hidden caption. One image per card and per dictionary (es, en, ca, fr, pt-BR, pt-PT, de, it) in
`src/assets/img/cards/`; the build writes `{{card:<file>}}` with the page's language and `/pt/` swaps them to
pt-PT in the browser. Rerun it when a card's text or the app's card changes, then build:

```
npx tsx --tsconfig ../../server/share/tsconfig.json tools/cards.mts   # from 03-code/apps/landing, ~1 min
```

It needs `satori`, `sharp`, `@resvg/resvg-js` and `fontkit` installed for the machine it runs on. The photos live in
`src/data/photos/`, with their author and address in `photos.json`; they are provisional, free of attribution, and show
no recognizable person. They stay out of `src/assets`, which is published whole.

## Shared links: `src/assets/qr.js`

On a computer, the page of a shared link draws its own address as a QR code in the browser (byte mode, level M,
versions 1 to 10); nothing leaves the page. A password recovery link never gets one. `tools/qr_reference.json` holds
the digests of the matrices of another encoder, which the tests compare with.

`src/data/routes.json` mirrors `DeeplinkBusiness.routes` of the app and `src/data/app-labels.json` the
Settings labels of `parameter_i18n`; update them when those change.

Legal documents are published in Spanish only, at the root (`/privacy`, `/terms`, `/ai`, `/guidelines`,
`/cookies`, `/legal`). Each source in `src/legal/` starts with
`<!-- page: x · title: … · description: … · version: N · lede: … -->` and is written as
`<section id="…" data-title="…">` blocks: the build adds the hero, the numbered headings, the table of
contents and a column label to every table cell. `{path:a,b}` renders an app menu path from
`app-labels.json`. Every other language gets a privacy summary at `/<lang>/privacy`
(`src/pages/privacy-basic.html`, keys `pb.*`), linked from its footer and pointing to the Spanish text.

## Legal versions: `/documents`

Every published version of a legal document is registered in `src/data/documents.json` and frozen in
`src/documents/<doc>/<YYMMDD>.html` (translations in `src/documents/<doc>/<lang>/`). A frozen file is the
exact page that was in force; its sha256 is what `core` records as proof of what a person was shown, so
it never changes: the build refuses one whose bytes no longer match the registry.

- `version` is `YYMMDD`, the Europe/Madrid date of `effective` (one version per document and day).
- `material` decides whether the app asks to accept it again; a minor change is announced in the app without blocking.
- `changes` is «what changes», per i18n file; a first version has none. The release build refuses a
  version without it in every published language.
- `legacy` (none since the restart of 04-11-2026) is an old URL a version was published at before `/documents`; it keeps
  serving the same bytes.

The build publishes `/documents/` (the index), `/documents/<doc>/` (opens the version in force, or the
announced one), `/documents/<doc>/<YYMMDD>` (the version's page, which frames the original),
`/documents/<doc>/original/<YYMMDD>` (the frozen bytes) and `/documents.json`, the manifest `core`
ingests. Which version is in force depends on today's date, so `site.js` decides it in the browser.

### The root page of each document, and the next version

`/terms`, `/privacy`… (and their translations) show **the frozen original in force** when the site is built, in
today's header and footer: the same text, the links to a route renamed since pointed at its new name, and no
version number. `src/legal/<doc>.html` is the **draft of the next version** and is published by freezing it:

```
python3 tools/build.py --freeze terms 261126   # writes src/documents/terms/261126.html (and the translations)
```

It refuses a pending field or note, a version that is not `YYMMDD` and a file that already exists, shows what
changes against the newest version registered and prints each sha256 for `src/data/documents.json`. A section
renamed in a new version keeps its old id in `data-was` (`<section id="law" data-title="…" data-was="ley">`,
`<h3 id="harassment" data-was="acoso">`), and `site.js` lands a link to the old name on it.

Which version is in force depends on the date, so `.github/workflows/rebuild.yml` rebuilds once a day (23:17 UTC,
after 00:00 in Madrid) and commits `docs/` when a root page or the index of documents changed. It never signs: a build without `--sign` keeps
the published signature when the manifest is byte for byte the same, and the job refuses a manifest that changed.
`SOFIA_NOW=2026-11-26T00:00:00+01:00 python3 tools/build.py --out /tmp/x` builds the site as it will be then.

### The restart of 04-11-2026

Before launch the history was restarted (Israel, 04-11-2026): every document has one version, 261104, with English
section ids (the Spanish ones in `data-was`), and the previous versions, their frozen files and their acceptances were
deleted (monorepo `sql/756`). `reset: 3` in the registry lets `--sign` publish serial 3 over the manifest of serial 2,
whose versions are gone; from serial 3 on, the usual rules hold.

### Signing the manifest

`--release --sign` also writes `/documents.json.sig`: an Ed25519 signature of `documents.json`, base64. The
private key is `secrets/documents-signing.sops.pem`, encrypted with SOPS for Israel's age key only
(`.sops.yaml`); the build decrypts it with `sops` into a pipe, so the key never touches the disk. The
public half is `secrets/documents-signing.pub.pem`, and `core` refuses a manifest whose signature does
not verify with it.

```
sops -d --input-type binary --output-type binary secrets/documents-signing.sops.pem | openssl pkey -pubout
```

prints the public key: it must match the `.pub.pem` (a way to check the age key decrypts it).
