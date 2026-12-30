"""HTML fragments, page assets and the search index."""

from __future__ import annotations

import asyncio
import gzip
import hashlib
import importlib.resources as resources
import json
import re
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

from _dashboard_state import WorktreeState
import _artifacts as artifacts
from _repro import details_sources
from _task_io import Task, _SECTION_ALIASES, body_sections

router = APIRouter()


# ---------------------------------------------------------------------------
# Jinja2 rendering helpers
# ---------------------------------------------------------------------------

_jinja_env = None


def _reader_sections(body):
    """Preserve headings while indexing repro fences across repeated Details sections."""
    index = 0
    for heading, content in body_sections(body):
        if _SECTION_ALIASES.get(heading, heading) == "Details":
            yield heading, content, index
            index += len(details_sources(content))
        else:
            yield heading, content, None


def _get_jinja_env():
    """Lazy-init and return the Jinja2 environment."""
    global _jinja_env
    if _jinja_env is not None:
        return _jinja_env

    from jinja2 import Environment, FileSystemLoader, PackageLoader

    if __package__:
        loader = PackageLoader(__package__, "templates")
    else:
        templates_dir = Path(__file__).parent / "templates"
        loader = FileSystemLoader(str(templates_dir))
    env = Environment(
        loader=loader,
        autoescape=True,
    )

    def vscode_link(path: str, project_root: str) -> str:
        """Rewrite a relative file path to a vscode:// URI."""
        abs_path = Path(project_root) / path
        return f"vscode://file/{abs_path}"

    def file_url(path: str) -> str:
        """Rewrite an image path to the /files/ route."""
        return f"/files/{path}"

    env.filters["vscode_link"] = vscode_link
    env.filters["file_url"] = file_url
    env.filters["without_fold_hints"] = _without_fold_hints
    env.globals["body_sections"] = _reader_sections
    env.globals["attachment_directory"] = artifacts.attachment_directory
    env.globals["html_frame"] = {
        "sandbox": artifacts.HTML_FRAME_SANDBOX,
        "csp": artifacts.HTML_FRAME_CSP,
        "theme_script": artifacts.HTML_THEME_SCRIPT,
    }

    _jinja_env = env
    return env


def _task_depth(task_path: str) -> int:
    """Return the depth of a task in the tree (0 for root children, etc.)."""
    if not task_path:
        return 0
    return task_path.count("/")


# Ad hoc inline snippets rendered via `Environment.from_string`, compiled once
# and cached (mirroring `_get_jinja_env`'s lazy singleton) instead of being
# recompiled from source on every call.
_NAV_NODE_SNIPPET = (
    '{%- from "nav_node.html" import render_nav_node -%}'
    '{{ render_nav_node(task, depth=depth) }}'
)
_nav_node_snippet_tmpl = None

# The root-or-children fragment shared by /nav and the standalone export: the
# root's own body when it has one, else its direct children — the single
# source both `nav_fragment` and `_build_standalone_fragments` render from.
_ROOT_OR_CHILDREN_SNIPPET = (
    '{%- from "nav_node.html" import render_nav_node -%}'
    '{% if root_task.body and root_task.body.strip() %}'
    '{{ render_nav_node(root_task, depth=0) }}'
    '{% else %}'
    '{% for child in root_task.children %}'
    '{{ render_nav_node(child, depth=0) }}'
    '{% endfor %}'
    '{% endif %}'
)
_root_or_children_tmpl = None


def _get_nav_node_snippet_template():
    """Lazy-init and cache the single-node nav snippet template."""
    global _nav_node_snippet_tmpl
    if _nav_node_snippet_tmpl is None:
        _nav_node_snippet_tmpl = _get_jinja_env().from_string(_NAV_NODE_SNIPPET)
    return _nav_node_snippet_tmpl


def _get_root_or_children_template():
    """Lazy-init and cache the shared root-or-children snippet template."""
    global _root_or_children_tmpl
    if _root_or_children_tmpl is None:
        _root_or_children_tmpl = _get_jinja_env().from_string(_ROOT_OR_CHILDREN_SNIPPET)
    return _root_or_children_tmpl


