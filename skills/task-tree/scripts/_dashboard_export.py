"""The offline dashboard: one HTML file with everything it needs."""

from __future__ import annotations

import asyncio
import base64
import gzip
import posixpath
import re
import subprocess
from dataclasses import replace
from pathlib import Path
from urllib.parse import unquote

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse

import _dashboard_render
import _dashboard_repro
import _dashboard_state
from _dashboard_state import WorktreeState
import _artifacts as artifacts
import _data_preview
from _dashboard_redact import Redactor
from _task_io import Task, prose_lines, collect_all_tasks, walk_tree

router = APIRouter()

# --- Route: GET /export (standalone subtree download) ----------------------
# The "Share" button backs onto this: it renders the same standalone single-file
# HTML the CLI `generate --root <path>` produces, scoped to a subtree, and serves
# it with Content-Disposition: attachment so the browser saves a portable file.


@router.get("/export")
async def export_subtree(request: Request, root: str = ""):
    """Download the standalone dashboard of *root*'s subtree, or of the whole tree
    when *root* is empty. Rendered off the event loop, so live updates continue.
    """
    state = await _dashboard_state.resolve_worktree(request)
    if state.root_task is None:
        raise HTTPException(status_code=500, detail="Task tree not initialized")
    if root and _dashboard_state._find_task(state, root) is None:
        raise HTTPException(status_code=404, detail=f"Task not found: {root}")

    html = await asyncio.to_thread(render_standalone_html, state.task_root, root=root or None)

    slug = root.rsplit("/", 1)[-1] if root else (state.root_task.slug or "plan")
    # Sanitize before interpolating into the quoted Content-Disposition value:
    # keep only filename-safe chars so a stray `"` (or path/control char) in a
    # slug cannot break out of the header. Falls back to "plan" if nothing left.
    safe_slug = re.sub(r"[^A-Za-z0-9._-]", "-", slug or "").strip("-") or "plan"
    filename = f"{safe_slug}-dashboard.html"
    return HTMLResponse(
        content=html,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ---------------------------------------------------------------------------
# Static HTML generation — single-file, server-less export from base.html
# ---------------------------------------------------------------------------
# The `generate` subcommand renders the SAME base.html template the live server
# serves, in standalone mode: every fragment the live client fetches (/nav,
# /nav/<path>, /node/<path>, /api/repro/*) is
# pre-rendered here with the identical Jinja partials/render helpers and
# embedded inline, and base.html's standalone fetch shim resolves the client's
# fetch() calls from that embedded map. There is exactly one dashboard source
# (base.html + its partials); no duplicate template string.


def _build_standalone_fragments(state: WorktreeState, redact: Redactor) -> dict[str, object]:
    """Pre-render every fragment the standalone client fetches, keyed by the exact
    URL it requests. Fragments equal the live routes' answers for *state*, with
    this computer's paths rewritten by *redact*.
    """
    assert state.root_task is not None
    root_task = redact.tree(state.root_task)
    fragments: dict[str, object] = {}

    # /nav — the body-free sidebar tree (root-or-children logic, depth<3 inline).
    env = _dashboard_render._get_jinja_env()
    fragments["/nav"] = _dashboard_render._render_root_or_children(root_task)

    # Per-task fragments: /node/<path>, and /nav/<path> for any non-leaf (the
    # depth>=3 lazy branches the sidebar requests on first open), keyed by the
    # bare path: the client fetches both with raw string concatenation, so their
    # URLs carry the path un-encoded. Include the root itself, not just its
    # descendants: the client fetches the root's /node/ body on initial load.
    # collect_all_tasks
    # excludes the root, so without it the root card shows "Could not load this
    # task" — and a leaf-only subtree export (root with no children) embeds no
    # node body at all. /nav/<path> stays descendants-only (the root is served
    # by the main /nav fragment, never /nav/).
    all_tasks = collect_all_tasks(root_task)
    for task in [root_task, *all_tasks]:
        fragments[f"/node/{task.path}"] = _dashboard_render._render_node_body(task, state.project_root)
        if task.children and task.path:
            fragments[f"/nav/{task.path}"] = _dashboard_render._render_nav_children(task)

    # Reproduction view — a snapshot of the graph and of the freshness state at
    # export time, built from the tree as written: a rewritten step would read as changed.
    fragments["/api/repro/graph"] = redact.data(_dashboard_repro._repro_graph_payload(state))
    status = _dashboard_repro._repro_status_payload(state)
    for key in ("read_at", "build", "known"):  # an export follows no build
        status.pop(key, None)
    fragments["/api/repro/status"] = redact.data(status)

    return fragments


def _rebase_subtree(task: Task, root_path: str) -> Task:
    """Copy *task*'s subtree with *root_path* as the empty-path root.

    Everything that renders a tree treats the empty path as its root. ``depends_on``
    holds sibling slugs and ``dir_path`` the real directory, so both are unchanged.
    """
    prefix = f"{root_path}/" if root_path else ""

    def _rebase(node: Task) -> Task:
        new_path = node.path[len(prefix):] if prefix and node.path.startswith(prefix) else node.path
        if node.path == root_path:
            new_path = ""
        return replace(node, path=new_path, children=[_rebase(c) for c in node.children])

    return _rebase(task)


# ---------------------------------------------------------------------------
# Standalone embedding — figures (base64 data URIs) and vendored render libs
# ---------------------------------------------------------------------------

# Image extension -> MIME, for the data: URI of an embedded figure.
_IMG_MIME = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".svg": "image/svg+xml",
    ".webp": "image/webp",
}

