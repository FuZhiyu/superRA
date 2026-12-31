"""Fixtures and helpers the dashboard test files share.

They import the web packages, so they stay out of conftest.py, which every test loads.
"""

from __future__ import annotations

import json
import re
import shutil
import socket
import subprocess
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import pytest

SCRIPTS_DIR = Path(__file__).parent

import _dashboard_export
import _dashboard_launch
import _dashboard_live
import _dashboard_render
import _dashboard_state
import plan_dashboard
from conftest import _write_task_md


@pytest.fixture
def task_root(tmp_path):
    """Create a minimal task tree for dashboard testing."""
    root = tmp_path / "superRA"
    root.mkdir()

    _write_task_md(root / "task.md", "Test Project", "not-started",
                   objective="A test tree.")

    d1 = root / "01-first"
    d1.mkdir()
    _write_task_md(d1 / "task.md", "First Task", "approved",
                   objective="Complete step 1.",
                   results="### Key Findings\n- Found 100 rows")

    d2 = root / "02-second"
    d2.mkdir()
    _write_task_md(d2 / "task.md", "Second Task", "not-started",
                   depends_on=["01-first"],
                   objective="Complete step 2.")

    d3 = root / "03-third"
    d3.mkdir()
    _write_task_md(d3 / "task.md", "Third Task", "not-started",
                   depends_on=["02-second"],
                   objective="Complete step 3.")

    return root


@pytest.fixture
def client(task_root):
    """Create a TestClient with the dashboard server pointed at task_root."""
    from starlette.testclient import TestClient

    # Reset module-level state
    _dashboard_state.TASK_ROOT = task_root
    _dashboard_render._jinja_env = None
    _dashboard_state.rebuild_tree()

    # Use the app without the lifespan (no watcher needed in tests), under a
    # loopback Host, as a browser on this machine sends: the comment routes
    # refuse an untrusted one.
    with TestClient(plan_dashboard.app, raise_server_exceptions=True,
                    base_url="http://127.0.0.1:8995") as c:
        yield c


# The page's whole script, as the server and the export assemble it.
CLIENT_JS = _dashboard_render._asset_bytes(SCRIPTS_DIR / "templates", "dashboard.js").decode()


@pytest.fixture(scope="module")
def require_chromium():
    playwright = pytest.importorskip("playwright.sync_api")
    with playwright.sync_playwright() as p:
        try:
            p.chromium.launch().close()
        except playwright.Error as exc:
            pytest.skip(f"Chromium unavailable: {exc}")


@pytest.fixture(scope="module")
def browser():
    """One browser for a test file: Chrome where it is installed, else playwright's Chromium."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        chrome = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
        try:
            browser = pw.chromium.launch(**({"executable_path": str(chrome)} if chrome.exists() else {}))
        except Exception as exc:
            pytest.skip(f"Chromium unavailable: {exc}")
        yield browser
        browser.close()


def _free_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("localhost", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _serve_live(task_root):
    _dashboard_state.TASK_ROOT = task_root
    _dashboard_render._jinja_env = None
    _dashboard_state._worktree_cache.clear()
    # Each test server uses its own event loop.
    _dashboard_state._worktree_locks.clear()
    _dashboard_state.rebuild_tree()
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    thread = threading.Thread(target=plan_dashboard.serve, args=(port,), daemon=True)
    thread.start()
    assert _dashboard_launch._wait_for_bind(port, timeout=5.0), "server did not bind"
    return port, thread


def _stop_live(thread):
    if _dashboard_live._server is not None:
        _dashboard_live._server.should_exit = True
    thread.join(timeout=5.0)


def _start_app(port=None, **config):
    """Serve the app as the test has set it up, on *port* or a free one. Returns its
    URL, and a function that stops it and tells whether it has ended."""
    import uvicorn

    port = port or _free_port()
    server = uvicorn.Server(uvicorn.Config(
        plan_dashboard.app, host="127.0.0.1", port=port, log_level="error", **config))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 15
    while not server.started:
        assert time.monotonic() < deadline, "server did not start"
        time.sleep(.05)

    def stop(timeout=5):
        server.should_exit = True
        thread.join(timeout)
        return not thread.is_alive()

    return f"http://127.0.0.1:{port}", stop


def _reset_worktrees():
    """Forget the worktrees, their pages and their watchers."""
    for registry in (_dashboard_state._worktree_cache, _dashboard_state._worktree_clients,
                     _dashboard_state._worktree_watchers, _dashboard_state._worktree_locks):
        registry.clear()


@contextmanager
def _browser_page(url, **context):
    """A Chromium page at *url* that reaches nothing beyond this machine."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(**context)
        page.route("https://**", lambda route: route.abort())
        page.goto(url, wait_until="domcontentloaded")
        yield page
        browser.close()