def _render_root_or_children(root_task: Task) -> str:
    """Render the root-or-children fragment for *root_task* (see the snippet)."""
    return _get_root_or_children_template().render(root_task=root_task)


def _render_nav_node(task: Task, depth: int | None = None) -> str:
    """Render one sidebar row and its children, without task bodies.

    *depth* sets how many levels of children are inline rather than lazy-loaded;
    ``None`` infers it from the task's position.
    """
    if depth is None:
        depth = _task_depth(task.path)
    return _get_nav_node_snippet_template().render(task=task, depth=depth)


def _render_nav_children(task: Task) -> str:
    """Render the nav_children.html fragment (body-free children) for a task."""
    env = _get_jinja_env()
    template = env.get_template("nav_children.html")
    return template.render(task=task)


def _render_node_body(task: Task, project_root: str) -> str:
    """Render the node_body.html fragment (body-only) for a single task."""
    env = _get_jinja_env()
    template = env.get_template("node_body.html")
    return template.render(task=task, project_root=project_root)


def _render_summary(root_task: Task | None) -> str:
    """Update the project title without walking or counting the task tree."""
    return _get_jinja_env().get_template("summary_bar.html").render(root_task=root_task)


# --- Route: GET /static/{name} (dashboard CSS/JS + vendored render libs) ---

# The client, in load order. The files are joined into one script, so a function
# can call any other; a value set at load is ready only for the files after it.
_CLIENT_SCRIPTS = tuple(f"dashboard-{part}.js" for part in (
    "build", "tables", "stream", "markdown", "find", "repro", "graph", "reader",
    "files", "tree", "live", "comments", "approval", "outline",
)) + ("dashboard.js",)


def _asset_bytes(directory, name: str) -> bytes:
    """One client for static responses, version hashes and offline exports."""
    sources = _CLIENT_SCRIPTS if name == "dashboard.js" else (name,)
    return b"\n".join((directory / source).read_bytes() for source in sources)


def _asset_version() -> str:
    """Short content hash of the dashboard's CSS and JS, for their ``?v=`` URLs.
    Without it a browser reuses its copy for the 1-hour ``max-age`` after an edit.
    """
    h = hashlib.sha256()
    for name in ("dashboard.css", "dashboard.js"):
        try:
            h.update(_asset_bytes(_TEMPLATES_DIR, name))
        except OSError:
            pass
    return h.hexdigest()[:12]


def _resource_dir(name: str):
    if __package__:
        return resources.files(__package__).joinpath(name)
    return Path(__file__).parent / name


_VENDOR_DIR = _resource_dir("vendor")
_TEMPLATES_DIR = _resource_dir("templates")

# Content-Type per served static asset; also the whitelist of servable names.
# Served from _TEMPLATES_DIR (base.html's extracted CSS/JS).
_STATIC_ASSET_TYPES = {
    "dashboard.css": "text/css; charset=utf-8",
    "dashboard.js": "text/javascript; charset=utf-8",
    "dashboard-stream.js": "text/javascript; charset=utf-8",
}

# Content-Type per vendored render-library asset; also the whitelist of names
# servable from _VENDOR_DIR. Names may include a subpath (e.g. "fonts/...",
# "languages/...") to match the on-disk vendor/ layout, since katex.min.css and
# highlight.min.js reference those siblings by relative URL. Keeps live mode
# (this route) and the standalone export (_build_standalone_assets) reading
# the same vendored files, so the dashboard needs no network access beyond the
# Google Fonts CDN link in base.html. See vendor/README.md for pinned versions.
_VENDOR_ASSET_TYPES = {
    "htmx.min.js": "text/javascript; charset=utf-8",
    "sse.js": "text/javascript; charset=utf-8",
    "markdown-it.min.js": "text/javascript; charset=utf-8",
    "hatex.js": "text/javascript; charset=utf-8",
    "katex.min.js": "text/javascript; charset=utf-8",
    "katex.min.css": "text/css; charset=utf-8",
    "texmath.min.js": "text/javascript; charset=utf-8",
    "highlight.min.js": "text/javascript; charset=utf-8",
    "languages/julia.min.js": "text/javascript; charset=utf-8",
    "notebook.min.js": "text/javascript; charset=utf-8",
    "purify.min.js": "text/javascript; charset=utf-8",
    "pdf.min.mjs": "text/javascript; charset=utf-8",
    "pdf.worker.min.mjs": "text/javascript; charset=utf-8",
    **{f"fonts/{p.name}": "font/woff2" for p in sorted(_VENDOR_DIR.glob("fonts/*.woff2"))},
}