# Markdown `![alt](src)` and HTML `<img src=...>` (single/double/unquoted) refs.
_MD_IMG_RE = re.compile(r"!\[[^\]]*\]\(\s*([^)\s]+)")
_HTML_IMG_RE = re.compile(r"""<img\b[^>]*?\bsrc\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""", re.IGNORECASE)


def _iter_body_image_srcs(body: str) -> list[str]:
    """Extract every image src referenced in a raw markdown body — both
    ``![alt](src)`` and ``<img src=...>`` forms — preserving first-seen order."""
    srcs: list[str] = []
    seen: set[str] = set()
    for m in _MD_IMG_RE.finditer(body):
        s = m.group(1).strip()
        if s and s not in seen:
            seen.add(s)
            srcs.append(s)
    for m in _HTML_IMG_RE.finditer(body):
        s = (m.group(1) or m.group(2) or m.group(3) or "").strip()
        if s and s not in seen:
            seen.add(s)
            srcs.append(s)
    return srcs


def _is_embeddable_src(src: str) -> bool:
    """A relative figure path we should embed — not absolute, not a URL, not an
    already-inlined data URI."""
    low = src.lower()
    return not (
        src.startswith("/")
        or low.startswith("http://")
        or low.startswith("https://")
        or low.startswith("data:")
    )


def _build_standalone_images(
    scoped_root: Task,
    task_root: Path | None = None,
) -> dict[str, str]:
    """Map each relative image in the exported task bodies to a data URI.

    A key is the string the client computes for the image: ``task.path + '/' + src``,
    or ``src`` alone in the root body, using the re-based path. Bytes come from the
    task's real directory. An unreadable or unknown file is skipped, and the client
    falls back to its relative path.
    """
    images: dict[str, str] = {}
    for task in [scoped_root, *collect_all_tasks(scoped_root)]:
        if not task.body:
            continue
        for src in _iter_body_image_srcs(task.body):
            if not _is_embeddable_src(src):
                continue
            key = f"{task.path}/{src}" if task.path else src
            if key in images:
                continue
            clean = src.split("?", 1)[0].split("#", 1)[0]
            ext = Path(clean).suffix.lower()
            mime = _IMG_MIME.get(ext)
            if mime is None:
                continue
            parts = Path(clean).parts
            if (
                task_root is not None
                and parts
                and parts[0] == "attachments"
            ):
                try:
                    artifacts.resolve_artifact(task_root, task, clean)
                    with artifacts.open_artifact_file(
                        task_root,
                        task,
                        clean,
                    ) as handle:
                        raw = handle.read()
                except (
                    OSError,
                    artifacts.ArtifactPathError,
                    artifacts.ArtifactSecurityError,
                ):
                    continue
            else:
                raw_path = task.dir_path / clean
                img_path = raw_path.resolve()
                if task_root is not None:
                    project_root = task_root.resolve().parent
                    if not img_path.is_relative_to(project_root):
                        continue
                    try:
                        rel_parts = raw_path.absolute().relative_to(project_root.absolute()).parts
                    except ValueError:
                        continue
                    try:
                        with artifacts.open_regular_file_nofollow(
                            project_root, rel_parts
                        ) as handle:
                            raw = handle.read()
                    except (OSError, artifacts.ArtifactSecurityError):
                        continue
                else:
                    try:
                        raw = img_path.read_bytes()
                    except OSError:
                        continue
            b64 = base64.b64encode(raw).decode("ascii")
            images[key] = f"data:{mime};base64,{b64}"
    return images