@contextmanager
def _live_page(task_root, route="", **context):
    """A page on a live server for *task_root*, opened at *route* (``#/01-first``)."""
    port, thread = _serve_live(task_root)
    try:
        with _browser_page(f"http://127.0.0.1:{port}/{route}", **context) as page:
            yield page
    finally:
        _stop_live(thread)


@contextmanager
def _export_page(task_root, route="", **options):
    """A page on the standalone export of *task_root*, opened from disk."""
    out = _dashboard_export.generate_dashboard(task_root, **options)
    with _browser_page(out.as_uri() + route) as page:
        yield page


# ---------------------------------------------------------------------------
# Node-backed client logic
#
# _extract_js_defs lifts pure client functions out of the page script, to run
# under node.  Skipped when node is unavailable.
# ---------------------------------------------------------------------------

_NODE = shutil.which("node")


def _extract_js_defs(names):
    """Slice the named top-level `function NAME`/`var NAME` definitions out of
    the page script.  Every top-level construct (function/var/comment/
    event-listener) starts at column 0, so each def spans from its own header
    line up to the next top-level construct — this captures balanced braces and
    multi-line `var` continuations without a JS parser."""
    # Column-0 boundaries that open a new top-level construct.
    boundaries = list(re.finditer(
        r"^(?:async function|function|var|window\.|/\*|//)", CLIENT_JS, re.M,
    ))
    offsets = [b.start() for b in boundaries] + [len(CLIENT_JS)]
    wanted = {}
    order = []
    for i, b in enumerate(boundaries):
        m = re.match(r"(?:async function|function|var)\s+([A-Za-z_$][\w$]*)",
                     CLIENT_JS[b.start():])
        if not m:
            continue
        name = m.group(1)
        if name in names:
            wanted[name] = CLIENT_JS[b.start():offsets[i + 1]].rstrip()
            order.append(name)
    missing = set(names) - set(wanted)
    assert not missing, f"definitions not found in the page script: {missing}"
    # Preserve source order so functions referencing earlier ones resolve.
    return "\n".join(wanted[n] for n in order)


# ---------------------------------------------------------------------------
# renderMarkdown image-rewrite (node-backed, behavioral)
#
# The server-mode `<img src>` rewrite is a code path inside renderMarkdown that
# string-presence assertions cannot exercise — an undefined identifier there
# (the deleted `pathPrefix`) sails through a green string suite but throws a
# ReferenceError at runtime, aborting the expand handler.  This harness extracts
# the real renderMarkdown source out of the page script and runs it under node against
# a minimal DOM/markdown shim, so the image branch actually executes and its
# rewritten `src` is asserted.  Passing sectionName=null skips the block-wrap
# loop (and its richer DOM needs); a body with only a relative image exercises
# the `/files/` branch and nothing else.  Skipped when node is unavailable.
# ---------------------------------------------------------------------------

_RENDER_MD_SHIM = r"""
// Minimal markdown-it stub: emit the one relative-image we feed in as HTML.
var md = { render: function (text) {
  var m = text.match(/!\[[^\]]*\]\(([^)]+)\)/);
  return m ? '<img src="' + m[1] + '">' : '<p>' + text + '</p>';
} };
// Minimal DOM: a div whose innerHTML setter parses <img src> / <a href> into
// element stubs, and whose querySelectorAll returns them for the rewrite loop.
function makeEl(tag) {
  return {
    tagName: tag.toUpperCase(), _attrs: {}, _imgs: [], _as: [],
    set innerHTML(html) {
      var self = this; this._imgs = []; this._as = [];
      var im; var ire = /<img[^>]*\bsrc="([^"]*)"[^>]*>/g;
      while ((im = ire.exec(html))) {
        (function (val) {
          self._imgs.push({
            _src: val, dataset: {},
            getAttribute: function (n) { return n === 'src' ? this._src : null; },
            setAttribute: function (n, v) { if (n === 'src') this._src = v; },
            closest: function () { return {}; },  // as if already linked: only the src is under test
          });
        })(im[1]);
      }
      this._html = html;
    },
    get innerHTML() {
      var out = '';
      for (var i = 0; i < this._imgs.length; i++) {
        out += '<img src="' + this._imgs[i]._src + '">';
      }
      return out;
    },
    querySelectorAll: function (sel) {
      if (sel === 'img[src]') return this._imgs;
      if (sel === 'a[href]') return this._as;
      return [];
    },
  };
}
var document = { createElement: function (t) { return makeEl(t); } };
var window = { STANDALONE: false };
function resolveInternalTaskPath() { return null; }
function repoFileHref(p) { return p; }
// renderMarkdown sanitizes md.render output through DOMPurify before DOM
// insertion. These link/image-rewrite tests run before sanitization matters,
// so a pass-through stub keeps the rewrite branch exercising real logic. The
// hostile-input behavior of the real DOMPurify is proven in the browser drive
// recorded in the task Results.
var DOMPurify = { sanitize: function (html) { return html; } };
"""


