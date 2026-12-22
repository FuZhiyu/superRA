# Vendored render libraries (live server + standalone export)

These files are served locally in both dashboard modes, so no render library is fetched from a CDN. The live `serve` path exposes them at `GET /static/{name}` (`_VENDOR_ASSET_TYPES` in `_dashboard_render.py`); `_dashboard_export.py` also reads them at **export build time** and inlines them into the standalone single-file dashboard (`_build_standalone_assets`), so both a live session and a downloaded/offline export render markdown, math, and syntax-highlighted code with zero render-library network calls. Google Fonts stays CDN-loaded (`base.html` head) — the one permitted fetch; its absence only degrades typography (system-font fallback).

The pinned versions match the CDN tags formerly in `templates/base.html`, now mirrored by the vendored file names (`markdown-it@14`, `katex@0.16`, `markdown-it-texmath@1`, `@highlightjs/cdn-assets@11`, `dompurify@3`, `htmx.org@2`, `htmx-ext-sse@2`). `notebookjs@0.8.3` supplies the static notebook DOM model used by the task-file canvas. The markdown/math CDN tags resolved to the exact versions below on 2026-06-01; the highlight.js tag resolved on 2026-06-11; the dompurify tag resolved on 2026-06-15; the htmx/sse tags resolved on 2026-07-19; notebookjs resolved on 2026-07-25.

## Pinned versions and sources

| File | Package | Version | Source URL |
| --- | --- | --- | --- |
| `markdown-it.min.js` | markdown-it | 14.2.0 | `https://cdn.jsdelivr.net/npm/markdown-it@14.2.0/dist/markdown-it.min.js` |
| `hatex.js` | HaTeX | 1.11.2 | `https://raw.githubusercontent.com/mejistus/hatex/d457fa6f11b0418b748aad91380328a9dbb71aca/dist/hatex.js` |
| `katex.min.js` | katex | 0.16.47 | `https://cdn.jsdelivr.net/npm/katex@0.16.47/dist/katex.min.js` |
| `katex.min.css` | katex | 0.16.47 | `https://cdn.jsdelivr.net/npm/katex@0.16.47/dist/katex.min.css` |
| `texmath.min.js` | markdown-it-texmath | 1.0.0 | `https://cdn.jsdelivr.net/npm/markdown-it-texmath@1.0.0/texmath.min.js` |
| `highlight.min.js` | @highlightjs/cdn-assets | 11.11.1 | `https://cdn.jsdelivr.net/npm/@highlightjs/cdn-assets@11.11.1/highlight.min.js` |
| `languages/julia.min.js` | @highlightjs/cdn-assets | 11.11.1 | `https://cdn.jsdelivr.net/npm/@highlightjs/cdn-assets@11.11.1/languages/julia.min.js` |
| `notebook.min.js` | notebookjs | 0.8.3 | `https://cdn.jsdelivr.net/npm/notebookjs@0.8.3/notebook.min.js` |
| `purify.min.js` | dompurify | 3.4.10 | `https://cdn.jsdelivr.net/npm/dompurify@3.4.10/dist/purify.min.js` |
| `pdf.min.mjs` | pdfjs-dist | 5.7.284 | `https://cdn.jsdelivr.net/npm/pdfjs-dist@5.7.284/legacy/build/pdf.min.mjs` |
| `pdf.worker.min.mjs` | pdfjs-dist | 5.7.284 | `https://cdn.jsdelivr.net/npm/pdfjs-dist@5.7.284/legacy/build/pdf.worker.min.mjs` |
| `htmx.min.js` | htmx.org | 2.0.10 | `https://cdn.jsdelivr.net/npm/htmx.org@2.0.10/dist/htmx.min.js` |
| `sse.js` | htmx-ext-sse | 2.2.4 | `https://cdn.jsdelivr.net/npm/htmx-ext-sse@2.2.4/sse.js` |
| `fonts/KaTeX_*.woff2` | katex | 0.16.47 | `https://cdn.jsdelivr.net/npm/katex@0.16.47/dist/fonts/<name>.woff2` |

The 20 `fonts/KaTeX_*.woff2` files are every font `katex.min.css` references via `url(fonts/KaTeX_*.woff2)`. Only the **woff2** sources are vendored; the build helper rewrites each `@font-face` to a single base64 `data:` woff2 URI (the woff/ttf fallback sources are dropped — modern browsers all accept woff2).

`hatex.js` runs only in the LaTeX table worker. Upstream SHA-256 is `c418f399ce113c21cefb1a8e6d264cfa58afbd20d270d0f6e0cde2e647828589`. When updating, prepend the MIT notice from `LICENSE` at the same revision. Preserve the two local safeguards. Set `window.hatexUnknownCommand` in the inline command fallback so unsupported commands produce a visible warning. Bound repeated column expansion in both the linter and parser. Run `test_latex_table_embeds` in `test_artifact_ui.py` against both live and exported pages.

`purify.min.js` is DOMPurify. markdown-it runs with `html:true`, so every `md.render(...)` result is sanitized through `DOMPurify.sanitize(..., { ADD_ATTR: ['style', 'class'] })` before DOM insertion (`renderMarkdown` in `base.html`). The default allowlist strips scripts/iframes/event handlers/`javascript:` URLs; `ADD_ATTR` keeps `style`/`class` so agent-authored HTML can use inline styles and dashboard CSS tokens. Because exports are published to GitHub Pages, sanitization is a hard gate on untrusted task content, not optional.