def _standalone_image_artifact_keys(
    task_root: Path,
    scoped_root: Task,
    standalone_images: dict[str, str],
) -> dict[tuple[str, str], str]:
    """Map exported companion images to their ``STANDALONE_IMAGES`` key, so a figure
    shown in a task body and in its Files view is embedded once.
    """
    keys: dict[tuple[str, str], str] = {}
    for task in [scoped_root, *collect_all_tasks(scoped_root)]:
        if not task.body:
            continue
        for src in _iter_body_image_srcs(task.body):
            if not _is_embeddable_src(src):
                continue
            clean = src.split("?", 1)[0].split("#", 1)[0]
            try:
                resolved = artifacts.resolve_artifact(task_root, task, clean)
                relative = resolved.relative_to(task.dir_path.resolve()).as_posix()
            except (
                OSError,
                ValueError,
                artifacts.ArtifactPathError,
                artifacts.ArtifactSecurityError,
            ):
                continue
            client_key = f"{task.path}/{src}" if task.path else src
            if client_key not in standalone_images:
                continue
            keys.setdefault((task.path, relative), client_key)
    return keys


# Stands in for a figure that names a folder in bytes the export cannot rewrite.
_LEFT_OUT_IMAGE = "data:image/svg+xml;base64," + base64.b64encode(
    b'<svg xmlns="http://www.w3.org/2000/svg" width="560" height="60"><text x="8" y="36" font-family="sans-serif" '
    b'font-size="14" fill="#777">Figure left out: its file names a folder on the computer that made this copy.</text></svg>'
).decode("ascii")


def _redact_files(root: Task, images: dict[str, str], packed: dict, redact: Redactor) -> None:
    """Rewrite the embedded files in place. One that cannot be rewritten is left out, with the reason."""
    folders = {task.path: redact.folder(task) for task in [root, *collect_all_tasks(root)]}
    for key, uri in images.items():
        head, _, data = uri.partition(",")
        clean = redact.file(base64.b64decode(data))
        images[key] = _LEFT_OUT_IMAGE if clean is None else f"{head},{base64.b64encode(clean).decode('ascii')}"
    for task_path, files in packed["contents"].items():
        entries = {entry["path"]: entry for entry in packed["manifests"][task_path]["files"]}
        for path, payload in list(files.items()):
            base = (Path(folders[task_path]) / path).parent.as_posix()
            clean = redact.file(base64.b64decode(payload["data"]), base)
            if clean is None:
                del files[path]
                entries[path]["export"] = {"status": "omitted", "reason": "names-a-folder", "bytes": entries[path]["size"]}
            else:
                payload["data"] = base64.b64encode(clean).decode("ascii")


# KaTeX @font-face blocks reference woff2 (and woff/ttf fallbacks) via url(...);
# match a whole @font-face block so we can rewrite just its src to one data URI.
_FONTFACE_RE = re.compile(r"@font-face\s*\{[^}]*\}", re.IGNORECASE)
_FONT_URL_RE = re.compile(r"url\(\s*(?:fonts/)?(KaTeX_[A-Za-z0-9_-]+)\.woff2\s*\)", re.IGNORECASE)


def _inline_katex_css(css: str, fonts_dir: Path) -> str:
    """Return KaTeX's CSS with each ``@font-face`` holding its woff2 bytes as a
    ``data:`` URI and no other source.
    """

    def _replace_block(block_match: re.Match[str]) -> str:
        block = block_match.group(0)
        font_match = _FONT_URL_RE.search(block)
        if font_match is None:
            return block
        woff2 = fonts_dir / f"{font_match.group(1)}.woff2"
        try:
            raw = woff2.read_bytes()
        except OSError:
            return block
        b64 = base64.b64encode(raw).decode("ascii")
        data_src = f'src:url(data:font/woff2;base64,{b64}) format("woff2")'
        # Replace the original src:...; (which lists woff2/woff/ttf) with our one.
        return re.sub(r"src\s*:[^;}]*", data_src, block, count=1)

    return _FONTFACE_RE.sub(_replace_block, css)