def _render_markdown_image_src(
    root_prefix, task_path, src, active_wt="", repo_file_base=""
):
    defs = _extract_js_defs(["wtUrl", "isRelativeResource", "decodePathHref", "normalizeProjectPath", "renderMarkdown"])
    harness = (
        _RENDER_MD_SHIM
        + "var ACTIVE_WT = " + json.dumps(active_wt) + ";\n"
        + "var RESOLVED_ROOT = '/abs/root';\n"
        + "var ROOT_PREFIX = " + json.dumps(root_prefix) + ";\n"
        + "var REPO_ROOT_PREFIX = ROOT_PREFIX;\n"
        + "var REPO_FILE_BASE = " + json.dumps(repo_file_base) + ";\n"
        + "var DOC_LOCAL_LINKS = [];\n"
        + defs + "\n"
        + "var body = '![fig](" + src + ")';\n"
        + "var html = renderMarkdown(body, null, " + json.dumps(task_path) + ");\n"
        + "var m = html.match(/<img src=\"([^\"]*)\">/);\n"
        + "console.log(JSON.stringify({src: m ? m[1] : null}));\n"
    )
    proc = subprocess.run(
        [_NODE, "-e", harness], capture_output=True, text=True, timeout=20
    )
    assert proc.returncode == 0, f"node failed (ReferenceError?):\n{proc.stderr}"
    return json.loads(proc.stdout.strip().splitlines()[-1])["src"]


def _nested_tree(tmp_path):
    """Two six-level branches, deeper than the sidebar's first response."""
    root = tmp_path / "superRA"
    for branch in ("a", "x"):
        path = root
        for name in ("", branch, "b", "c", "d", "e", "f"):
            path = path / name
            path.mkdir(exist_ok=True)
            _write_task_md(path / "task.md", f"Title {branch}{name}", "not-started", objective="Text.")
    return root


def _client_for(task_root, base_url: str | None = None, peer: str | None = None):
    """Build a TestClient pointed at *task_root* (any basename), launch worktree.

    *base_url* overrides the default ``http://testserver`` origin and *peer* the
    client address; both matter only where the page asks whether the browser is
    on this machine (``LOCAL_OPEN``, ``/api/open``).
    """
    from starlette.testclient import TestClient

    _dashboard_state.TASK_ROOT = task_root
    _dashboard_render._jinja_env = None
    _dashboard_state._worktree_cache.clear()
    _dashboard_state.rebuild_tree()
    kwargs = {"base_url": base_url} if base_url else {}
    if peer:
        kwargs["client"] = (peer, 50000)
    return TestClient(plan_dashboard.app, raise_server_exceptions=True, **kwargs)


def _tiny_pdf(draw=b'0 0 1 rg 20 20 160 60 re f'):
    """A PDF of one page, 200 by 100 points, with this drawing on it."""
    objs = [b'<< /Type /Catalog /Pages 2 0 R >>', b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
            b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 100] /Contents 4 0 R >>']
    objs.append(b'<< /Length %d >>\nstream\n%s\nendstream' % (len(draw), draw))
    out, offsets = bytearray(b'%PDF-1.4\n'), []
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += b'%d 0 obj\n%s\nendobj\n' % (i, body)
    xref = len(out)
    out += b'xref\n0 %d\n0000000000 65535 f \n' % (len(objs) + 1) + b''.join(b'%010d 00000 n \n' % o for o in offsets)
    out += b'trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n' % (len(objs) + 1, xref)
    return bytes(out)