`highlight.min.js` is the highlight.js "common" bundle (36 languages, covering bash/shell, python, yaml, markdown, json among the doc/task content). It does **not** include Julia, so `languages/julia.min.js` is vendored alongside it; loaded after the bundle, that module registers Julia onto the global `hljs`. Highlight colors are theme-driven CSS (`--hl-*` tokens in `base.html`), so no highlight.js theme stylesheet is vendored. To extend language coverage, vendor more `languages/<lang>.min.js` modules from the same CDN path and load each after the bundle.

`pdf.min.mjs` and `pdf.worker.min.mjs` are pdf.js, live-server only: the file hover preview imports them on the first PDF hover (never at page load) to render page 1 as a thumbnail, and the standalone export does not inline them. They are the `legacy/` build: the modern build calls `Map.prototype.getOrInsertComputed` and `Math.sumPrecise` unguarded and fails on Safari 18 (macOS Sequoia); the legacy build bundles core-js polyfills for them.

`notebook.min.js` is notebookjs's browser build. Dashboard code keeps its `executeJavaScript` flag false and replaces its cell/output renderers with the existing markdown-it, KaTeX, Highlight.js, and DOMPurify boundary. The adapter supports the common static notebook subset and emits an explicit fallback for active or unknown MIME types.

## SHA-256 (top-level files)

```
b4c12c3d2258bbeb272ff688fea9cbf991925288d19c03ce5cacb486dc0112e4  markdown-it.min.js
8be6f0a1ae93e7fa45404d4e83fdb77e79e481ea7003bd592040428522858017  hatex.js
a29d2961d3146de5949d78ac7c1a9d93ae54955bad22a6db4fbe836e88e8bf48  katex.min.js
0289a02cf451a44dd73add683a09644252363871ac11713a647b732cee8b1ee3  katex.min.css
b01b706e6d23e8270a55228fdba35b557127b6f2af5b4c23ca22b15bdbd1c09d  texmath.min.js
c4a399dd6f488bc97a3546e3476747b3e714c99c57b9473154c6fb8d259b9381  highlight.min.js
03330298d96dc711b8f66fc8075ff4a1ab9f830a87c5c6c9ae0503733ba99da4  languages/julia.min.js
673b1916c250d2093c8c8920e5503348a2283ef67d6ad429f0b0dc6c98f7c115  notebook.min.js
9aca84b86a0c35926d47994f354b37116044aab0aac9874f35a44322a5c96565  purify.min.js
93a1c3b8106822070313c9a001623d086be33bc1f7743081eef27353f7266959  pdf.min.mjs
cd10f3bdfa9bb5eb7632776675385f5948f4b09afe6b8b563b6199aa99d5da52  pdf.worker.min.mjs
71ea67185bfa8c98c39d31717c6fce5d852370fcdfd129db4543774d3145c0de  htmx.min.js
3b5992a541619babefc4c169505af474df5c3039da51e59b96ccf9241ecd61d2  sse.js
```

## Re-fetch recipe

To re-pin against the current CDN major tags (and update the table/hashes above):

```sh
DST=skills/task-tree/scripts/vendor
curl -sL "https://cdn.jsdelivr.net/npm/markdown-it@14/dist/markdown-it.min.js"      -o "$DST/markdown-it.min.js"
curl -sL "https://cdn.jsdelivr.net/npm/katex@0.16/dist/katex.min.js"                -o "$DST/katex.min.js"
curl -sL "https://cdn.jsdelivr.net/npm/katex@0.16/dist/katex.min.css"               -o "$DST/katex.min.css"
curl -sL "https://cdn.jsdelivr.net/npm/markdown-it-texmath@1/texmath.min.js"        -o "$DST/texmath.min.js"
curl -sL "https://cdn.jsdelivr.net/npm/@highlightjs/cdn-assets@11/highlight.min.js" -o "$DST/highlight.min.js"
curl -sL "https://cdn.jsdelivr.net/npm/notebookjs@0.8.3/notebook.min.js"              -o "$DST/notebook.min.js"
curl -sL "https://cdn.jsdelivr.net/npm/dompurify@3/dist/purify.min.js"             -o "$DST/purify.min.js"
curl -sL "https://cdn.jsdelivr.net/npm/pdfjs-dist@5/legacy/build/pdf.min.mjs"            -o "$DST/pdf.min.mjs"
curl -sL "https://cdn.jsdelivr.net/npm/pdfjs-dist@5/legacy/build/pdf.worker.min.mjs"     -o "$DST/pdf.worker.min.mjs"
curl -sL "https://cdn.jsdelivr.net/npm/htmx.org@2/dist/htmx.min.js"                -o "$DST/htmx.min.js"
curl -sL "https://cdn.jsdelivr.net/npm/htmx-ext-sse@2/sse.js"                      -o "$DST/sse.js"
mkdir -p "$DST/languages"
curl -sL "https://cdn.jsdelivr.net/npm/@highlightjs/cdn-assets@11/languages/julia.min.js" -o "$DST/languages/julia.min.js"
# Fonts: every name katex.min.css references via url(fonts/KaTeX_*.woff2)
for f in $(grep -oE 'fonts/KaTeX_[A-Za-z0-9_-]+\.woff2' "$DST/katex.min.css" | sort -u); do
  curl -sL "https://cdn.jsdelivr.net/npm/katex@0.16/dist/$f" -o "$DST/$f"
done
```

The exact resolved version of a major CDN tag is in the response's `x-jsd-version` header (`curl -sI <url> | grep x-jsd-version`).