_TABLE_TARGET = r"""(?:<([^>\n]+)>|([^\s]+))\s+(?:"embed"|'embed'|\(embed\))"""
_TABLE_LINK = re.compile(r"(?<!!)\[[^\]\n]*\]\(\s*" + _TABLE_TARGET + r"\s*\)")
_TABLE_DEFINITION = re.compile(r"^ {0,3}\[([^\]]+)\]:\s*" + _TABLE_TARGET + r"\s*$")


def _table_destinations(body: str):
    """Find direct and reference-style embeds outside documented examples."""
    lines = body.splitlines()
    definitions = {}
    labels = set()
    for i in prose_lines(lines):
        line = re.sub(r"(`+).*?\1", "", lines[i])
        definition = _TABLE_DEFINITION.match(line)
        if definition:
            definitions.setdefault(definition[1].casefold(), definition[2] or definition[3])
            continue
        for match in _TABLE_LINK.finditer(line):
            yield match[1] or match[2]
        for match in re.finditer(r"(?<!!)\[([^\]]+)\](?:\[([^\]]*)\]|(?!\())", line):
            labels.add((match[2] or match[1]).casefold())
    for label, target in definitions.items():
        if label in labels:
            yield target


def _add_standalone_tables(root: Task, contents: dict, redact: Redactor) -> None:
    """Sample only explicitly embedded, already packed attachment bytes.

    A Markdown destination is only a lookup key, never a filesystem path.
    Keep data samples separate from the raw attachment budget.
    """
    remaining = 2 << 20
    attempts = 20
    for task in [root, *collect_all_tasks(root)]:
        files = contents.get(task.path, {})
        if not any(Path(key).suffix.lower() in _data_preview.EXTENSIONS for key in files):
            continue
        sources = {"": task.body or ""}
        for key, payload in files.items():
            if key.lower().endswith((".md", ".markdown")):
                sources[key] = base64.b64decode(payload["data"]).decode("utf-8", errors="replace")
        for source, body in sources.items():
            for target in _table_destinations(body):
                href = unquote(target)
                key = posixpath.normpath(posixpath.join(posixpath.dirname(source), href))
                payload = files.get(key)
                suffix = Path(key).suffix.lower()
                if not payload or suffix not in _data_preview.EXTENSIONS or "table" in payload or "tableError" in payload:
                    continue
                if not attempts or not remaining:
                    payload["tableError"] = "This export reached its table preview limit."
                    continue
                attempts -= 1
                try:
                    sample = _data_preview.packed_preview(base64.b64decode(payload["data"]), suffix)
                    size = len(_data_preview.preview_json(sample))
                    if size > remaining:
                        payload["tableError"] = "This export reached its table preview limit."
                        continue
                    payload["table"] = redact.data(sample)
                    remaining -= size
                except _data_preview.PreviewError as exc:
                    payload["tableError"] = redact.text(str(exc))
                except (OSError, ValueError, subprocess.SubprocessError):
                    payload["tableError"] = "Table preview unavailable in this export."