@router.get("/static/{name:path}")
async def static_asset(name: str, request: Request):
    """Serve the dashboard's CSS and JS and the vendored libraries, cacheable for
    an hour and revalidated by ETag. ``index`` versions the CSS and JS URLs.
    """
    if name in _VENDOR_ASSET_TYPES:
        content_type = _VENDOR_ASSET_TYPES[name]
        source_dir = _VENDOR_DIR
    else:
        content_type = _STATIC_ASSET_TYPES.get(name)
        source_dir = _TEMPLATES_DIR
    if content_type is None:
        raise HTTPException(status_code=404, detail="Unknown static asset")
    try:
        data = _asset_bytes(source_dir, name)
    except OSError:
        raise HTTPException(status_code=404, detail="Unknown static asset")
    etag = f'"{hashlib.sha256(data).hexdigest()[:16]}"'
    headers = {"ETag": etag, "Cache-Control": "public, max-age=3600"}
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers=headers)
    return Response(content=data, media_type=content_type, headers=headers)


async def _encoded_response(request: Request, content: str, media_type: str) -> Response:
    """Compress large dashboard payloads off-loop without buffering event streams."""
    body = content.encode("utf-8")
    headers = {"Vary": "Accept-Encoding"}
    for value in request.headers.get("accept-encoding", "").lower().split(","):
        coding, _, params = value.partition(";")
        if coding.strip() == "gzip" and not re.fullmatch(r"\s*q=0(?:\.0*)?\s*", params):
            body = await asyncio.to_thread(gzip.compress, body, compresslevel=1)
            headers["Content-Encoding"] = "gzip"
            break
    return Response(body, media_type=media_type, headers=headers)


async def _json_response(request: Request, payload: dict | list) -> Response:
    return await _encoded_response(
        request, json.dumps(payload, ensure_ascii=False, separators=(",", ":")), "application/json"
    )


# Strip markdown punctuation/fences from a body so the search index matches on
# readable words rather than `#`, backticks, link syntax, etc.  Cheap and lossy
# by design — substring search over titles + body prose is the goal.
_MD_NOISE_RE = re.compile(r"(```.*?```|`[^`]*`)", re.DOTALL)
_MD_PUNCT_RE = re.compile(r"[#>*_\[\]()|`]+")


def _without_fold_hints(text: str) -> str:
    """Omit disclosure metadata from previews and search, keeping the source intact."""
    return re.sub(r"(?m)^[ \t]*<!-- superra:fold -->[ \t]*\r?$", "", text)


def _search_text(body: str) -> str:
    """Flatten a raw markdown body to indexable plain text: drop fenced/inline
    code, strip markdown punctuation, and collapse whitespace."""
    if not body:
        return ""
    text = _MD_NOISE_RE.sub(" ", _without_fold_hints(body))
    text = _MD_PUNCT_RE.sub(" ", text)
    return " ".join(text.split())


def _live_search_index(state: WorktreeState, all_tasks: list[Task]) -> list[dict[str, str]]:
    if state.search_index is None:
        state.search_index = _build_search_index(state.root_task, all_tasks)
    return state.search_index


def _build_search_index(root_task: Task, all_tasks: list[Task]) -> list[dict[str, str]]:
    """One search record per task, root included: its ``path``, ``slug``, ``title``
    and flattened body ``text``. The live and embedded indexes both come from here.
    """
    index: list[dict[str, str]] = []
    for task in [root_task, *all_tasks]:
        index.append({
            "path": task.path,
            "slug": task.slug,
            "title": task.title or "",
            "status": task.status,
            "text": _search_text(task.body),
        })
    return index