def _build_standalone_assets(*, include_tables: bool = False) -> dict[str, str]:
    """The render libraries and the dashboard's own CSS and JS as the strings the
    standalone template inlines, keyed by template variable.
    """
    def _read_js(directory: Path, name: str) -> str:
        # Guard against a future re-pin/edit whose body contains a literal
        # </script> that would prematurely close the inline block (none do today).
        text = _dashboard_render._asset_bytes(directory, name).decode("utf-8")
        return re.sub(r"</(script)", r"<\\/\1", text, flags=re.IGNORECASE)

    fonts_dir = _dashboard_render._VENDOR_DIR / "fonts"
    katex_css = (_dashboard_render._VENDOR_DIR / "katex.min.css").read_text(encoding="utf-8")
    katex_css = _inline_katex_css(katex_css, fonts_dir)
    katex_css = re.sub(r"</(style)", r"<\\/\1", katex_css, flags=re.IGNORECASE)
    dashboard_css = (_dashboard_render._TEMPLATES_DIR / "dashboard.css").read_text(encoding="utf-8")
    dashboard_css = re.sub(r"</(style)", r"<\\/\1", dashboard_css, flags=re.IGNORECASE)
    return {
        "htmx_js": _read_js(_dashboard_render._VENDOR_DIR, "htmx.min.js"),
        "sse_js": _read_js(_dashboard_render._VENDOR_DIR, "sse.js"),
        "markdown_it_js": _read_js(_dashboard_render._VENDOR_DIR, "markdown-it.min.js"),
        "hatex_js": _read_js(_dashboard_render._VENDOR_DIR, "hatex.js") if include_tables else "",
        "katex_js": _read_js(_dashboard_render._VENDOR_DIR, "katex.min.js"),
        "texmath_js": _read_js(_dashboard_render._VENDOR_DIR, "texmath.min.js"),
        "hljs_js": _read_js(_dashboard_render._VENDOR_DIR, "highlight.min.js"),
        "hljs_julia_js": _read_js(_dashboard_render._VENDOR_DIR, "languages/julia.min.js"),
        "notebook_js": _read_js(_dashboard_render._VENDOR_DIR, "notebook.min.js"),
        "purify_js": _read_js(_dashboard_render._VENDOR_DIR, "purify.min.js"),
        "dashboard_js": _read_js(_dashboard_render._TEMPLATES_DIR, "dashboard.js"),
        "katex_css": katex_css,
        "dashboard_css": dashboard_css,
    }


def render_standalone_html(
    task_root: Path,
    output_path: Path | None = None,
    root: str | None = None,
    repo_file_base: str = "",
    repo_root_prefix: str = "",
    doc_mode: bool = False,
    doc_local_links: list[str] | None = None,
) -> str:
    """Return the standalone dashboard as one HTML string, written nowhere.

    *root* names a task path to export as its own tree. *output_path* only fixes
    where ``<img>`` sources resolve from when the file is opened.

    *repo_file_base* points file links at a repository browser, such as
    ``https://github.com/owner/repo/blob/sha``, instead of a local editor;
    *repo_root_prefix* is then the task root's path within the repository, by
    default its basename.

    *doc_mode* renders the tree as documentation, without workflow chrome, and
    resolves file links from the repository root. *doc_local_links* names files
    published beside the site, whose links stay relative.

    The file names nothing about this computer: `Redactor` rewrites every path in
    the tree, the graph, the logs and the attachments, and the page's own roots are
    relative to the project. Pass anything new that is embedded through it.
    """
    full_root = walk_tree(task_root)
    project_root = str(task_root.resolve().parent)

    if root:
        full_index: dict[str, Task] = {}
        _dashboard_state._build_index(full_root, full_index)
        located = full_index.get(root)
        if located is None:
            raise KeyError(f"Task not found: {root}")
        # The dir the subtree's figures resolve against (its real on-disk dir).
        subtree_dir = located.dir_path
        scoped_root = _rebase_subtree(located, root)
    else:
        scoped_root = full_root
        subtree_dir = task_root

    state = WorktreeState(wt_id="", task_root=task_root, project_root=project_root, root_task=scoped_root)

    redact = Redactor(task_root, _dashboard_repro._repro_graph(state), doc_mode)
    fragments = _build_standalone_fragments(state, redact)
    scoped_root = redact.tree(scoped_root)
    all_tasks = collect_all_tasks(scoped_root)

    # Where the embedded task tree sits relative to the dashboard file, so
    # standalone <img> sources resolve from a file:// open.  Tasks reference
    # figures relative to their dir, and re-based task paths are relative to the
    # subtree root, so the prefix is the subtree dir relative to the output file.
    # A file written above the project gets none: the prefix would name its folder.
    standalone_tree_dir = ""
    output_parent = output_path.resolve().parent if output_path is not None else None
    if output_parent is not None and output_parent.is_relative_to(project_root):
        try:
            tree_rel = subtree_dir.resolve().relative_to(output_parent)
            standalone_tree_dir = f"{tree_rel.as_posix()}/" if tree_rel.as_posix() != "." else ""
        except ValueError:
            standalone_tree_dir = ""
        # The committed default (dashboard.html written INTO the subtree dir)
        # means task dirs sit beside the file, so no prefix is needed.
        if output_parent == subtree_dir.resolve():
            standalone_tree_dir = ""

    # Figures: a { client-key -> data-URI } map the standalone img loop consults
    # before its relative-path fallback, so figures survive a moved/offline file.
    standalone_images = _build_standalone_images(scoped_root, task_root)
    standalone_artifacts = artifacts.build_standalone_artifacts(
        task_root,
        scoped_root,
        repo_file_base=repo_file_base,
        repo_root_prefix=repo_root_prefix.strip("/") or task_root.resolve().name,
        image_artifact_keys=_standalone_image_artifact_keys(
            task_root,
            scoped_root,
            standalone_images,
        ),
    )
    _redact_files(scoped_root, standalone_images, standalone_artifacts, redact)
    for task_path, manifest in standalone_artifacts["manifests"].items():
        fragments[f"/api/artifacts?task={task_path}"] = manifest
    _add_standalone_tables(scoped_root, standalone_artifacts["contents"], redact)
    # Only an export with a readable PDF needs the local renderer and worker.
    standalone_pdf = {}
    if any(entry["kind"] == "pdf" and entry["previewable"] and entry["export"]["status"] != "omitted"
           for manifest in standalone_artifacts["manifests"].values() for entry in manifest["files"]):
        for name in ("pdf.min.mjs", "pdf.worker.min.mjs"):
            packed = gzip.compress(_dashboard_render._asset_bytes(_dashboard_render._VENDOR_DIR, name), mtime=0)
            standalone_pdf[name] = base64.b64encode(packed).decode("ascii")
    # Render libraries: inlined JS/CSS read from the vendored files (font-inlined
    # KaTeX CSS), emitted in standalone mode instead of the CDN tags.
    standalone_assets = _build_standalone_assets(include_tables=any(
        path.lower().endswith(".tex")
        for files in standalone_artifacts["contents"].values() for path in files
    ))

    env = _dashboard_render._get_jinja_env()
    template = env.get_template("base.html")
    # XSS-safe: the embedded fragments and data are injected via Jinja's `| tojson`
    # filter, which escapes `<`, `>`, `&`, and line separators (so an embedded
    # `</script>` cannot prematurely close the <script> block).
    # The page resolves file paths against the project root and the dir task paths
    # are relative to: the subtree dir for a --root export (paths re-based to it),
    # else the task root. An export has no disk to reach, so its project root is "".
    resolved_root = "/" + "/".join(filter(None, [task_root.resolve().name, root]))
    return template.render(
        root_task=scoped_root,
        all_tasks=all_tasks,
        project_root="",
        resolved_root=resolved_root,
        root_prefix=Path(resolved_root).name,
        standalone=True,
        standalone_fragments=fragments,
        standalone_tree_dir=standalone_tree_dir,
        standalone_images=standalone_images,
        standalone_artifacts=standalone_artifacts,
        standalone_pdf=standalone_pdf,
        standalone_assets=standalone_assets,
        repo_file_base=repo_file_base.rstrip("/"),
        repo_root_prefix=repo_root_prefix.strip("/"),
        doc_mode=doc_mode,
        doc_local_links=doc_local_links or [],
        search_index=_dashboard_render._build_search_index(scoped_root, all_tasks),
    )


def generate_dashboard(
    task_root: Path,
    output_path: Path | None = None,
    root: str | None = None,
    repo_file_base: str = "",
    repo_root_prefix: str = "",
    doc_mode: bool = False,
    doc_local_links: list[str] | None = None,
) -> Path:
    """Write the standalone dashboard to *output_path* and return that path, by
    default ``task_root / "dashboard.html"``. See `render_standalone_html` for the
    other arguments.
    """
    if output_path is None:
        output_path = task_root / "dashboard.html"

    html = render_standalone_html(
        task_root, output_path, root, repo_file_base=repo_file_base,
        repo_root_prefix=repo_root_prefix,
        doc_mode=doc_mode, doc_local_links=doc_local_links,
    )
    output_path.write_text(html, encoding="utf-8")
    print(f"Dashboard written to {output_path}")
    return output_path
