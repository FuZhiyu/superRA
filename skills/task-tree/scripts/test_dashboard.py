#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pytest", "httpx", "pyyaml", "fastapi", "jinja2"]
# ///
"""Tests for the live dashboard server, comments system, SSE, and templates.

Also contains the canonical tests for plan_dashboard static export, server
lifecycle, and the master-detail partials (moved from test_task_tree.py).
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import textwrap
import threading
import time
from io import StringIO
from pathlib import Path
from unittest.mock import patch

import pytest

SCRIPTS_DIR = Path(__file__).parent
sys.path.insert(0, str(SCRIPTS_DIR))

import _task_io
import dashboard_artifact_workflow
import plan_dashboard
import cli
from _comments import (
    add_comment,
    delete_comment,
    load_comments,
    resolve_anchors,
    resolve_comment,
    save_comments,
    split_into_blocks,
)

# Shared helpers — canonical definitions live in conftest.py.
from conftest import _launch_state, _write_task_md, _write_tiny_png, _serve_plan


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

def _arrow_preview_worker(tmp_path, body):
    reader = SCRIPTS_DIR / "data_preview_arrow.py"
    worker = tmp_path / reader.name
    header = reader.read_text().partition("# ///\n")[0]
    worker.write_text(header + "# ///\n" + f"""
import sys
from pathlib import Path
sys.path.insert(0, {str(SCRIPTS_DIR)!r})
import _data_preview as p
from data_preview_arrow import read_arrow
""" + textwrap.dedent(body))
    shutil.copyfile(str(reader) + ".lock", str(worker) + ".lock")
    return worker


@pytest.fixture
def plan_root(tmp_path):
    """Create a minimal plan tree for dashboard testing."""
    root = tmp_path / "superRA"
    root.mkdir()

    _write_task_md(root / "task.md", "Test Project", "not-started",
                   objective="A test plan.")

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
def postponed_plan_root(tmp_path):
    """Plan tree exercising postponed rendering: a postponed leaf, a sibling
    blocked by a postponed dependency, an approved leaf, and a branch whose
    children are all postponed (rolls up to postponed)."""
    root = tmp_path / "superRA"
    root.mkdir()
    _write_task_md(root / "task.md", "Postponed Fixture Root", "in-progress",
                   objective="Fixture tree for postponed rendering.")

    leaf = root / "01-postponed-leaf"
    leaf.mkdir()
    _write_task_md(leaf / "task.md", "A postponed leaf", "postponed",
                   objective="Parked leaf.")

    blocked = root / "02-blocked-by-postponed"
    blocked.mkdir()
    _write_task_md(blocked / "task.md", "Blocked by postponed dep", "not-started",
                   depends_on=["01-postponed-leaf"],
                   objective="Depends on the postponed leaf.")

    approved = root / "03-approved-leaf"
    approved.mkdir()
    _write_task_md(approved / "task.md", "An approved leaf", "approved",
                   objective="Done work.")

    branch = root / "04-postponed-branch"
    branch.mkdir()
    _write_task_md(branch / "task.md", "A postponed branch", "in-progress",
                   objective="Branch with all children postponed.")
    for child in ("a", "b"):
        cd = branch / child
        cd.mkdir()
        _write_task_md(cd / "task.md", f"branch child {child}", "postponed",
                       objective="Postponed child.")

    return root


@pytest.fixture
def client(plan_root):
    """Create a TestClient with the dashboard server pointed at plan_root."""
    from starlette.testclient import TestClient

    # Reset module-level state
    plan_dashboard.PLAN_ROOT = plan_root
    plan_dashboard._jinja_env = None
    plan_dashboard.rebuild_tree()

    # Use the app without the lifespan (no watcher needed in tests), under a
    # loopback Host, as a browser on this machine sends: the comment routes
    # refuse an untrusted one.
    with TestClient(plan_dashboard.app, raise_server_exceptions=True,
                    base_url="http://127.0.0.1:8995") as c:
        yield c


@pytest.fixture
def flow_plan_root(tmp_path):
    """A plan tree with one parent whose direct children form a branching
    dependency chain (a -> b, a -> c, b -> d) and a second parent whose
    children have no inter-child dependency.

    Statuses are deliberately varied so per-child fill colors are testable.
    """
    root = tmp_path / "superRA"
    root.mkdir()
    _write_task_md(root / "task.md", "Test Project", "not-started",
                   objective="A test plan.")

    # Parent with a branching dependency chain among its direct children.
    flow = root / "00-flow"
    flow.mkdir()
    _write_task_md(flow / "task.md", "Flow Parent", "in-progress",
                   objective="Branching children.")
    children = {
        "a": ("Child A", "approved", []),
        "b": ("Child B", "in-progress", ["a"]),
        "c": ("Child C", "not-started", ["a"]),
        "d": ("Child D", "not-started", ["b"]),
    }
    for slug, (title, status, deps) in children.items():
        d = flow / slug
        d.mkdir()
        _write_task_md(d / "task.md", title, status,
                       depends_on=deps, objective=f"Task {slug}.")

    # Parent whose children have no inter-child dependency.
    flat = root / "01-flat"
    flat.mkdir()
    _write_task_md(flat / "task.md", "Flat Parent", "not-started",
                   objective="Independent children.")
    for slug in ("x", "y"):
        d = flat / slug
        d.mkdir()
        _write_task_md(d / "task.md", f"Child {slug.upper()}", "not-started",
                       objective=f"Task {slug}.")

    return root


@pytest.fixture
def flow_client(flow_plan_root):
    """TestClient pointed at the branching-dependency plan tree."""
    from starlette.testclient import TestClient

    plan_dashboard.PLAN_ROOT = flow_plan_root
    plan_dashboard._jinja_env = None
    plan_dashboard.rebuild_tree()
    with TestClient(plan_dashboard.app, raise_server_exceptions=True) as c:
        yield c


# ---------------------------------------------------------------------------
# TestServerRoutes
# ---------------------------------------------------------------------------


class TestServerRoutes:
    def test_index_returns_200(self, client):
        resp = client.get("/")
        assert resp.status_code == 200
        assert "Test Project" in resp.text

    def test_healthz_reports_dashboard_identity(self, client, monkeypatch):
        """The launcher's reuse probe relies on this identity payload."""
        monkeypatch.setattr(plan_dashboard, "DOC_MODE", False)
        monkeypatch.setattr(plan_dashboard, "REPO_ID", "abc123repoid")
        resp = client.get("/healthz")
        assert resp.status_code == 200
        body = resp.json()
        assert body["service"] == "superra-dashboard"
        assert body["pid"] == os.getpid()
        assert body["doc_mode"] is False
        assert body["repo_id"] == "abc123repoid"

    def test_healthz_reflects_doc_mode(self, client, monkeypatch):
        monkeypatch.setattr(plan_dashboard, "DOC_MODE", True)
        assert client.get("/healthz").json()["doc_mode"] is True

    def test_index_contains_workspace_shell(self, client):
        # The master-detail workspace renders an empty shell server-side; the
        # nav-tree and active-node regions are filled client-side from
        # /nav and /node, so the index no longer embeds the task-node tree.
        resp = client.get("/")
        text = resp.text
        assert 'id="nav-tree"' in text
        assert 'id="crumbs"' in text
        assert 'id="active-node"' in text
        assert 'id="task-subtasks"' in text
        # Workspace toggle; the standalone DAG button is removed.
        assert 'id="btn-workspace"' in text
        assert 'id="btn-dag"' not in text

    def test_export_returns_attachment(self, client):
        """The Share route returns standalone HTML as a file download."""
        resp = client.get("/export")
        assert resp.status_code == 200
        cd = resp.headers.get("content-disposition", "")
        assert "attachment" in cd
        assert ".html" in cd
        assert "window.STANDALONE = true" in resp.text

    def test_export_subtree_scopes_and_names_file(self, flow_client):
        """A root= export scopes the embedded data to that subtree and names the
        download after the subtree slug."""
        resp = flow_client.get("/export", params={"root": "00-flow"})
        assert resp.status_code == 200
        assert 'filename="00-flow-dashboard.html"' in resp.headers.get(
            "content-disposition", ""
        )
        html = resp.text
        # Re-based subtree children (consumed by dashboard.js's TASK_PATHS set)
        # present; out-of-subtree sibling absent.
        m = re.search(r"var ALL_TASK_PATHS = (\[.*?\]);", html)
        assert m is not None
        paths = json.loads(m.group(1))
        assert "a" in paths
        assert "01-flat" not in paths

    def test_export_unknown_root_returns_404(self, client):
        resp = client.get("/export", params={"root": "no/such"})
        assert resp.status_code == 404

    def test_export_filename_is_sanitized(self, client):
        """The download filename is interpolated into a quoted Content-Disposition
        value, so the slug must be restricted to filename-safe chars — a stray `"`
        (or path/control char) cannot break out of the header. The route's slug
        comes from a task slug, but defense-in-depth keeps the header safe even if
        an unusual slug ever reaches it (mirrors the route's sanitize regex)."""
        import re as _re

        # The header for a normal export carries only the safe charset between the
        # wrapping quotes (no raw quote injection possible).
        cd = client.get("/export").headers.get("content-disposition", "")
        m = _re.search(r'filename="([^"]*)"', cd)
        assert m, f"no quoted filename in: {cd!r}"
        name = m.group(1)
        assert _re.fullmatch(r"[A-Za-z0-9._-]+", name), f"unsafe filename: {name!r}"
        assert name.endswith("-dashboard.html")
        # The sanitizing transform the route applies neutralizes a hostile slug.
        sanitize = lambda s: _re.sub(r"[^A-Za-z0-9._-]", "-", s or "").strip("-") or "plan"
        assert sanitize('evil"drop') == "evil-drop"  # the `"` cannot escape the header
        assert sanitize("a/b") == "a-b"  # path separators neutralized
        assert sanitize("") == "plan"
        # Whatever the slug, the result is always header-safe (the property that
        # matters), even if dots survive (they are filename-safe).
        for hostile in ('x"y', "../../etc/passwd", "a;b\nc", "  "):
            assert _re.fullmatch(r"[A-Za-z0-9._-]+", sanitize(hostile))

    def test_export_does_not_disturb_live_state(self, client):
        """Rendering an export must restore the live server's module state so
        subsequent live routes are unaffected."""
        before = client.get("/node/01-first").text
        client.get("/export", params={"root": "01-first"})
        after = client.get("/node/01-first").text
        assert before == after
        # And the live index still serves (state intact).
        assert client.get("/").status_code == 200

    def test_index_wires_share_button(self, client):
        """The live page carries the Share affordance: the per-node Share button
        is emitted in the active-node card and backed by shareSubtree(), served
        from the extracted dashboard.js (see /static/dashboard.js)."""
        html = client.get("/").text
        assert re.search(r'<script src="/static/dashboard\.js\?v=[0-9a-f]{12}"></script>', html)
        js = client.get("/static/dashboard.js").text
        assert "function shareSubtree" in js
        # The button is gated to server mode in the card header builder.
        assert "shareSubtree(" in js
        assert "window.STANDALONE ? '' :" in js

    def test_served_page_loads_render_libraries_locally(self, client):
        """Server mode loads every render library from this process's own
        /static/{name} route (vendored under vendor/), not a CDN, and does NOT
        inline the libraries or font woff2 data URIs the way standalone does —
        Google Fonts is the sole remaining CDN reference."""
        html = client.get("/").text
        assert '<script src="/static/htmx.min.js"></script>' in html
        assert '<script src="/static/sse.js"></script>' in html
        assert '<script src="/static/markdown-it.min.js"></script>' in html
        assert '<link rel="stylesheet" href="/static/katex.min.css">' in html
        assert '<script src="/static/katex.min.js"></script>' in html
        assert '<script src="/static/texmath.min.js"></script>' in html
        assert '<script src="/static/highlight.min.js"></script>' in html
        assert '<script src="/static/languages/julia.min.js"></script>' in html
        assert '<script src="/static/purify.min.js"></script>' in html
        # The HTML-attachment frame policy names CDN hosts as data; no tag loads one.
        assert not re.search(r'(?:src|href)="https://cdn\.jsdelivr\.net', html)
        assert "fonts.googleapis.com" in html
        # No standalone-only inlining leaks into the served page.
        assert "data:font/woff2;base64," not in html
        assert "var STANDALONE_IMAGES =" not in html
        assert "window.STANDALONE = false" in html

    def test_static_route_serves_vendored_render_libraries(self, client):
        """GET /static/{name} serves every vendored render-library asset the live
        page references — including nested-path assets (highlight.js's julia
        language module, katex's woff2 fonts) — with a matching Content-Type and
        an ETag that 304s on repeat."""
        for name, content_type in (
            ("htmx.min.js", "text/javascript"),
            ("sse.js", "text/javascript"),
            ("markdown-it.min.js", "text/javascript"),
            ("katex.min.js", "text/javascript"),
            ("katex.min.css", "text/css"),
            ("texmath.min.js", "text/javascript"),
            ("highlight.min.js", "text/javascript"),
            ("languages/julia.min.js", "text/javascript"),
            ("purify.min.js", "text/javascript"),
            ("pdf.min.mjs", "text/javascript"),
            ("pdf.worker.min.mjs", "text/javascript"),
            ("fonts/KaTeX_Main-Regular.woff2", "font/woff2"),
        ):
            resp = client.get(f"/static/{name}")
            assert resp.status_code == 200, name
            assert resp.headers["content-type"].startswith(content_type), name
            etag = resp.headers["etag"]
            again = client.get(f"/static/{name}", headers={"if-none-match": etag})
            assert again.status_code == 304, name

    def test_katex_css_font_urls_resolve_under_static(self, client):
        """katex.min.css references its woff2 fonts via a relative
        ``url(fonts/KaTeX_*.woff2)``; served from /static/katex.min.css, the
        browser resolves that against /static/fonts/..., which must also be a
        servable route (not just the top-level vendor files)."""
        css = client.get("/static/katex.min.css").text
        names = set(re.findall(r"url\(fonts/(KaTeX_[A-Za-z0-9_-]+\.woff2)\)", css))
        assert len(names) == 20
        for name in names:
            assert client.get(f"/static/fonts/{name}").status_code == 200

    def test_static_route_still_rejects_unknown_names(self, client):
        """The whitelist still 404s a name outside both the template and vendor
        asset maps (path traversal / unknown-asset guard preserved)."""
        assert client.get("/static/unknown.js").status_code == 404
        assert client.get("/static/../plan_dashboard.py").status_code in (404, 400)

    def test_files_serves_existing_file(self, client, plan_root):
        # Create a test file in the project root
        project_root = plan_root.parent
        test_file = project_root / "test_image.txt"
        test_file.write_text("file content here")
        resp = client.get("/files/test_image.txt")
        assert resp.status_code == 200

    def test_files_rejects_path_traversal(self, client):
        resp = client.get("/files/../../../etc/passwd")
        assert resp.status_code in (403, 404)

    def test_files_returns_404_for_missing(self, client):
        resp = client.get("/files/no_such_file.txt")
        assert resp.status_code == 404

    def test_file_peek_answers_kind_size_and_bounded_head(self, client, plan_root):
        """The hover preview reads a stat plus at most PEEK_HEAD_BYTES, marks an
        image or PDF previewable only under the preview limit, and answers a
        missing output as not built rather than an error."""
        root = plan_root.parent
        (root / "out").mkdir()
        (root / "out" / "table.csv").write_text("a,b\n" + "1,2\n" * 5000)
        _write_tiny_png(root / "out" / "fig.png")
        (root / "out" / "big.pdf").write_bytes(b"%PDF-1.4\n" + b"0" * (2 * 1024 * 1024 + 1))
        (root / "out" / "panel.parquet").write_bytes(b"PAR1\0\0")

        csv = client.get("/api/file-peek", params={"path": "out/table.csv"}).json()
        assert csv["kind"] == "text" and csv["truncated"]
        assert csv["head"].startswith("a,b\n1,2") and len(csv["head"]) == plan_dashboard.PEEK_HEAD_BYTES
        png = client.get("/api/file-peek", params={"path": "out/fig.png"}).json()
        assert png["kind"] == "image" and png["previewable"] and "head" not in png
        pdf = client.get("/api/file-peek", params={"path": "out/big.pdf"}).json()
        assert pdf["kind"] == "pdf" and not pdf["previewable"]
        parquet = client.get("/api/file-peek", params={"path": "out/panel.parquet"}).json()
        assert parquet["kind"] == "binary" and not parquet["previewable"] and "head" not in parquet
        folder = client.get("/api/file-peek", params={"path": "out"}).json()
        assert folder == {**folder, "kind": "directory", "entries": 4, "entries_capped": False}
        assert client.get("/api/file-peek", params={"path": "out/later.csv"}).json() == {"exists": False}
        assert client.get("/api/file-peek", params={"path": "../../etc/passwd"}).status_code == 403
        assert client.get("/api/file-peek", params={"path": "out/fig.png\0x"}).status_code == 400

    def test_file_peek_answers_an_online_only_file_from_its_stat(self, client, plan_root, monkeypatch):
        """An `SF_DATALESS` file or folder, or a legacy Dropbox placeholder, is
        never opened or listed: the route returns `online_only` and the size the
        stat knows."""
        import builtins
        import _repro_state
        root = plan_root.parent
        (root / "cloud").mkdir()
        (root / "cloud" / "vendor.csv").write_text("v\n" * 1000)
        (root / "cloud" / "folder").mkdir()
        (root / "cloud" / "placeholder.csv").write_bytes(b"")
        dataless = {(i.st_dev, i.st_ino) for i in (os.stat(root / "cloud" / name) for name in ("vendor.csv", "folder"))}
        placeholder = os.path.realpath(root / "cloud" / "placeholder.csv")
        monkeypatch.setattr(_repro_state, "file_flags",
                            lambda info: _repro_state.SF_DATALESS if (info.st_dev, info.st_ino) in dataless else 0)
        monkeypatch.setattr(_repro_state, "has_placeholder_xattr", lambda path: os.path.realpath(path) == placeholder)
        real_open, real_scandir = builtins.open, os.scandir

        def refuse(path):
            if os.path.realpath(path).startswith(os.path.realpath(root / "cloud")):
                raise AssertionError(f"read online-only {path}")
        monkeypatch.setattr(builtins, "open", lambda f, *a, **k: (refuse(f), real_open(f, *a, **k))[1])
        monkeypatch.setattr(os, "scandir", lambda p=".": (refuse(p), real_scandir(p))[1])

        peek = lambda path: client.get("/api/file-peek", params={"path": path}).json()  # noqa: E731
        assert peek("cloud/vendor.csv") == {"exists": True, "online_only": True, "kind": "file", "size": 2000,
                                            "mtime_ns": os.stat(root / "cloud" / "vendor.csv").st_mtime_ns}
        assert peek("cloud/folder")["online_only"] and peek("cloud/folder")["size"] is None
        assert peek("cloud/placeholder.csv")["online_only"] and peek("cloud/placeholder.csv")["size"] is None
        assert client.post("/api/data-preview", json={"path": "cloud/vendor.csv"}).status_code == 409

    def test_data_preview_limits_csv_rows_columns_and_cells(self, client, plan_root):
        columns = [f"col{i}" for i in range(40)]
        sample = '"<b>quoted, text</b>","line one\nline two",' + "x" * 500
        path = plan_root.parent / "table.csv"
        path.write_text(",".join(columns) + "\n" + (sample + "\n") * 60)

        response = client.post("/api/data-preview", json={"path": "table.csv"})
        assert response.status_code == 200
        data = response.json()
        assert data["column_count"] == len(columns)
        assert data["columns"] == columns[:24]
        assert len(data["rows"]) == 50
        assert data["rows"][0][:2] == ["<b>quoted, text</b>", "line one\nline two"]
        assert len(data["rows"][0][2]) == 160 and data["rows"][0][2].endswith("…")

        path.write_text('a,b\n1,"unclosed\n')
        assert client.post("/api/data-preview", json={"path": "table.csv"}).status_code == 422

    def test_data_preview_csv_types_and_bounded_records(self, client, plan_root):
        import _data_preview

        path = plan_root.parent / "table.csv"
        path.write_bytes(b"id,n,b,empty,mix,code\r1,2.5,true,,5,001\r2,3,FALSE,,word,002\r")
        post = lambda: client.post("/api/data-preview", json={"path": path.name})
        data = post().json()
        assert data["types"] == ["integer", "number", "boolean", "unknown", "text", "text"]
        assert data["inferred_types"] and data["rows"][0] == ["1", "2.5", "true", "", "5", "001"]
        path.write_bytes(b"value\n" + b"x" * 150_000 + b"\n")
        data = post().json()
        assert not data["input_limited"] and data["rows"] == [["x" * 159 + "…"]]
        for ending in (b"\r", b"\n", b"\r\n"):
            path.write_bytes(ending.join((b"value", b'"a' + ending + b'b"', b'x' * _data_preview.CSV_BYTES)))
            data = post().json()
            assert data["rows"] == [["a" + ending.decode() + "b"]] and data["input_limited"]
            path.write_bytes(b"v" + ending + (b"1" + ending) * _data_preview.CSV_BYTES)
            data = post().json()
            assert len(data["rows"]) == 50 and not data["input_limited"]

    def test_data_preview_caps_input_and_response_bytes(self, client, plan_root, monkeypatch):
        import _data_preview

        path = plan_root.parent / "table.csv"
        path.write_text("id\n12345\n")
        monkeypatch.setattr(_data_preview, "BINARY_BYTES", 4)
        with pytest.raises(_data_preview.PreviewError, match="input budget"):
            with _data_preview.decoder_input(path) as source:
                assert source.read(3) == b"id\n"
                source.seek(0)
                source.read(3)
        monkeypatch.setattr(_data_preview, "RESPONSE_BYTES", 16)
        response = client.post("/api/data-preview", json={"path": path.name})
        assert response.status_code == 422 and "response budget" in response.json()["detail"]

    def test_data_preview_checks_json_origin_before_opening_file(self, client, monkeypatch):
        def unexpected(*args):
            pytest.fail("Rejected request reached the file resolver")
        monkeypatch.setattr(plan_dashboard, "_project_path", unexpected)
        url = "/api/data-preview"
        assert client.get(url).status_code == 405
        assert client.post(url, data={"path": "panel.arrow"}).status_code == 415
        for headers in ({"host": "untrusted.invalid"}, {"sec-fetch-site": "cross-site"}):
            assert client.post(url, json={"path": "panel.arrow"}, headers=headers).status_code == 403

    @pytest.mark.parametrize("extension", [".parquet", ".arrow", ".arrows", ".feather", ".dta"])
    def test_data_preview_real_binary_readers(self, client, plan_root, extension):
        fixtures = SCRIPTS_DIR.parents[2] / "tests" / "fixtures" / "data-preview"
        # Format comes from the project entry, while authorization follows the link.
        target = plan_root.parent / "data"
        shutil.copyfile(fixtures / ("panel" + extension), target)
        link = plan_root.parent / ("table" + extension)
        link.symlink_to(target)
        response = client.post("/api/data-preview", json={"path": link.name})
        assert response.status_code == 200, response.text
        data = response.json()
        assert len(data["rows"]) == 50
        if extension == ".dta":
            assert data["types"] == ["int32", "string"]
            assert data["rows"][-1] == ["49", "label"]
        else:
            field = "element" if extension == ".parquet" else "item"
            assert data["types"] == ["int64", "string", f"list<{field}: int64>"]
            assert data["rows"][0] == ["0", None, "<2 items>"]
            assert data["rows"][-1] == ["49", "café", "<2 items>"]

    def test_data_preview_arrow_large_batches_and_partial_results(self, client, plan_root, tmp_path, monkeypatch):
        import _data_preview

        worker = _arrow_preview_worker(tmp_path, """
            if sys.argv[1] == "--fixtures":
                import random
                import pyarrow as pa
                import pyarrow.ipc as ipc
                import pyarrow.parquet as parquet

                def array(dtype, rows, data):
                    return pa.Array.from_buffers(dtype, rows, [None, pa.py_buffer(data)])

                def write(name, *batches, compression=None):
                    options = ipc.IpcWriteOptions(compression=compression)
                    with ipc.new_file(Path(sys.argv[2]) / name, batches[0].schema, options=options) as writer:
                        for batch in batches:
                            writer.write_batch(batch)

                names = [f"id{i}" for i in range(24)]
                numeric = array(pa.int64(), 100_000, bytes(800_000))
                write("numeric.arrow", pa.record_batch([numeric] * 24, names=names))
                large_rows = (12 << 20) // 8
                large = array(pa.int64(), large_rows, bytes(large_rows * 8))
                codes = array(pa.int8(), large_rows, bytes(large_rows))
                category = pa.DictionaryArray.from_arrays(codes, pa.array(["category"]))
                write("mapped.feather", pa.record_batch([large, category], names=["id", "label"]))

                small = pa.record_batch([pa.array([7, 8])], names=["id"])
                noise = array(pa.int64(), 1 << 18, random.Random(123).randbytes(2 << 20))
                write("partial.arrow", small, pa.record_batch([noise], names=["id"]), compression="zstd")

                flags = array(pa.bool_(), 12_288, bytes(1_536))
                skipped = array(pa.binary(1024), 12_288, bytes(12 << 20))
                table = pa.table([flags] * 24 + [skipped], names=names + ["skipped"])
                parquet.write_table(table, Path(sys.argv[2]) / "wide.parquet", use_dictionary=False)
            else:
                if Path(sys.argv[1]).name != "numeric.arrow":
                    p.BINARY_BYTES = 1 << 20
                    p.VM_HEADROOM = 8 << 20
                p.run_reader(read_arrow)
        """)
        subprocess.run(["uv", "run", "--locked", "--no-build", "--script", str(worker),
                        "--fixtures", str(plan_root.parent)], check=True, timeout=45)
        monkeypatch.setattr(_data_preview, "__file__", str(tmp_path / "_data_preview.py"))

        def sample(name):
            response = client.post("/api/data-preview", json={"path": name})
            assert response.status_code == 200, response.text
            return response.json()

        numeric = sample("numeric.arrow")
        assert len(numeric["rows"]) == 50 and len(numeric["columns"]) == 24
        mapped = sample("mapped.feather")
        assert mapped["rows"] == [["0", "category"]] * 50 and "limit_reason" not in mapped
        partial = sample("partial.arrow")
        assert partial["columns"] == ["id"] and partial["types"] == ["int64"]
        assert partial["rows"] == [["7"], ["8"]]
        assert "1 MiB preview input budget" in partial["limit_reason"]
        wide = sample("wide.parquet")
        assert wide["column_count"] == 25 and wide["rows"] == [["False"] * 24] * 50

    def test_data_preview_serves_requests_during_native_decode(self, client, plan_root, tmp_path, monkeypatch):
        from concurrent.futures import ThreadPoolExecutor
        import _data_preview

        # Run the real locked worker with a small decode budget. Pause its first file read
        # so the concurrent request has a deterministic window inside the decoder.
        ready, release = tmp_path / "reading", tmp_path / "continue"
        _arrow_preview_worker(tmp_path, f"""
import time
p.VM_HEADROOM = 8 << 20
original = p.LimitedInput.read
def read(self, size=-1):
    if not Path({str(ready)!r}).exists():
        Path({str(ready)!r}).touch()
        deadline = time.monotonic() + 12
        while not Path({str(release)!r}).exists() and time.monotonic() < deadline:
            time.sleep(0.02)
    return original(self, size)
p.LimitedInput.read = read
p.run_reader(read_arrow)
""")
        monkeypatch.setattr(_data_preview, "__file__", str(tmp_path / "_data_preview.py"))
        fixtures = SCRIPTS_DIR.parents[2] / "tests" / "fixtures" / "data-preview"
        shutil.copyfile(fixtures / "groups.feather", plan_root.parent / "groups.feather")
        (plan_root.parent / "status.csv").write_text("ok\n1\n")
        with ThreadPoolExecutor(2) as pool:
            pending = pool.submit(client.post, "/api/data-preview", json={"path": "groups.feather"})
            try:
                deadline = time.monotonic() + _data_preview.READER_SECONDS
                while not ready.exists() and not pending.done() and time.monotonic() < deadline:
                    time.sleep(0.02)
                assert ready.exists(), pending.result(timeout=1).text
                peek = pool.submit(client.get, "/api/file-peek", params={"path": "status.csv"})
                assert peek.result(timeout=3).json()["head"] == "ok\n1\n"
                busy = client.post("/api/data-preview", json={"path": "groups.feather"})
                assert busy.status_code == 422 and "Another data preview" in busy.json()["detail"]
                assert not pending.done()
            finally:
                release.touch()
            response = pending.result(timeout=12)
        assert response.status_code == 200, response.text
        data = response.json()
        assert data["columns"] and data["types"] and data["rows"] == []
        assert "8 MiB preview decode memory budget" in data["limit_reason"]
        assert not _data_preview._reader_slot.locked()

    def test_data_preview_reports_cpu_limit(self):
        import signal
        from unittest.mock import Mock
        import _data_preview

        for code in (-signal.SIGXCPU, 128 + signal.SIGXCPU):
            process = Mock(returncode=code)
            process.communicate.return_value = (b"", None)
            with pytest.raises(_data_preview.PreviewError, match="CPU budget"):
                _data_preview._read_until_limit(process)

    def test_data_preview_kills_over_budget_reader_and_releases_slot(self, monkeypatch):
        import subprocess
        from pathlib import Path
        from unittest.mock import MagicMock

        import _data_preview

        process = MagicMock()
        process.pid = 42
        process.poll.return_value = None
        process.communicate.side_effect = subprocess.TimeoutExpired("reader", 0.2)
        popen = MagicMock()
        popen.return_value.__enter__.return_value = process
        kill = MagicMock()
        monkeypatch.setattr(_data_preview.shutil, "which", lambda _: "/bin/uv")
        monkeypatch.setattr(subprocess, "Popen", popen)
        monkeypatch.setattr(_data_preview.os, "killpg", kill)
        monkeypatch.setattr(_data_preview, "_group_rss_kib", lambda _: _data_preview.READER_RSS_KIB + 1)

        with pytest.raises(_data_preview.PreviewError, match="memory budget"):
            _data_preview.read_binary(Path("wide.parquet"), ".parquet")
        kill.assert_called_once_with(42, _data_preview.signal.SIGKILL)
        assert not _data_preview._reader_slot.locked()

    def test_symlinked_folders_and_declared_external_paths_are_readable(self, plan_root, tmp_path_factory):
        """A symlink inside the project is the researcher's own inclusion, and a path
        the reproduction graph declares is too; `..` and anything else outside stay
        refused."""
        outside = tmp_path_factory.mktemp("elsewhere")
        (outside / "sub").mkdir(parents=True)
        (outside / "raw.csv").write_text("id,x\n1,2\n")
        (outside / "secret.txt").write_text("no")
        external = tmp_path_factory.mktemp("external")
        (external / "result.csv").write_text("a\n1\n")
        (external / "other.csv").write_text("no")
        (plan_root.parent / "data").symlink_to(outside, target_is_directory=True)
        task = plan_root / "05-external"
        task.mkdir()
        (task / "task.md").write_text(
            "---\ntitle: External output\nstatus: in-progress\n---\n\n## Objective\n\nWrite outside.\n\n"
            f"## Reproduction\n\n```yaml\nsteps:\n  - name: ext\n    cmd: echo hi\n    outs: [{external / 'result.csv'}]\n```\n"
        )
        with _client_for(plan_root) as c:
            def peek(path):
                return c.get("/api/file-peek", params={"path": path})
            assert c.get("/files/data/raw.csv").text == "id,x\n1,2\n"
            assert peek("data/raw.csv").json()["head"] == "id,x\n1,2\n"
            assert peek("data/sub/../secret.txt").status_code == 403
            assert peek(str(external / "result.csv")).json()["head"] == "a\n1\n"
            assert peek(str(external / "other.csv")).status_code == 403
            assert peek(str(outside / "raw.csv")).status_code == 403

    def test_events_sse_generator_yields_heartbeat(self, client):
        """The SSE event_generator yields a heartbeat as its first message.

        We drive the generator directly rather than through the HTTP layer to
        avoid blocking on the long-lived stream.  ``/events`` now resolves the
        worktree from the request and registers/unregisters the client's queue
        per worktree, so we pass a real Request and check it cleaned up.  The
        ``client`` fixture seeds the launch worktree state the resolver needs.
        """
        from starlette.requests import Request

        loop = asyncio.new_event_loop()

        def _req() -> Request:
            return Request({
                "type": "http", "method": "GET", "path": "/events",
                "query_string": b"", "headers": [],
            })

        async def _test():
            wt = plan_dashboard._launch_wt_id
            gen = plan_dashboard.sse_events(_req())
            resp = await gen
            body_iter = resp.body_iterator
            first = await body_iter.__anext__()
            assert "heartbeat" in first
            assert resp.media_type == "text/event-stream"
            # The client registered itself and started the launch watcher.
            assert wt in plan_dashboard._worktree_clients
            assert wt in plan_dashboard._worktree_watchers
            # Closing the stream removes the queue and stops the watcher.
            await body_iter.aclose()
            assert wt not in plan_dashboard._worktree_clients
            assert wt not in plan_dashboard._worktree_watchers

        try:
            loop.run_until_complete(_test())
        finally:
            plan_dashboard._worktree_clients.clear()
            plan_dashboard._worktree_watchers.clear()
            loop.close()

    def test_events_sse_generator_ends_on_queue_overflow(self, client):
        """A queue-overflowed client has its connection ended by the generator
        (not silently unsubscribed), and `_open_connection_count()` stays
        truthful once that teardown completes -- the invariant the idle
        monitor depends on (registered queues == open connections)."""
        from starlette.requests import Request

        loop = asyncio.new_event_loop()

        def _req() -> Request:
            return Request({
                "type": "http", "method": "GET", "path": "/events",
                "query_string": b"", "headers": [],
            })

        async def _test():
            wt = plan_dashboard._launch_wt_id
            gen = plan_dashboard.sse_events(_req())
            resp = await gen
            body_iter = resp.body_iterator
            await body_iter.__anext__()  # initial heartbeat

            queue = next(iter(plan_dashboard._worktree_clients[wt]))
            for _ in range(queue.maxsize):
                queue.put_nowait("filler")
            assert plan_dashboard._open_connection_count() == 1

            # Overflow it exactly the way production broadcasts do.
            await plan_dashboard._broadcast("full-reload", "{}", wt)

            # Drain the buffered messages ahead of the close sentinel; the
            # generator ends the stream (StopAsyncIteration) once it reads it,
            # instead of idling on a connection nothing will ever drain.
            ended = False
            for _ in range(queue.maxsize + 1):
                try:
                    await asyncio.wait_for(body_iter.__anext__(), timeout=1)
                except StopAsyncIteration:
                    ended = True
                    break
            assert ended, "generator did not end on the close sentinel"
            assert wt not in plan_dashboard._worktree_clients
            assert plan_dashboard._open_connection_count() == 0

        try:
            loop.run_until_complete(_test())
        finally:
            plan_dashboard._worktree_clients.clear()
            plan_dashboard._worktree_watchers.clear()
            loop.close()

    def test_comment_api_crud(self, client, plan_root):
        """Test the full comment lifecycle: create -> list -> resolve -> delete."""
        # POST create
        resp = client.post(
            "/api/task/01-first/comment",
            json={
                "section": "Objective",
                "block_index": 0,
                "text_preview": "Complete step 1.",
                "body": "This looks good.",
                "author": "tester",
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "created"
        comment_id = data["id"]

        # GET list
        resp = client.get("/api/task/01-first/comments")
        assert resp.status_code == 200
        comments = resp.json()
        assert len(comments) >= 1
        assert any(c["id"] == comment_id for c in comments)

        # PATCH resolve (toggle)
        resp = client.patch(f"/api/task/01-first/comment/{comment_id}")
        assert resp.status_code == 200
        assert resp.json()["resolved"] is True

        # DELETE
        resp = client.delete(f"/api/task/01-first/comment/{comment_id}")
        assert resp.status_code == 200
        assert resp.json()["status"] == "deleted"

        # Verify it's gone
        resp = client.get("/api/task/01-first/comments")
        assert all(c["id"] != comment_id for c in resp.json())

    def test_comments_summary_empty(self, client):
        """GET /api/comments/summary returns {} when no comments exist."""
        resp = client.get("/api/comments/summary")
        assert resp.status_code == 200
        assert resp.json() == {}

    def test_comments_summary_counts_unresolved(self, client, plan_root):
        """GET /api/comments/summary returns counts of unresolved comments per task."""
        # Add comments to different tasks
        add_comment(plan_root / "01-first", "Objective", 0, "p1", "body1", author="u")
        add_comment(plan_root / "01-first", "Results", 0, "p2", "body2", author="u")
        add_comment(plan_root / "02-second", "Objective", 0, "p3", "body3", author="u")

        resp = client.get("/api/comments/summary")
        assert resp.status_code == 200
        data = resp.json()
        assert data["01-first"] == 2
        assert data["02-second"] == 1
        assert "03-third" not in data  # no comments

    def test_comments_summary_excludes_resolved(self, client, plan_root):
        """Resolved comments are not counted in the summary."""
        c = add_comment(plan_root / "01-first", "Objective", 0, "p", "body", author="u")
        resolve_comment(plan_root / "01-first", c.id)

        resp = client.get("/api/comments/summary")
        assert resp.status_code == 200
        data = resp.json()
        # c is resolved, so 01-first should not appear (count == 0)
        assert "01-first" not in data

    def test_comments_summary_nested_tasks(self, client, plan_root):
        """Summary includes comments on nested child tasks."""
        child = plan_root / "01-first" / "sub"
        child.mkdir()
        _write_task_md(child / "task.md", "Sub Task", "not-started",
                       objective="A child.")
        plan_dashboard.rebuild_tree()

        add_comment(child, "Objective", 0, "preview", "nested comment", author="u")

        resp = client.get("/api/comments/summary")
        assert resp.status_code == 200
        data = resp.json()
        assert data["01-first/sub"] == 1

    def test_comment_api_404_on_bad_task(self, client):
        resp = client.post(
            "/api/task/nonexistent/comment",
            json={"body": "test"},
        )
        assert resp.status_code == 404

    def test_comment_resolve_404_on_bad_id(self, client):
        resp = client.patch("/api/task/01-first/comment/9999")
        assert resp.status_code == 404

    def test_comment_delete_404_on_bad_id(self, client):
        resp = client.delete("/api/task/01-first/comment/9999")
        assert resp.status_code == 404

    def test_comment_create_refuses_a_blind_or_cross_site_post(self, client, plan_root):
        """A sandboxed project page from /files/ can send a text/plain POST
        without a preflight; create takes same-origin JSON only."""
        url = "/api/task/01-first/comment"
        body = json.dumps({"section": "Objective", "block_index": 0, "body": "forged"})
        json_type = {"content-type": "application/json"}
        assert client.post(url, content=body, headers={"content-type": "text/plain"}).status_code == 415
        assert client.post(url, content=body, headers={**json_type, "sec-fetch-site": "cross-site"}).status_code == 403
        assert client.post(url, content=body, headers={**json_type, "host": "evil.example.com:8995"}).status_code == 403
        assert load_comments(plan_root / "01-first") == []

    @pytest.mark.parametrize("method", ["PATCH", "DELETE"])
    def test_comment_edit_resolve_delete_refuse_cross_site(self, client, plan_root, method):
        """Edit, resolve, and delete need a trusted Host and a same-origin
        Sec-Fetch-Site; a body-less same-origin request still works."""
        c = add_comment(plan_root / "01-first", "Objective", 0, "p", "keep", author="u")
        url = f"/api/task/01-first/comment/{c.id}"
        edit = {"content": json.dumps({"body": "forged"})} if method == "PATCH" else {}
        for headers in ({"sec-fetch-site": "cross-site"}, {"sec-fetch-site": "same-site"},
                        {"host": "evil.example.com:8995"}):
            assert client.request(method, url, headers=headers, **edit).status_code == 403
        [kept] = load_comments(plan_root / "01-first")
        assert (kept.body, kept.resolved) == ("keep", False)
        assert client.request(method, url, headers={"sec-fetch-site": "same-origin"}).status_code == 200


# ---------------------------------------------------------------------------
# Per-worktree state + request resolution
#
# The dashboard serves any discovered worktree on demand, resolved per request
# from the ``?wt=<name>`` query param (worktree id = canonical selector token).  A
# request with no ``?wt=`` resolves to the launch worktree; an unknown ``?wt=``
# is a 404.  These tests build two distinct trees, seed both into the worktree
# cache, and assert each request renders from the matching tree's state.
# ---------------------------------------------------------------------------


@pytest.fixture
def two_worktree_client(tmp_path):
    """A TestClient with two worktree trees ('wt-a', 'wt-b') seeded in the
    worktree cache, the first as the launch (default) worktree.

    Each worktree's plan root lives at ``tmp_path/<wt-id>/superRA`` so the
    directory basename (the worktree id) is distinct and stable.  Yields
    ``(client, wt_a_id, wt_b_id)``.
    """
    from starlette.testclient import TestClient

    def _make_tree(wt_id: str, title_suffix: str):
        wt_dir = tmp_path / wt_id
        wt_dir.mkdir()
        root = wt_dir / "superRA"
        root.mkdir()
        _write_task_md(root / "task.md", f"Project {title_suffix}", "not-started",
                       objective=f"Plan {title_suffix}.")
        d1 = root / "01-first"
        d1.mkdir()
        _write_task_md(d1 / "task.md", f"First {title_suffix}", "approved",
                       objective=f"Step one in {title_suffix}.")
        return root

    root_a = _make_tree("wt-a", "A")
    root_b = _make_tree("wt-b", "B")

    plan_dashboard._jinja_env = None
    plan_dashboard._worktree_cache.clear()

    # Launch worktree = wt-a (the default when no ?wt= is given).
    plan_dashboard.PLAN_ROOT = root_a
    plan_dashboard.rebuild_tree()
    wt_a_id = plan_dashboard._launch_wt_id

    # Seed wt-b into the cache directly (a second discovered worktree).
    wt_b_id = plan_dashboard._worktree_id_for_plan_root(root_b)
    plan_dashboard._worktree_cache[wt_b_id] = plan_dashboard._build_worktree_state(
        wt_b_id, root_b
    )

    # Run without the lifespan watcher (no need; cache is seeded manually).
    c = TestClient(plan_dashboard.app, raise_server_exceptions=True)
    try:
        yield c, wt_a_id, wt_b_id
    finally:
        plan_dashboard._worktree_cache.clear()


@pytest.fixture
def collision_worktree_client(tmp_path, monkeypatch):
    """A launch and selected worktree with the same basename and distinct images."""
    from starlette.testclient import TestClient

    def _make_tree(parent: str, title: str) -> Path:
        root = tmp_path / parent / "shared name" / "superRA"
        root.mkdir(parents=True)
        _write_task_md(
            root / "task.md",
            title,
            "not-started",
            objective=f"Task tree for {title}.",
        )
        task = root / "01-first"
        task.mkdir()
        _write_task_md(
            task / "task.md",
            f"First task in {title}",
            "approved",
            objective=f"Task in {title}.",
        )
        attachments = task / "attachments"
        attachments.mkdir()
        attachments.joinpath("figure.png").write_bytes(title.encode())
        if title == "Project B":
            attachments.joinpath("b-only.png").write_bytes(b"B only")
        return root

    root_a = _make_tree("parent one", "Project A")
    root_b = _make_tree("parent two", "Project B")
    discovered = {
        "parent one/shared name": root_a,
        "parent two/shared name": root_b,
    }
    monkeypatch.setattr(
        plan_dashboard, "_discovered_worktree_map", lambda: discovered
    )
    monkeypatch.setattr(plan_dashboard, "PLAN_ROOT", root_a)
    plan_dashboard._jinja_env = None
    plan_dashboard._worktree_cache.clear()
    plan_dashboard.rebuild_tree()

    client = TestClient(plan_dashboard.app, raise_server_exceptions=True)
    try:
        yield client, root_a, root_b
    finally:
        plan_dashboard._worktree_cache.clear()


class TestPerWorktreeResolution:
    def test_collision_safe_dashboard_url_routes_to_invoking_worktree(
        self, collision_worktree_client
    ):
        """The emitted canonical URL for B must route back to B's task tree."""
        client, _root_a, root_b = collision_worktree_client

        url = plan_dashboard._dashboard_url(8123, root_b)
        assert url == (
            "http://localhost:8123/"
            "?wt=parent%20two%2Fshared%20name"
        )
        response = client.get(url)
        assert response.status_code == 200
        assert "Project B" in response.text
        assert "Project A" not in response.text

    @pytest.mark.skipif(shutil.which("node") is None, reason="node not available")
    def test_collision_safe_selector_routes_relative_image_to_selected_bytes(
        self, collision_worktree_client
    ):
        """The canonical selector must survive the image rewrite so /files
        returns bytes from the selected worktree rather than the launch worktree."""
        client, _root_a, root_b = collision_worktree_client
        wt_b = plan_dashboard._worktree_id_for_plan_root(root_b)
        image_url = _render_markdown_image_src(
            "superRA", "01-first", "attachments/figure.png", wt_b
        )
        assert image_url == (
            "/files/superRA/01-first/attachments/figure.png"
            "?wt=parent%20two%2Fshared%20name"
        )
        selected = client.get(image_url)
        assert selected.status_code == 200
        assert selected.content == b"Project B"

        b_only_url = _render_markdown_image_src(
            "superRA", "01-first", "attachments/b-only.png", wt_b
        )
        assert client.get(b_only_url).content == b"B only"

        launch_url = _render_markdown_image_src(
            "superRA", "01-first", "attachments/figure.png"
        )
        assert "?wt=" not in launch_url
        assert client.get(launch_url).content == b"Project A"

    def test_node_resolves_by_wt_param(self, two_worktree_client):
        client, wt_a, wt_b = two_worktree_client
        a = client.get(f"/node/01-first?wt={wt_a}")
        b = client.get(f"/node/01-first?wt={wt_b}")
        assert a.status_code == 200 and b.status_code == 200
        assert "Step one in A." in a.text
        assert "Step one in B." in b.text
        assert "Step one in B." not in a.text

    def test_nav_resolves_by_wt_param(self, two_worktree_client):
        client, wt_a, wt_b = two_worktree_client
        a = client.get(f"/nav?wt={wt_a}").text
        b = client.get(f"/nav?wt={wt_b}").text
        # Both trees have a single '01-first' child; titles differ per tree.
        assert "First A" in a
        assert "First B" in b
        assert "First B" not in a

    def test_index_resolves_by_wt_param(self, two_worktree_client):
        client, wt_a, wt_b = two_worktree_client
        assert "Project A" in client.get(f"/?wt={wt_a}").text
        assert "Project B" in client.get(f"/?wt={wt_b}").text

    def test_no_wt_param_returns_launch_worktree(self, two_worktree_client):
        client, wt_a, wt_b = two_worktree_client
        # Launch worktree is wt-a; a request with no ?wt= must render it.
        assert "Step one in A." in client.get("/node/01-first").text
        assert "Project A" in client.get("/").text

    def test_comments_summary_resolves_by_wt_param(self, two_worktree_client):
        client, wt_a, wt_b = two_worktree_client
        a_state = plan_dashboard._worktree_cache[wt_a]
        b_state = plan_dashboard._worktree_cache[wt_b]
        add_comment(a_state.plan_root / "01-first", "Objective", 0, "p", "ba", author="u")
        add_comment(b_state.plan_root / "01-first", "Objective", 0, "p", "bb", author="u")
        add_comment(b_state.plan_root / "01-first", "Objective", 1, "p2", "bb2", author="u")
        assert client.get(f"/api/comments/summary?wt={wt_a}").json() == {"01-first": 1}
        assert client.get(f"/api/comments/summary?wt={wt_b}").json() == {"01-first": 2}

    def test_unknown_wt_returns_404(self, two_worktree_client):
        client, wt_a, wt_b = two_worktree_client
        # A ?wt= that is neither the launch worktree nor a discovered one. The
        # tmp trees are not git worktrees, so discovery yields no match -> 404.
        assert client.get("/node/01-first?wt=no-such-worktree").status_code == 404
        assert client.get("/nav?wt=no-such-worktree").status_code == 404

    def test_state_cached_and_rebuilt_on_invalidation(self, two_worktree_client):
        client, wt_a, wt_b = two_worktree_client
        # Cache hit: resolving the launch worktree twice returns the same object.
        from starlette.requests import Request

        def _req(qs: str) -> Request:
            scope = {
                "type": "http", "method": "GET", "path": "/",
                "query_string": qs.encode(), "headers": [],
            }
            return Request(scope)

        first = asyncio.run(plan_dashboard.resolve_worktree(_req(f"wt={wt_a}")))
        second = asyncio.run(plan_dashboard.resolve_worktree(_req(f"wt={wt_a}")))
        assert first is second  # cache hit, not rebuilt

        # Edit the launch worktree's task on disk, then invalidate via the hook.
        task_md = first.plan_root / "01-first" / "task.md"
        task_md.write_text(task_md.read_text().replace("First A", "Edited A"))
        # Pre-invalidation: cached state still shows the old title.
        assert first.task_index["01-first"].title == "First A"
        rebuilt = plan_dashboard.rebuild_worktree_state(wt_a)
        assert rebuilt is first  # same object, refreshed in place
        assert first.task_index["01-first"].title == "Edited A"


# ---------------------------------------------------------------------------
# TestDataLayer
# ---------------------------------------------------------------------------


class TestDataLayer:
    def test_concurrent_worktree_switch_walks_once(self, plan_root, monkeypatch):
        monkeypatch.setattr(plan_dashboard, "_worktree_cache", {})
        monkeypatch.setattr(plan_dashboard, "_worktree_locks", {})
        monkeypatch.setattr(plan_dashboard, "_discovered_worktree_map", lambda: {"other": plan_root})
        request = plan_dashboard.Request({"type": "http", "query_string": b"wt=other"})

        async def switch():
            return await asyncio.gather(*(plan_dashboard.resolve_worktree(request) for _ in range(3)))

        with patch.object(plan_dashboard, "_build_worktree_state", wraps=plan_dashboard._build_worktree_state) as walk:
            first, second, third = asyncio.run(switch())
            assert first is second is third
            assert walk.call_count == 1

    def test_rebuild_tree_populates_index(self, plan_root):
        plan_dashboard.PLAN_ROOT = plan_root
        plan_dashboard.rebuild_tree()
        assert "" in _launch_state(plan_dashboard).task_index  # root
        assert "01-first" in _launch_state(plan_dashboard).task_index
        assert "02-second" in _launch_state(plan_dashboard).task_index
        assert "03-third" in _launch_state(plan_dashboard).task_index

    def test_rebuild_task_updates_single(self, plan_root):
        plan_dashboard.PLAN_ROOT = plan_root
        plan_dashboard.rebuild_tree()

        # Modify the task on disk
        task_md = plan_root / "01-first" / "task.md"
        content = task_md.read_text()
        content = content.replace("First Task", "Updated First Task")
        task_md.write_text(content)

        updated, children_changed = plan_dashboard.rebuild_task("01-first")
        assert updated is not None
        assert updated.title == "Updated First Task"
        assert _launch_state(plan_dashboard).task_index["01-first"].title == "Updated First Task"
        assert children_changed is False

    def test_rebuild_task_discovers_existing_children(self, plan_root):
        # Add a child to 01-first
        child = plan_root / "01-first" / "sub"
        child.mkdir()
        _write_task_md(child / "task.md", "Sub Task", "not-started")
        plan_dashboard.PLAN_ROOT = plan_root
        plan_dashboard.rebuild_tree()

        original = _launch_state(plan_dashboard).task_index["01-first"]
        assert len(original.children) == 1

        updated, children_changed = plan_dashboard.rebuild_task("01-first")
        assert updated is not None
        assert updated.children[0] is original.children[0]
        assert len(updated.children) == 1
        assert updated.children[0].title == "Sub Task"
        assert children_changed is False

    def test_rebuild_task_discovers_new_children(self, plan_root):
        """A new child created after the initial tree build is discovered."""
        plan_dashboard.PLAN_ROOT = plan_root
        plan_dashboard.rebuild_tree()

        original = _launch_state(plan_dashboard).task_index["01-first"]
        assert len(original.children) == 0

        # Create a new child directory after the tree was built
        child = plan_root / "01-first" / "sub"
        child.mkdir()
        _write_task_md(child / "task.md", "New Child", "not-started")

        updated, children_changed = plan_dashboard.rebuild_task("01-first")
        assert updated is not None
        assert children_changed is True
        assert len(updated.children) == 1
        assert updated.children[0].title == "New Child"
        # New child should be in the flat index
        assert "01-first/sub" in _launch_state(plan_dashboard).task_index

    def test_rebuild_task_removes_deleted_children(self, plan_root):
        """A child removed from disk is dropped from the tree and index."""
        child = plan_root / "01-first" / "sub"
        child.mkdir()
        _write_task_md(child / "task.md", "Doomed Child", "not-started")
        plan_dashboard.PLAN_ROOT = plan_root
        plan_dashboard.rebuild_tree()

        assert "01-first/sub" in _launch_state(plan_dashboard).task_index
        assert len(_launch_state(plan_dashboard).task_index["01-first"].children) == 1

        # Remove the child's task.md (simulating directory deletion)
        (child / "task.md").unlink()
        child.rmdir()

        updated, children_changed = plan_dashboard.rebuild_task("01-first")
        assert updated is not None
        assert children_changed is True
        assert len(updated.children) == 0
        assert "01-first/sub" not in _launch_state(plan_dashboard).task_index

    def test_rebuild_task_returns_none_for_deleted(self, plan_root):
        plan_dashboard.PLAN_ROOT = plan_root
        plan_dashboard.rebuild_tree()
        # Remove the task.md
        (plan_root / "01-first" / "task.md").unlink()
        result, children_changed = plan_dashboard.rebuild_task("01-first")
        assert result is None
        assert "01-first" not in _launch_state(plan_dashboard).task_index

    def test_rebuild_task_surfaces_parse_error(self, plan_root):
        """A task.md broken during a watcher rebuild logs an error and returns
        the last-good task flagged with `parse_error`, instead of silently
        continuing to serve the last-good parse with no signal."""
        plan_dashboard.PLAN_ROOT = plan_root
        plan_dashboard.rebuild_tree()
        assert _launch_state(plan_dashboard).task_index["01-first"].parse_error == ""

        task_md = plan_root / "01-first" / "task.md"
        # Invalid UTF-8 (0xC3 without a valid continuation byte): parse_task's
        # `read_text(encoding="utf-8")` raises UnicodeDecodeError.
        task_md.write_bytes(b"---\ntitle: Broken\xc3\x28---\nBody\n")

        updated, children_changed = plan_dashboard.rebuild_task("01-first")

        assert children_changed is False
        assert updated is not None
        assert updated.parse_error != ""
        # Last-good content is preserved; only the error flag is new.
        assert updated.title == "First Task"
        assert _launch_state(plan_dashboard).task_index["01-first"].parse_error != ""

    def test_build_index_creates_flat_dict(self, plan_root):
        plan_dashboard.PLAN_ROOT = plan_root
        plan_dashboard.rebuild_tree()
        root = _launch_state(plan_dashboard).root_task
        idx: dict[str, _task_io.Task] = {}
        plan_dashboard._build_index(root, idx)
        assert "" in idx
        assert "01-first" in idx
        assert "02-second" in idx
        assert "03-third" in idx
        assert len(idx) == 4  # root + 3 children


# ---------------------------------------------------------------------------
# TestComments
# ---------------------------------------------------------------------------


class TestComments:
    def test_load_comments_empty_for_missing(self, tmp_path):
        assert load_comments(tmp_path) == []

    def test_add_comment_auto_increment(self, tmp_path):
        c1 = add_comment(tmp_path, "Objective", 0, "preview1", "body1", author="user")
        c2 = add_comment(tmp_path, "Objective", 1, "preview2", "body2", author="user")
        assert c1.id == 1
        assert c2.id == 2

    def test_add_comment_gap_handling(self, tmp_path):
        """After deleting a comment, next ID should still be max+1."""
        c1 = add_comment(tmp_path, "Objective", 0, "p1", "b1", author="u")
        c2 = add_comment(tmp_path, "Objective", 1, "p2", "b2", author="u")
        delete_comment(tmp_path, c1.id)
        c3 = add_comment(tmp_path, "Objective", 2, "p3", "b3", author="u")
        assert c3.id == 3  # max was 2, so next is 3

    def test_resolve_comment_toggles(self, tmp_path):
        c = add_comment(tmp_path, "Objective", 0, "preview", "body", author="u")
        assert c.resolved is False
        resolved = resolve_comment(tmp_path, c.id)
        assert resolved is not None
        assert resolved.resolved is True
        # Toggle back
        unresolved = resolve_comment(tmp_path, c.id)
        assert unresolved is not None
        assert unresolved.resolved is False

    def test_resolve_nonexistent_returns_none(self, tmp_path):
        assert resolve_comment(tmp_path, 999) is None

    def test_delete_comment_returns_bool(self, tmp_path):
        c = add_comment(tmp_path, "S", 0, "p", "b", author="u")
        assert delete_comment(tmp_path, c.id) is True
        assert delete_comment(tmp_path, c.id) is False  # already deleted

    def test_split_into_blocks_paragraphs(self):
        text = "First paragraph.\n\nSecond paragraph.\n\nThird."
        blocks = split_into_blocks(text)
        assert len(blocks) == 3
        assert blocks[0] == "First paragraph."
        assert blocks[1] == "Second paragraph."
        assert blocks[2] == "Third."

    def test_split_into_blocks_fenced_code(self):
        text = "Before.\n\n```python\nx = 1\ny = 2\n```\n\nAfter."
        blocks = split_into_blocks(text)
        assert len(blocks) == 3
        assert "```python" in blocks[1]
        assert "x = 1" in blocks[1]

    def test_split_into_blocks_lists(self):
        text = "Intro.\n\n- item 1\n- item 2\n- item 3\n\nEnd."
        blocks = split_into_blocks(text)
        assert len(blocks) == 3
        # The list items should be grouped into one block
        assert "item 1" in blocks[1]
        assert "item 2" in blocks[1]
        assert "item 3" in blocks[1]

    def test_resolve_anchors_exact_match(self):
        body = "## Objective\n\nFirst block.\n\nSecond block.\n"
        from _comments import Comment, CommentAnchor
        anchor = CommentAnchor(section="Objective", block_index=0, text_preview="First block.")
        comment = Comment(id=1, author="u", timestamp="2026-01-01", resolved=False,
                          anchor=anchor, body="test")
        result = resolve_anchors([comment], body)
        assert result[0].orphaned is False
        assert result[0].anchor.block_index == 0

    def test_resolve_anchors_shifted_block(self):
        """When a block has moved to a different index, resolve_anchors should update."""
        body = "## Objective\n\nNew first block.\n\nOriginal block.\n"
        from _comments import Comment, CommentAnchor
        anchor = CommentAnchor(section="Objective", block_index=0, text_preview="Original block.")
        comment = Comment(id=1, author="u", timestamp="2026-01-01", resolved=False,
                          anchor=anchor, body="test")
        result = resolve_anchors([comment], body)
        assert result[0].orphaned is False
        assert result[0].anchor.block_index == 1  # shifted to index 1

    def test_resolve_anchors_orphan_detection(self):
        body = "## Objective\n\nCompletely different content.\n"
        from _comments import Comment, CommentAnchor
        anchor = CommentAnchor(section="Objective", block_index=0, text_preview="Gone text.")
        comment = Comment(id=1, author="u", timestamp="2026-01-01", resolved=False,
                          anchor=anchor, body="test")
        result = resolve_anchors([comment], body)
        assert result[0].orphaned is True

    def test_resolve_anchors_missing_section(self):
        body = "## Results\n\nSome results.\n"
        from _comments import Comment, CommentAnchor
        anchor = CommentAnchor(section="Objective", block_index=0, text_preview="text")
        comment = Comment(id=1, author="u", timestamp="2026-01-01", resolved=False,
                          anchor=anchor, body="test")
        result = resolve_anchors([comment], body)
        assert result[0].orphaned is True

    def test_yaml_roundtrip(self, tmp_path):
        c = add_comment(tmp_path, "Objective", 0, "preview", "body text", author="user1")
        loaded = load_comments(tmp_path)
        assert len(loaded) == 1
        assert loaded[0].id == c.id
        assert loaded[0].author == "user1"
        assert loaded[0].body == "body text"
        assert loaded[0].anchor.section == "Objective"
        assert loaded[0].anchor.block_index == 0
        assert loaded[0].anchor.text_preview == "preview"
        assert loaded[0].resolved is False


# ---------------------------------------------------------------------------
# TestSSEBroadcast
# ---------------------------------------------------------------------------


class TestSSEBroadcast:
    """Broadcast framing, scoped to a worktree's client set (task 02)."""

    @staticmethod
    def _register(wt: str, queue: asyncio.Queue) -> None:
        plan_dashboard._worktree_clients.setdefault(wt, set()).add(queue)

    @staticmethod
    def _cleanup(wt: str) -> None:
        plan_dashboard._worktree_clients.pop(wt, None)

    def test_broadcast_single_line(self):
        """Single-line data gets proper SSE framing."""
        loop = asyncio.new_event_loop()
        queue: asyncio.Queue[str] = asyncio.Queue()
        self._register("wt-a", queue)
        try:
            loop.run_until_complete(plan_dashboard._broadcast("test-event", "hello", "wt-a"))
            msg = loop.run_until_complete(asyncio.wait_for(queue.get(), timeout=1))
            assert msg.startswith("event: test-event\n")
            assert "data: hello\n" in msg
        finally:
            self._cleanup("wt-a")
            loop.close()

    def test_broadcast_multiline(self):
        """Multi-line data gets per-line data: prefix per SSE spec."""
        loop = asyncio.new_event_loop()
        queue: asyncio.Queue[str] = asyncio.Queue()
        self._register("wt-a", queue)
        try:
            loop.run_until_complete(
                plan_dashboard._broadcast("task:foo", "line1\nline2\nline3", "wt-a")
            )
            msg = loop.run_until_complete(asyncio.wait_for(queue.get(), timeout=1))
            assert "event: task:foo\n" in msg
            assert "data: line1\n" in msg
            assert "data: line2\n" in msg
            assert "data: line3\n" in msg
        finally:
            self._cleanup("wt-a")
            loop.close()

    def test_event_naming_task_path(self):
        """Per-task events use event: task:{path} naming."""
        loop = asyncio.new_event_loop()
        queue: asyncio.Queue[str] = asyncio.Queue()
        self._register("wt-a", queue)
        try:
            loop.run_until_complete(
                plan_dashboard._broadcast("task:my/nested/path", "<div>html</div>", "wt-a")
            )
            msg = loop.run_until_complete(asyncio.wait_for(queue.get(), timeout=1))
            assert msg.startswith("event: task:my/nested/path\n")
        finally:
            self._cleanup("wt-a")
            loop.close()

    def test_broadcast_overflow_queues_close_sentinel_not_silent_drop(self):
        """A full queue is not silently unsubscribed here: `_broadcast` drops its
        oldest message and queues a close sentinel instead, leaving the queue
        registered so `_open_connection_count()` stays truthful until the
        `/events` generator itself ends the connection and removes it."""
        loop = asyncio.new_event_loop()
        queue: asyncio.Queue[str] = asyncio.Queue(maxsize=1)
        # Fill the queue
        queue.put_nowait("filler")
        self._register("wt-a", queue)
        try:
            # This should not raise; the full queue's oldest entry is dropped to
            # make room for the close sentinel.
            loop.run_until_complete(plan_dashboard._broadcast("e", "data", "wt-a"))
            # Still registered: `_broadcast` never removes a client itself.
            assert queue in plan_dashboard._worktree_clients.get("wt-a", set())
            assert queue.get_nowait() is plan_dashboard._QUEUE_CLOSE
        finally:
            self._cleanup("wt-a")
            loop.close()

    def test_broadcast_scoped_to_worktree(self):
        """A broadcast to worktree A reaches only A's queues, never B's."""
        loop = asyncio.new_event_loop()
        qa: asyncio.Queue[str] = asyncio.Queue()
        qb: asyncio.Queue[str] = asyncio.Queue()
        self._register("wt-a", qa)
        self._register("wt-b", qb)
        try:
            loop.run_until_complete(
                plan_dashboard._broadcast("task:01-first", "<div>a</div>", "wt-a")
            )
            msg = loop.run_until_complete(asyncio.wait_for(qa.get(), timeout=1))
            assert "task:01-first" in msg
            # B's queue saw nothing.
            assert qb.empty()
        finally:
            self._cleanup("wt-a")
            self._cleanup("wt-b")
            loop.close()

    def test_broadcast_to_empty_worktree_is_noop(self):
        """A broadcast after the last client left does not raise."""
        loop = asyncio.new_event_loop()
        try:
            # No clients registered for this worktree at all.
            loop.run_until_complete(
                plan_dashboard._broadcast("full-reload", "{}", "gone")
            )
        finally:
            loop.close()


# ---------------------------------------------------------------------------
# TestWatcherLifecycle
# ---------------------------------------------------------------------------


class TestWatcherLifecycle:
    """Per-worktree watcher spawn/teardown (task 02).

    These exercise ``_ensure_watcher`` / ``_stop_watcher`` and the ``/events``
    register-then-ensure ordering directly, since TestClient disables lifespan
    and a live HTTP stream would block.  Each test runs on a fresh event loop and
    seeds a real on-disk plan root so ``watchfiles.awatch`` has a valid dir to
    watch; the watcher is cancelled before it ever needs a real fs event.
    """

    def _seed(self, tmp_path, wt_id: str):
        """Create a minimal plan tree and cache a WorktreeState for *wt_id*."""
        root = tmp_path / wt_id / "superRA"
        root.mkdir(parents=True)
        _write_task_md(root / "task.md", f"Root {wt_id}", "not-started",
                       objective="seed")
        plan_dashboard._worktree_cache[wt_id] = plan_dashboard._build_worktree_state(
            wt_id, root
        )

    def _reset(self):
        plan_dashboard._worktree_cache.clear()
        plan_dashboard._worktree_clients.clear()
        plan_dashboard._worktree_watchers.clear()
        plan_dashboard._worktree_locks.clear()

    def test_first_client_starts_exactly_one_watcher(self, tmp_path):
        loop = asyncio.new_event_loop()
        self._reset()
        self._seed(tmp_path, "wt-a")

        async def _test():
            queue: asyncio.Queue[str] = asyncio.Queue()
            plan_dashboard._worktree_clients["wt-a"] = {queue}
            await plan_dashboard._ensure_watcher("wt-a")
            task = plan_dashboard._worktree_watchers.get("wt-a")
            assert task is not None and not task.done()
            # Nothing changed since the page was rendered: no reload.
            assert queue.empty()
            # A second ensure for the same worktree does not start a second.
            await plan_dashboard._ensure_watcher("wt-a")
            assert plan_dashboard._worktree_watchers["wt-a"] is task
            assert queue.empty()
            await plan_dashboard._stop_watcher("wt-a")

        try:
            loop.run_until_complete(_test())
        finally:
            self._reset()
            loop.close()

    def test_watcher_start_ignores_child_order(self, tmp_path):
        """Building the reproduction graph reorders cached children in place;
        a page load after that is still not told to reload."""
        loop = asyncio.new_event_loop()
        self._reset()
        self._seed(tmp_path, "wt-a")
        root = plan_dashboard._worktree_cache["wt-a"].plan_root
        for name in ("a", "b"):
            (root / name).mkdir()
            _write_task_md(root / name / "task.md", name.upper(), "not-started")
        plan_dashboard.rebuild_worktree_state("wt-a")
        plan_dashboard._worktree_cache["wt-a"].root_task.children.reverse()

        async def _test():
            queue: asyncio.Queue[str] = asyncio.Queue()
            plan_dashboard._worktree_clients["wt-a"] = {queue}
            await plan_dashboard._ensure_watcher("wt-a")
            assert queue.empty()
            await plan_dashboard._stop_watcher("wt-a")

        try:
            loop.run_until_complete(_test())
        finally:
            self._reset()
            loop.close()

    def test_replacing_the_tree_drops_the_graph_built_from_it(self, tmp_path):
        """The refetch after a reload must not get a graph of the old tree,
        which the cache would serve: task.md mtimes match the edit already."""
        self._reset()
        self._seed(tmp_path, "wt-a")
        state = plan_dashboard._worktree_cache["wt-a"]
        plan_dashboard._repro_graph(state)
        assert state.graph_cache is not None
        plan_dashboard.rebuild_worktree_state("wt-a")
        assert state.graph_cache is None
        self._reset()

    def test_watcher_start_reloads_after_unwatched_new_task(self, tmp_path):
        loop = asyncio.new_event_loop()
        self._reset()
        self._seed(tmp_path, "wt-a")
        state = plan_dashboard._worktree_cache["wt-a"]
        (state.plan_root / "added").mkdir()
        _write_task_md(state.plan_root / "added" / "task.md", "Added", "not-started")

        async def _test():
            queue: asyncio.Queue[str] = asyncio.Queue()
            plan_dashboard._worktree_clients["wt-a"] = {queue}
            await plan_dashboard._ensure_watcher("wt-a")
            assert "event: full-reload" in queue.get_nowait()
            assert "added" in state.task_index
            await plan_dashboard._stop_watcher("wt-a")

        try:
            loop.run_until_complete(_test())
        finally:
            self._reset()
            loop.close()

    def test_last_disconnect_stops_watcher(self, tmp_path):
        loop = asyncio.new_event_loop()
        self._reset()
        self._seed(tmp_path, "wt-a")

        async def _test():
            await plan_dashboard._ensure_watcher("wt-a")
            assert "wt-a" in plan_dashboard._worktree_watchers
            await plan_dashboard._stop_watcher("wt-a")
            # Popped, not left as a zombie entry.
            assert "wt-a" not in plan_dashboard._worktree_watchers

        try:
            loop.run_until_complete(_test())
        finally:
            self._reset()
            loop.close()

    def test_reconnect_rebuilds_edits_made_while_watcher_stopped(self, tmp_path):
        from starlette.requests import Request

        loop = asyncio.new_event_loop()
        self._reset()
        self._seed(tmp_path, "wt-a")

        request = Request({
            "type": "http",
            "method": "GET",
            "path": "/events",
            "query_string": b"wt=wt-a",
            "headers": [],
        })

        async def _test():
            await plan_dashboard._ensure_watcher("wt-a")
            await plan_dashboard._stop_watcher("wt-a")

            state = plan_dashboard._worktree_cache["wt-a"]
            _write_task_md(
                state.plan_root / "task.md",
                "Root wt-a",
                "not-started",
                objective="edited while disconnected",
            )
            assert state.task_index[""].objective.strip() == "seed"

            response = await plan_dashboard.sse_events(request)
            body_iter = response.body_iterator
            assert "heartbeat" in await body_iter.__anext__()
            refresh = await asyncio.wait_for(body_iter.__anext__(), timeout=0.1)
            assert "event: full-reload" in refresh
            assert "data: {}" in refresh
            assert (
                state.task_index[""].objective.strip()
                == "edited while disconnected"
            )
            await body_iter.aclose()
            assert "wt-a" not in plan_dashboard._worktree_watchers

        try:
            loop.run_until_complete(_test())
        finally:
            self._reset()
            loop.close()

    def test_stop_is_bounded_under_repeated_cancellation(self, monkeypatch):
        """A non-finishing watcher is force-cancelled after a cooperative bound."""
        loop = asyncio.new_event_loop()
        self._reset()
        monkeypatch.setattr(
            plan_dashboard, "WATCHER_STOP_TIMEOUT", 0.03, raising=False
        )
        monkeypatch.setattr(
            plan_dashboard, "WATCHER_CANCEL_TIMEOUT", 0.03, raising=False
        )
        forced_exit_delays = []
        monkeypatch.setattr(
            plan_dashboard,
            "_schedule_forced_process_exit",
            forced_exit_delays.append,
            raising=False,
        )

        async def _test():
            stop_event = asyncio.Event()
            teardown_started = asyncio.Event()
            never_finishes_cooperatively = asyncio.Event()
            hard_cancelled = False

            async def _watcher():
                nonlocal hard_cancelled
                await stop_event.wait()
                teardown_started.set()
                try:
                    await never_finishes_cooperatively.wait()
                except asyncio.CancelledError:
                    hard_cancelled = True
                    # Model a faulty replacement/native boundary that suppresses
                    # hard cancellation too. _stop_watcher must still return.
                    await never_finishes_cooperatively.wait()

            watcher = asyncio.create_task(_watcher())
            plan_dashboard._worktree_watchers["wt-a"] = watcher
            plan_dashboard._worktree_stop_events["wt-a"] = stop_event

            stopper = asyncio.create_task(plan_dashboard._stop_watcher("wt-a"))
            await teardown_started.wait()
            for _ in range(3):
                stopper.cancel()
                await asyncio.sleep(0)
            await asyncio.sleep(0.08)
            completed_within_bound = stopper.done()

            # Let the reviewed, unbounded implementation unwind so a failing
            # assertion cannot strand this test's event loop.
            if not completed_within_bound:
                never_finishes_cooperatively.set()
            with pytest.raises(asyncio.CancelledError):
                await stopper

            assert completed_within_bound, "watcher teardown exceeded its bound"
            assert hard_cancelled, "non-finishing watcher was not force-cancelled"
            assert forced_exit_delays == [plan_dashboard.WATCHER_PROCESS_EXIT_TIMEOUT]
            assert not watcher.done(), "cancellation-suppressing watcher unexpectedly ended"
            never_finishes_cooperatively.set()
            await watcher
            assert watcher.done() and not watcher.cancelled()

        try:
            loop.run_until_complete(_test())
        finally:
            self._reset()
            loop.close()

    def test_late_watcher_completion_disarms_process_exit(self, monkeypatch):
        """A watcher finishing after both bounds cancels its armed watchdog."""
        loop = asyncio.new_event_loop()
        self._reset()
        monkeypatch.setattr(plan_dashboard, "WATCHER_STOP_TIMEOUT", 0.01)
        monkeypatch.setattr(plan_dashboard, "WATCHER_CANCEL_TIMEOUT", 0.01)
        forced_exits = []
        monkeypatch.setattr(plan_dashboard.os, "_exit", forced_exits.append)
        monkeypatch.setattr(plan_dashboard, "_standalone_process_owner", True)

        class FakeTimer:
            instances = []

            def __init__(self, delay, function, args=()):
                self.delay = delay
                self.function = function
                self.args = args
                self.daemon = False
                self.started = False
                self.cancelled = False
                self.instances.append(self)

            def start(self):
                self.started = True

            def cancel(self):
                self.cancelled = True

            def fire(self):
                if not self.cancelled:
                    self.function(*self.args)

        monkeypatch.setattr(plan_dashboard.threading, "Timer", FakeTimer)

        async def _test():
            stop_event = asyncio.Event()
            release = asyncio.Event()

            async def _watcher():
                await stop_event.wait()
                try:
                    await release.wait()
                except asyncio.CancelledError:
                    await release.wait()

            watcher = asyncio.create_task(_watcher())
            plan_dashboard._worktree_watchers["wt-a"] = watcher
            plan_dashboard._worktree_stop_events["wt-a"] = stop_event

            await plan_dashboard._stop_watcher("wt-a")
            assert len(FakeTimer.instances) == 1
            watchdog = FakeTimer.instances[0]
            assert watchdog.started and not watchdog.cancelled

            release.set()
            await watcher
            await asyncio.sleep(0)
            assert watchdog.cancelled
            watchdog.fire()
            assert forced_exits == []

        try:
            loop.run_until_complete(_test())
        finally:
            self._reset()
            loop.close()

    def test_embedded_server_thread_cannot_arm_process_exit(self, monkeypatch):
        """An in-process server thread never owns or terminates its host process."""
        import threading

        created = []
        monkeypatch.setattr(plan_dashboard, "_standalone_process_owner", True)
        monkeypatch.setattr(
            plan_dashboard.threading,
            "Timer",
            lambda *args, **kwargs: created.append((args, kwargs)),
        )
        results = []
        thread = threading.Thread(
            target=lambda: results.append(
                plan_dashboard._schedule_forced_process_exit(0.01)
            )
        )
        thread.start()
        thread.join(timeout=2.0)
        assert not thread.is_alive()
        assert results == [None]
        assert created == []

    def test_embedded_main_thread_cannot_arm_process_exit(self, monkeypatch):
        """A stale server handle cannot grant main-thread process ownership."""
        created = []
        monkeypatch.setattr(plan_dashboard, "_server", object())
        monkeypatch.setattr(
            plan_dashboard.threading,
            "Timer",
            lambda *args, **kwargs: created.append((args, kwargs)),
        )

        monkeypatch.setattr(plan_dashboard, "_standalone_process_owner", False)
        assert plan_dashboard._schedule_forced_process_exit(0.01) is None
        assert created == []

    def test_crashed_watcher_is_respawned(self, tmp_path):
        loop = asyncio.new_event_loop()
        self._reset()
        self._seed(tmp_path, "wt-a")

        async def _test():
            # A present-but-done() task stands in for a crashed/finished watcher.
            async def _noop():
                return None
            dead = asyncio.create_task(_noop())
            await dead
            assert dead.done()
            plan_dashboard._worktree_watchers["wt-a"] = dead
            # ensure_watcher must treat the done task as absent and respawn.
            await plan_dashboard._ensure_watcher("wt-a")
            fresh = plan_dashboard._worktree_watchers["wt-a"]
            assert fresh is not dead
            assert not fresh.done()
            await plan_dashboard._stop_watcher("wt-a")

        try:
            loop.run_until_complete(_test())
        finally:
            self._reset()
            loop.close()

    def test_content_edit_under_a_is_scoped_to_a(self, tmp_path):
        """A content edit under worktree A broadcasts a task:<path> event to A's
        clients and nothing to B's."""
        import watchfiles

        loop = asyncio.new_event_loop()
        self._reset()
        # Two worktrees, each with a child task to edit.
        for wt in ("wt-a", "wt-b"):
            root = tmp_path / wt / "superRA"
            root.mkdir(parents=True)
            _write_task_md(root / "task.md", f"Root {wt}", "not-started",
                           objective="seed")
            child = root / "01-first"
            child.mkdir()
            _write_task_md(child / "task.md", f"First {wt}", "approved",
                           objective="step")
            plan_dashboard._worktree_cache[wt] = (
                plan_dashboard._build_worktree_state(wt, root)
            )
        plan_dashboard._jinja_env = None

        qa: asyncio.Queue[str] = asyncio.Queue(maxsize=256)
        qb: asyncio.Queue[str] = asyncio.Queue(maxsize=256)
        plan_dashboard._worktree_clients["wt-a"] = {qa}
        plan_dashboard._worktree_clients["wt-b"] = {qb}

        async def _test():
            state_a = plan_dashboard._worktree_cache["wt-a"]
            edited = state_a.plan_root / "01-first" / "task.md"
            # A pure content edit (no child-set change) -> task:<path> fragment.
            changes = {(watchfiles.Change.modified, str(edited))}
            await plan_dashboard._rebuild_and_broadcast(state_a, changes)
            # A saw a task-scoped event; B's queue stayed empty.
            assert not qa.empty()
            msg = qa.get_nowait()
            assert "event: task:01-first" in msg
            assert qb.empty()

        try:
            loop.run_until_complete(_test())
        finally:
            self._reset()
            plan_dashboard._jinja_env = None
            loop.close()

    def test_events_registers_queue_before_ensuring_watcher(self, tmp_path):
        """No event-loss on the init race: the client's queue is in the
        worktree's client set before its watcher can emit.

        We patch ``_ensure_watcher`` to capture whether the queue is already
        registered at the moment the watcher would be ensured.
        """
        from starlette.requests import Request

        loop = asyncio.new_event_loop()
        self._reset()
        self._seed(tmp_path, "wt-a")
        plan_dashboard._launch_wt_id = "wt-a"

        seen = {}

        async def _spy(wt):
            seen["clients_at_ensure"] = len(plan_dashboard._worktree_clients.get(wt, set()))

        def _req() -> Request:
            return Request({
                "type": "http", "method": "GET", "path": "/events",
                "query_string": b"wt=wt-a", "headers": [],
            })

        async def _test():
            with patch.object(plan_dashboard, "_ensure_watcher", _spy):
                gen = plan_dashboard.sse_events(_req())
                resp = await gen
                body_iter = resp.body_iterator
                first = await body_iter.__anext__()
                assert "heartbeat" in first
                # The watcher (spy) ran only after the queue was registered.
                assert seen["clients_at_ensure"] == 1
                await body_iter.aclose()

        try:
            loop.run_until_complete(_test())
        finally:
            self._reset()
            loop.close()


# ---------------------------------------------------------------------------
# TestTemplateRendering
# ---------------------------------------------------------------------------


class TestTemplateRendering:
    def setup_method(self):
        """Reset the Jinja env so each test gets a clean state."""
        plan_dashboard._jinja_env = None

    def test_render_nav_node_has_sse_swap(self, plan_root):
        plan_dashboard.PLAN_ROOT = plan_root
        plan_dashboard.rebuild_tree()
        task = _launch_state(plan_dashboard).task_index["01-first"]
        html = plan_dashboard._render_nav_node(task)
        assert 'sse-swap="task:01-first"' in html
        assert 'hx-swap="outerHTML"' in html

    def test_render_nav_node_has_badge(self, plan_root):
        plan_dashboard.PLAN_ROOT = plan_root
        plan_dashboard.rebuild_tree()
        task = _launch_state(plan_dashboard).task_index["01-first"]
        html = plan_dashboard._render_nav_node(task)
        assert "badge-approved" in html
        assert "01-first" in html  # slug

    def test_render_nav_node_shows_parse_error(self, plan_root):
        """A task carrying `parse_error` renders a visible error badge, so a
        broken task.md is a loud client-side signal, not silent staleness."""
        import dataclasses

        plan_dashboard.PLAN_ROOT = plan_root
        plan_dashboard.rebuild_tree()
        task = _launch_state(plan_dashboard).task_index["01-first"]
        errored = dataclasses.replace(task, parse_error="UnicodeDecodeError: boom")
        html = plan_dashboard._render_nav_node(errored)
        assert 'data-parse-error="true"' in html
        assert "badge-error" in html

        # A task with no parse error renders neither.
        clean_html = plan_dashboard._render_nav_node(task)
        assert "data-parse-error" not in clean_html
        assert "badge-error" not in clean_html

    def test_postponed_renders_badge_and_status(self, postponed_plan_root):
        plan_dashboard.PLAN_ROOT = postponed_plan_root
        plan_dashboard.rebuild_tree()
        task = _launch_state(plan_dashboard).task_index["01-postponed-leaf"]
        html = plan_dashboard._render_nav_node(task)
        assert "badge-postponed" in html
        assert 'data-status="postponed"' in html

    def test_root_or_children_template_is_shared_and_precompiled(self, plan_root):
        """`/nav` and the standalone export render the root-or-children
        fragment from one cached compiled Template, not a fresh
        `from_string` recompile per call."""
        plan_dashboard.PLAN_ROOT = plan_root
        plan_dashboard.rebuild_tree()
        state = _launch_state(plan_dashboard)

        html = plan_dashboard._render_root_or_children(state.root_task)
        tmpl_after_first_call = plan_dashboard._root_or_children_tmpl
        assert tmpl_after_first_call is not None
        assert "01-first" in html

        plan_dashboard._render_root_or_children(state.root_task)
        # Second call reuses the same compiled Template object.
        assert plan_dashboard._root_or_children_tmpl is tmpl_after_first_call

    def test_vscode_link_filter(self, plan_root):
        plan_dashboard.PLAN_ROOT = plan_root
        env = plan_dashboard._get_jinja_env()
        result = env.filters["vscode_link"]("src/main.py", "/project")
        assert result == "vscode://file//project/src/main.py"

    def test_file_url_filter(self, plan_root):
        plan_dashboard.PLAN_ROOT = plan_root
        env = plan_dashboard._get_jinja_env()
        result = env.filters["file_url"]("images/fig1.png")
        assert result == "/files/images/fig1.png"

    def test_script_payload_escapes_closing_script_tag(self, plan_root):
        """</script> in markdown content must be escaped so it cannot break out
        of the <script type="text/x-markdown"> payload container.

        (The payload used to live in a <template> element — hence the old test
        name — but was moved to a <script type="text/x-markdown"> tag, whose
        only breakout sequence is </script>.)
        """
        plan_dashboard.PLAN_ROOT = plan_root

        # Write a task whose body contains a literal </script>
        task_md = plan_root / "01-first" / "task.md"
        content = task_md.read_text()
        content = content.replace("Complete step 1.", "Use </script> tag in code.")
        task_md.write_text(content)
        plan_dashboard.rebuild_tree()

        state = _launch_state(plan_dashboard)
        task = state.task_index["01-first"]
        html = plan_dashboard._render_node_body(task, state.project_root)
        # The content's </script> is backslash-escaped to <\/script> so it does
        # not prematurely close the payload container.
        assert "<\\/script>" in html


# ---------------------------------------------------------------------------
# TestCLI
# ---------------------------------------------------------------------------


# base.html carries page structure + a small Jinja-templated config script; its
# CSS and JS live in the extracted dashboard.css/dashboard.js static files (see
# template-split). BASE_HTML concatenates all three template sources (in their
# render order: CSS, then markup, then JS) so the many literal-content checks
# below keep working unchanged against "the template source" regardless of
# which of the three files a given rule/function now lives in.
BASE_HTML = (
    (SCRIPTS_DIR / "templates" / "dashboard.css").read_text(encoding="utf-8")
    + (SCRIPTS_DIR / "templates" / "base.html").read_text(encoding="utf-8")
    + (SCRIPTS_DIR / "templates" / "dashboard.js").read_text(encoding="utf-8")
)


# ---------------------------------------------------------------------------
# Mermaid-removal regression
#
# The children panel was a clickable mermaid DAG; mermaid and its click-wiring
# were removed.  One descriptive
# `mermaid` token survives in a comment and the `.mermaid` div is the line-based
# parser source, so we assert the *live* references are gone, not the bare word.
# ---------------------------------------------------------------------------


class TestMermaidRemoval:
    def test_no_mermaid_cdn_script(self):
        assert not re.search(r"<script[^>]+src=[^>]*mermaid", BASE_HTML, re.I)

    def test_no_mermaid_runtime_calls(self):
        assert "mermaid.initialize" not in BASE_HTML
        assert "mermaid.run" not in BASE_HTML

    def test_no_wire_dag_node_clicks(self):
        assert "wireDagNodeClicks" not in BASE_HTML

    def test_served_page_has_no_mermaid_runtime(self, client):
        text = client.get("/").text
        assert not re.search(r"<script[^>]+src=[^>]*mermaid", text, re.I)
        assert "mermaid.initialize" not in text
        assert "mermaid.run" not in text
        assert "wireDagNodeClicks" not in text


# ---------------------------------------------------------------------------
# Touch-aware sidebar + iPad breakpoints (cheap template-level regression)
#
# The behavioral gate is the Playwright touch drive (see the task file); these
# assert the rendered template still carries the touch primitives so a future
# edit that drops one fails here cheaply, without a browser.
# ---------------------------------------------------------------------------


class TestTouchSidebar:
    def test_viewport_fit_cover(self):
        """viewport-fit=cover is required for env(safe-area-inset-*) to resolve
        to non-zero values inside the notch/home-indicator region on iOS."""
        m = re.search(r'<meta name="viewport" content="([^"]*)"', BASE_HTML)
        assert m and "viewport-fit=cover" in m.group(1)

    def test_capability_detection_media_queries(self):
        """Mode is chosen by input capability, not raw width: the coarse-pointer
        / no-hover query and the portrait query must both be present."""
        assert "(hover: none), (pointer: coarse)" in BASE_HTML
        assert "(orientation: portrait)" in BASE_HTML
        assert "function sbIsTouch" in BASE_HTML
        assert "function sbIsPortrait" in BASE_HTML

    def test_mouse_only_chrome_disabled_on_touch(self):
        """The hover-rail is a fine-pointer affordance hidden under .sb-touch;
        the drag-resizer stays, widened to a touch hit area with touch-action
        opted out so a drag reaches the pointer handlers."""
        assert ".sb-touch .sidebar-rail { display: none; }" in BASE_HTML
        assert ".sb-touch .sidebar-resizer { display: none; }" not in BASE_HTML
        assert ".sb-touch .sidebar-resizer {" in BASE_HTML
        assert "touch-action: none;" in BASE_HTML
        assert "sbIsTouch()) return;" not in BASE_HTML

    def test_resizer_rides_the_open_drawer_edge(self):
        """Drawer mode hides the handle while closed and fixes it on the open
        drawer's edge, clamped to the drawer's 86vw cap in JS and CSS alike."""
        assert ".sb-drawer .sidebar-resizer { display: none; }" in BASE_HTML
        assert ".sb-touch.sb-drawer.sb-drawer-open .sidebar-resizer {" in BASE_HTML
        assert "window.innerWidth * 0.86" in BASE_HTML

    def test_hamburger_shown_in_drawer_mode_above_breakpoint(self):
        """A touch landscape iPad collapsed to the drawer sits above the 860px
        width media query, so the hamburger is driven by the body drawer-mode
        class (the hamburger is outside the workspace, so a descendant selector
        on .sb-drawer cannot reach it)."""
        assert "body.sb-drawer-mode .nav-hamburger { display: inline-flex; }" in BASE_HTML
        assert "sb-drawer-mode" in BASE_HTML

    def test_safe_area_insets_present(self):
        """The fixed header and the off-canvas drawer pad past the notch / home
        indicator with env(safe-area-inset-*)."""
        assert "env(safe-area-inset-top)" in BASE_HTML
        assert "env(safe-area-inset-left)" in BASE_HTML
        assert "env(safe-area-inset-right)" in BASE_HTML
        assert "env(safe-area-inset-bottom)" in BASE_HTML

    def test_served_page_carries_touch_primitives(self, client):
        """The same primitives survive the live render (server path), not just
        the raw template: the page links dashboard.css and the served file
        carries the touch primitives."""
        text = client.get("/").text
        assert "viewport-fit=cover" in text
        assert re.search(r'<link rel="stylesheet" href="/static/dashboard\.css\?v=[0-9a-f]{12}">', text)
        css = client.get("/static/dashboard.css").text
        assert "(hover: none), (pointer: coarse)" in css
        assert "env(safe-area-inset-top)" in css
        assert "body.sb-drawer-mode .nav-hamburger" in css


class TestTouchPolish:
    """Cheap template-level regression assertions for the 02-touch-polish layer
    (tap targets, shared search, content safe-areas, scroll ergonomics).
    The behavioral gate is the Playwright drive; these guard against accidental
    deletion of the load-bearing primitives."""

    def test_tap_targets_gated_behind_coarse_pointer(self):
        """Tap-target enlargement must be gated behind (pointer: coarse) so the
        desktop mouse density is untouched."""
        assert "@media (pointer: coarse)" in BASE_HTML
        # The enlargement floor (>=44px) lives inside the coarse-pointer block.
        coarse = BASE_HTML.split("@media (pointer: coarse)", 1)[1]
        assert "min-height: 44px" in coarse
        assert "width: 44px; height: 44px;" in coarse  # pin-toggle ::before slop

    def test_caret_coarse_rule_outweighs_base_rule(self):
        """The coarse `.task-toggle` hit-area override must out-specify the later
        unconditional `.task-toggle { width:16px; height:16px }` base rule, or
        source order shadows it and the caret stays 16x16 on touch.  The fix uses
        the child selector `.task-row > .task-toggle` (specificity 0,0,2,0) which
        wins regardless of source order.  (The behavioral gate is the rendered
        assertion in TestTouchPolishRendered; this cheap check catches a
        regression even where a browser is unavailable.)"""
        coarse = BASE_HTML.split("@media (pointer: coarse)", 1)[1].split("}\n}", 1)[0]
        # The coarse caret override must use the higher-specificity child selector,
        # not a bare `.task-toggle` (which would tie the base rule and lose).
        assert ".task-row > .task-toggle {" in coarse
        # And it must set the square 44x44 box (rotation-safe: an expanded caret
        # rotates the whole hit box, so a 28x44 box would become 44x28 = 28px tall).
        m = re.search(r"\.task-row > \.task-toggle \{[^}]*?"
                      r"width:\s*44px;\s*height:\s*44px;", coarse, re.S)
        assert m, "coarse `.task-row > .task-toggle` must set width:44px; height:44px"

    def test_search_has_one_trigger_across_screen_sizes(self):
        assert BASE_HTML.count('id="btn-find"') == 1
        assert 'id="search-trigger"' not in BASE_HTML
        assert ".hc-search-trigger" not in BASE_HTML

    def test_tap_highlight_suppressed_with_active_feedback(self):
        """The default gray tap flash is suppressed and replaced by a real
        :active affordance (so taps still give feedback)."""
        assert "-webkit-tap-highlight-color: transparent;" in BASE_HTML
        assert ".task-row:active" in BASE_HTML

    def test_content_safe_area_insets(self):
        """The detail panel and the bottom sheet pad past the home indicator /
        notch with env(safe-area-inset-*) (complements 01's chrome insets)."""
        assert "env(safe-area-inset-bottom)" in BASE_HTML
        assert "env(safe-area-inset-right)" in BASE_HTML

    def test_scroll_ergonomics(self):
        """overscroll containment on the scroll regions."""
        assert "overscroll-behavior: contain;" in BASE_HTML

    def test_served_page_carries_polish_primitives(self, client):
        """The polish primitives survive the live render (server path): markup
        stays inline, CSS/JS are served from the extracted static files."""
        text = client.get("/").text
        assert 'id="workspace-filter-bar"' in text
        assert re.search(r'<link rel="stylesheet" href="/static/dashboard\.css\?v=[0-9a-f]{12}">', text)
        assert re.search(r'<script src="/static/dashboard\.js\?v=[0-9a-f]{12}"></script>', text)
        css = client.get("/static/dashboard.css").text
        assert "@media (pointer: coarse)" in css
        assert "-webkit-tap-highlight-color: transparent;" in css
        js = client.get("/static/dashboard.js").text
        assert "function openWorkspaceFilter" in js


def _have_chromium() -> bool:
    """True only if Playwright AND a launchable Chromium are both available, so
    the rendered touch tests are skipped (not errored) on a bare CI box."""
    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        return False
    try:
        with sync_playwright() as p:
            b = p.chromium.launch()
            b.close()
        return True
    except Exception:
        return False


@pytest.mark.skipif(not _have_chromium(), reason="playwright+chromium unavailable")
class TestTouchPolishRendered:
    """Touch controls rendered by the live server."""

    def _serve(self, plan_root):
        import threading
        plan_dashboard.PLAN_ROOT = plan_root
        plan_dashboard._jinja_env = None
        plan_dashboard.rebuild_tree()
        # Pick a free port the same way the lifespan tests do.
        import socket
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        t = threading.Thread(target=plan_dashboard.serve, args=(port,), daemon=True)
        t.start()
        assert plan_dashboard._wait_for_bind(port, timeout=5.0), "server did not bind"
        return port, t

    def _stop(self, t):
        if plan_dashboard._server is not None:
            plan_dashboard._server.should_exit = True
        t.join(timeout=5.0)

    def test_caret_hit_box_is_44_tall_on_touch(self, plan_root):
        """On a coarse/touch render the non-leaf `.task-toggle` caret must measure
        >=44px tall — the regression that caught the shadowed coarse rule (the
        caret was stuck at 16x16 because the later base rule won on source
        order)."""
        from playwright.sync_api import sync_playwright
        port, t = self._serve(plan_root)
        try:
            with sync_playwright() as p:
                b = p.chromium.launch()
                # iPad landscape: coarse pointer, pinned sidebar, tree visible.
                ctx = b.new_context(viewport={"width": 1024, "height": 768},
                                    device_scale_factor=2, is_mobile=True, has_touch=True)
                pg = ctx.new_page()
                pg.goto(f"http://127.0.0.1:{port}/", wait_until="domcontentloaded")
                pg.wait_for_selector(".task-row > .task-toggle:not(.leaf)", timeout=5000)
                box = pg.evaluate(
                    """() => {
                        const el = document.querySelector('.task-row > .task-toggle:not(.leaf)');
                        if (!el) return null;
                        const r = el.getBoundingClientRect();
                        return {w: r.width, h: r.height};
                    }""")
                b.close()
            assert box is not None, "no non-leaf caret found in the rendered tree"
            assert box["h"] >= 44 - 0.5, f"caret height {box['h']:.1f}px < 44 (rule shadowed)"
            assert box["w"] >= 28 - 0.5, f"caret width {box['w']:.1f}px < 28"
        finally:
            self._stop(t)

    def test_touch_header_and_drawer_across_rotation(self, plan_root):
        from playwright.sync_api import sync_playwright
        port, t = self._serve(plan_root)
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch()
                page = browser.new_page(viewport={"width": 1024, "height": 768},
                                        is_mobile=True, has_touch=True)
                page.route("https://**", lambda route: route.abort())
                page.goto(f"http://127.0.0.1:{port}/")
                page.wait_for_selector("#nav-tree .task-row")
                page.locator("#header-title").evaluate("e => e.textContent = 'Long title '.repeat(30)")
                menu = page.locator("#nav-hamburger")
                toggle = page.locator("#navigation-toggle")
                assert menu.is_hidden()
                page.locator("#pin-toggle").tap()
                menu.wait_for()
                assert page.locator("#workspace.sb-unpinned").count() == 0
                menu.tap()
                page.locator("#pin-toggle").tap()
                toggle.tap()
                for width, height in [(1024, 1366), (768, 1024), (390, 844), (320, 568), (844, 390)]:
                    page.set_viewport_size({"width": width, "height": height})
                    menu.wait_for()
                    assert toggle.is_hidden()
                    assert page.locator(".header").bounding_box()["height"] <= (110 if width <= 620 else 60)
                    assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
                    assert page.get_by_role("button", name="Find a task, step, or file").count() == 1
                    menu.tap()
                    page.locator(".drawer-close").tap()
                    assert menu.get_attribute("aria-expanded") == "false"
                page.locator("#project-toggle").tap()
                assert page.locator("#summary-bar").is_visible()
                page.locator("#btn-find").tap()
                assert page.locator("#project-info").is_hidden()
                assert page.locator("#search-palette-input").evaluate("e => parseFloat(getComputedStyle(e).fontSize)") >= 16
                page.keyboard.press("Escape")
                page.set_viewport_size({"width": 1024, "height": 768})
                toggle.wait_for()
                assert toggle.get_attribute("aria-expanded") == "false"
                toggle.tap()
                assert page.locator("#sidebar").is_visible()
                browser.close()
        finally:
            self._stop(t)


@pytest.mark.skipif(not _have_chromium(), reason="playwright+chromium unavailable")
class TestCommentActionsRendered:
    """Resolve and delete send a body-less PATCH and DELETE; the header-only
    same-origin guard must still pass the page's own requests."""

    _serve = TestTouchPolishRendered._serve
    _stop = TestTouchPolishRendered._stop

    def test_resolve_and_delete_from_the_page(self, plan_root):
        from playwright.sync_api import sync_playwright
        add_comment(plan_root / "01-first", "Objective", 0, "Complete step 1.", "check this", author="u")
        port, t = self._serve(plan_root)
        try:
            with sync_playwright() as p:
                b = p.chromium.launch()
                pg = b.new_page()
                pg.goto(f"http://127.0.0.1:{port}/#/01-first", wait_until="domcontentloaded")
                item = pg.locator(".comment-item", has_text="check this")
                item.wait_for(timeout=5000)
                item.locator("button", has_text="Resolve").click()
                pg.wait_for_selector(".comment-item.comment-resolved", timeout=5000)
                assert load_comments(plan_root / "01-first")[0].resolved
                pg.locator(".comment-item button", has_text="Delete").click()
                pg.wait_for_function("() => !document.querySelector('.comment-item')", timeout=5000)
                b.close()
            assert load_comments(plan_root / "01-first") == []
        finally:
            self._stop(t)

    def test_refused_write_shows_its_reason(self, plan_root, monkeypatch):
        from playwright.sync_api import sync_playwright
        add_comment(plan_root / "01-first", "Objective", 0, "Complete step 1.", "check this", author="u")
        monkeypatch.setattr(plan_dashboard, "_is_trusted_authority", lambda authority: False)
        port, t = self._serve(plan_root)
        try:
            with sync_playwright() as p:
                b = p.chromium.launch()
                pg = b.new_page()
                pg.goto(f"http://127.0.0.1:{port}/#/01-first", wait_until="domcontentloaded")
                item = pg.locator(".comment-item", has_text="check this")
                item.wait_for(timeout=5000)
                item.locator("button", has_text="Resolve").click()
                toast = pg.locator("#open-toast.visible")
                toast.wait_for(timeout=5000)
                assert toast.inner_text() == "Comment not saved: Untrusted Host header"
                b.close()
            assert not load_comments(plan_root / "01-first")[0].resolved
        finally:
            self._stop(t)


@pytest.mark.skipif(not _have_chromium(), reason="playwright+chromium unavailable")
class TestFrontendPolishRendered:
    """Browser-driven regressions for the 2026-07-19 frontend-polish fixes:
    a live task: SSE event's title change must reach the breadcrumb and the
    root's Subtasks list without a reload, and a burst of task: events must
    collapse into a single /api/comments/summary fetch.

    Both tests broadcast synthetic `task:<path>` SSE events directly (the
    exact fragment + event name `_rebuild_and_broadcast` sends on a real edit)
    rather than editing task.md on disk and waiting on the real watcher: this
    repo's watchfiles/FSEvents backend reports a file's first post-connect
    change as Added (not Modified) regardless of how long it has existed,
    which would route the edit through the unrelated full-reload path instead
    of the task:<path> path this task's fix targets — masking the very
    regression these tests exist to catch.  The server itself is real (a real
    `uvicorn.Server` on a real socket, driven by a real browser over SSE); only
    the disk-watch trigger is replaced with a direct, deterministic broadcast."""

    def _serve(self, plan_root):
        import threading

        import uvicorn

        plan_dashboard.PLAN_ROOT = plan_root
        plan_dashboard._jinja_env = None
        plan_dashboard.rebuild_tree()
        import socket
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()

        # Built inline (not plan_dashboard.serve()) so the test retains the
        # server's event loop — needed to schedule the synthetic broadcast
        # coroutine from the main thread via run_coroutine_threadsafe.
        loop = asyncio.new_event_loop()
        config = uvicorn.Config(plan_dashboard.app, host="127.0.0.1", port=port,
                                 log_level="warning")
        server = uvicorn.Server(config)
        plan_dashboard._server = server

        def _run():
            asyncio.set_event_loop(loop)
            loop.run_until_complete(server.serve())

        t = threading.Thread(target=_run, daemon=True)
        t.start()
        assert plan_dashboard._wait_for_bind(port, timeout=5.0), "server did not bind"
        return port, server, loop, t

    def _stop(self, server, t):
        server.should_exit = True
        t.join(timeout=5.0)

    def _broadcast_title_edit(self, loop, task_path, new_title):
        """Simulate the watcher's reaction to a title edit: patch the in-memory
        task index (mirrors rebuild_state_task's title-changed branch, minus
        the disk re-parse) and broadcast the same task:<path> nav fragment
        `_rebuild_and_broadcast` sends for a real content-only edit."""
        from dataclasses import replace as dc_replace

        async def _do():
            state = plan_dashboard._worktree_cache[plan_dashboard._launch_wt_id]
            updated = dc_replace(state.task_index[task_path], title=new_title)
            plan_dashboard._replace_node_in_tree(state, updated)
            fragment = plan_dashboard._render_nav_node(updated)
            await plan_dashboard._broadcast(f"task:{task_path}", fragment, state.wt_id)

        asyncio.run_coroutine_threadsafe(_do(), loop).result(timeout=5)

    def test_title_edit_propagates_to_breadcrumb_and_subtasks(self, tmp_path):
        """A live title edit (no reload) must reach the root's Subtasks list,
        read off the swapped sidebar row, and the breadcrumb of a task whose
        ancestor was renamed."""
        from playwright.sync_api import sync_playwright

        root = tmp_path / "superRA"
        root.mkdir()
        _write_task_md(root / "task.md", "Root", "in-progress", objective="Root.")
        parent = root / "01-parent"
        parent.mkdir()
        _write_task_md(parent / "task.md", "Original Parent", "in-progress",
                       objective="Parent.")
        child = parent / "01-child"
        child.mkdir()
        _write_task_md(child / "task.md", "Child", "not-started", objective="Child.")

        port, server, loop, t = self._serve(root)
        try:
            with sync_playwright() as p:
                b = p.chromium.launch()
                pg = b.new_page()
                pg.goto(f"http://127.0.0.1:{port}/", wait_until="domcontentloaded")
                pg.wait_for_selector('#task-subtasks [data-value="01-parent"]', timeout=5000)
                assert "Original Parent" in pg.inner_text('#task-subtasks [data-value="01-parent"]')

                # No navigation or reload follows — just the task: SSE event.
                self._broadcast_title_edit(loop, "01-parent", "Renamed Parent")
                pg.wait_for_function(
                    "document.querySelector('#task-subtasks [data-value=\\\"01-parent\\\"]')"
                    ".textContent.indexOf('Renamed Parent') >= 0",
                    timeout=5000,
                )

                # Descend into the child: the ancestor crumb for 01-parent must
                # already carry the renamed title (same pathTitles map).
                pg.evaluate("setActive('01-parent/01-child')")
                pg.wait_for_selector("#crumbs .crumb", timeout=5000)
                assert "Renamed Parent" in pg.inner_text("#crumbs")

                # Rename again while the crumb is on screen; it must update live.
                # htmx listens for the swapped-in row only once the first swap
                # settles, so an event sent before that is dropped.
                pg.wait_for_function(
                    "!!((document.getElementById('task-01-parent') || {})"
                    "['htmx-internal-data'] || {}).sseEventListener",
                    timeout=5000,
                )
                self._broadcast_title_edit(loop, "01-parent", "Renamed Again")
                pg.wait_for_function(
                    "document.getElementById('crumbs').textContent"
                    ".indexOf('Renamed Again') >= 0",
                    timeout=5000,
                )
                b.close()
        finally:
            self._stop(server, t)

    def test_sse_burst_triggers_one_comment_summary_fetch(self, tmp_path):
        """A burst of task: SSE events (three sibling task edits) must
        coalesce into exactly one /api/comments/summary fetch, not one per
        event."""
        from playwright.sync_api import sync_playwright

        root = tmp_path / "superRA"
        root.mkdir()
        _write_task_md(root / "task.md", "Root", "in-progress", objective="Root.")
        for i in range(1, 4):
            d = root / f"0{i}-leaf"
            d.mkdir()
            _write_task_md(d / "task.md", f"Leaf {i}", "not-started", objective="Leaf.")

        port, server, loop, t = self._serve(root)
        try:
            with sync_playwright() as p:
                b = p.chromium.launch()
                pg = b.new_page()
                pg.goto(f"http://127.0.0.1:{port}/", wait_until="domcontentloaded")
                # Let the page-load fetch (DOMContentLoaded's own
                # updateTreeCommentBadges call) settle before counting.
                pg.wait_for_timeout(400)

                summary_requests = []
                pg.on(
                    "request",
                    lambda req: summary_requests.append(req.url)
                    if "/api/comments/summary" in req.url else None,
                )

                for i in range(1, 4):
                    self._broadcast_title_edit(loop, f"0{i}-leaf", f"Leaf {i} edited")

                pg.wait_for_function(
                    "document.getElementById('task-03-leaf') &&"
                    " document.getElementById('task-03-leaf').textContent"
                    ".indexOf('Leaf 3 edited') >= 0",
                    timeout=5000,
                )
                pg.wait_for_timeout(400)  # past the 150ms debounce window
                b.close()
            assert len(summary_requests) == 1, (
                "expected exactly one /api/comments/summary fetch for the burst, "
                f"got {len(summary_requests)}: {summary_requests}"
            )
        finally:
            self._stop(server, t)


# ---------------------------------------------------------------------------
# Node-backed client logic
#
# Tests below extract pure client functions from the dashboard JS and run them
# under node.  Skipped when node is unavailable.
# ---------------------------------------------------------------------------

_NODE = shutil.which("node")


def _extract_js_defs(names):
    """Slice the named top-level `function NAME`/`var NAME` definitions out of
    base.html's inline script.  Every top-level construct (function/var/comment/
    event-listener) starts at column 0, so each def spans from its own header
    line up to the next top-level construct — this captures balanced braces and
    multi-line `var` continuations without a JS parser."""
    # Column-0 boundaries that open a new top-level construct.
    boundaries = list(re.finditer(
        r"^(?:async function|function|var|window\.|/\*|//)", BASE_HTML, re.M,
    ))
    offsets = [b.start() for b in boundaries] + [len(BASE_HTML)]
    wanted = {}
    order = []
    for i, b in enumerate(boundaries):
        m = re.match(r"(?:async function|function|var)\s+([A-Za-z_$][\w$]*)",
                     BASE_HTML[b.start():])
        if not m:
            continue
        name = m.group(1)
        if name in names:
            wanted[name] = BASE_HTML[b.start():offsets[i + 1]].rstrip()
            order.append(name)
    missing = set(names) - set(wanted)
    assert not missing, f"definitions not found in base.html: {missing}"
    # Preserve source order so functions referencing earlier ones resolve.
    return "\n".join(wanted[n] for n in order)


# ---------------------------------------------------------------------------
# applyFiltersToNode (node-backed): single-pass sidebar filter walk
#
# A minimal DOM shim (no browser needed) so the recursive filter walk itself
# runs, not just a string search over the source.  `_makeFilterNode` builds a
# tree of stub elements exposing exactly the surface applyFiltersToNode reads
# (dataset, classList.toggle, querySelector/querySelectorAll scoped to
# `.task-row`/`.task-children`).
# ---------------------------------------------------------------------------

_FILTER_NODE_SHIM = r"""
function _makeFilterNode(path, status, title, children) {
  var classes = {};
  var kids = children || [];
  return {
    dataset: { status: status, path: path },
    classList: {
      toggle: function (cls, force) { classes[cls] = !!force; },
      contains: function (cls) { return !!classes[cls]; },
    },
    querySelector: function (sel) {
      if (sel === ':scope > .task-row > .task-title-text') {
        TITLE_QUERY_COUNT++;
        return { textContent: title };
      }
      return null;
    },
    querySelectorAll: function (sel) {
      return sel === ':scope > .task-children > .task-node' ? kids : [];
    },
  };
}
var TITLE_QUERY_COUNT = 0;
"""


@pytest.mark.skipif(_NODE is None, reason="node not available")
class TestFilterSinglePassClientLogic:
    def _run(self, harness_body):
        defs = _extract_js_defs(["applyFiltersToNode"])
        script = _FILTER_NODE_SHIM + defs + "\n" + harness_body
        proc = subprocess.run([_NODE, "-e", script], capture_output=True, text=True, timeout=20)
        assert proc.returncode == 0, f"node failed:\n{proc.stderr}"
        return json.loads(proc.stdout.strip().splitlines()[-1])

    def test_visits_each_node_exactly_once(self):
        """A linear 6-node chain where only the deepest leaf's title matches
        the search term (every ancestor's own row does not, forcing a full
        descendant scan before returning at every level under the pre-fix
        algorithm): the prior per-node nodeMatchesSearch recursion plus
        applyFiltersToNode's own recursion cost 6+5+4+3+2+1=21 title lookups
        (O(n^2), confirmed against the pre-fix code in a scratch repro); the
        single-pass walk costs exactly 6 (one per node)."""
        out = self._run(
            "var n5=_makeFilterNode('a/b/c/d/e/f','not-started','unique-target',[]);"
            "var n4=_makeFilterNode('a/b/c/d/e','not-started','plain',[n5]);"
            "var n3=_makeFilterNode('a/b/c/d','not-started','plain',[n4]);"
            "var n2=_makeFilterNode('a/b/c','not-started','plain',[n3]);"
            "var n1=_makeFilterNode('a/b','not-started','plain',[n2]);"
            "var n0=_makeFilterNode('a','not-started','plain',[n1]);"
            "applyFiltersToNode(n0, '', 'unique-target');"
            "console.log(JSON.stringify({count: TITLE_QUERY_COUNT}));"
        )
        assert out["count"] == 6

    def test_cross_descendant_match_preserved(self):
        """Filter semantics are unchanged: a branch is visible when one
        descendant alone satisfies the status pill and a different descendant
        alone satisfies the search text, even though neither descendant (nor
        the branch's own row) satisfies both together — the pre-fix
        nodeMatchesStatus(el) && nodeMatchesSearch(el) behavior."""
        out = self._run(
            "var a=_makeFilterNode('r/a','approved','Alpha',[]);"          # status only
            "var b=_makeFilterNode('r/b','not-started','target-zzz',[]);"  # search only
            "var root=_makeFilterNode('r','in-progress','Root',[a,b]);"
            "applyFiltersToNode(root, 'approved', 'zzz');"
            "console.log(JSON.stringify({"
            "  root: !root.classList.contains('hidden'),"
            "  a: !a.classList.contains('hidden'),"
            "  b: !b.classList.contains('hidden')}));"
        )
        assert out["root"] is True   # visible via the cross-descendant match
        assert out["a"] is False     # status-only match alone stays hidden
        assert out["b"] is False     # search-only match alone stays hidden

    def test_no_match_anywhere_hides_whole_branch(self):
        out = self._run(
            "var leaf=_makeFilterNode('r/x','not-started','Nothing',[]);"
            "var root=_makeFilterNode('r','not-started','Root',[leaf]);"
            "applyFiltersToNode(root, 'approved', 'zzz');"
            "console.log(JSON.stringify({"
            "  root: !root.classList.contains('hidden'),"
            "  leaf: !leaf.classList.contains('hidden')}));"
        )
        assert out["root"] is False
        assert out["leaf"] is False


# ---------------------------------------------------------------------------
# renderMarkdown image-rewrite (node-backed, behavioral)
#
# The server-mode `<img src>` rewrite is a code path inside renderMarkdown that
# string-presence assertions cannot exercise — an undefined identifier there
# (the deleted `pathPrefix`) sails through a green string suite but throws a
# ReferenceError at runtime, aborting the expand handler.  This harness extracts
# the real renderMarkdown source out of base.html and runs it under node against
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
            _src: val,
            getAttribute: function (n) { return n === 'src' ? this._src : null; },
            setAttribute: function (n, v) { if (n === 'src') this._src = v; },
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
    defs = _extract_js_defs(["wtUrl", "isRelativeResource", "renderMarkdown"])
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


@pytest.mark.skipif(_NODE is None, reason="node not available")
class TestRenderMarkdownImageRewrite:
    def _run(self, root_prefix, task_path, src, active_wt="", repo_file_base=""):
        return {
            "src": _render_markdown_image_src(
                root_prefix, task_path, src, active_wt, repo_file_base
            )
        }

    def test_server_image_src_uses_root_prefix_and_task_path(self):
        """Server mode rewrites a relative image to
        /files/<ROOT_PREFIX>/<taskPath>/<src> — the resolved-root basis, so the
        /files/ route (which resolves under project_root = resolved-root parent)
        finds the file."""
        out = self._run("superRA", "01-alpha/01-model", "attachments/fig.png")
        assert out["src"] == "/files/superRA/01-alpha/01-model/attachments/fig.png"

    def test_server_image_src_for_nondefault_root(self):
        """A non-`superRA` resolved root carries its own basename into the
        /files/ path — no hardcoded `superRA/` segment."""
        out = self._run("tasks", "01-alpha", "fig.png")
        assert out["src"] == "/files/tasks/01-alpha/fig.png"

    def test_server_image_src_for_root_body(self):
        """The root body (empty taskPath) drops the task-dir segment but keeps the
        root prefix: /files/<ROOT_PREFIX>/<src>."""
        out = self._run("superRA", "", "fig.png")
        assert out["src"] == "/files/superRA/fig.png"

    def test_server_image_src_preserves_existing_query_string(self):
        out = self._run(
            "superRA", "01-alpha", "fig.png?download=1", "parent two/shared name"
        )
        assert out["src"] == (
            "/files/superRA/01-alpha/fig.png?download=1"
            "&wt=parent%20two%2Fshared%20name"
        )

    @pytest.mark.parametrize(
        "src",
        ["http://example.test/fig.png", "https://example.test/fig.png", "/fig.png"],
    )
    def test_absolute_image_src_is_unchanged(self, src):
        assert self._run("superRA", "01-alpha", src, "selected")["src"] == src


# ---------------------------------------------------------------------------
# Sidebar state preservation: the active page stays expanded to its children,
# and manually-opened branches survive a structural full-reload instead of
# folding back to the root. Wiring-level regression checks (the functions are
# DOM-bound, so we assert their presence + the call sites that drive them, in
# the style of TestTouchSidebar above).
# ---------------------------------------------------------------------------
class TestSidebarStatePreservation:
    def test_capture_restore_helpers_present(self):
        """The snapshot/restore pair the full-reload path relies on must exist."""
        assert "function getExpandedNavPaths()" in BASE_HTML
        assert "async function restoreExpandedNavPaths(paths)" in BASE_HTML

    def test_restore_is_shallow_to_deep(self):
        """Restoring must expand parents before descendants so each lazy branch
        is in the DOM by the time its children are re-opened — i.e. sort by
        path depth before walking."""
        m = re.search(
            r"async function restoreExpandedNavPaths\(paths\)\s*\{.*?\n\}",
            BASE_HTML, re.S,
        )
        assert m, "restoreExpandedNavPaths not found"
        body = m.group(0)
        assert ".sort(" in body and "split('/').length" in body

    def test_full_reload_captures_before_rebuild_and_restores_after(self):
        """onFullReload must snapshot the open branches before loadNavTree wipes
        them, then restore them — otherwise the tree folds to the root."""
        m = re.search(r"async function onFullReload\(\)\s*\{.*?\n\}", BASE_HTML, re.S)
        assert m, "onFullReload not found"
        body = m.group(0)
        cap = body.index("getExpandedNavPaths()")
        reload_ = body.index("await loadNavTree()")
        restore = body.index("restoreExpandedNavPaths(expanded)")
        assert cap < reload_ < restore

    def test_active_page_expands_to_its_children(self):
        """updateSidebar must open the current page's own caret (expandNavNode on
        the target), not just its ancestor chain."""
        m = re.search(r"async function updateSidebar\(path\)\s*\{.*?\n\}", BASE_HTML, re.S)
        assert m, "updateSidebar not found"
        body = m.group(0)
        assert "await expandNavNode(target)" in body

    def test_expands_root_container_before_segment_walk(self):
        """On a fresh deep-link load the root/umbrella container (path "") holds
        every top-level task but is named by no path segment, so the segment walk
        skips it and a top-level or deep target stays hidden in a collapsed root.
        updateSidebar must expand navNodeId('') BEFORE the ancestor segment loop."""
        m = re.search(r"async function updateSidebar\(path\)\s*\{.*?\n\}", BASE_HTML, re.S)
        assert m, "updateSidebar not found"
        body = m.group(0)
        assert "document.getElementById(navNodeId(''))" in body
        root_expand = body.index("expandNavNode(rootNode)")
        seg_loop = body.index("for (var i = 0; i < segs.length - 1; i++)")
        assert root_expand < seg_loop, "root must be expanded before the segment walk"


class TestWorktreeSelectorLiveRefresh:
    def test_refresh_on_open_wiring_present(self):
        """Opening the dropdown re-fetches the worktree list so a worktree added
        since page load appears without a manual page refresh."""
        assert "function initWorktreeSelectorRefresh()" in BASE_HTML
        assert "initWorktreeSelectorRefresh();" in BASE_HTML
        m = re.search(
            r"function initWorktreeSelectorRefresh\(\)\s*\{.*?\n\}", BASE_HTML, re.S
        )
        assert m
        body = m.group(0)
        assert "'mousedown'" in body and "'focus'" in body
        assert "fetchWorktrees()" in body

    def test_signature_guard_prevents_popup_flicker(self):
        """populateWorktreeSelector must short-circuit when the option set is
        unchanged, so a refresh-on-open does not rewrite options under the open
        native picker."""
        assert "_wtSignature" in BASE_HTML
        m = re.search(
            r"function populateWorktreeSelector\(data\)\s*\{.*?\n\}", BASE_HTML, re.S
        )
        assert m
        body = m.group(0)
        assert "signature === _wtSignature" in body


# ---------------------------------------------------------------------------
# TestFileLinkConsistency — every task-path -> file href derives from the
# resolved root's absolute path (not a hardcoded `superRA/` under PROJECT_ROOT),
# so links are correct for a non-default --root, a rootless forest, and a
# subtree export, while the conventional superRA/ layout stays unchanged.
# ---------------------------------------------------------------------------


def _injected_root_vars(html: str) -> dict[str, str]:
    """Pull the resolved-root JS vars the page bakes in for the file-link builders."""
    out = {}
    for name in ("RESOLVED_ROOT", "ROOT_PREFIX", "PROJECT_ROOT"):
        m = re.search(rf"var {name} = (.*?);", html)
        assert m, f"{name} not injected"
        out[name] = json.loads(m.group(1))
    return out


@pytest.fixture
def nondefault_root(tmp_path):
    """A task root NOT named `superRA`, nested one level under a project dir, with
    an umbrella task.md and a deep child.  Exercises the non-default --root case."""
    proj = tmp_path / "myproject"
    root = proj / "tasks"
    root.mkdir(parents=True)
    _write_task_md(root / "task.md", "Umbrella", "in-progress",
                   objective="See [code/main.py:5](code/main.py#L5).")
    deep = root / "01-alpha" / "01-model"
    deep.mkdir(parents=True)
    _write_task_md(deep / "task.md", "Deep", "not-started",
                   objective="Body link to [run.py:1](run.py#L1).")
    return root


@pytest.fixture
def forest_root(tmp_path):
    """A rootless forest: superRA/ with NO umbrella task.md, two top-level trees,
    one with a deep descendant.  Exercises the synthetic-container (path == "")
    render/route plus deep file-link resolution."""
    root = tmp_path / "superRA"
    (root / "01-alpha" / "01-model").mkdir(parents=True)
    _write_task_md(root / "01-alpha" / "task.md", "Alpha", "in-progress",
                   objective="Alpha root.")
    _write_task_md(root / "01-alpha" / "01-model" / "task.md", "Alpha Model",
                   "not-started", objective="See [x.py:1](x.py#L1).")
    (root / "02-beta").mkdir(parents=True)
    _write_task_md(root / "02-beta" / "task.md", "Beta", "not-started",
                   objective="Beta root.")
    assert not (root / "task.md").exists()  # truly rootless
    return root


def _client_for(plan_root, base_url: str | None = None, peer: str | None = None):
    """Build a TestClient pointed at *plan_root* (any basename), launch worktree.

    *base_url* overrides the default ``http://testserver`` origin and *peer* the
    client address; both matter only where the page asks whether the browser is
    on this machine (``LOCAL_OPEN``, ``/api/open``).
    """
    from starlette.testclient import TestClient

    plan_dashboard.PLAN_ROOT = plan_root
    plan_dashboard._jinja_env = None
    plan_dashboard._worktree_cache.clear()
    plan_dashboard.rebuild_tree()
    kwargs = {"base_url": base_url} if base_url else {}
    if peer:
        kwargs["client"] = (peer, 50000)
    return TestClient(plan_dashboard.app, raise_server_exceptions=True, **kwargs)


class TestFileLinkConsistency:
    # --- Injected resolved-root template vars -----------------------------

    def test_index_injects_resolved_root_for_nondefault_root(self, nondefault_root):
        """The page bakes in the resolved root's absolute path and basename — the
        single base every file-link builder prepends instead of a literal
        `superRA/` under PROJECT_ROOT."""
        with _client_for(nondefault_root) as c:
            v = _injected_root_vars(c.get("/").text)
        assert v["RESOLVED_ROOT"] == str(nondefault_root.resolve())
        assert v["ROOT_PREFIX"] == "tasks"  # basename, NOT "superRA"
        # PROJECT_ROOT is the parent, so the OLD `PROJECT_ROOT + '/superRA/'`
        # reconstruction would have pointed at a nonexistent superRA/ dir.
        assert v["PROJECT_ROOT"] == str(nondefault_root.resolve().parent)
        assert not (Path(v["PROJECT_ROOT"]) / "superRA").exists()

    def test_nondefault_root_task_link_resolves_on_disk(self, nondefault_root):
        """taskFileVscodeHref(path) == RESOLVED_ROOT + '/' + path + '/task.md'
        must name a real file for a non-default root (the deep task.md)."""
        with _client_for(nondefault_root) as c:
            v = _injected_root_vars(c.get("/").text)
        built = Path(v["RESOLVED_ROOT"]) / "01-alpha/01-model" / "task.md"
        assert built.resolve() == (nondefault_root / "01-alpha/01-model/task.md").resolve()
        assert built.is_file()
        # In-body relative-link base: RESOLVED_ROOT + '/' + taskPath + '/' + href.
        body_target = Path(v["RESOLVED_ROOT"]) / "01-alpha/01-model" / "run.py"
        assert body_target.parent.is_dir()  # the dir the relative link resolves into

    def test_builders_use_resolved_root_not_hardcoded_superra(self):
        """The link builders prepend RESOLVED_ROOT/ROOT_PREFIX, not a literal
        `superRA/` under PROJECT_ROOT — guards the delink against regression."""
        # taskFileVscodeHref: local link off RESOLVED_ROOT, GitHub off ROOT_PREFIX.
        m = re.search(r"function taskFileVscodeHref\(path\)\s*\{.*?\n\}", BASE_HTML, re.S)
        assert m
        fn = m.group(0)
        # The `vscode://file/` scheme is composed once in vscodeFileUri; the local
        # branch prepends RESOLVED_ROOT via that shared helper.
        assert "vscodeFileUri(RESOLVED_ROOT + '/' + rel)" in fn
        assert "function vscodeFileUri(absPath)" in BASE_HTML
        assert "return 'vscode://file/' + absPath;" in BASE_HTML
        # GitHub branch uses the repo-root-relative prefix (so a nested tree keeps
        # its `docs/...` lead), not the bare basename or a hardcoded segment.
        assert "REPO_ROOT_PREFIX ? REPO_ROOT_PREFIX + '/' : ''" in fn
        assert "/superRA/" not in fn  # no hardcoded path segment
        # renderMarkdown in-body base also derives from RESOLVED_ROOT/ROOT_PREFIX
        # (PROJECT_ROOT only for a project file shown in the reading pane).
        assert "var fileRoot = RESOLVED_ROOT;" in BASE_HTML
        assert "vscode://file/' + fileRoot + '/' + contentDirRel + relHref" in BASE_HTML
        assert "var repoPathPrefix = rootRel + contentDirRel;" in BASE_HTML
        # The old hardcoded prefixes are gone from the builders.
        assert "'superRA/' + path + '/task.md'" not in BASE_HTML
        assert "pathPrefix = taskPath ? 'superRA/'" not in BASE_HTML
        # Forward guard: the surviving server-mode image rewrite must use the
        # resolved-root basis (repoPathPrefix), not the deleted `pathPrefix`.
        # Without this, the def-deletion check above guards the regression
        # backwards and a dangling `pathPrefix` reference ships green
        # (TestRenderMarkdownImageRewrite executes it; this pins the source).
        assert "wtUrl('/files/' + repoPathPrefix + src)" in BASE_HTML
        assert "'/files/' + pathPrefix + src" not in BASE_HTML

    # --- Forest render / route / link -------------------------------------

    def test_forest_index_and_nav_render(self, forest_root):
        """A rootless forest renders (synthetic container, path == "") and the nav
        lists every independent top-level tree."""
        with _client_for(forest_root) as c:
            assert c.get("/").status_code == 200
            nav = c.get("/nav")
            assert nav.status_code == 200
            assert "01-alpha" in nav.text and "02-beta" in nav.text

    def test_forest_deep_node_routes_and_links_resolve(self, forest_root):
        """A deep forest task routes by its resolved-root-relative path and its
        task-file link resolves to a real on-disk file (the descended-path bug
        would have dropped the `01-alpha` segment)."""
        with _client_for(forest_root) as c:
            assert c.get("/node/01-alpha/01-model").status_code == 200
            v = _injected_root_vars(c.get("/").text)
        built = Path(v["RESOLVED_ROOT"]) / "01-alpha/01-model" / "task.md"
        assert built.resolve() == (forest_root / "01-alpha/01-model/task.md").resolve()
        assert built.is_file()

    def test_forest_synthetic_root_renders_and_routes(self, forest_root):
        """The synthetic container root (no umbrella task.md, path == "") renders
        as the empty-path root node and is reachable via /node/ so deep-linking /
        setActive('') back to the container works."""
        with _client_for(forest_root) as c:
            # navNodeId's fallback (empty path -> 'task-root') mirrors
            # nav_node.html's own id attribute — real code, not template output.
            js = c.get("/static/dashboard.js").text
            assert "'task-' + ((path || '').replace(/\\//g, '-') || 'root')" in js
            # The container's own /node/ (empty path) route resolves.
            assert c.get("/node/").status_code == 200
        # The breadcrumb builds a clickable root crumb that ascends via
        # setActive('') — the entry point that returns to the container. The
        # label is 'root' in tracker mode and the site title in doc-mode, so the
        # assertion pins the empty-path ascent, not the literal label.
        assert "addCrumb(rootLabel, '', segs.length === 0 && !artifactPath)" in BASE_HTML

    # --- Subtree export resolved-root basis -------------------------------

    def test_subtree_export_resolved_root_is_subtree_dir(self, plan_root):
        """A --root subtree export re-bases paths to the subtree, so RESOLVED_ROOT
        must be the subtree dir (not the full plan root) — else re-based links
        drop the subtree segment and point at missing files."""
        plan_dashboard._jinja_env = None
        # Give the subtree a child so a re-based deep path exists.
        sub = plan_root / "01-first" / "01-leaf"
        sub.mkdir()
        _write_task_md(sub / "task.md", "Leaf", "not-started", objective="x.")
        html = plan_dashboard.render_standalone_html(plan_root, root="01-first")
        v = _injected_root_vars(html)
        assert v["RESOLVED_ROOT"] == str((plan_root / "01-first").resolve())
        # Re-based "01-leaf/task.md" resolves under the subtree dir, on disk.
        built = Path(v["RESOLVED_ROOT"]) / "01-leaf" / "task.md"
        assert built.resolve() == (sub / "task.md").resolve()
        assert built.is_file()

    # --- Conventional layout unchanged ------------------------------------

    def test_conventional_superra_layout_unchanged(self, plan_root):
        """With an umbrella superRA/task.md, RESOLVED_ROOT is the superRA dir and
        ROOT_PREFIX is `superRA` — the conventional links keep resolving exactly
        as before the delink."""
        with _client_for(plan_root) as c:
            v = _injected_root_vars(c.get("/").text)
        assert v["RESOLVED_ROOT"] == str(plan_root.resolve())
        assert v["ROOT_PREFIX"] == "superRA"
        built = Path(v["RESOLVED_ROOT"]) / "01-first" / "task.md"
        assert built.is_file()

    # --- Server vscode_link filter ----------------------------------------

    def test_vscode_link_filter_joins_resolved_root(self, plan_root):
        """The server vscode_link filter joins whatever base it is handed with the
        path (no hardcoded `superRA/`): handed the resolved root, it yields a real
        file URI; the conventional and non-default roots behave identically."""
        plan_dashboard.PLAN_ROOT = plan_root
        plan_dashboard._jinja_env = None
        env = plan_dashboard._get_jinja_env()
        vscode_link = env.filters["vscode_link"]
        resolved = str(plan_root.resolve())
        result = vscode_link("01-first/task.md", resolved)
        assert result == f"vscode://file/{resolved}/01-first/task.md"
        # Non-default root: same join, no `superRA/` assumption baked into the filter.
        other = "/tmp/myproject/tasks"
        assert vscode_link("01-alpha/task.md", other) == (
            "vscode://file//tmp/myproject/tasks/01-alpha/task.md"
        )


# ---------------------------------------------------------------------------
# TestWorktreeRootFollowing — RESOLVED_ROOT / ROOT_PREFIX follow the active
# worktree (each worktree's root may sit at a different path / basename), like
# PROJECT_ROOT, so file links stay correct after a ?wt= switch.
# ---------------------------------------------------------------------------


class TestWorktreeRootFollowing:
    def test_worktrees_endpoint_exposes_plan_root(self, two_worktree_client):
        """/api/worktrees carries each plan-bearing worktree's absolute plan_root
        so the client can re-point RESOLVED_ROOT per ?wt= (file links follow the
        active tab).  The endpoint enumerates the real git worktrees; the contract
        under test is the per-entry plan_root field, not the seeded fixture ids."""
        client, _wt_a, _wt_b = two_worktree_client
        data = client.get("/api/worktrees").json()
        with_plan = [e for e in data["worktrees"] if e.get("has_plan")]
        assert with_plan, "expected at least one plan-bearing worktree"
        for e in with_plan:
            assert "plan_root" in e, "each plan-bearing entry carries plan_root"
            assert Path(e["plan_root"]).is_absolute()
            # plan_root is the resolved task root, distinct from the worktree path.
            assert e["plan_root"] != e["path"]

    def test_fetch_worktrees_repoints_resolved_root(self):
        """fetchWorktrees indexes plan_root per wt_id and re-points RESOLVED_ROOT /
        ROOT_PREFIX to the active worktree, guarded for standalone (empty list)."""
        m = re.search(r"function fetchWorktrees\(\)\s*\{.*?\n\}", BASE_HTML, re.S)
        assert m
        fn = m.group(0)
        assert "_wtResolvedRoots[wt.wt_id || ''] = wt.plan_root || '';" in fn
        assert "RESOLVED_ROOT = resolved;" in fn
        # ROOT_PREFIX is recomputed from the active worktree's resolved root.
        assert "ROOT_PREFIX = resolved.split('/')" in fn
        # Non-empty guard preserves the baked-in roots in standalone mode.
        assert "if (resolved) {" in fn


# ---------------------------------------------------------------------------
# TestWorktreeOpenButton — the header "VS Code" button: with the local-open route
# it opens the ACTIVE task's file in the window already holding this worktree;
# without it, the pre-route vscode:// deep link to the checkout root.  Shown for
# a single worktree too.
# ---------------------------------------------------------------------------


class TestWorktreeOpenButton:
    def test_button_rendered_in_live_page(self, plan_root):
        """A server-backed page renders the button (id + shared .open-btn class)
        as a sibling of the worktree selector, hidden until JS reveals it."""
        with _client_for(plan_root) as c:
            html = c.get("/").text
        m = re.search(r'<a class="open-btn" id="worktree-open-btn"[^>]*>', html)
        assert m, "worktree-open button not rendered"
        tag = m.group(0)
        assert 'target="_blank"' in tag
        assert "display:none" in tag  # hidden until updateWorktreeOpenHref runs

    def test_button_not_inside_selector_div(self):
        """The button lives OUTSIDE #worktree-selector so populateWorktreeSelector's
        `≤1 worktree → hide` never touches it: opening the worktree is useful with
        a single worktree too."""
        m = re.search(
            r'<div class="worktree-selector" id="worktree-selector">.*?</div>',
            BASE_HTML, re.S,
        )
        assert m
        assert "worktree-open-btn" not in m.group(0)
        # populateWorktreeSelector toggles only #worktree-selector, never the button.
        fn = re.search(r"function populateWorktreeSelector\(data\)\s*\{.*?\n\}",
                       BASE_HTML, re.S)
        assert fn and "worktree-open-btn" not in fn.group(0)

    def test_hidden_without_an_editor_to_open(self):
        """GitHub-file mode has no local folder, and a browser on another machine
        no editor holding this worktree, so both hide the button."""
        fn = re.search(r"function updateWorktreeOpenHref\(\)\s*\{.*?\n\}",
                       BASE_HTML, re.S)
        assert fn
        body = fn.group(0)
        assert "if (REPO_FILE_BASE || !window.LOCAL_OPEN) { btn.style.display = 'none'; return; }" in body
        assert "vscodeFileUri(PROJECT_ROOT)" not in body

    def test_local_open_targets_active_task_file_in_this_worktree(self):
        """The button opens the ACTIVE task's file with target 'editor', so the
        route can pass the worktree folder alongside it and the file lands in the
        window holding this worktree."""
        fn = re.search(r"function updateWorktreeOpenHref\(\)\s*\{.*?\n\}",
                       BASE_HTML, re.S)
        assert fn
        body = fn.group(0)
        assert "taskFileOpenPath(activePath)" in body
        assert "'data-open-target', 'editor'" in body

    def test_label_is_vs_code_not_workspace(self):
        """`Workspace` is already the #btn-workspace view toggle in the same
        header, so the button is labelled `VS Code`."""
        fn = re.search(r"function updateWorktreeOpenHref\(\)\s*\{.*?\n\}",
                       BASE_HTML, re.S)
        assert fn and "<span>VS Code</span>" in fn.group(0)
        assert 'id="btn-workspace"' in BASE_HTML  # the colliding label still exists

    def test_href_repoints_on_navigation(self):
        """setActive re-points the button, so it follows the researcher through the
        tree instead of freezing on the task that was active at page load."""
        fn = re.search(r"function setActive\(path, artifactPath\)\s*\{.*?\n\}",
                       BASE_HTML, re.S)
        assert fn and "updateWorktreeOpenHref();" in fn.group(0)

    def test_href_refreshed_on_worktree_change(self):
        """The href re-points on the same paths that re-point PROJECT_ROOT: inside
        fetchWorktrees (initial load + ?wt= switch via applyWorktree) and once at
        module init off the baked-in PROJECT_ROOT before the fetch resolves."""
        fw = re.search(r"function fetchWorktrees\(\)\s*\{.*?\n\}", BASE_HTML, re.S)
        assert fw and "updateWorktreeOpenHref();" in fw.group(0)
        # Init call sits alongside the module-eval fetchWorktrees() bootstrap.
        assert re.search(
            r"updateWorktreeOpenHref\(\);.*?\nfetchWorktrees\(\);", BASE_HTML, re.S
        )

    def test_doc_mode_hides_via_shared_rule(self):
        """Doc-mode hides the button through the existing shared .open-btn rule
        (the button carries that class), so no bespoke doc-mode CSS is needed."""
        assert "html[data-doc-mode] .open-btn," in BASE_HTML

    def test_standalone_omits_button(self, plan_root):
        """Standalone export omits the button (no local worktree to open from a
        file:// export) — it sits in the same not-standalone template block as the
        selector."""
        html = plan_dashboard.generate_dashboard(plan_root).read_text("utf-8")
        assert 'id="worktree-open-btn"' not in html


# ---------------------------------------------------------------------------
# TestTabTitle — the browser tab names the active page, then where it lives (the
# worktree live, the site's own name in a doc site or export), so several tabs of
# several worktrees of one repo are tellable apart.  The composition runs under
# node against the extracted functions; the call-site wiring (which navigation
# paths repaint it) is pinned against the JS source.
# ---------------------------------------------------------------------------


def _tab_title(body: str, site_title: str = "superRA") -> str:
    """Run the extracted tab-title functions under node against a stubbed
    window/document.  *body* sets state and calls them; returns document.title."""
    defs = _extract_js_defs(["worktreeLabel", "setTabTitle", "refreshTabTitle"])
    script = (
        "var window = {};\n"
        "var document = { title: %s };\n"
        "var SITE_TITLE = document.title;\n"
        "var _tabTaskTitle = '';\n"
        "var _wtTabLabels = {};\n"
        "var ACTIVE_WT = '';\n"
        "var _launchWtId = '';\n" % json.dumps(site_title)
        + defs + "\n" + body + "\n"
        "console.log(JSON.stringify(document.title));"
    )
    proc = subprocess.run([_NODE, "-e", script], capture_output=True, text=True, timeout=20)
    assert proc.returncode == 0, f"node failed:\n{proc.stderr}"
    return json.loads(proc.stdout.strip().splitlines()[-1])


@pytest.mark.skipif(_NODE is None, reason="node not available")
class TestTabTitle:
    def test_task_leads_worktree_follows(self):
        """Tabs truncate from the right, so the specific half (the task) leads."""
        assert _tab_title(
            "_launchWtId = 'wt1';"
            "_wtTabLabels = { wt1: 'feature-branch' };"
            "setTabTitle('Tab Title Names the Active Task');"
        ) == "Tab Title Names the Active Task · feature-branch"

    def test_worktree_half_is_the_branch(self):
        """The worktree reads as its branch when it has one."""
        assert _tab_title(
            "_wtTabLabels = { '': worktreeLabel({ branch: 'main', path: '/repos/checkout' }) };"
            "setTabTitle('T');"
        ) == "T · main"

    def test_detached_head_falls_back_to_directory_name(self):
        """No branch (detached HEAD) → the worktree's directory name."""
        assert _tab_title(
            "_wtTabLabels = { '': worktreeLabel({ branch: '', path: '/repos/wt-detached' }) };"
            "setTabTitle('T');"
        ) == "T · wt-detached"

    def test_worktree_switch_repaints(self):
        """Switching ?wt= re-points the worktree half without a page reload."""
        assert _tab_title(
            "_launchWtId = 'wt1';"
            "_wtTabLabels = { wt1: 'main', wt2: 'side-branch' };"
            "setTabTitle('T');"
            "ACTIVE_WT = 'wt2';"
            "refreshTabTitle();"
        ) == "T · side-branch"

    def test_root_falls_back_to_the_server_rendered_title(self):
        """The root node has no task title of its own — the tree's name is it."""
        assert _tab_title(
            "_wtTabLabels = { '': 'main' };"
            "setTabTitle(SITE_TITLE);"
        ) == "superRA · main"

    def test_worktree_half_omitted_until_the_fetch_lands(self):
        """First render happens before /api/worktrees resolves: the task name alone,
        never a dangling separator."""
        assert _tab_title("setTabTitle('T');") == "T"

    def test_doc_mode_names_the_site_not_a_worktree(self):
        """A published doc site has no worktree identity to show."""
        assert _tab_title(
            "window.DOC_MODE = true;"
            "_wtTabLabels = { '': 'main' };"
            "setTabTitle('Quickstart');",
            site_title="superRA docs",
        ) == "Quickstart · superRA docs"

    def test_doc_mode_root_is_the_site_alone(self):
        """At the doc-site root both halves are the site — do not repeat it."""
        assert _tab_title(
            "window.DOC_MODE = true;"
            "setTabTitle(SITE_TITLE);",
            site_title="superRA docs",
        ) == "superRA docs"

    def test_standalone_tracks_the_page_under_the_export_name(self):
        """An export tracks the page like every other mode; with no worktree to
        name — and none to misname once the file moves — the export's own name is
        the second half.  This is the published docs site's own path."""
        assert _tab_title(
            "window.STANDALONE = true;"
            "_wtTabLabels = { '': 'main' };"   # never populated offline; ignored anyway
            "setTabTitle('Domain Skills');",
            site_title="superRA Documentation",
        ) == "Domain Skills · superRA Documentation"

    def test_standalone_root_is_the_export_name_alone(self):
        """At an export's root both halves are the export — do not repeat it."""
        assert _tab_title(
            "window.STANDALONE = true;"
            "setTabTitle(SITE_TITLE);",
            site_title="superRA Documentation",
        ) == "superRA Documentation"

    def test_failed_card_load_drops_the_stale_task_name(self):
        """The error path clears the task half, so the tab reads as the tree alone
        rather than naming a task the card is no longer showing."""
        assert _tab_title(
            "_wtTabLabels = { '': 'main' };"
            "setTabTitle('Previously Shown Task');"
            "setTabTitle('');"
        ) == "superRA · main"


class TestTabTitleWiring:
    def test_set_from_the_active_card_load(self):
        """loadActiveNode resolves the display title for the card head; the tab
        takes the same resolved value rather than the path slug."""
        fn = re.search(r"async function loadActiveNode\(path\)\s*\{.*?\n\}",
                       BASE_HTML, re.S)
        assert fn
        body = fn.group(0)
        assert "setTabTitle(path ? title : SITE_TITLE);" in body
        # Deep descent: the sidebar row carrying the real title may not be in yet.
        assert "if (path && !pathTitles[path]) patchTabTitleWhenReady(path, token);" in body

    def test_card_and_tab_agree_on_the_error_paths(self):
        """A /node fetch that fails after a successful navigation replaces the card
        with an error; the tab must stop naming the task it was showing."""
        fn = re.search(r"async function loadActiveNode\(path\)\s*\{.*?\n\}",
                       BASE_HTML, re.S)
        assert fn
        body = fn.group(0)
        not_ok = re.search(r"if \(!resp\.ok\) \{.*?\n    \}", body, re.S)
        assert not_ok and "setTabTitle('');" in not_ok.group(0)
        catch = re.search(r"\} catch \(e\) \{.*?\n  \}", body, re.S)
        assert catch and "setTabTitle('');" in catch.group(0)

    def test_attachment_pane_names_the_tab(self):
        """An attachment takes over the same reading pane, so it is the page the
        tab names; a manifest/entry failure clears it like the card error paths."""
        fn = re.search(
            r"function loadActiveArtifact\(taskPath, artifactPath\)\s*\{.*?\n\}",
            BASE_HTML, re.S,
        )
        assert fn
        body = fn.group(0)
        assert "buildArtifactPageHead(taskPath, entry.name)" in body
        assert "showArtifactLoadError(region, token, error)" in body
        head = re.search(r"function buildArtifactPageHead\(taskPath, name\)\s*\{.*?\n\}", BASE_HTML, re.S)
        assert head and "setTabTitle(name);" in head.group(0)
        error = re.search(r"function showArtifactLoadError\(region, token, error\)\s*\{.*?\n\}", BASE_HTML, re.S)
        assert error and "setTabTitle('');" in error.group(0)

    def test_deep_descent_patch_awaits_the_sidebar_update(self):
        """Same completion hook as the status badge — not a fixed-interval poll —
        and it bails when the user has navigated on."""
        fn = re.search(r"function patchTabTitleWhenReady\(path, token\)\s*\{.*?\n\}",
                       BASE_HTML, re.S)
        assert fn
        body = fn.group(0)
        assert "_lastSidebarUpdate.then(" in body
        assert "if (token !== loadActiveNode._token) return;" in body
        assert "if (pathTitles[path]) setTabTitle(pathTitles[path]);" in body

    def test_worktree_half_follows_the_worktree_fetch(self):
        """fetchWorktrees indexes each worktree's label and repaints — it resolves
        after the first card render and again on every ?wt= switch."""
        fn = re.search(r"function fetchWorktrees\(\)\s*\{.*?\n\}", BASE_HTML, re.S)
        assert fn
        body = fn.group(0)
        assert "_wtTabLabels[wt.wt_id || ''] = worktreeLabel(wt);" in body
        assert "refreshTabTitle();" in body

    def test_selector_and_tab_share_one_worktree_name(self):
        """The dropdown decorates the shared label; both start from branch-or-dir."""
        fn = re.search(r"function populateWorktreeSelector\(data\)\s*\{.*?\n\}",
                       BASE_HTML, re.S)
        assert fn and "var label = worktreeLabel(wt);" in fn.group(0)

    def test_site_title_captured_from_the_server_rendered_head(self):
        """The server already renders the tree's own name into <title>; capture it
        once at load rather than re-deriving it."""
        assert "var SITE_TITLE = document.title;" in BASE_HTML
        assert "<title>{{ root_task.title or 'Plan Dashboard' }}</title>" in BASE_HTML


# ---------------------------------------------------------------------------
# TestLocalOpen — POST /api/open hands a project-root-relative path to the
# machine the server runs on (OS default application, or this worktree's editor
# window), plus the render-time flag the page reads to choose between the route
# and its vscode:// links.  The route starts processes, so its refusals (bind,
# mode, content type, cross-site, path containment) are pinned as tightly as its
# happy paths.
# ---------------------------------------------------------------------------


def _read_local_open_flag(html: str) -> str:
    m = re.search(r"window\.LOCAL_OPEN = (\w+);", html)
    assert m, "LOCAL_OPEN not injected"
    return m.group(1)


class TestLocalOpen:
    # --- Render-time flag -------------------------------------------------

    def test_flag_true_for_a_browser_on_this_machine(self, plan_root, monkeypatch):
        """Loopback, or the address the connection arrived on (the researcher's own
        desktop reaching an off-loopback bind through its own LAN/Tailscale IP)."""
        monkeypatch.setattr(plan_dashboard, "DOC_MODE", False)
        for base, peer in (("http://127.0.0.1:8995", "127.0.0.1"), ("http://localhost:8995", "::1"),
                           ("http://100.64.0.5:8995", "100.64.0.5")):
            with _client_for(plan_root, base_url=base, peer=peer) as c:
                assert _read_local_open_flag(c.get("/").text) == "true", base

    def test_flag_false_for_another_machine(self, plan_root, monkeypatch):
        """A phone or another computer has nothing here to open a file with, so its
        page opens files in the reading pane and never calls the route."""
        monkeypatch.setattr(plan_dashboard, "DOC_MODE", False)
        with _client_for(plan_root, base_url="http://100.64.0.5:8995", peer="100.64.0.9") as c:
            assert _read_local_open_flag(c.get("/").text) == "false"

    def test_flag_false_behind_a_reverse_proxy(self, plan_root, monkeypatch):
        """A proxy on this machine connects from loopback but forwards the public
        name, so the browser behind it is not taken for a local one."""
        monkeypatch.setattr(plan_dashboard, "DOC_MODE", False)
        with _client_for(plan_root, base_url="http://127.0.0.1:8995", peer="127.0.0.1") as c:
            page = c.get("/", headers={"host": "mac.tailnet.ts.net"}).text
            assert _read_local_open_flag(page) == "false"

    def test_flag_false_in_doc_mode(self, plan_root, monkeypatch):
        monkeypatch.setattr(plan_dashboard, "DOC_MODE", True)
        with _client_for(plan_root, base_url="http://127.0.0.1:8995", peer="127.0.0.1") as c:
            assert _read_local_open_flag(c.get("/").text) == "false"

    def test_flag_false_in_standalone_export(self, plan_root):
        html = plan_dashboard.generate_dashboard(plan_root).read_text("utf-8")
        assert _read_local_open_flag(html) == "false"

    def test_loopback_host_predicate(self):
        for host in ("127.0.0.1", "127.0.0.53", "localhost", "::1", "[::1]"):
            assert plan_dashboard._is_loopback_host(host), host
        for host in ("0.0.0.0", "192.168.1.10", "100.64.0.1", "::", "", "example.com"):
            assert not plan_dashboard._is_loopback_host(host), host

    # --- Opening ----------------------------------------------------------

    def _spawns(self, monkeypatch):
        """Capture every process the route would launch, without launching one."""
        calls: list[list[str]] = []
        monkeypatch.setattr(plan_dashboard, "_spawn", calls.append)
        monkeypatch.setattr(plan_dashboard, "DOC_MODE", False)
        return calls

    def _client(self, plan_root):
        """A loopback client with a loopback ``Host`` authority — what a browser on
        the researcher's own machine sends, and what the route requires."""
        return _client_for(plan_root, base_url="http://127.0.0.1:8995", peer="127.0.0.1")

    def test_native_open_hands_file_to_os(self, plan_root, monkeypatch):
        calls = self._spawns(monkeypatch)
        with self._client(plan_root) as c:
            r = c.post("/api/open", json={"path": "superRA/01-first/task.md"})
        assert r.status_code == 200
        assert r.json() == {"status": "opened", "target": "native"}
        assert len(calls) == 1
        argv = calls[0]
        assert argv[0] in ("open", "xdg-open")  # the platform's default-app opener
        assert argv[1] == str((plan_root / "01-first" / "task.md").resolve())

    def test_editor_open_passes_worktree_folder_with_the_file(self, plan_root, monkeypatch):
        """`code <folder> <file>` reuses the window already holding that folder, so
        with several worktrees of one repo open the file lands in the right one."""
        calls = self._spawns(monkeypatch)
        monkeypatch.setattr(plan_dashboard, "_editor_executable", lambda: "/usr/local/bin/code")
        with self._client(plan_root) as c:
            r = c.post(
                "/api/open",
                json={"path": "superRA/01-first/task.md", "target": "editor"},
            )
        assert r.status_code == 200
        assert r.json() == {"status": "opened", "target": "editor"}
        assert calls == [[
            "/usr/local/bin/code",
            str(plan_root.resolve().parent),
            str((plan_root / "01-first" / "task.md").resolve()),
        ]]

    def test_editor_falls_back_to_vscode_uri_without_a_cli(self, plan_root, monkeypatch):
        """No editor CLI on PATH → hand the vscode:// URI back to the page (the
        pre-route behavior) rather than failing the click."""
        calls = self._spawns(monkeypatch)
        monkeypatch.setattr(plan_dashboard, "_editor_executable", lambda: None)
        with self._client(plan_root) as c:
            r = c.post(
                "/api/open",
                json={"path": "superRA/01-first/task.md", "target": "editor"},
            )
        assert r.status_code == 200
        body = r.json()
        assert body["status"] == "fallback"
        assert body["uri"] == f"vscode://file/{(plan_root / '01-first' / 'task.md').resolve()}"
        assert calls == []

    def test_editor_executable_is_env_overridable(self, monkeypatch):
        """VS Code forks (cursor, code-insiders, codium) ship a differently-named
        CLI, so the executable is an environment override."""
        monkeypatch.setattr(plan_dashboard.shutil, "which", lambda name: "/bin/" + name)
        monkeypatch.delenv(plan_dashboard.EDITOR_ENV_VAR, raising=False)
        assert plan_dashboard._editor_executable() == "/bin/code"
        monkeypatch.setenv(plan_dashboard.EDITOR_ENV_VAR, "cursor")
        assert plan_dashboard._editor_executable() == "/bin/cursor"

    def test_spawn_starts_no_shell(self, monkeypatch):
        """The path reaches execvp as an argv element, never a command line."""
        seen = {}

        def _fake_popen(argv, **kw):
            seen["argv"] = argv
            seen["kw"] = kw

        monkeypatch.setattr(plan_dashboard.subprocess, "Popen", _fake_popen)
        plan_dashboard._spawn(["open", "/tmp/a b; rm -rf /"])
        assert seen["argv"] == ["open", "/tmp/a b; rm -rf /"]
        assert not seen["kw"].get("shell", False)

    # --- Refusals ---------------------------------------------------------

    def test_refuses_another_machine(self, plan_root, monkeypatch):
        calls = self._spawns(monkeypatch)
        with _client_for(plan_root, base_url="http://100.64.0.5:8995", peer="100.64.0.9") as c:
            r = c.post("/api/open", json={"path": "superRA/01-first/task.md"})
        assert r.status_code == 403
        assert calls == []

    def test_refuses_in_doc_mode(self, plan_root, monkeypatch):
        calls = self._spawns(monkeypatch)
        monkeypatch.setattr(plan_dashboard, "DOC_MODE", True)
        with self._client(plan_root) as c:
            r = c.post("/api/open", json={"path": "superRA/01-first/task.md"})
        assert r.status_code == 403
        assert calls == []

    def test_refuses_non_json_content_type(self, plan_root, monkeypatch):
        """Requiring application/json forces a preflight on any cross-origin fetch,
        and no CORS middleware answers it."""
        calls = self._spawns(monkeypatch)
        with self._client(plan_root) as c:
            r = c.post(
                "/api/open",
                content=b'{"path": "superRA/01-first/task.md"}',
                headers={"content-type": "application/x-www-form-urlencoded"},
            )
        assert r.status_code == 415
        assert calls == []

    def test_refuses_cross_site_request(self, plan_root, monkeypatch):
        """Sec-Fetch-Site closes the simple-form-POST path that would skip the
        preflight; same-origin and a direct navigation (`none`) stay allowed."""
        calls = self._spawns(monkeypatch)
        with self._client(plan_root) as c:
            body = {"path": "superRA/01-first/task.md"}
            assert c.post(
                "/api/open", json=body, headers={"sec-fetch-site": "cross-site"}
            ).status_code == 403
            assert calls == []
            assert c.post(
                "/api/open", json=body, headers={"sec-fetch-site": "same-origin"}
            ).status_code == 200
        assert len(calls) == 1

    def test_refuses_path_outside_project_root(self, plan_root, monkeypatch):
        calls = self._spawns(monkeypatch)
        with self._client(plan_root) as c:
            for escape in ("../../../../etc/hosts", "/etc/hosts"):
                r = c.post("/api/open", json={"path": escape})
                assert r.status_code == 403, escape
        assert calls == []

    def test_missing_file_is_404(self, plan_root, monkeypatch):
        calls = self._spawns(monkeypatch)
        with self._client(plan_root) as c:
            r = c.post("/api/open", json={"path": "superRA/nope/task.md"})
        assert r.status_code == 404
        assert calls == []

    def test_unknown_target_is_rejected(self, plan_root, monkeypatch):
        calls = self._spawns(monkeypatch)
        with self._client(plan_root) as c:
            r = c.post(
                "/api/open",
                json={"path": "superRA/01-first/task.md", "target": "browser"},
            )
        assert r.status_code == 400
        assert calls == []

    def test_refuses_foreign_host_authority(self, plan_root, monkeypatch):
        """DNS rebinding defeats both origin checks: a page on evil.example.com that
        rebinds the name to 127.0.0.1 is same-origin to the browser, so it needs no
        preflight and sends `Sec-Fetch-Site: same-origin` freely.  What it cannot
        change is the authority it puts in `Host`, so the route requires one naming
        this machine.  The deterministic 8100–8999 port makes the precondition cheap to meet,
        and the route starts processes."""
        calls = self._spawns(monkeypatch)
        with self._client(plan_root) as c:
            r = c.post(
                "/api/open",
                json={"path": "superRA/01-first/task.md", "target": "editor"},
                headers={
                    "host": "evil.example.com:8995",
                    "origin": "http://evil.example.com:8995",
                    "sec-fetch-site": "same-origin",
                },
            )
        assert r.status_code == 403
        assert "only for a browser on this machine" in r.json()["detail"]
        assert calls == []

    def test_host_and_peer_parsing(self):
        """`Host` loses its port and IPv6 brackets, and a dual-stack bind's
        IPv4-mapped peer compares as plain IPv4."""
        from types import SimpleNamespace
        for authority, host in (("127.0.0.1:8995", "127.0.0.1"), ("[::1]:8995", "::1"),
                                ("[::1]", "::1"), ("localhost", "localhost"), ("", "")):
            assert plan_dashboard._authority_host(authority) == host, authority
        req = SimpleNamespace(scope={"server": ("::ffff:192.168.1.5", 8995)})
        assert plan_dashboard._names_this_machine(req, "192.168.1.5")
        assert plan_dashboard._names_this_machine(req, "::ffff:127.0.0.1")
        assert not plan_dashboard._names_this_machine(req, "192.168.1.6")

    def test_refuses_a_directory(self, plan_root, monkeypatch):
        """Files only, matching /files/.  No surface sends a directory, and on macOS
        an .app bundle is a directory that `open` would execute."""
        calls = self._spawns(monkeypatch)
        with self._client(plan_root) as c:
            r = c.post("/api/open", json={"path": "superRA/01-first", "target": "editor"})
        assert r.status_code == 404
        assert calls == []

    def test_non_string_path_is_rejected(self, plan_root, monkeypatch):
        """A malformed body is a 400, not a coerced `"['a']"` that 404s."""
        calls = self._spawns(monkeypatch)
        with self._client(plan_root) as c:
            for bad in (["a"], 7, {"a": 1}, None, ""):
                r = c.post("/api/open", json={"path": bad})
                assert r.status_code == 400, bad
        assert calls == []

    def test_route_takes_a_decoded_path(self, plan_root, monkeypatch):
        """The route's `path` is a real filesystem path.  A JSON body passes through
        no decoding layer the way a URL path does, so a percent-encoded value names
        no file — which is why the client decodes markdown-it's encoding first."""
        calls = self._spawns(monkeypatch)
        spaced = plan_root / "01-first" / "my memo.md"
        spaced.write_text("memo\n", encoding="utf-8")
        with self._client(plan_root) as c:
            assert c.post(
                "/api/open", json={"path": "superRA/01-first/my memo.md"}
            ).status_code == 200
            assert c.post(
                "/api/open", json={"path": "superRA/01-first/my%20memo.md"}
            ).status_code == 404
            # The /files/ route reads the same file fine — it rides a URL path,
            # which Starlette decodes.  Same composition, different decoding.
            assert c.get("/files/superRA/01-first/my%20memo.md").status_code == 200
        assert len(calls) == 1

    # --- Client wiring ----------------------------------------------------

    def test_open_path_composition_matches_files_route(self):
        """taskRelOpenPath composes the same project-root-relative address the
        /files/ route is handed, so both agree for any --root.  task.md and an
        attachment share it, so the card head and the artifact pane cannot drift."""
        fn = re.search(r"function taskRelOpenPath\(path, rel\)\s*\{.*?\n\}", BASE_HTML, re.S)
        assert fn
        assert "ROOT_PREFIX ? ROOT_PREFIX + '/' : ''" in fn.group(0)
        assert "/superRA/" not in fn.group(0)  # no hardcoded root segment
        assert "return taskRelOpenPath(path, 'task.md');" in BASE_HTML
        assert "taskRelOpenPath(taskPath, entry.path)" in BASE_HTML

    def test_body_links_carry_open_path_beside_the_vscode_href(self):
        """A body file link keeps its vscode:// href (modifier/middle click, and it
        carries the line anchor) and gains the route address for a plain click.
        The address rides `contentDirRel`, the same base the vscode:// href uses,
        so the two cannot drift: the task directory for a body link, the
        attachment's own folder for an attachment link outside `attachments/`."""
        assert (
            "a.setAttribute('data-open-path', normalizeProjectPath(rootRel + contentDirRel + decodePathHref(relHref.replace(/[?#].*$/, ''))));"
            in BASE_HTML
        )

    @pytest.mark.skipif(_NODE is None, reason="node not available")
    def test_open_path_collapses_dotdot_inside_the_project(self):
        """`/api/open` refuses a written-out `..`, so a body link such as
        `../../output/fig.png` that stays inside the project reaches it collapsed;
        one that climbs above the root stays as written for the server to refuse."""
        script = _extract_js_defs(["normalizeProjectPath"]) + """
console.log(JSON.stringify([
  normalizeProjectPath('superRA/a/b/../../output/fig.png'),
  normalizeProjectPath('superRA/a/./b/../c.md'),
  normalizeProjectPath('superRA/../../etc/hosts'),
]));"""
        proc = subprocess.run([_NODE, "-e", script], capture_output=True, text=True, timeout=20)
        assert proc.returncode == 0, proc.stderr
        assert json.loads(proc.stdout) == [
            "superRA/output/fig.png", "superRA/a/c.md", "superRA/../../etc/hosts",
        ]

    def test_attachment_links_carry_open_path(self):
        """A link between attachments in a rendered companion also opens on the
        host; the raw /api/artifact href stays for modifier/middle clicks."""
        assert (
            "a.setAttribute('data-open-path', taskRelOpenPath(taskPath, artifactTarget));"
            in BASE_HTML
        )

    def test_artifact_pane_open_matches_the_task_file_button(self):
        """The artifact pane's Open carries the same pair the card head's task.md
        button does — a route address for the plain click, the /api/artifact href
        for modifier/middle clicks — so no surface offers a browser-only open the
        task file itself does not."""
        fn = re.search(
            r"function buildArtifactActions\(taskPath, entry\)\s*\{.*?\n\}",
            BASE_HTML,
            re.S,
        )
        assert fn
        body = fn.group(0)
        assert "open.textContent = entry.kind === 'html' && !window.STANDALONE ? 'Open in new tab' : 'Open';" in body
        assert "Open raw" not in BASE_HTML
        assert "open.href = openHref;" in body
        assert (
            "open.setAttribute('data-open-path', taskRelOpenPath(taskPath, entry.path));"
            in body
        )
        # Gated: a doc-mode / standalone / off-loopback page keeps the href alone,
        # and an HTML attachment always opens the sandboxed frame route.
        assert re.search(
            r"if \(window\.LOCAL_OPEN && entry\.kind !== 'html'\) \{[^}]*data-open-path[^}]*\}",
            body, re.S,
        )

    def test_body_link_open_path_is_percent_decoded(self):
        """markdown-it encodes a link href (`my file.md` -> `my%20file.md`), and the
        route takes a real filesystem path, so the client decodes before sending.
        The vscode:// href keeps the encoded form — VS Code decodes the URI."""
        fn = re.search(r"function decodePathHref\(path\)\s*\{.*?\n\}", BASE_HTML, re.S)
        assert fn
        body = fn.group(0)
        assert "decodeURIComponent(path)" in body
        assert "catch (e)" in body and "return path;" in body  # malformed % survives

    def test_plain_left_click_only(self):
        """Modifier and middle clicks fall through to the href so the browser's own
        open-elsewhere gestures survive."""
        m = re.search(
            r"document\.addEventListener\('click', function\(e\) \{.*?\n\}\);",
            BASE_HTML, re.S,
        )
        assert m
        handler = m.group(0)
        assert "closest('[data-open-path]')" in handler
        assert "e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey" in handler
        assert "e.preventDefault();" in handler

    def test_failed_open_is_surfaced_in_the_page(self):
        """A refused or failed open reports in the page — otherwise the button just
        looks dead, since a successful open's only result is on the desktop."""
        fn = re.search(r"function openLocalPath\(path, target\)\s*\{.*?\n\}", BASE_HTML, re.S)
        assert fn
        body = fn.group(0)
        assert "showOpenError(" in body
        # The no-editor-CLI answer is followed rather than reported as an error.
        assert "data.status === 'fallback'" in body
        assert "function showOpenError(msg)" in BASE_HTML
        assert ".open-toast {" in BASE_HTML

    def test_card_head_button_opens_in_default_application(self):
        """The card-head button targets the OS default application (no editor named
        in its label, icon, or title); a standalone export keeps its VS Code link,
        and a live page on another machine gets no button."""
        fn = re.search(r"async function loadActiveNode\(path\)\s*\{.*?\n\}", BASE_HTML, re.S)
        assert fn
        body = fn.group(0)
        assert "var openNative = window.LOCAL_OPEN && !REPO_FILE_BASE;" in body
        assert "openNative ? 'Open' : 'VS Code'" in body
        assert "((openNative || REPO_FILE_BASE || window.STANDALONE) ? '<a class=\"open-btn reader-btn\"" in body
        assert "openNative ? OPEN_ICON : EDITOR_ICON" in body
        assert "taskFileOpenPath(path)" in body

    def test_chrome_icons_are_one_outline_family(self):
        """Both glyphs are 2px-stroke outlines on the same grid — a solid brand mark
        beside an outline glyph is the "reads as foreign" this chrome pass fixes."""
        for name in ("EDITOR_ICON", "OPEN_ICON"):
            m = re.search(rf"var {name} =\n(.*?);\n", BASE_HTML, re.S)
            assert m, name
            svg = m.group(1)
            assert "stroke-width=\"2\"" in svg, name
            assert "fill=\"none\"" in svg, name
            assert "fill=\"currentColor\"" not in svg, name
        assert "VSCODE_ICON" not in BASE_HTML  # the solid brand mark is gone

    def test_chrome_buttons_share_one_treatment(self):
        """The card-head and header buttons carry the same class, and its hover uses
        the palette accent like the neighbouring Share button — no VS Code blue."""
        assert ".open-btn {" in BASE_HTML
        m = re.search(r"\.open-btn:hover \{(.*?)\}", BASE_HTML, re.S)
        assert m
        hover = m.group(1)
        assert "var(--accent-soft)" in hover and "var(--accent)" in hover
        assert "#007acc" not in BASE_HTML  # the off-palette blue is gone
        assert "height: var(--control-h);" in re.search(
            r"\.open-btn \{(.*?)\}", BASE_HTML, re.S
        ).group(1)


# ---------------------------------------------------------------------------
# Dashboard export, standalone, and artifact-workflow tests
# (moved from test_task_tree.py)
# ---------------------------------------------------------------------------

# --- Dashboard tests ---


class TestDashboard:
    """The static `generate` path renders base.html in standalone mode — one
    template, server-less, with all fragments embedded inline."""

    def test_generate_dashboard(self, plan_root):
        output = plan_root / "dashboard.html"
        ret = plan_dashboard.generate_dashboard(plan_root, output)
        assert ret == output
        assert output.exists()
        html = output.read_text(encoding="utf-8")
        # Rendered from base.html: real titles, not the old fallback string.
        assert "Test Project" in html
        assert "First Task" in html
        # base.html's full feature set (absent from the deleted DASHBOARD_HTML).
        assert "function renderMarkdown" in html
        assert "katex" in html

    def test_generate_defaults_output_into_plan_root(self, plan_root):
        ret = plan_dashboard.generate_dashboard(plan_root)
        assert ret == plan_root / "dashboard.html"
        assert ret.exists()

    def test_generate_is_standalone(self, plan_root):
        html = plan_dashboard.generate_dashboard(plan_root).read_text("utf-8")
        assert "window.STANDALONE = true" in html
        assert "STANDALONE_FRAGMENTS =" in html

    def test_generate_has_no_live_server_calls(self, plan_root):
        """The export must make zero network/SSE calls for task data. The
        htmx SSE extension is inlined (like every other render library — see
        vendor/README.md), but it only opens a connection for an element
        carrying `sse-connect`/`hx-ext="sse"`, and no such element is emitted
        in standalone output, so the inlined (inert) library code is not a
        live call."""
        html = plan_dashboard.generate_dashboard(plan_root).read_text("utf-8")
        assert "sse-connect=" not in html
        assert 'hx-ext="sse"' not in html
        assert "new WebSocket" not in html
        # No live server-only affordances rendered.
        assert 'id="worktree-selector"' not in html
        assert 'id="sse-full-reload"' not in html

    def test_generate_embeds_fragments_inline(self, plan_root):
        """Every fragment the standalone client fetches is pre-rendered inline."""
        html = plan_dashboard.generate_dashboard(plan_root).read_text("utf-8")
        # Nav tree and per-node bodies.
        assert "/nav" in html
        assert "/node/01-first" in html
        # The embedded data carries the section markdown payloads.
        assert "Found 100 rows" in html

    def test_generate_embeds_internal_task_link_resolver(self, plan_root):
        """In-tree task citations route to internal hash navigation: the resolver
        and its task-path membership set must survive into the embedded output so
        a future refactor can't silently drop the feature from the static export."""
        html = plan_dashboard.generate_dashboard(plan_root).read_text("utf-8")
        assert "resolveInternalTaskPath" in html
        assert "TASK_PATHS" in html

    def test_generate_accepts_repo_file_base_for_static_links(self, plan_root):
        """GitHub artifact exports carry a repository blob base so standalone
        file links and the task-file button open GitHub instead of local editor
        links."""
        out = plan_root / "dashboard.html"
        plan_dashboard.generate_dashboard(
            plan_root,
            out,
            repo_file_base="https://github.com/owner/repo/blob/abc123/",
        )
        html = out.read_text("utf-8")
        assert 'var REPO_FILE_BASE = "https://github.com/owner/repo/blob/abc123";' in html
        assert "function repoFileHref(path)" in html

    def test_cli_dashboard_export_forwards_repo_file_base(self, plan_root, monkeypatch):
        calls = []

        def fake_module_main(module_name, argv=None, *, pass_argv=True):
            calls.append((module_name, argv, pass_argv))

        monkeypatch.setattr(cli, "_module_main", fake_module_main)
        cli.main([
            "dashboard",
            "export",
            "--root",
            str(plan_root),
            "--repo-file-base",
            "https://github.com/owner/repo/blob/abc123",
        ])

        assert calls == [(
            "plan_dashboard",
            [
                "generate",
                "--plan-root",
                str(plan_root),
                "--repo-file-base",
                "https://github.com/owner/repo/blob/abc123",
            ],
            True,
        )]

    def test_generate_repo_file_prefix_for_nested_root(self, plan_root):
        """--repo-file-prefix sets the repo-root-relative prefix for repo links,
        so a tree below the repo root keeps its leading path instead of the bare
        basename; default keeps the basename (REPO_ROOT_PREFIX falls back)."""
        out = plan_root / "dashboard.html"
        plan_dashboard.generate_dashboard(
            plan_root, out,
            repo_file_base="https://github.com/owner/repo/blob/abc123",
            repo_root_prefix="docs/showcase-demo",
        )
        html = out.read_text("utf-8")
        assert 'var REPO_ROOT_PREFIX = "docs/showcase-demo" || ROOT_PREFIX;' in html

    def test_generate_repo_file_prefix_default_falls_back(self, plan_root):
        """No --repo-file-prefix -> empty literal, so REPO_ROOT_PREFIX || ROOT_PREFIX
        resolves to the basename (a tree at the repo root is unaffected)."""
        out = plan_root / "dashboard.html"
        plan_dashboard.generate_dashboard(plan_root, out)
        assert 'var REPO_ROOT_PREFIX = "" || ROOT_PREFIX;' in out.read_text("utf-8")

    def test_cli_dashboard_export_forwards_repo_file_prefix(self, plan_root, monkeypatch):
        calls = []
        monkeypatch.setattr(
            cli, "_module_main",
            lambda mod, argv, **kw: calls.append(argv),
        )
        cli.main([
            "dashboard", "export", "--root", str(plan_root),
            "--repo-file-base", "https://github.com/owner/repo/blob/abc123",
            "--repo-file-prefix", "docs/showcase-demo",
        ])
        argv = calls[0]
        assert "--repo-file-prefix" in argv
        assert argv[argv.index("--repo-file-prefix") + 1] == "docs/showcase-demo"

    def test_dashboard_html_constant_removed(self):
        """The duplicate hand-maintained template is gone — one source remains."""
        src = (SCRIPTS_DIR / "plan_dashboard.py").read_text("utf-8")
        assert "DASHBOARD_HTML" not in src

    def test_vscode_file_links_translate_line_anchors(self):
        """File links keep their GitHub-style line anchor as VS Code's :line form
        so clicking jumps to the cited line (vscode://file ignores a #L fragment).
        Guards the renderMarkdown anchor-translation logic against removal."""
        src = BASE_HTML
        assert "match(/#L" in src
        assert "repoFileHref(repoLinkPrefix + href)" in src

    def test_build_standalone_fragments_match_server_routes(self, plan_root):
        """Pre-rendered fragments are byte-identical to the live route output."""
        pytest.importorskip("httpx")
        from fastapi.testclient import TestClient

        plan_dashboard.PLAN_ROOT = plan_root
        plan_dashboard.generate_dashboard(plan_root)
        # render_standalone_html builds its render state as parameters rather
        # than module globals, so build the same whole-tree state here to
        # reproduce its fragment map.
        state = plan_dashboard.WorktreeState(
            wt_id="", plan_root=plan_root,
            project_root=str(plan_root.resolve().parent),
            root_task=plan_dashboard.walk_plan(plan_root),
        )
        fragments = plan_dashboard._build_standalone_fragments(state)

        with TestClient(plan_dashboard.app) as c:
            assert fragments["/nav"] == c.get("/nav").text
            assert fragments["/node/01-first"] == c.get("/node/01-first").text

    def test_standalone_embeds_root_node_body(self, plan_with_branches):
        """The root's OWN /node/ body must be embedded, not just descendants'.

        collect_all_tasks excludes the root, so without including it the root
        card fetches a missing /node/ fragment and renders "Could not load this
        task" — and a leaf-only subtree export (a re-based root with no children)
        embeds no node body at all.
        """
        plan_dashboard.PLAN_ROOT = plan_with_branches

        # Whole tree: the root's /node/ (empty path) fragment is embedded.
        whole = plan_dashboard.render_standalone_html(plan_with_branches, root=None)
        assert '"/node/"' in whole

        # Leaf subtree: the re-based root has the empty path; its body must be
        # present and reachable (the exact case that rendered "Could not load").
        leaf = plan_dashboard.render_standalone_html(
            plan_with_branches, root="01-data-prep/02-merge"
        )
        assert '"/node/"' in leaf
        assert "Merge Data" in leaf

    def test_subtree_export_scopes_paths_to_subtree(self, plan_with_branches):
        """A --root export re-bases every embedded task path so the subtree node
        is the root: paths are relative to it and out-of-subtree siblings are
        absent."""
        out = plan_with_branches / "sub.html"
        plan_dashboard.generate_dashboard(
            plan_with_branches, out, root="01-data-prep"
        )
        html = out.read_text("utf-8")
        m = re.search(r"var ALL_TASK_PATHS = (\[.*?\]);", html)
        assert m is not None
        paths = json.loads(m.group(1))
        # Re-based: the subtree's children appear under their relative paths.
        assert "01-load" in paths
        assert "02-merge" in paths
        # The full tree path of the subtree root is gone (re-based to "").
        assert not any(p.startswith("01-data-prep") for p in paths)
        # The out-of-subtree sibling never enters the embedded path set.
        assert "02-estimation" not in paths

    def test_subtree_export_fragments_cover_only_subtree(self, plan_with_branches):
        """The pre-rendered fragment map covers exactly the subtree, keyed by
        re-based paths, with no whole-tree-only fragments leaking in."""
        out = plan_with_branches / "sub.html"
        plan_dashboard.generate_dashboard(
            plan_with_branches, out, root="01-data-prep"
        )
        html = out.read_text("utf-8")
        assert '"/node/01-load"' in html
        assert '"/node/02-merge"' in html
        # Out-of-subtree node fragment must not be embedded.
        assert '"/node/02-estimation"' not in html
        # No un-rebased full-path fragment keys survive.
        assert '/node/01-data-prep/' not in html

    def test_subtree_export_is_offline_clean(self, plan_with_branches):
        """The subtree export inherits the standalone offline-clean property:
        embedded data, no SSE/worktree controls. (The inlined htmx SSE
        extension is inert without a `sse-connect`/`hx-ext="sse"` element —
        see test_generate_has_no_live_server_calls.)"""
        out = plan_with_branches / "sub.html"
        plan_dashboard.generate_dashboard(
            plan_with_branches, out, root="01-data-prep"
        )
        html = out.read_text("utf-8")
        assert "window.STANDALONE = true" in html
        assert "STANDALONE_FRAGMENTS =" in html
        assert "sse-connect=" not in html
        assert 'hx-ext="sse"' not in html
        assert 'id="worktree-selector"' not in html
        assert 'id="sse-full-reload"' not in html

    def test_subtree_export_unknown_root_raises(self, plan_with_branches):
        with pytest.raises(KeyError):
            plan_dashboard.generate_dashboard(
                plan_with_branches, plan_with_branches / "x.html", root="no/such"
            )

    def test_whole_tree_export_unchanged_by_root_param(self, plan_root):
        """generate_dashboard(root=None) is byte-identical to the bare call —
        adding the subtree-scoping branch did not perturb the whole-tree path."""
        output_dir = plan_root.parent / "exports"
        output_dir.mkdir()
        a = plan_dashboard.generate_dashboard(plan_root, output_dir / "a.html")
        b = plan_dashboard.generate_dashboard(
            plan_root, output_dir / "b.html", root=None
        )
        assert a.read_text("utf-8") == b.read_text("utf-8")


class TestDashboardArtifactWorkflow:
    def test_sanitize_artifact_slug_matches_workflow_contract(self):
        assert dashboard_artifact_workflow.sanitize_artifact_slug("Feature/Foo Bar") == "feature-foo-bar"
        assert dashboard_artifact_workflow.sanitize_artifact_slug("analysis/task_tree.v2") == "analysis-task_tree.v2"
        assert dashboard_artifact_workflow.sanitize_artifact_slug("!!!") == "ref"

    def test_artifact_name_for_ref_uses_branch_stable_prefix(self):
        assert (
            dashboard_artifact_workflow.artifact_name_for_ref("Plan/GitHub Dashboard")
            == "superra-dashboard-plan-github-dashboard-e5f9ea141877"
        )

    def test_artifact_name_resists_slug_collisions(self):
        slash = dashboard_artifact_workflow.artifact_name_for_ref("feature/foo")
        hyphen = dashboard_artifact_workflow.artifact_name_for_ref("feature-foo")
        assert slash.startswith("superra-dashboard-feature-foo-")
        assert hyphen.startswith("superra-dashboard-feature-foo-")
        assert slash != hyphen

    def test_generated_workflow_preserves_schema_and_step_order(self):
        workflow = dashboard_artifact_workflow.render_workflow(
            dashboard_artifact_workflow.WorkflowConfig(
                branch_patterns=("main", "feature/**"),
            )
        )
        lines = workflow.splitlines()

        on_idx = lines.index("on:")
        push_idx = lines.index("  push:")
        branches_idx = lines.index("    branches:")
        dispatch_idx = lines.index("  workflow_dispatch:")
        permissions_idx = lines.index("permissions:")
        assert on_idx < push_idx < branches_idx < dispatch_idx < permissions_idx
        assert lines[permissions_idx + 1:permissions_idx + 3] == [
            "  contents: read",
            "  actions: write",
        ]
        assert branches_idx < lines.index('      - "main"') < dispatch_idx
        assert branches_idx < lines.index('      - "feature/**"') < dispatch_idx
        assert workflow.index("actions/github-script@v7") < workflow.index(
            "actions/upload-artifact@v4"
        )

    def test_install_workflow_creates_default_managed_file(self, tmp_path):
        result = dashboard_artifact_workflow.install_workflow(
            tmp_path,
            preview_ref="feature/foo",
        )
        assert result.created is True
        assert result.path == tmp_path / ".github/workflows/superra-dashboard-artifact.yml"
        content = result.path.read_text(encoding="utf-8")
        assert dashboard_artifact_workflow.MANAGED_MARKER in content
        assert result.artifact_name_preview.startswith("superra-dashboard-feature-foo-")

    def test_install_workflow_is_idempotent_for_managed_file(self, tmp_path):
        first = dashboard_artifact_workflow.install_workflow(tmp_path)
        second = dashboard_artifact_workflow.install_workflow(tmp_path)
        assert first.created is True
        assert second.created is False
        assert first.path.read_text(encoding="utf-8") == second.path.read_text(encoding="utf-8")

    def test_install_workflow_refuses_unmanaged_overwrite(self, tmp_path):
        target = tmp_path / ".github/workflows/superra-dashboard-artifact.yml"
        target.parent.mkdir(parents=True)
        target.write_text("name: existing\n", encoding="utf-8")
        with pytest.raises(FileExistsError):
            dashboard_artifact_workflow.install_workflow(tmp_path)

    def test_install_workflow_force_overwrites_unmanaged_file(self, tmp_path):
        target = tmp_path / ".github/workflows/custom.yml"
        target.parent.mkdir(parents=True)
        target.write_text("name: existing\n", encoding="utf-8")
        result = dashboard_artifact_workflow.install_workflow(
            tmp_path,
            workflow_path=".github/workflows/custom.yml",
            force=True,
        )
        assert result.created is False
        assert dashboard_artifact_workflow.MANAGED_MARKER in target.read_text(encoding="utf-8")

    def test_cli_dashboard_artifact_setup_writes_configured_workflow(self, tmp_path):
        cli.main([
            "dashboard",
            "artifact",
            "setup",
            "--repo-root",
            str(tmp_path),
            "--workflow-path",
            ".github/workflows/custom.yml",
            "--task-root",
            "customRA",
            "--output",
            "build/dashboard.html",
            "--artifact-prefix",
            "custom-dashboard",
            "--retention-days",
            "5",
            "--branch",
            "main",
            "--branch",
            "analysis/**",
            "--skip-missing-task-root",
            "--preview-ref",
            "Feature/Foo",
        ])
        target = tmp_path / ".github/workflows/custom.yml"
        content = target.read_text(encoding="utf-8")
        assert '--root "customRA"' in content
        assert '--output "build/dashboard.html"' in content
        assert "custom-dashboard-$slug-$ref_hash" in content
        assert "retention-days: 5" in content
        assert '      - "main"' in content
        assert '      - "analysis/**"' in content

    def test_cli_dashboard_artifact_setup_reports_guard_errors(self, tmp_path):
        with pytest.raises(SystemExit) as excinfo:
            cli.main([
                "dashboard",
                "artifact",
                "setup",
                "--repo-root",
                str(tmp_path),
                "--workflow-path",
                "../escape.yml",
            ])
        assert excinfo.value.code == 1

    def test_dashboard_export_payload_path_from_minimal_tree(self, tmp_path):
        repo = tmp_path / "repo"
        task_root = repo / "superRA"
        task_root.mkdir(parents=True)
        _write_task_md(task_root / "task.md", "Artifact Smoke", "not-started", objective="Smoke tree.")
        output = repo / ".superra-dashboard" / "dashboard.html"
        output.parent.mkdir(parents=True)
        cli.main([
            "dashboard",
            "export",
            "--root",
            str(task_root),
            "--output",
            str(output),
        ])
        html = output.read_text(encoding="utf-8")
        assert "Artifact Smoke" in html
        assert "window.STANDALONE = true" in html


class TestStandaloneSelfContained:
    """The standalone export embeds figures (base64 data URIs) and inlines the
    vendored render libraries (markdown-it/texmath/KaTeX + woff2 fonts) so a
    moved/offline single file renders figures and math with no CDN fetch.

    These committed assertions are SOURCE-PRESENCE checks (the data URIs, inline
    script/style bodies, and CDN-tag absence are in the output string). The
    behavioral proof — that a browser actually decodes the figure and renders the
    KaTeX DOM from a file:// open with the network blocked — is a separate
    headless-Chromium check, recorded in the task's Results (not committed here,
    since there is no browser harness in this suite).
    """

    @pytest.fixture
    def fig_math_plan(self, tmp_path):
        """A two-task plan: a root and one child whose body has a relative figure
        and a `$...$` math expression — the minimum to exercise both embeddings."""
        root = tmp_path / "superRA"
        root.mkdir()
        _write_task_md(root / "task.md", "Embed Project", "not-started",
                       objective="Root overview.")
        child = root / "01-figmath"
        child.mkdir()
        _write_tiny_png(child / "attachments" / "demo.png")
        _write_task_md(
            child / "task.md", "Figure and Math", "not-started",
            objective="Math $e^{i\\pi}+1=0$ and a figure.\n\n"
                      "![red square](attachments/demo.png)",
        )
        return root

    def test_figure_embedded_as_data_uri(self, fig_math_plan):
        """A relative figure in a task body is base64-embedded under the exact
        client key, and its data URI carries the correct PNG MIME."""
        out = fig_math_plan / "export.html"
        plan_dashboard.generate_dashboard(
            fig_math_plan, out, root="01-figmath"
        )
        html = out.read_text("utf-8")
        # The map var is present and contains a PNG data URI for the figure.
        assert "var STANDALONE_IMAGES =" in html
        assert "data:image/png;base64," in html
        # Re-based root key: the child becomes the root (path ""), so the figure
        # key is the bare src, not a task-path-prefixed one.
        assert "attachments/demo.png" in html

    def test_image_map_keys_and_mime(self, fig_math_plan):
        """_build_standalone_images keys by the client-computed string and picks
        MIME by extension; the bytes round-trip through the data URI."""
        import base64

        full = plan_dashboard.walk_plan(fig_math_plan)
        # Whole-tree (un-rebased) tree: the child keeps its real path "01-figmath",
        # so the key is "01-figmath/attachments/demo.png".
        images = plan_dashboard._build_standalone_images(full)
        key = "01-figmath/attachments/demo.png"
        assert key in images
        assert images[key].startswith("data:image/png;base64,")
        # Decoding the data URI yields a valid PNG (magic bytes).
        b64 = images[key].split(",", 1)[1]
        assert base64.b64decode(b64).startswith(b"\x89PNG\r\n\x1a\n")

    def test_image_map_skips_remote_and_absolute(self, tmp_path):
        """http(s)/absolute/data srcs are never embedded; only resolvable
        relative figures are."""
        root = tmp_path / "superRA"
        root.mkdir()
        _write_task_md(root / "task.md", "Root", "not-started")
        child = root / "01-mixed"
        child.mkdir()
        _write_tiny_png(child / "local.png")
        _write_task_md(
            child / "task.md", "Mixed", "not-started",
            objective="![a](local.png) ![b](https://x/y.png) "
                      "![c](/abs.png) ![d](data:image/png;base64,AAAA)",
        )
        images = plan_dashboard._build_standalone_images(
            plan_dashboard.walk_plan(root)
        )
        assert "01-mixed/local.png" in images
        assert not any("https://x/y.png" in k for k in images)
        assert not any(k.endswith("/abs.png") for k in images)
        assert "01-mixed/data:image/png;base64,AAAA" not in images

    def test_image_map_handles_html_img_tag(self, tmp_path):
        """`<img src=...>` references are embedded the same as `![alt](src)`."""
        root = tmp_path / "superRA"
        root.mkdir()
        _write_task_md(root / "task.md", "Root", "not-started")
        child = root / "01-html"
        child.mkdir()
        _write_tiny_png(child / "pic.png")
        _write_task_md(
            child / "task.md", "Html", "not-started",
            objective='An image: <img src="pic.png" alt="p">',
        )
        images = plan_dashboard._build_standalone_images(
            plan_dashboard.walk_plan(root)
        )
        assert "01-html/pic.png" in images

    def test_standalone_inlines_render_libraries(self, fig_math_plan):
        """Standalone output inlines the vendored markdown-it/texmath/KaTeX/htmx/sse
        JS and the font-inlined KaTeX CSS — and drops the CDN tags for all of
        them (every render library is offline-functional)."""
        out = fig_math_plan / "export.html"
        plan_dashboard.generate_dashboard(fig_math_plan, out, root="01-figmath")
        html = out.read_text("utf-8")
        # Inline library bodies present (version banner / global from each lib).
        assert "markdown-it 14.2.0" in html
        assert "katex" in html.lower()
        assert 'version:"2.0.10"' in html  # htmx
        assert "Server Sent Events Extension" in html  # sse.js
        # KaTeX @font-face rewritten to a base64 woff2 data URI (inlined fonts).
        assert "data:font/woff2;base64," in html
        # No render-library CDN tag survives in standalone.
        assert "cdn.jsdelivr.net/npm/markdown-it@" not in html
        assert "cdn.jsdelivr.net/npm/katex@" not in html
        assert "cdn.jsdelivr.net/npm/markdown-it-texmath@" not in html
        assert "cdn.jsdelivr.net/npm/htmx" not in html
        # Google Fonts is the one CDN tag left (allowed by scope).
        assert "fonts.googleapis.com" in html
        assert 'display=swap" rel="stylesheet">' in html  # the export keeps the blocking link

    def test_img_loop_consults_standalone_images_first(self):
        """The client img[src] loop looks up STANDALONE_IMAGES before its
        relative-path fallback (guards the lookup against removal)."""
        src = BASE_HTML
        assert "STANDALONE_IMAGES.hasOwnProperty(key)" in src

    def test_inline_katex_css_uses_woff2_only(self):
        """The CSS font-inlining rewrites every @font-face to one base64 woff2
        data URI and emits no remaining url(fonts/...woff2) reference."""
        assets = plan_dashboard._build_standalone_assets()
        css = assets["katex_css"]
        assert "data:font/woff2;base64," in css
        # Every original url(fonts/KaTeX_*.woff2) is replaced by a data URI.
        assert "url(fonts/KaTeX_" not in css
        # All 20 KaTeX font faces are inlined.
        assert css.count("data:font/woff2;base64,") == 20

    def test_vendor_files_present(self):
        """The vendored render libraries and the full woff2 font set exist so the
        export build is hermetic (no fetch-at-build)."""
        vendor = SCRIPTS_DIR / "vendor"
        for name in ("markdown-it.min.js", "katex.min.js",
                     "katex.min.css", "texmath.min.js", "htmx.min.js",
                     "sse.js", "README.md"):
            assert (vendor / name).exists(), f"missing vendored {name}"
        woff2 = list((vendor / "fonts").glob("KaTeX_*.woff2"))
        assert len(woff2) == 20, f"expected 20 woff2 fonts, found {len(woff2)}"


# ---------------------------------------------------------------------------
# Dual-use dashboard features: doc-mode, code highlighting, client search
# ---------------------------------------------------------------------------


def _docs_plan(tmp_path):
    """A two-node plan: a root landing page and one child doc page, each with a
    fenced code block — the minimum to exercise doc-mode, highlighting, and
    search over titles + body text."""
    root = tmp_path / "superRA"
    root.mkdir()
    _write_task_md(
        root / "task.md", "Quickstart Home", "not-started",
        objective="Welcome to the docs about panel regressions.",
    )
    child = root / "01-merge-guide"
    child.mkdir()
    _write_task_md(
        child / "task.md", "Merging Datasets", "approved",
        objective="How to merge CRSP and Compustat with a left join.\n\n"
                  "```python\ndf.merge(other, how='left')\n```\n\n"
                  "```julia\nf(x) = x^2\n```",
    )
    return root


def _docs_client(plan_root):
    """A TestClient serving *plan_root* — mirrors the `client` fixture setup so
    doc-mode/highlight/search tests can serve the docs plan directly."""
    from starlette.testclient import TestClient

    plan_dashboard.PLAN_ROOT = plan_root
    plan_dashboard._jinja_env = None
    plan_dashboard.rebuild_tree()
    return TestClient(plan_dashboard.app, raise_server_exceptions=True)


class TestDocMode:
    """Opt-in doc-mode renders the tree as documentation: task-workflow chrome is
    suppressed, while a default (no-flag) export stays unchanged."""

    def test_doc_mode_sets_attribute_and_flag(self, tmp_path):
        """--doc-mode marks <html data-doc-mode> and sets window.DOC_MODE true."""
        plan = _docs_plan(tmp_path)
        out = plan / "doc.html"
        plan_dashboard.generate_dashboard(plan, out, doc_mode=True)
        html = out.read_text("utf-8")
        assert 'data-doc-mode="true"' in html
        assert "window.DOC_MODE = true" in html

    def test_default_export_is_not_doc_mode(self, tmp_path):
        """Without the flag the export carries no doc-mode attribute and the flag
        is false — the default dashboard is unchanged."""
        plan = _docs_plan(tmp_path)
        out = plan / "default.html"
        plan_dashboard.generate_dashboard(plan, out)
        html = out.read_text("utf-8")
        assert 'data-doc-mode="true"' not in html
        assert "window.DOC_MODE = false" in html

    def test_doc_mode_suppresses_chrome_via_css(self, tmp_path):
        """Doc-mode output carries the chrome-suppression rules keyed off
        html[data-doc-mode] (badges, progress, summary bar, kanban toggle, DAG)."""
        plan = _docs_plan(tmp_path)
        out = plan / "doc.html"
        plan_dashboard.generate_dashboard(plan, out, doc_mode=True)
        html = out.read_text("utf-8")
        for selector in (
            "html[data-doc-mode] .badge",
            "html[data-doc-mode] #summary-bar",
            "html[data-doc-mode] #task-subtasks",
        ):
            assert selector in html, f"missing doc-mode rule: {selector}"

    def test_active_node_badge_gated_on_doc_mode(self):
        """The one JS-built status badge (active-node head) is gated on
        !window.DOC_MODE so it never renders in doc-mode."""
        src = BASE_HTML
        assert "(status && !window.DOC_MODE)" in src

    def test_doc_mode_default_off_in_render(self, tmp_path):
        """generate_dashboard defaults doc_mode off (explicit-opt-in invariant)."""
        plan = _docs_plan(tmp_path)
        out = plan / "default.html"
        plan_dashboard.generate_dashboard(plan, out)
        assert 'data-doc-mode' not in out.read_text("utf-8").split("\n")[1]

    def test_serve_index_carries_doc_mode_flag(self, tmp_path, monkeypatch):
        """The live index route honors the module DOC_MODE flag set by
        `serve --doc-mode`."""
        plan = _docs_plan(tmp_path)
        monkeypatch.setattr(plan_dashboard, "DOC_MODE", True)
        with _docs_client(plan) as client:
            html = client.get("/").text
        assert 'data-doc-mode="true"' in html
        assert "window.DOC_MODE = true" in html

    def test_serve_index_default_not_doc_mode(self, tmp_path, monkeypatch):
        """With DOC_MODE off (default) the served page carries no doc-mode."""
        plan = _docs_plan(tmp_path)
        monkeypatch.setattr(plan_dashboard, "DOC_MODE", False)
        with _docs_client(plan) as client:
            html = client.get("/").text
        assert 'data-doc-mode="true"' not in html
        assert "window.DOC_MODE = false" in html

    def test_cli_generate_doc_mode_flag(self, tmp_path):
        """`generate --doc-mode` reaches generate_dashboard."""
        plan = _docs_plan(tmp_path)
        out = plan / "cli-doc.html"
        plan_dashboard.main(
            ["generate", "--plan-root", str(plan), "--output", str(out), "--doc-mode"]
        )
        assert 'data-doc-mode="true"' in out.read_text("utf-8")

    def test_cli_dashboard_export_doc_mode_forwards(self, tmp_path, monkeypatch):
        """`cli dashboard export --doc-mode` forwards --doc-mode to generate."""
        plan = _docs_plan(tmp_path)
        out = plan / "cli-exp.html"
        captured = {}

        def fake_main(argv):
            captured["argv"] = argv

        monkeypatch.setattr(cli, "_module_main", lambda mod, argv: fake_main(argv))
        cli.main([
            "dashboard", "--root", str(plan), "export",
            "--output", str(out), "--doc-mode",
        ])
        assert "--doc-mode" in captured["argv"]

    def test_cli_dashboard_export_doc_mode_before_subcommand(self, tmp_path, monkeypatch):
        """--doc-mode also works placed before the `export` subcommand."""
        plan = _docs_plan(tmp_path)
        captured = {}
        monkeypatch.setattr(cli, "_module_main",
                            lambda mod, argv: captured.__setitem__("argv", argv))
        cli.main(["dashboard", "--root", str(plan), "--doc-mode", "export"])
        assert "--doc-mode" in captured["argv"]

    def test_doc_local_links_embedded(self, tmp_path):
        """--doc-local-link basenames land in the embedded DOC_LOCAL_LINKS so the
        client leaves those sibling-artifact links relative; default is empty."""
        plan = _docs_plan(tmp_path)
        out = plan / "doc.html"
        plan_dashboard.generate_dashboard(
            plan, out, doc_mode=True,
            doc_local_links=["demo-tree.html", "superra-dev-tree.html"],
        )
        html = out.read_text("utf-8")
        assert ('var DOC_LOCAL_LINKS = ["demo-tree.html", "superra-dev-tree.html"];'
                in html)

    def test_doc_local_links_default_empty(self, tmp_path):
        """Without --doc-local-link the embedded list is empty (no regression)."""
        plan = _docs_plan(tmp_path)
        out = plan / "doc.html"
        plan_dashboard.generate_dashboard(plan, out, doc_mode=True)
        assert "var DOC_LOCAL_LINKS = [];" in out.read_text("utf-8")

    def test_cli_generate_doc_local_link_repeatable(self, tmp_path):
        """`generate --doc-local-link` is repeatable and reaches the export."""
        plan = _docs_plan(tmp_path)
        out = plan / "cli-doc.html"
        plan_dashboard.main([
            "generate", "--plan-root", str(plan), "--output", str(out),
            "--doc-mode",
            "--doc-local-link", "demo-tree.html",
            "--doc-local-link", "superra-dev-tree.html",
        ])
        assert ('var DOC_LOCAL_LINKS = ["demo-tree.html", "superra-dev-tree.html"];'
                in out.read_text("utf-8"))

    def test_cli_dashboard_export_doc_local_link_forwards(self, tmp_path, monkeypatch):
        """`cli dashboard export --doc-local-link` forwards each to generate."""
        plan = _docs_plan(tmp_path)
        captured = {}
        monkeypatch.setattr(cli, "_module_main",
                            lambda mod, argv: captured.__setitem__("argv", argv))
        cli.main([
            "dashboard", "--root", str(plan), "export", "--doc-mode",
            "--doc-local-link", "demo-tree.html",
            "--doc-local-link", "superra-dev-tree.html",
        ])
        argv = captured["argv"]
        assert argv.count("--doc-local-link") == 2
        assert "demo-tree.html" in argv and "superra-dev-tree.html" in argv

    @pytest.mark.skipif(_NODE is None, reason="node not available")
    def test_doc_mode_link_rewrite_behavioral(self):
        """Run renderMarkdown under node and assert the doc-mode link branch:
        a repo-relative authority link resolves repo-root-relative against the
        blob base (not against the doc node dir), a sibling-export link stays a
        plain relative href, and with doc-mode off the link is task-relative."""
        defs = _extract_js_defs([
            "encodeRepoPath",
            "repoFileHref",
            "isRelativeResource",
            "resolveInternalTaskPath",
            "artifactDirectory",
            "resolveArtifactRelativePath",
            "isHtmlArtifactPath",
            "attachmentHash",
            "renderMarkdown",
        ])
        shim = r"""
var md = { render: function (text) {
  var out = text;
  out = out.replace(/\[([^\]]*)\]\(([^)]+)\)/g,
    function (_, t, h) { return '<a href="' + h + '">' + t + '</a>'; });
  return out;
} };
function makeEl(tag) {
  return {
    tagName: tag.toUpperCase(), _as: [],
    set innerHTML(html) {
      var self = this; this._as = [];
      var am; var are = /<a[^>]*\bhref="([^"]*)"[^>]*>/g;
      while ((am = are.exec(html))) {
        (function (val) {
          var attrs = { href: val };
          self._as.push({
            _attrs: attrs,
            getAttribute: function (n) { return attrs[n] != null ? attrs[n] : null; },
            setAttribute: function (n, v) { attrs[n] = v; },
            removeAttribute: function (n) { delete attrs[n]; },
            classList: { add: function () {} },
          });
        })(am[1]);
      }
    },
    get innerHTML() {
      var out = '';
      for (var i = 0; i < this._as.length; i++) {
        out += '<a href="' + (this._as[i]._attrs.href || '') + '"></a>';
      }
      return out;
    },
    querySelectorAll: function (sel) {
      if (sel === 'a[href]') return this._as;
      return [];
    },
  };
}
var document = { createElement: function (t) { return makeEl(t); } };
// Pass-through DOMPurify: renderMarkdown sanitizes before DOM insertion, but
// this link-rewrite branch runs after sanitization, so the stub keeps the
// rewrite logic real (see _RENDER_MD_SHIM for the same rationale).
var DOMPurify = { sanitize: function (html) { return html; } };
"""

        def run(body, task_path, doc_mode, local_links):
            harness = (
                shim
                + "var window = { STANDALONE: false, DOC_MODE: "
                + ("true" if doc_mode else "false") + " };\n"
                + "var RESOLVED_ROOT = '/abs/docs/site';\n"
                + "var ROOT_PREFIX = 'site';\n"
                + "var REPO_ROOT_PREFIX = 'site';\n"
                + "var REPO_FILE_BASE = 'https://gh/owner/repo/blob/sha';\n"
                + "var DOC_LOCAL_LINKS = " + json.dumps(local_links) + ";\n"
                + "var TASK_PATHS = {};\n"
                + defs + "\n"
                + "var out = renderMarkdown(" + json.dumps(body) + ", null, "
                + json.dumps(task_path) + ");\n"
                + "var m = out.match(/href=\"([^\"]*)\"/);\n"
                + "console.log(JSON.stringify({href: m ? m[1] : null}));\n"
            )
            proc = subprocess.run(
                [_NODE, "-e", harness], capture_output=True, text=True, timeout=20
            )
            assert proc.returncode == 0, proc.stderr
            return json.loads(proc.stdout.strip().splitlines()[-1])["href"]

        # Authority link on a deep doc page -> repo-root-relative blob URL.
        href = run("[superplan](skills/superplan/SKILL.md)",
                   "03-concepts/01-the-workflow", True,
                   ["demo-tree.html"])
        assert href == "https://gh/owner/repo/blob/sha/skills/superplan/SKILL.md"

        # Sibling-export link stays a plain relative href (build artifact).
        href = run("[demo](demo-tree.html)", "06-showcase", True,
                   ["demo-tree.html", "superra-dev-tree.html"])
        assert href == "demo-tree.html"

        # Doc-mode off: the same href is task-relative (no rebasing change).
        href = run("[fig](skills/superplan/SKILL.md)",
                   "03-concepts/01-the-workflow", False, [])
        assert href == (
            "https://gh/owner/repo/blob/sha/"
            "site/03-concepts/01-the-workflow/skills/superplan/SKILL.md"
        )


class TestCodeHighlighting:
    """Fenced code blocks render with highlight.js, wired into the markdown-it
    path and inlined in the standalone export with theme-aware token colors."""

    def test_markdown_it_wired_with_highlight(self):
        """markdown-it is constructed with the highlightFence highlighter."""
        src = BASE_HTML
        assert "highlight: highlightFence" in src
        assert "function highlightFence" in src

    def test_unknown_language_falls_through(self):
        """highlightFence returns '' for an unknown/absent language so markdown-it
        keeps its default (plain) rendering — no regression for untagged code."""
        src = BASE_HTML
        # Guard the gate that only highlights a registered language.
        assert "hljs.getLanguage(lang)" in src

    def test_standalone_inlines_highlight_js(self, tmp_path):
        """The standalone export inlines the highlight.js bundle + the julia
        language module and drops the highlight.js CDN tags."""
        plan = _docs_plan(tmp_path)
        out = plan / "doc.html"
        plan_dashboard.generate_dashboard(plan, out)
        html = out.read_text("utf-8")
        assert "hljs" in html  # bundle global present inline
        assert "cdn.jsdelivr.net/npm/@highlightjs" not in html

    def test_highlight_assets_built(self):
        """_build_standalone_assets reads the vendored highlight bundle + julia."""
        assets = plan_dashboard._build_standalone_assets()
        assert assets["hljs_js"]
        assert assets["hljs_julia_js"]

    def test_theme_aware_highlight_tokens(self):
        """Highlight token colors are theme tokens (--hl-*) defined in both the
        light root and the dark theme block, so code is readable in both."""
        src = BASE_HTML
        # Defined once in :root (light) and once in [data-theme="dark"].
        assert src.count("--hl-keyword:") == 2
        assert ".rendered-md .hljs-keyword" in src

    def test_vendor_highlight_files_present(self):
        """The highlight.js bundle and the julia language module are vendored."""
        vendor = SCRIPTS_DIR / "vendor"
        assert (vendor / "highlight.min.js").exists()
        assert (vendor / "languages" / "julia.min.js").exists()

    def test_served_page_loads_highlight_locally(self, tmp_path):
        """Server mode loads highlight.js from the local /static/ route, not a
        CDN (mirrors the markdown-it/katex/htmx local routes)."""
        plan = _docs_plan(tmp_path)
        with _docs_client(plan) as client:
            html = client.get("/").text
        assert '<script src="/static/highlight.min.js"></script>' in html
        assert "cdn.jsdelivr.net/npm/@highlightjs" not in html


class TestRawHtmlSanitization:
    """Agent-authored raw HTML in task markdown renders via markdown-it (html:true)
    and is sanitized through DOMPurify before DOM insertion.

    Like the figure/highlight standalone tests, these committed checks are
    SOURCE-PRESENCE assertions over base.html / the export / the vendored asset.
    The behavioral proof — that a browser passes a styled <div> through with its
    style attribute, neutralizes a hostile <script>/onerror=/javascript: fixture,
    and leaves plain-markdown escaping unchanged — is a headless-Chromium drive
    recorded in the task's Results, since this suite has no browser/JS harness.
    """

    def test_markdownit_html_enabled(self):
        """markdown-it is constructed with html:true so agent-authored HTML in a
        task body is emitted as live HTML rather than escaped text."""
        src = BASE_HTML
        assert "window.markdownit({ html: true," in src
        # The old escape-everything config must be gone (would re-break raw HTML).
        assert "html: false" not in src

    def test_render_result_is_sanitized(self):
        """Every md.render(...) result flows through DOMPurify.sanitize before it
        reaches the DOM, with style/class kept for authored inline styling. The
        single renderMarkdown helper is the only md.render call site, so covering
        it covers task sections, doc pages, and section previews."""
        src = BASE_HTML
        assert (
            "DOMPurify.sanitize(md.render(text), { ADD_ATTR: ['style', 'class'] })"
            in src
        )
        # No raw md.render(...) reaches innerHTML unsanitized: the only call site
        # is the one wrapped above.
        assert src.count("md.render(") == 1

    def test_vendor_purify_present(self):
        """DOMPurify is vendored for the standalone (offline/published) export."""
        assert (SCRIPTS_DIR / "vendor" / "purify.min.js").exists()

    def test_purify_asset_built(self):
        """_build_standalone_assets reads the vendored DOMPurify body."""
        assets = plan_dashboard._build_standalone_assets()
        assert assets["purify_js"]
        assert "DOMPurify" in assets["purify_js"]

    def test_standalone_inlines_purify(self, tmp_path):
        """The standalone export inlines DOMPurify and drops its CDN tag, so a
        published/offline single file sanitizes with no network call."""
        plan = _docs_plan(tmp_path)
        out = plan / "doc.html"
        plan_dashboard.generate_dashboard(plan, out)
        html = out.read_text("utf-8")
        assert "DOMPurify" in html  # inline body present
        assert "cdn.jsdelivr.net/npm/dompurify@" not in html

    def test_served_page_loads_purify_locally(self, tmp_path):
        """Server mode loads DOMPurify from the local /static/ route, not a CDN
        (mirrors the markdown-it/katex/highlight/htmx local routes)."""
        plan = _docs_plan(tmp_path)
        with _docs_client(plan) as client:
            html = client.get("/").text
        assert '<script src="/static/purify.min.js"></script>' in html
        assert "cdn.jsdelivr.net/npm/dompurify@" not in html


class TestServerSideEscaping:
    """Jinja autoescape is the one trust boundary for agent-written task
    content: titles and section previews render as literal text everywhere the
    server embeds them; the text/x-markdown payload stays raw (server-side)
    because it is sanitized client-side by DOMPurify (TestRawHtmlSanitization).

    The fixture plants `<script>`, `<img src=x onerror=...>`, single/double
    quotes, and a standalone ` --> ` line across a root title, a leaf title,
    and a leaf section body.
    """

    # Titles avoid a trailing/leading quote character: the frontmatter parser's
    # `raw.strip("\"'")` unwraps the YAML double-quote delimiters by stripping
    # any quote characters off the edges, so an adversarial quote sitting at
    # the very edge of the value (rather than embedded inside it) would be
    # eaten along with the delimiter — a fixture-authoring pitfall, not part
    # of this task's escaping surface. Quote coverage lives in SECTION_BODY,
    # a raw markdown value with no such unwrapping.
    ROOT_TITLE = "<script>alert(1)</script> it's fine"
    LEAF_TITLE = "<script>alert(2)</script>"
    SECTION_BODY = (
        'Has <img src=x onerror=alert(3)> and quotes: it\'s a "test".\n'
        "\n"
        " --> \n"
        "\n"
        "More text after the breakout line.\n"
    )

    @pytest.fixture
    def adversarial_plan_root(self, tmp_path):
        root = tmp_path / "superRA"
        root.mkdir()
        root.joinpath("task.md").write_text(
            "---\n"
            f'title: "{self.ROOT_TITLE}"\n'
            "status: not-started\n"
            "depends_on: []\n"
            "---\n\n"
            "## Objective\n\nRoot fixture.\n",
            encoding="utf-8",
        )
        leaf = root / "01-adversarial"
        leaf.mkdir()
        leaf.joinpath("task.md").write_text(
            "---\n"
            f'title: "{self.LEAF_TITLE}"\n'
            "status: not-started\n"
            "depends_on: []\n"
            "---\n\n"
            f"## Objective\n\n{self.SECTION_BODY}",
            encoding="utf-8",
        )
        return root

    @pytest.fixture
    def adv_client(self, adversarial_plan_root):
        from starlette.testclient import TestClient

        plan_dashboard.PLAN_ROOT = adversarial_plan_root
        plan_dashboard._jinja_env = None
        plan_dashboard.rebuild_tree()
        with TestClient(plan_dashboard.app, raise_server_exceptions=True) as c:
            yield c

    def test_page_title_and_header_escaped(self, adv_client):
        """The root title reaches <title> and #header-title as literal text."""
        html = adv_client.get("/").text
        assert "<script>alert(1)</script>" not in html
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
        assert "it&#39;s fine" in html

    def test_sidebar_row_escaped(self, adv_client):
        """The leaf title reaches the sidebar nav row as literal text."""
        html = adv_client.get("/nav").text
        assert "<script>alert(2)</script>" not in html
        assert "&lt;script&gt;alert(2)&lt;/script&gt;" in html

    def test_comment_anchor_selectors_use_css_escape(self):
        """A `"` in a `##` header used to throw out of querySelector and abort
        comment loading for the whole task; CSS.escape guards both
        section-name selector sites (grouped anchor match, orphan-section
        lookup)."""
        src = BASE_HTML
        assert 'CSS.escape(c.anchor.section)' in src
        assert 'CSS.escape(secName)' in src

    def test_section_preview_literal_but_markdown_payload_stays_raw(self, adv_client):
        """The section preview shows literal text (escaped); the x-markdown
        payload — read via textContent and sanitized client-side — carries the
        content unescaped, since a <script> element's raw-text content model
        never decodes HTML entities."""
        html = adv_client.get("/node/01-adversarial").text

        preview_match = re.search(
            r'<span class="section-preview">(.*?)</span>', html, re.S
        )
        assert preview_match, "section-preview span not found"
        preview = preview_match.group(1)
        assert "<img" not in preview
        assert "&lt;img" in preview

        payload_match = re.search(
            r'<script type="text/x-markdown">(.*?)</script>', html, re.S
        )
        assert payload_match, "x-markdown payload not found"
        payload = payload_match.group(1)
        assert "<img src=x onerror=alert(3)>" in payload
        assert 'it\'s a "test"' in payload
        assert " --> " in payload

    def test_standalone_export_escapes_titles_and_previews(
        self, adversarial_plan_root, tmp_path
    ):
        """The same escaping holds in a standalone export. The root title
        renders directly (server-escaped as in the live page); per-task nav
        rows and the kanban card are delivered as pre-rendered HTML fragments
        embedded via `| tojson` for client-side swap-in, so their HTML-escaped
        text is additionally JSON-string-encoded (`<` -> `\\u003c` etc.)
        rather than appearing as a literal `&lt;` substring."""
        out = tmp_path / "export.html"
        plan_dashboard.generate_dashboard(adversarial_plan_root, out)
        html = out.read_text("utf-8")

        assert "<script>alert(1)</script>" not in html
        assert "<script>alert(2)</script>" not in html
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html  # <title>, literal

        # Kanban card / sidebar row render the leaf title escaped
        # (the search-index "title" field is a separate, inert JSON payload
        # escaped by the client's escapeHtml at display time, per
        # TestClientSearch — not asserted here).
        escaped_leaf_title = "\\u0026lt;script\\u0026gt;alert(2)\\u0026lt;/script\\u0026gt;"
        assert html.count(escaped_leaf_title) == 1  # nav row

        # The x-markdown payload (client DOMPurify gate) stays raw even inside
        # the JSON-embedded fragment — only JSON-string-encoded, not
        # HTML-escaped.
        assert "\\u003cimg src=x onerror=alert(3)\\u003e" in html
        assert "\\u0026lt;img src=x onerror=alert(3)" in html  # section preview


class TestClientSearch:
    """Full-text search over node titles + body text, navigating to results in
    both the live server and the standalone export."""

    def test_search_index_records_titles_and_body(self, tmp_path):
        """The index has one record per node (root included) carrying path, slug,
        title, and flattened body text."""
        plan = _docs_plan(tmp_path)
        full = plan_dashboard.walk_plan(plan)
        index = plan_dashboard._build_search_index(
            full, plan_dashboard.collect_all_tasks(full)
        )
        by_path = {r["path"]: r for r in index}
        assert "" in by_path and "01-merge-guide" in by_path
        # Title is indexed.
        assert by_path["01-merge-guide"]["title"] == "Merging Datasets"
        # Body prose is indexed (a phrase that is NOT in the title).
        assert "left join" in by_path["01-merge-guide"]["text"].lower()
        # Root body prose is indexed too.
        assert "panel regressions" in by_path[""]["text"].lower()

    def test_search_text_strips_code_and_markdown(self):
        """_search_text drops fenced/inline code and markdown punctuation."""
        text = plan_dashboard._search_text(
            "## Heading\n\nSome **prose** with `inline` code.\n\n"
            "```python\nsecret_token = 1\n```\n"
        )
        assert "prose" in text
        assert "Heading" in text
        # Code content and markdown punctuation are gone.
        assert "secret_token" not in text
        assert "#" not in text and "`" not in text

    def test_search_index_embedded_in_export(self, tmp_path):
        """The standalone export embeds SEARCH_INDEX so search runs offline."""
        plan = _docs_plan(tmp_path)
        out = plan / "doc.html"
        plan_dashboard.generate_dashboard(plan, out)
        html = out.read_text("utf-8")
        assert "var SEARCH_INDEX =" in html
        m = re.search(r"var SEARCH_INDEX = (\[.*?\]);", html, re.DOTALL)
        assert m is not None
        index = json.loads(m.group(1))
        assert any("left join" in r["text"].lower() for r in index)

    def test_search_palette_ui_and_navigation(self):
        """The palette UI, the title+body scorer, and navigation-via-setActive
        are wired (selecting a result routes exactly as a sidebar click)."""
        src = BASE_HTML
        assert 'id="search-palette"' in src
        assert "function runSearch" in src
        assert "function scoreSearchRecord" in src
        # Graph search follows task links through the same router as the reader.
        assert "reproFollowTask(rec.path" in src

    def test_search_keyboard_affordances(self):
        """Keyboard: focus shortcut ('/' or Ctrl/Cmd-K), arrow navigation, Enter
        to open, Escape to dismiss."""
        src = BASE_HTML
        assert "openSearchPalette()" in src
        assert "ArrowDown" in src and "ArrowUp" in src
        assert "event.key === 'Enter'" in src
        assert "event.key === 'Escape'" in src

    def test_search_index_endpoint_returns_index(self, tmp_path):
        """The live /api/search-index endpoint returns the same index shape so
        search reflects current tree state after a full-reload."""
        plan = _docs_plan(tmp_path)
        with _docs_client(plan) as client:
            data = client.get("/api/search-index").json()
        by_path = {r["path"]: r for r in data}
        assert "01-merge-guide" in by_path
        assert "left join" in by_path["01-merge-guide"]["text"].lower()

    def test_page_and_search_share_index_until_edit(self, client, plan_root):
        with patch.object(plan_dashboard, "_search_text", wraps=plan_dashboard._search_text) as flatten:
            page = client.get("/", headers={"Accept-Encoding": "gzip"})
            assert page.headers["content-encoding"] == "gzip"
            before = client.get("/api/search-index", headers={"Accept-Encoding": "gzip;q=0"})
            assert "content-encoding" not in before.headers
            assert flatten.call_count == len(before.json())
            _write_task_md(plan_root / "task.md", "New root", "in-progress", objective="Revised.")
            plan_dashboard.rebuild_task("")
            after = client.get("/api/search-index")
            assert after.headers["content-encoding"] == "gzip"
            assert after.json()[0]["title"] == "New root"
            assert "Revised" in after.json()[0]["text"]
            assert "New root" in client.get("/").text
            assert flatten.call_count == 2 * len(before.json())

    def test_search_index_refreshed_on_reload(self):
        """The client re-fetches /api/search-index on a structural full-reload and
        on a worktree switch so live search stays current."""
        src = BASE_HTML
        assert "function refreshSearchIndex" in src
        assert "refreshSearchIndex()" in src


# ---------------------------------------------------------------------------
# Master-detail server partials and lifecycle tests
# (moved from test_task_tree.py)
# ---------------------------------------------------------------------------

# --- Master-detail server partials (/nav, /nav/{path}, /node/{path}) -------


class TestMasterDetailPartials:
    """Shape checks for the additive master-detail server endpoints."""

    def _deep_plan(self, tmp_path):
        """A plan tree deep enough (>=4 levels) to exercise lazy nav loading."""
        root = tmp_path / "superRA"
        root.mkdir()
        _write_task_md(root / "task.md", "Root", "not-started",
                       objective="Root objective.")
        a = root / "01-a"
        a.mkdir()
        _write_task_md(a / "task.md", "A", "approved",
                       objective="A obj.", results="Found 100 rows")
        b = root / "02-b"
        b.mkdir()
        _write_task_md(b / "task.md", "B", "not-started",
                       depends_on=["01-a"],
                       objective="B obj.")
        x = b / "01-x"
        x.mkdir()
        _write_task_md(x / "task.md", "X", "approved", objective="X obj.")
        y = b / "02-y"
        y.mkdir()
        _write_task_md(y / "task.md", "Y", "not-started",
                       depends_on=["01-x"], objective="Y obj.")
        deep = y / "01-deep"
        deep.mkdir()
        _write_task_md(deep / "task.md", "Deep", "not-started",
                       objective="deep obj.")
        deeper = deep / "01-deeper"
        deeper.mkdir()
        _write_task_md(deeper / "task.md", "Deeper", "not-started",
                       objective="deeper obj.")
        return root

    def _client(self, plan_root):
        pytest.importorskip("httpx")
        from fastapi.testclient import TestClient
        plan_dashboard.PLAN_ROOT = plan_root
        return TestClient(plan_dashboard.app)

    def test_nav_is_body_free(self, tmp_path):
        with self._client(self._deep_plan(tmp_path)) as c:
            r = c.get("/nav")
            assert r.status_code == 200
            # Rows for the whole tree, but no body / section markup.
            assert 'class="task-body"' not in r.text
            assert 'class="section-content"' not in r.text
            assert "data-section=" not in r.text
            # Per-node attributes the rest of the system keys off are intact.
            assert 'id="task-01-a"' in r.text
            assert 'data-path="01-a"' in r.text
            assert 'sse-swap="task:01-a"' in r.text
            assert "badge-approved" in r.text

    def test_nav_lazy_loads_deep_children(self, tmp_path):
        with self._client(self._deep_plan(tmp_path)) as c:
            r = c.get("/nav")
            # Depth >=3 children are not inlined: the depth-3 boundary node
            # renders an EMPTY .task-children container (its child node is
            # absent), which the sidebar's markLazyNodes() flags client-side
            # for lazy load. No server-emitted needsLoad flag is shipped.
            assert "needsLoad" not in r.text
            assert 'id="02-b-02-y-01-deep-children"' in r.text
            assert 'id="task-02-b-02-y-01-deep-01-deeper"' not in r.text

    def test_nav_path_returns_deep_children_body_free(self, tmp_path):
        with self._client(self._deep_plan(tmp_path)) as c:
            r = c.get("/nav/02-b/02-y/01-deep")
            assert r.status_code == 200
            assert 'id="task-02-b-02-y-01-deep-01-deeper"' in r.text
            assert 'class="task-body"' not in r.text

    def test_nav_path_missing_404(self, tmp_path):
        with self._client(self._deep_plan(tmp_path)) as c:
            assert c.get("/nav/does-not-exist").status_code == 404

    def test_node_is_body_only(self, tmp_path):
        with self._client(self._deep_plan(tmp_path)) as c:
            r = c.get("/node/01-a")
            assert r.status_code == 200
            assert 'data-section="Objective"' in r.text
            assert 'data-section="Results"' in r.text
            assert '<script type="text/x-markdown">' in r.text
            # No row, no children container.
            assert 'class="task-row"' not in r.text
            assert 'class="task-children"' not in r.text

    def test_node_has_no_depends_pill(self, tmp_path):
        """Prerequisites read in the reader's Connections, not a body pill."""
        with self._client(self._deep_plan(tmp_path)) as c:
            assert 'class="task-meta"' not in c.get("/node/02-b").text

    def test_node_missing_404(self, tmp_path):
        with self._client(self._deep_plan(tmp_path)) as c:
            assert c.get("/node/does-not-exist").status_code == 404

    def test_existing_routes_unaffected(self, tmp_path):
        with self._client(self._deep_plan(tmp_path)) as c:
            assert c.get("/").status_code == 200


class TestIdleShutdown:
    """Unit tests for the idle-shutdown mechanism (task 01).

    Tests drive the pure decision function and the monitor coroutine with
    sub-second timeouts so no test sleeps for real wall-clock seconds.
    """

    # ------------------------------------------------------------------
    # _should_idle_exit — pure function, no side effects
    # ------------------------------------------------------------------

    def test_should_not_exit_when_connections_present(self):
        assert plan_dashboard._should_idle_exit(3, 999.0, 5.0) is False

    def test_should_not_exit_before_timeout(self):
        assert plan_dashboard._should_idle_exit(0, 4.9, 5.0) is False

    def test_should_exit_exactly_at_timeout(self):
        assert plan_dashboard._should_idle_exit(0, 5.0, 5.0) is True

    def test_should_exit_after_timeout(self):
        assert plan_dashboard._should_idle_exit(0, 10.0, 5.0) is True

    # ------------------------------------------------------------------
    # _open_connection_count — reads _worktree_clients
    # ------------------------------------------------------------------

    def test_connection_count_empty(self):
        saved = plan_dashboard._worktree_clients.copy()
        plan_dashboard._worktree_clients.clear()
        try:
            assert plan_dashboard._open_connection_count() == 0
        finally:
            plan_dashboard._worktree_clients.clear()
            plan_dashboard._worktree_clients.update(saved)

    def test_connection_count_with_clients(self):
        import asyncio

        saved = plan_dashboard._worktree_clients.copy()
        plan_dashboard._worktree_clients.clear()
        try:
            q1: asyncio.Queue[str] = asyncio.Queue()
            q2: asyncio.Queue[str] = asyncio.Queue()
            q3: asyncio.Queue[str] = asyncio.Queue()
            plan_dashboard._worktree_clients["wt-a"] = {q1, q2}
            plan_dashboard._worktree_clients["wt-b"] = {q3}
            assert plan_dashboard._open_connection_count() == 3
        finally:
            plan_dashboard._worktree_clients.clear()
            plan_dashboard._worktree_clients.update(saved)

    # ------------------------------------------------------------------
    # _idle_monitor coroutine — driven with sub-second timeout
    # ------------------------------------------------------------------

    def test_monitor_exits_when_no_clients(self):
        """Monitor sets should_exit after idle timeout with zero connections."""
        import asyncio

        class FakeServer:
            should_exit = False

        saved_clients = plan_dashboard._worktree_clients.copy()
        saved_server = plan_dashboard._server
        plan_dashboard._worktree_clients.clear()

        fake = FakeServer()
        plan_dashboard._server = fake  # type: ignore[assignment]
        try:
            asyncio.run(plan_dashboard._idle_monitor(timeout=0.05, poll=0.01))
        finally:
            plan_dashboard._server = saved_server
            plan_dashboard._worktree_clients.clear()
            plan_dashboard._worktree_clients.update(saved_clients)

        assert fake.should_exit is True

    def test_monitor_does_not_exit_while_clients_present(self):
        """Monitor resets its timer while connections are open and does not fire."""
        import asyncio

        class FakeServer:
            should_exit = False

        saved_clients = plan_dashboard._worktree_clients.copy()
        saved_server = plan_dashboard._server

        q: asyncio.Queue[str] = asyncio.Queue()
        plan_dashboard._worktree_clients.clear()
        plan_dashboard._worktree_clients["wt-a"] = {q}

        fake = FakeServer()
        plan_dashboard._server = fake  # type: ignore[assignment]

        async def _run():
            task = asyncio.create_task(
                plan_dashboard._idle_monitor(timeout=0.05, poll=0.01)
            )
            # Let several poll cycles pass with a client present.
            await asyncio.sleep(0.12)
            assert not fake.should_exit, "should not have exited with a client"
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

        try:
            asyncio.run(_run())
        finally:
            plan_dashboard._server = saved_server
            plan_dashboard._worktree_clients.clear()
            plan_dashboard._worktree_clients.update(saved_clients)

    def test_monitor_exits_after_last_client_leaves(self):
        """Timer starts (or restarts) once the last client disconnects."""
        import asyncio

        class FakeServer:
            should_exit = False

        saved_clients = plan_dashboard._worktree_clients.copy()
        saved_server = plan_dashboard._server

        q: asyncio.Queue[str] = asyncio.Queue()
        plan_dashboard._worktree_clients.clear()
        plan_dashboard._worktree_clients["wt-a"] = {q}

        fake = FakeServer()
        plan_dashboard._server = fake  # type: ignore[assignment]

        async def _run():
            task = asyncio.create_task(
                plan_dashboard._idle_monitor(timeout=0.05, poll=0.01)
            )
            # Remove the client mid-run; monitor should now count down.
            await asyncio.sleep(0.02)
            plan_dashboard._worktree_clients.clear()
            # Wait for idle window to complete.
            await asyncio.sleep(0.12)
            await task  # monitor coroutine should have returned normally

        try:
            asyncio.run(_run())
        finally:
            plan_dashboard._server = saved_server
            plan_dashboard._worktree_clients.clear()
            plan_dashboard._worktree_clients.update(saved_clients)

        assert fake.should_exit is True


class TestIdleShutdownLifespan:
    """Drive the real serve()/lifespan/SSE path with a sub-second idle timeout.

    These lock in the linchpin behavior the task-01 unit tests verify in
    isolation: the actual ``uvicorn.Server`` self-exits while idle, stays up
    while a client is connected, and the periodic heartbeat prunes a dead SSE
    connection from the open-connection count.
    """

    def _free_port(self):
        import socket as _socket

        s = _socket.socket(_socket.AF_INET, _socket.SOCK_STREAM)
        s.bind(("localhost", 0))
        port = s.getsockname()[1]
        s.close()
        return port

    def test_server_self_exits_when_idle(self, tmp_path):
        """A real serve() with a sub-second IDLE_TIMEOUT and no clients exits."""
        pytest.importorskip("uvicorn")
        import threading

        plan_root = _serve_plan(tmp_path)
        plan_dashboard.PLAN_ROOT = plan_root
        port = self._free_port()

        saved_timeout = plan_dashboard.IDLE_TIMEOUT
        saved_hb = plan_dashboard.HEARTBEAT_INTERVAL
        plan_dashboard.IDLE_TIMEOUT = 0.3
        plan_dashboard.HEARTBEAT_INTERVAL = 0.1
        t = threading.Thread(target=plan_dashboard.serve, args=(port,), daemon=True)
        try:
            t.start()
            # Server must come up, then self-exit within the idle window.
            assert plan_dashboard._wait_for_bind(port, timeout=5.0)
            t.join(timeout=5.0)
            assert not t.is_alive(), "server did not self-exit while idle"
            assert not plan_dashboard._port_serving(port)
        finally:
            plan_dashboard.IDLE_TIMEOUT = saved_timeout
            plan_dashboard.HEARTBEAT_INTERVAL = saved_hb
            if plan_dashboard._server is not None:
                plan_dashboard._server.should_exit = True
            t.join(timeout=5.0)

    def test_server_stays_up_while_client_connected(self, tmp_path):
        """An open /events client holds the server past several idle windows."""
        pytest.importorskip("uvicorn")
        pytest.importorskip("httpx")
        import threading

        import httpx

        plan_root = _serve_plan(tmp_path)
        plan_dashboard.PLAN_ROOT = plan_root
        port = self._free_port()
        url = f"http://localhost:{port}"

        saved_timeout = plan_dashboard.IDLE_TIMEOUT
        saved_hb = plan_dashboard.HEARTBEAT_INTERVAL
        plan_dashboard.IDLE_TIMEOUT = 0.3
        plan_dashboard.HEARTBEAT_INTERVAL = 0.1
        t = threading.Thread(target=plan_dashboard.serve, args=(port,), daemon=True)
        try:
            t.start()
            assert plan_dashboard._wait_for_bind(port, timeout=5.0)

            # Hold an SSE connection open across multiple idle windows.
            with httpx.Client(timeout=5.0) as client:
                with client.stream("GET", f"{url}/events") as resp:
                    assert resp.status_code == 200
                    it = resp.iter_lines()
                    next(it)  # initial heartbeat — connection established
                    time.sleep(1.0)  # >3 idle windows
                    assert t.is_alive(), "server exited while a client was connected"
                    assert plan_dashboard._port_serving(port)

            # Client gone — server now self-exits within an idle window.
            t.join(timeout=5.0)
            assert not t.is_alive(), "server did not exit after client left"
        finally:
            plan_dashboard.IDLE_TIMEOUT = saved_timeout
            plan_dashboard.HEARTBEAT_INTERVAL = saved_hb
            if plan_dashboard._server is not None:
                plan_dashboard._server.should_exit = True
            t.join(timeout=5.0)

    def test_heartbeat_prunes_dead_connection(self, tmp_path):
        """A dropped SSE connection is removed from the count after a heartbeat.

        Opens a streaming /events request, abandons it, and asserts the periodic
        heartbeat write fails and the generator's finally drops the queue so the
        open-connection count returns to zero.
        """
        pytest.importorskip("uvicorn")
        pytest.importorskip("httpx")
        import threading

        import httpx

        plan_root = _serve_plan(tmp_path)
        plan_dashboard.PLAN_ROOT = plan_root
        port = self._free_port()
        url = f"http://localhost:{port}"

        saved_timeout = plan_dashboard.IDLE_TIMEOUT
        saved_hb = plan_dashboard.HEARTBEAT_INTERVAL
        # Keep the server alive long enough to observe the prune, but use a tiny
        # heartbeat so the dead-connection write happens quickly.
        plan_dashboard.IDLE_TIMEOUT = 5.0
        plan_dashboard.HEARTBEAT_INTERVAL = 0.1
        t = threading.Thread(target=plan_dashboard.serve, args=(port,), daemon=True)
        try:
            t.start()
            assert plan_dashboard._wait_for_bind(port, timeout=5.0)

            client = httpx.Client(timeout=5.0)
            stream_cm = client.stream("GET", f"{url}/events")
            resp = stream_cm.__enter__()
            assert resp.status_code == 200
            next(resp.iter_lines())  # establish, registering the queue

            # The connection is registered server-side.
            deadline = time.monotonic() + 3.0
            while plan_dashboard._open_connection_count() == 0 and time.monotonic() < deadline:
                time.sleep(0.05)
            assert plan_dashboard._open_connection_count() >= 1

            # Abandon the connection hard, then wait for a heartbeat to prune it.
            try:
                resp.close()
            except Exception:
                pass
            try:
                stream_cm.__exit__(None, None, None)
            except Exception:
                pass
            client.close()

            deadline = time.monotonic() + 3.0
            while plan_dashboard._open_connection_count() > 0 and time.monotonic() < deadline:
                time.sleep(0.05)
            assert plan_dashboard._open_connection_count() == 0, (
                "dead connection was not pruned from the count"
            )
        finally:
            plan_dashboard.IDLE_TIMEOUT = saved_timeout
            plan_dashboard.HEARTBEAT_INTERVAL = saved_hb
            if plan_dashboard._server is not None:
                plan_dashboard._server.should_exit = True
            t.join(timeout=5.0)

    def test_detached_repeated_abrupt_disconnects_exit_cleanly(self, tmp_path):
        """Detached servers exit after concurrent RSTs and native watcher close.

        The child wraps the real watchfiles watcher with a post-cleanup stall.
        This deterministically reaches Uvicorn's graceful-shutdown race: the
        native watcher has closed, but the watcher task does not finish unless
        the bounded fallback cancels it.  The reviewed unbounded implementation
        leaves the detached child alive and its port open.
        """
        pytest.importorskip("uvicorn")
        pytest.importorskip("watchfiles")
        import struct
        import threading

        plan_root = _serve_plan(tmp_path)
        runner = tmp_path / "detached_dashboard_runner.py"
        runner.write_text(
            "\n".join(
                [
                    "import sys",
                    "from pathlib import Path",
                    f"sys.path.insert(0, {str(SCRIPTS_DIR)!r})",
                    "plan_root, port, marker_path = sys.argv[1:4]",
                    f"source_path = Path({str(SCRIPTS_DIR / 'plan_dashboard.py')!r})",
                    "source = source_path.read_text(encoding='utf-8')",
                    "injection = '''",
                    "original_watch = _watch_worktree",
                    "marker = Path(_test_marker_path)",
                    "async def delayed_finish(wt, stop_event):",
                    "    await original_watch(wt, stop_event)",
                    "    marker.write_text('native watcher closed', encoding='utf-8')",
                    "    while True:",
                    "        try:",
                    "            await asyncio.Event().wait()",
                    "        except asyncio.CancelledError:",
                    (
                        "            marker.write_text('native watcher closed\\\\n"
                        "hard cancel suppressed', encoding='utf-8')"
                    ),
                    "_watch_worktree = delayed_finish",
                    "IDLE_TIMEOUT = 0.3",
                    "HEARTBEAT_INTERVAL = 0.05",
                    "WATCHER_STOP_TIMEOUT = 0.1",
                    "WATCHER_CANCEL_TIMEOUT = 0.1",
                    "WATCHER_PROCESS_EXIT_TIMEOUT = 0.1",
                    "'''",
                    "entry = '\\nif __name__ == \"__main__\":\\n'",
                    "source = source.replace(entry, '\\n' + injection + entry, 1)",
                    (
                        "sys.argv = [str(source_path), 'serve', '--foreground', "
                        "'--root', plan_root, '--port', port, '--no-open']"
                    ),
                    (
                        "scope = {'__name__': '__main__', '__file__': "
                        "str(source_path), '__package__': None, "
                        "'_test_marker_path': marker_path}"
                    ),
                    "exec(compile(source, str(source_path), 'exec'), scope)",
                ]
            ),
            encoding="utf-8",
        )

        def _connect(port):
            client = socket.create_connection(("127.0.0.1", port), timeout=5.0)
            client.sendall(
                b"GET /events HTTP/1.1\r\n"
                + f"Host: 127.0.0.1:{port}\r\n".encode()
                + b"Accept: text/event-stream\r\nConnection: keep-alive\r\n\r\n"
            )
            received = b""
            while b": heartbeat\n\n" not in received:
                received += client.recv(4096)
            return client

        for cycle in range(2):
            port = self._free_port()
            marker = tmp_path / f"native-closed-{cycle}"
            log_path = tmp_path / f"detached-{cycle}.log"
            with log_path.open("wb") as log:
                process = subprocess.Popen(
                    [
                        sys.executable,
                        str(runner),
                        str(plan_root),
                        str(port),
                        str(marker),
                    ],
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                )
            try:
                assert os.getsid(process.pid) == process.pid
                assert plan_dashboard._wait_for_bind(port, timeout=5.0)

                clients = [_connect(port) for _ in range(8)]
                barrier = threading.Barrier(len(clients))

                def _reset(client):
                    barrier.wait()
                    client.setsockopt(
                        socket.SOL_SOCKET,
                        socket.SO_LINGER,
                        struct.pack("ii", 1, 0),
                    )
                    client.close()

                closers = [
                    threading.Thread(target=_reset, args=(client,))
                    for client in clients
                ]
                for closer in closers:
                    closer.start()
                for closer in closers:
                    closer.join(timeout=2.0)

                deadline = time.monotonic() + 5.0
                while process.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.05)
                assert process.poll() == 0, (
                    f"cycle {cycle}: detached server did not exit; "
                    f"log={log_path.read_text(encoding='utf-8', errors='replace')}"
                )
                assert marker.read_text(encoding="utf-8") == (
                    "native watcher closed\nhard cancel suppressed"
                )
                assert not plan_dashboard._port_serving(port)
                assert not plan_dashboard._pid_alive(process.pid)
            finally:
                if process.poll() is None:
                    process.kill()
                process.wait(timeout=5.0)


class TestEventLoopOffload:
    """A slow blocking route (``/export``) must not freeze the event loop: the
    SSE heartbeat and a concurrent cheap request stay live while it renders.

    Drives a real ``serve()`` (real uvicorn event loop + real threadpool), so
    ``asyncio.to_thread`` genuinely hands the blocking core to a worker thread
    rather than the single-threaded ``TestClient`` portal used elsewhere in this
    file, which would not exercise threadpool offload at all.
    """

    def _free_port(self):
        import socket as _socket

        s = _socket.socket(_socket.AF_INET, _socket.SOCK_STREAM)
        s.bind(("localhost", 0))
        port = s.getsockname()[1]
        s.close()
        return port

    def test_slow_export_does_not_block_heartbeat_or_concurrent_request(
        self, tmp_path, monkeypatch
    ):
        pytest.importorskip("uvicorn")
        pytest.importorskip("httpx")
        import threading

        import httpx

        plan_root = _serve_plan(tmp_path)
        plan_dashboard.PLAN_ROOT = plan_root
        port = self._free_port()
        url = f"http://localhost:{port}"

        # Inject an artificial delay into /export's blocking core (a real OS
        # sleep — blocking the worker thread, not the event loop).
        real_render = plan_dashboard.render_standalone_html

        def _slow_render(*args, **kwargs):
            time.sleep(1.5)
            return real_render(*args, **kwargs)

        monkeypatch.setattr(plan_dashboard, "render_standalone_html", _slow_render)

        saved_hb = plan_dashboard.HEARTBEAT_INTERVAL
        plan_dashboard.HEARTBEAT_INTERVAL = 0.2
        t = threading.Thread(target=plan_dashboard.serve, args=(port,), daemon=True)
        try:
            t.start()
            assert plan_dashboard._wait_for_bind(port, timeout=5.0)

            with httpx.Client(timeout=10.0) as client:
                with client.stream("GET", f"{url}/events") as sse_resp:
                    assert sse_resp.status_code == 200
                    lines = sse_resp.iter_lines()
                    next(lines)  # initial heartbeat — connection established

                    export_result: dict[str, object] = {}

                    def _do_export():
                        export_result["resp"] = client.get(
                            f"{url}/export", timeout=10.0
                        )

                    export_thread = threading.Thread(target=_do_export)
                    start = time.monotonic()
                    export_thread.start()

                    # The heartbeat interval (0.2s) is well under the slow
                    # export's 1.5s delay, so a periodic heartbeat must still
                    # arrive promptly while /export is in flight.
                    next(lines)
                    hb_elapsed = time.monotonic() - start
                    assert hb_elapsed < 1.0, (
                        f"SSE heartbeat blocked for {hb_elapsed:.2f}s by /export"
                    )

                    # A concurrent cheap request also completes promptly rather
                    # than queuing behind the slow render.
                    cheap_start = time.monotonic()
                    cheap_resp = client.get(f"{url}/healthz", timeout=5.0)
                    cheap_elapsed = time.monotonic() - cheap_start
                    assert cheap_resp.status_code == 200
                    assert cheap_elapsed < 1.0, (
                        f"/healthz took {cheap_elapsed:.2f}s while /export was slow"
                    )

                    export_thread.join(timeout=10.0)
            assert export_result["resp"].status_code == 200
        finally:
            plan_dashboard.HEARTBEAT_INTERVAL = saved_hb
            if plan_dashboard._server is not None:
                plan_dashboard._server.should_exit = True
            t.join(timeout=5.0)


class TestRuntimeFileKeying:
    """PID/log files are keyed to the same repo identity as the port."""

    def test_runtime_dir_uses_git_common_dir(self, tmp_path):
        common = tmp_path / "common.git"
        common.mkdir()
        plan_root = tmp_path / "wt" / "superRA"
        plan_root.mkdir(parents=True)
        assert plan_dashboard._runtime_dir(plan_root, str(common)) == common
        assert plan_dashboard._pid_file(plan_root, str(common)) == (
            common / "superra-dashboard.pid"
        )
        assert plan_dashboard._log_file(plan_root, str(common)) == (
            common / "superra-dashboard.log"
        )

    def test_runtime_dir_falls_back_to_plan_root(self, tmp_path):
        plan_root = tmp_path / "superRA"
        plan_root.mkdir()
        assert plan_dashboard._runtime_dir(plan_root, None) == plan_root.resolve()
        assert plan_dashboard._pid_file(plan_root, None) == (
            plan_root.resolve() / "superra-dashboard.pid"
        )

    def test_shared_across_worktrees_of_one_repo(self, tmp_path):
        """Two worktrees of the same repo resolve to one PID file."""
        common = tmp_path / "common.git"
        common.mkdir()
        wt_a = tmp_path / "a" / "superRA"
        wt_b = tmp_path / "b" / "superRA"
        wt_a.mkdir(parents=True)
        wt_b.mkdir(parents=True)
        assert plan_dashboard._pid_file(wt_a, str(common)) == plan_dashboard._pid_file(
            wt_b, str(common)
        )

    def test_default_port_is_deterministic_even_when_busy(self, tmp_path):
        """The port must not walk off a busy port to the next free one.

        A busy deterministic port means a server may already be there to reuse;
        walking to the next free port is what planted a second server per repo.
        The derivation must be a pure function of the repo identity.
        """
        common = tmp_path / "common.git"
        common.mkdir()
        plan_root = tmp_path / "wt" / "superRA"
        plan_root.mkdir(parents=True)
        port = plan_dashboard._default_port(plan_root, str(common))
        assert 8100 <= port <= 8999
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", port))
        listener.listen(1)
        try:
            assert plan_dashboard._default_port(plan_root, str(common)) == port, (
                "a busy port must still be returned, not incremented"
            )
        finally:
            listener.close()


class TestPidHelpers:
    """PID-file read/health helpers used by idempotent launch and stop."""

    def test_read_pid_missing_file(self, tmp_path):
        assert plan_dashboard._read_pid(tmp_path / "nope.pid") is None

    def test_read_pid_garbage(self, tmp_path):
        p = tmp_path / "x.pid"
        p.write_text("not-a-number", encoding="utf-8")
        assert plan_dashboard._read_pid(p) is None

    def test_read_pid_valid(self, tmp_path):
        p = tmp_path / "x.pid"
        p.write_text("12345\n", encoding="utf-8")
        assert plan_dashboard._read_pid(p) == 12345

    def test_read_pid_port_roundtrip(self, tmp_path):
        p = tmp_path / "x.pid"
        plan_dashboard._write_pid_port(p, 12345, 8123, "192.168.1.5")
        assert plan_dashboard._read_pid_port(p) == (12345, 8123, "192.168.1.5")
        assert plan_dashboard._read_pid(p) == 12345

    def test_read_pid_port_legacy_pid_only(self, tmp_path):
        """A legacy pid-only file parses as (pid, None, None)."""
        p = tmp_path / "x.pid"
        p.write_text("12345\n", encoding="utf-8")
        assert plan_dashboard._read_pid_port(p) == (12345, None, None)

    def test_read_pid_port_legacy_pid_and_port_only(self, tmp_path):
        """A legacy pid+port file (predating the host field) parses host as None."""
        p = tmp_path / "x.pid"
        p.write_text("12345 8123\n", encoding="utf-8")
        assert plan_dashboard._read_pid_port(p) == (12345, 8123, None)

    def test_pid_alive_self(self):
        assert plan_dashboard._pid_alive(os.getpid()) is True

    def test_pid_alive_dead(self):
        # A very high PID is almost certainly not in use.
        assert plan_dashboard._pid_alive(2_000_000_000) is False

    def test_running_pid_stale_file_cleaned(self, tmp_path):
        """A PID file naming a dead process is removed and None returned."""
        p = tmp_path / "x.pid"
        p.write_text("2000000000", encoding="utf-8")
        port = TestIdleShutdownLifespan()._free_port()  # nothing serving here
        assert plan_dashboard._running_pid(p, port) is None
        assert not p.exists(), "stale PID file should be cleaned up"

    def test_running_pid_alive_but_port_dead(self, tmp_path):
        """A live PID whose port is not serving is treated as stale."""
        p = tmp_path / "x.pid"
        p.write_text(str(os.getpid()), encoding="utf-8")
        port = TestIdleShutdownLifespan()._free_port()
        assert plan_dashboard._running_pid(p, port) is None
        assert not p.exists()

    def test_running_pid_probes_recorded_port(self, tmp_path):
        """Reuse probes the PID file's recorded port, not the passed-in port.

        Mirrors the real case where a server bound a different port than a fresh
        derivation would pick (the deterministic port was occupied at launch).
        """
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.bind(("localhost", 0))
        listener.listen(1)
        recorded_port = listener.getsockname()[1]
        try:
            p = tmp_path / "x.pid"
            plan_dashboard._write_pid_port(p, os.getpid(), recorded_port)
            other_port = TestIdleShutdownLifespan()._free_port()  # nothing serving
            result = plan_dashboard._running_pid(p, other_port)
            assert result == (os.getpid(), recorded_port, "127.0.0.1")
        finally:
            listener.close()


class TestBackgroundLaunch:
    """End-to-end process-management tests for serve_background / stop_background.

    Each test launches a real detached server with a sub-second idle timeout
    (passed to the child via its ``--idle-timeout`` arg) so the test is
    self-cleaning even if an assertion bails early.  Kept few and deterministic
    per planner guidance.
    """

    def test_background_launch_returns_and_writes_pid(self, tmp_path):
        pytest.importorskip("uvicorn")
        plan_root = _serve_plan(tmp_path)
        common = tmp_path / "common.git"
        common.mkdir()
        port = TestIdleShutdownLifespan()._free_port()
        pid_path = plan_dashboard._pid_file(plan_root, str(common))
        try:
            rc = plan_dashboard.serve_background(
                plan_root, port, str(common), open_browser=False
            )
            assert rc == 0
            assert pid_path.exists(), "PID file should be written"
            pid = plan_dashboard._read_pid(pid_path)
            assert pid is not None and plan_dashboard._pid_alive(pid)
            assert plan_dashboard._port_serving(port)
        finally:
            plan_dashboard.stop_background(plan_root, str(common))

    def test_idempotent_second_launch_reuses_server(self, tmp_path, capsys):
        pytest.importorskip("uvicorn")
        plan_root = _serve_plan(tmp_path)
        common = tmp_path / "common.git"
        common.mkdir()
        port = TestIdleShutdownLifespan()._free_port()
        pid_path = plan_dashboard._pid_file(plan_root, str(common))
        log_path = plan_dashboard._log_file(plan_root, str(common))
        try:
            assert plan_dashboard.serve_background(
                plan_root, port, str(common), open_browser=False
            ) == 0
            pid1 = plan_dashboard._read_pid(pid_path)
            expected_url = plan_dashboard._dashboard_url(port, plan_root)
            assert capsys.readouterr().out == (
                f"Dashboard running at {expected_url} (PID {pid1})\n"
                f"Logs: {log_path}\n"
            )
            # Second launch must reuse, not spawn a duplicate.
            assert plan_dashboard.serve_background(
                plan_root, port, str(common), open_browser=False
            ) == 0
            pid2 = plan_dashboard._read_pid(pid_path)
            assert capsys.readouterr().out == (
                f"Dashboard already running at {expected_url} (PID {pid1})\n"
            )
            assert pid1 == pid2, "second launch spawned a different process"
            assert plan_dashboard._pid_alive(pid1)
        finally:
            plan_dashboard.stop_background(plan_root, str(common))

    def test_background_launch_opens_browser_before_return(self, tmp_path, monkeypatch):
        pytest.importorskip("uvicorn")
        plan_root = _serve_plan(tmp_path)
        common = tmp_path / "common.git"
        common.mkdir()
        port = TestIdleShutdownLifespan()._free_port()
        opened: list[str] = []
        monkeypatch.setattr(plan_dashboard.webbrowser, "open", lambda url: opened.append(url))
        try:
            assert plan_dashboard.serve_background(
                plan_root, port, str(common), open_browser=True
            ) == 0
            assert opened == [plan_dashboard._dashboard_url(port, plan_root)]
        finally:
            plan_dashboard.stop_background(plan_root, str(common))

    def test_idempotent_second_launch_opens_existing_server(self, tmp_path, monkeypatch):
        pytest.importorskip("uvicorn")
        plan_root = _serve_plan(tmp_path)
        common = tmp_path / "common.git"
        common.mkdir()
        port = TestIdleShutdownLifespan()._free_port()
        opened: list[str] = []
        monkeypatch.setattr(plan_dashboard.webbrowser, "open", lambda url: opened.append(url))
        try:
            assert plan_dashboard.serve_background(
                plan_root, port, str(common), open_browser=False
            ) == 0
            assert plan_dashboard.serve_background(
                plan_root, port, str(common), open_browser=True
            ) == 0
            assert opened == [plan_dashboard._dashboard_url(port, plan_root)]
        finally:
            plan_dashboard.stop_background(plan_root, str(common))

    def test_repo_reuse_opens_invoking_worktree(self, tmp_path, monkeypatch):
        """A repo-shared server launched from A must reopen scoped to B."""
        pytest.importorskip("uvicorn")
        (tmp_path / "worktree-a").mkdir()
        (tmp_path / "worktree-b").mkdir()
        plan_a = _serve_plan(tmp_path / "worktree-a")
        plan_b = _serve_plan(tmp_path / "worktree-b")
        common = tmp_path / "common.git"
        common.mkdir()
        port = TestIdleShutdownLifespan()._free_port()
        opened: list[str] = []
        monkeypatch.setattr(plan_dashboard.webbrowser, "open", lambda url: opened.append(url))
        try:
            assert plan_dashboard.serve_background(
                plan_a, port, str(common), open_browser=False
            ) == 0
            assert plan_dashboard.serve_background(
                plan_b, port, str(common), open_browser=True
            ) == 0
            expected = plan_dashboard._dashboard_url(port, plan_b)
            assert opened == [expected]
        finally:
            plan_dashboard.stop_background(plan_a, str(common))

    def test_scoped_url_encodes_collision_safe_selector(self, tmp_path, monkeypatch):
        plan_root = tmp_path / "shared name" / "superRA"
        plan_root.mkdir(parents=True)
        monkeypatch.setattr(
            plan_dashboard,
            "_discovered_worktree_map",
            lambda: {"parent one/shared name": plan_root},
        )
        assert plan_dashboard._dashboard_url(8123, plan_root) == (
            "http://localhost:8123/?wt=parent%20one%2Fshared%20name"
        )

    def test_stop_terminates_and_removes_pid(self, tmp_path):
        pytest.importorskip("uvicorn")
        plan_root = _serve_plan(tmp_path)
        common = tmp_path / "common.git"
        common.mkdir()
        port = TestIdleShutdownLifespan()._free_port()
        pid_path = plan_dashboard._pid_file(plan_root, str(common))
        assert plan_dashboard.serve_background(
            plan_root, port, str(common), open_browser=False
        ) == 0
        pid = plan_dashboard._read_pid(pid_path)
        rc = plan_dashboard.stop_background(plan_root, str(common))
        assert rc == 0
        assert not pid_path.exists(), "PID file should be removed on stop"
        # Process should be gone.
        deadline = time.monotonic() + 5.0
        while plan_dashboard._pid_alive(pid) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert not plan_dashboard._pid_alive(pid)
        assert not plan_dashboard._port_serving(port)

    def test_stop_noop_when_nothing_running(self, tmp_path):
        plan_root = _serve_plan(tmp_path)
        common = tmp_path / "common.git"
        common.mkdir()
        # No server, no PID file — clean no-op.
        assert plan_dashboard.stop_background(plan_root, str(common)) == 0

    def test_stale_pid_file_does_not_block_launch(self, tmp_path):
        pytest.importorskip("uvicorn")
        plan_root = _serve_plan(tmp_path)
        common = tmp_path / "common.git"
        common.mkdir()
        port = TestIdleShutdownLifespan()._free_port()
        pid_path = plan_dashboard._pid_file(plan_root, str(common))
        # Plant a stale PID file (dead process).
        pid_path.write_text("2000000000", encoding="utf-8")
        try:
            rc = plan_dashboard.serve_background(
                plan_root, port, str(common), open_browser=False
            )
            assert rc == 0, "stale PID file should not block a fresh launch"
            pid = plan_dashboard._read_pid(pid_path)
            assert pid is not None and pid != 2000000000
            assert plan_dashboard._pid_alive(pid)
        finally:
            plan_dashboard.stop_background(plan_root, str(common))

    def test_bind_failure_surfaces_nonzero(self, tmp_path):
        """A child that cannot bind its port → non-zero exit, no PID file.

        Occupies a port with a bound-but-not-listening socket: uvicorn cannot
        bind it (address in use) and the child exits, while TCP connects are
        refused so the supervisor's bind poll never sees a false "serving".  The
        supervisor must time out, surface the error, and return non-zero rather
        than leaving a dead background process.
        """
        pytest.importorskip("uvicorn")
        plan_root = _serve_plan(tmp_path)
        common = tmp_path / "common.git"
        common.mkdir()
        # Bind but do not listen → port is occupied, connects are refused.
        # Bind loopback to match the child's default --host 127.0.0.1 bind, so
        # the child genuinely collides (a 0.0.0.0 blocker would not block a later
        # 127.0.0.1 bind on macOS, letting the child bind loopback and "succeed").
        blocker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        blocker.bind(("127.0.0.1", 0))
        port = blocker.getsockname()[1]
        assert not plan_dashboard._port_serving(port), "blocker should refuse connects"
        try:
            rc = plan_dashboard.serve_background(
                plan_root, port, str(common), open_browser=False, bind_timeout=3.0
            )
            assert rc != 0, "bind failure should produce a non-zero exit code"
            # No PID file left naming a dead background process.
            assert not plan_dashboard._pid_file(plan_root, str(common)).exists()
        finally:
            blocker.close()
            plan_dashboard.stop_background(plan_root, str(common))

    def test_background_server_self_exits_when_idle(self, tmp_path):
        """A backgrounded server with no clients self-exits within the idle window.

        Launches a real detached child with a short ``idle_timeout`` so the
        self-exit happens in a couple of seconds, then asserts the process and
        port are gone without an explicit stop.  This proves background-default
        is safe to leak: the detached server self-cleans like any other.
        """
        pytest.importorskip("uvicorn")
        plan_root = _serve_plan(tmp_path)
        common = tmp_path / "common.git"
        common.mkdir()
        port = TestIdleShutdownLifespan()._free_port()
        pid_path = plan_dashboard._pid_file(plan_root, str(common))
        try:
            assert plan_dashboard.serve_background(
                plan_root, port, str(common), open_browser=False, idle_timeout=0.5
            ) == 0
            pid = plan_dashboard._read_pid(pid_path)
            assert pid is not None
            # Genuinely detached and reachable from the parent process.
            assert plan_dashboard._port_serving(port)
            # No client opened — it self-exits within the (shrunk) idle window.
            deadline = time.monotonic() + 10.0
            while plan_dashboard._pid_alive(pid) and time.monotonic() < deadline:
                time.sleep(0.1)
            assert not plan_dashboard._pid_alive(pid), "background server did not self-exit"
            assert not plan_dashboard._port_serving(port)
        finally:
            plan_dashboard.stop_background(plan_root, str(common))

    def test_probe_reuse_when_pid_file_missing(self, tmp_path):
        """A live server with no PID file is reused via /healthz, not duplicated.

        Reproduces the core duplicate-spawn: a server is genuinely serving the
        repo port but this launch sees no valid PID file (a foreground launch
        writes none; a background file can be lost or removed while the process
        lives).  The relaunch must recover the running server via its /healthz
        identity, repair the PID file, and spawn no second process.
        """
        pytest.importorskip("uvicorn")
        plan_root = _serve_plan(tmp_path)
        common = tmp_path / "common.git"
        common.mkdir()
        port = TestIdleShutdownLifespan()._free_port()
        pid_path = plan_dashboard._pid_file(plan_root, str(common))
        try:
            assert plan_dashboard.serve_background(
                plan_root, port, str(common), open_browser=False
            ) == 0
            pid1 = plan_dashboard._read_pid(pid_path)
            assert pid1 is not None and plan_dashboard._pid_alive(pid1)
            # Simulate the missing/stale PID file while the server stays alive.
            pid_path.unlink()
            rc = plan_dashboard.serve_background(
                plan_root, port, str(common), open_browser=False
            )
            assert rc == 0, "probe reuse should succeed without spawning"
            assert pid_path.exists(), "probe reuse must repair the PID file"
            pid2 = plan_dashboard._read_pid(pid_path)
            assert pid2 == pid1, "reuse must recover the running PID, not spawn a duplicate"
            assert plan_dashboard._pid_alive(pid1)
        finally:
            plan_dashboard.stop_background(plan_root, str(common))

    def test_lost_race_terminates_child_and_reuses_winner(self, tmp_path, monkeypatch):
        """A launch that loses the concurrent bind race reuses the winner and
        leaves no lingering child.

        Both reuse layers miss (no server found pre-spawn), the child is spawned,
        but by the time the port serves a dashboard a *different* PID answers
        /healthz — a concurrent launch won.  The redundant child must be
        terminated (not left alive-but-not-listening) and the winner reused.
        """
        plan_root = _serve_plan(tmp_path)
        common = tmp_path / "common.git"
        common.mkdir()
        port = 34567
        pid_path = plan_dashboard._pid_file(plan_root, str(common))

        class _FakeProc:
            pid = 55555

            def poll(self):
                return None  # our child is alive (a lingering loser)

        winner_repo = plan_dashboard._repo_id(str(common), plan_root)
        monkeypatch.setattr(plan_dashboard, "_discovered_worktree_map", lambda: {})
        monkeypatch.setattr(plan_dashboard.subprocess, "Popen", lambda cmd, **kw: _FakeProc())
        monkeypatch.setattr(plan_dashboard, "_running_pid", lambda *a, **k: None)
        monkeypatch.setattr(plan_dashboard, "_probe_dashboard", lambda *a, **k: None)
        # The winner is our own repo (same repo id) — a same-repo race, so we
        # reuse it rather than spawn a second server.
        monkeypatch.setattr(
            plan_dashboard, "_wait_for_dashboard", lambda *a, **k: (77777, False, winner_repo)
        )
        terminated: list[int] = []
        monkeypatch.setattr(
            plan_dashboard, "_terminate", lambda pid, **k: (terminated.append(pid), True)[1]
        )

        rc = plan_dashboard.serve_background(
            plan_root, port, str(common), open_browser=False
        )
        assert rc == 0, "the race loser should reuse the winner and succeed"
        assert 55555 in terminated, "the redundant losing child must be terminated"
        assert plan_dashboard._read_pid(pid_path) == 77777, "PID file should name the winner"

    def test_failed_child_does_not_linger(self, tmp_path, monkeypatch):
        """When no dashboard comes up, a still-alive child is terminated, not left."""
        plan_root = _serve_plan(tmp_path)
        common = tmp_path / "common.git"
        common.mkdir()

        class _FakeProc:
            pid = 55555

            def poll(self):
                return None  # child alive but never brought the dashboard up

        monkeypatch.setattr(plan_dashboard, "_discovered_worktree_map", lambda: {})
        monkeypatch.setattr(plan_dashboard.subprocess, "Popen", lambda cmd, **kw: _FakeProc())
        monkeypatch.setattr(plan_dashboard, "_running_pid", lambda *a, **k: None)
        monkeypatch.setattr(plan_dashboard, "_probe_dashboard", lambda *a, **k: None)
        monkeypatch.setattr(plan_dashboard, "_wait_for_dashboard", lambda *a, **k: None)
        terminated: list[int] = []
        monkeypatch.setattr(
            plan_dashboard, "_terminate", lambda pid, **k: (terminated.append(pid), True)[1]
        )

        rc = plan_dashboard.serve_background(
            plan_root, 34568, str(common), open_browser=False
        )
        assert rc == 1
        assert 55555 in terminated, "a child that never serves must not be left lingering"

    def test_task_mode_launch_does_not_reuse_doc_mode_server(
        self, tmp_path, monkeypatch, capsys
    ):
        """A task-mode launch must never adopt a same-repo --doc-mode server.

        The PID file is per-repo, not per-mode, so a second server can't coexist:
        the repo-aware walk detects our repo already serving the port in the
        other mode and reports a conflict without spawning or reusing.
        """
        plan_root = _serve_plan(tmp_path)
        common = tmp_path / "common.git"
        common.mkdir()
        port = 34569
        repo = plan_dashboard._repo_id(str(common), plan_root)
        # The recorded server uses a non-loopback interface while this invocation
        # leaves --host at its loopback default. The PID fast path must report the
        # conflict against the recorded host rather than miss it in layer 2.
        recorded_host = "100.64.0.1"
        monkeypatch.setattr(
            plan_dashboard, "_running_pid", lambda *a, **k: (12321, port, recorded_host)
        )
        monkeypatch.setattr(
            plan_dashboard, "_probe_dashboard", lambda *a, **k: (12321, True, repo)
        )
        spawned: list[list[str]] = []

        def _fake_popen(cmd, **kw):
            spawned.append(cmd)
            raise AssertionError("must not spawn a conflicting cross-mode server")

        monkeypatch.setattr(plan_dashboard.subprocess, "Popen", _fake_popen)

        rc = plan_dashboard.serve_background(
            plan_root, port, str(common), doc_mode=False, open_browser=False
        )
        assert not spawned, "task-mode launch must not spawn atop a doc-mode server"
        assert rc == 1, "a same-repo cross-mode conflict should be reported"
        assert capsys.readouterr().err == (
            f"Error: http://{recorded_host}:{port} is already serving a doc-mode "
            "dashboard for this repo; stop it or launch with an explicit --port\n"
        )

    def test_different_repo_on_port_advances_to_next_free_port(self, tmp_path, monkeypatch):
        """A *different* repo colliding on our start port must not be reused or
        killed: probe reuse requires a repo-id match, so our launch advances to
        the next free port and spawns its own server there.
        """
        plan_root = _serve_plan(tmp_path)
        common = tmp_path / "common.git"
        common.mkdir()
        base = 34600
        our_repo = plan_dashboard._repo_id(str(common), plan_root)

        # A different repo's dashboard holds the start port; the next port is free.
        def _fake_probe(p, *a, **k):
            if p == base:
                return (99999, False, "a-different-repo-id")
            return None

        monkeypatch.setattr(plan_dashboard, "_probe_dashboard", _fake_probe)
        monkeypatch.setattr(plan_dashboard, "_running_pid", lambda *a, **k: None)
        # The start port is occupied (by the other repo); adjacent ports are free.
        monkeypatch.setattr(plan_dashboard, "_port_serving", lambda p, *a, **k: p == base)

        spawned: list[list[str]] = []

        class _FakeProc:
            pid = 55555

            def poll(self):
                return None

        def _fake_popen(cmd, **kw):
            spawned.append(cmd)
            return _FakeProc()

        monkeypatch.setattr(plan_dashboard, "_discovered_worktree_map", lambda: {})
        monkeypatch.setattr(plan_dashboard.subprocess, "Popen", _fake_popen)
        monkeypatch.setattr(
            plan_dashboard, "_wait_for_dashboard", lambda *a, **k: (55555, False, our_repo)
        )
        terminated: list[int] = []
        monkeypatch.setattr(
            plan_dashboard, "_terminate", lambda pid, **k: (terminated.append(pid), True)[1]
        )

        pid_path = plan_dashboard._pid_file(plan_root, str(common))
        rc = plan_dashboard.serve_background(
            plan_root, base, str(common), open_browser=False
        )
        assert rc == 0
        assert spawned, "our launch must spawn its own server"
        cmd = spawned[0]
        assert cmd[cmd.index("--port") + 1] == str(base + 1), (
            "must take the next free port, not the colliding repo's start port"
        )
        assert 99999 not in terminated, "the other repo's server must not be killed"
        assert plan_dashboard._read_pid(pid_path) == 55555

    def test_colliding_repos_each_get_own_server(self, tmp_path):
        """End-to-end: two different repos sharing a start port each run their
        own server; the second does not adopt (or later kill) the first's.
        """
        pytest.importorskip("uvicorn")
        (tmp_path / "a").mkdir()
        (tmp_path / "b").mkdir()
        plan_a = _serve_plan(tmp_path / "a")
        plan_b = _serve_plan(tmp_path / "b")
        common_a = tmp_path / "a.git"
        common_a.mkdir()
        common_b = tmp_path / "b.git"
        common_b.mkdir()
        port = TestIdleShutdownLifespan()._free_port()
        pid_a = plan_dashboard._pid_file(plan_a, str(common_a))
        pid_b = plan_dashboard._pid_file(plan_b, str(common_b))
        try:
            # Repo A takes the shared start port.
            assert plan_dashboard.serve_background(
                plan_a, port, str(common_a), open_browser=False
            ) == 0
            a_pid = plan_dashboard._read_pid(pid_a)
            assert a_pid is not None and plan_dashboard._pid_alive(a_pid)
            a_probe = plan_dashboard._probe_dashboard(port)
            assert a_probe is not None
            a_repo = a_probe[2]

            # Repo B collides on the same start port. It must not reuse A; it
            # walks to an adjacent free port and spawns its own server.
            assert plan_dashboard.serve_background(
                plan_b, port, str(common_b), open_browser=False
            ) == 0
            b_pid, b_port, _b_host = plan_dashboard._read_pid_port(pid_b)
            assert b_pid is not None and b_pid != a_pid, "B must not adopt A's server"
            assert b_port != port, "B must bind an adjacent port, not A's"
            assert plan_dashboard._pid_alive(a_pid), "A must be untouched by B's launch"
            # A still serves its own identity on the shared port.
            a_probe2 = plan_dashboard._probe_dashboard(port)
            assert a_probe2 is not None and a_probe2[0] == a_pid and a_probe2[2] == a_repo
            # B serves its own, distinct identity on its own port.
            b_probe = plan_dashboard._probe_dashboard(b_port)
            assert b_probe is not None and b_probe[0] == b_pid and b_probe[2] != a_repo
        finally:
            plan_dashboard.stop_background(plan_a, str(common_a))
            plan_dashboard.stop_background(plan_b, str(common_b))

    @staticmethod
    def _local_nonloopback_ip() -> str | None:
        """A non-loopback IPv4 address of this host, or None if unavailable.

        A UDP "connect" needs no actual reachability (UDP does not handshake)
        and yields this host's outbound-interface IP, reproducing the bug
        scenario: a server bound to *only* that interface, unreachable via
        127.0.0.1.
        """
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
        except OSError:
            return None
        finally:
            s.close()
        return ip if ip != "127.0.0.1" else None

    def test_nonloopback_host_launch_binds_reports_and_reuses(
        self, tmp_path, monkeypatch, capsys
    ):
        """A background launch bound to a non-loopback --host must be seen by
        the launcher's own readiness probe (not just by a loopback-only one),
        report a URL reachable at the bound host, and be reused (not re-spawned
        or killed) by an immediate second launch with the same --host.
        """
        pytest.importorskip("uvicorn")
        ip = self._local_nonloopback_ip()
        if ip is None:
            pytest.skip("no non-loopback interface available on this host")

        plan_root = _serve_plan(tmp_path)
        common = tmp_path / "common.git"
        common.mkdir()
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.bind((ip, 0))
            port = listener.getsockname()[1]
        pid_path = plan_dashboard._pid_file(plan_root, str(common))
        log_path = plan_dashboard._log_file(plan_root, str(common))
        pid: int | None = None
        try:
            rc = plan_dashboard.serve_background(
                plan_root, port, str(common), host=ip, open_browser=False
            )
            assert rc == 0, "launch bound to a non-loopback host must succeed"
            pid = plan_dashboard._read_pid(pid_path)
            assert pid is not None and plan_dashboard._pid_alive(pid)
            expected_url = plan_dashboard._dashboard_url(port, plan_root, ip)
            assert capsys.readouterr().out == (
                f"Dashboard running at {expected_url} (PID {pid})\n"
                f"Logs: {log_path}\n"
            )
            # The server is bound only to `ip`: reachable there, not via loopback
            # — this is exactly the scenario a loopback-only probe would miss.
            assert plan_dashboard._probe_dashboard(port, probe_host=ip) is not None
            assert plan_dashboard._probe_dashboard(port, probe_host="127.0.0.1") is None

            # An immediate re-launch with the same args must reuse, not spawn.
            spawned: list[list[str]] = []
            real_popen = plan_dashboard.subprocess.Popen

            def _tracking_popen(cmd, **kw):
                if (
                    len(cmd) > 2
                    and cmd[1] == str(Path(plan_dashboard.__file__).resolve())
                    and cmd[2] == "serve"
                ):
                    spawned.append(cmd)
                return real_popen(cmd, **kw)

            monkeypatch.setattr(plan_dashboard.subprocess, "Popen", _tracking_popen)
            rc2 = plan_dashboard.serve_background(
                plan_root, port, str(common), host=ip, open_browser=False
            )
            assert rc2 == 0
            assert capsys.readouterr().out == (
                f"Dashboard already running at {expected_url} (PID {pid})\n"
            )
            assert not spawned, "reuse must not spawn a second server"
            assert plan_dashboard._read_pid(pid_path) == pid, "reuse must keep the same PID"
        finally:
            plan_dashboard.stop_background(plan_root, str(common))
            if pid is not None:
                assert not plan_dashboard._pid_alive(pid)


# ---------------------------------------------------------------------------
# Canonical path basis: paths are relative to the resolved root, with forest
# support (regression for the descend bug that dropped a leading segment when
# <root>/task.md was absent).
# ---------------------------------------------------------------------------


@pytest.fixture
def forest_root(tmp_path):
    """A rootless forest: a superRA/ dir with no umbrella task.md, holding two
    independent top-level trees, each with descendants."""
    root = tmp_path / "superRA"
    root.mkdir()

    # Tree A: 01-alpha with a child and grandchild.
    a = root / "01-alpha"
    a.mkdir()
    _write_task_md(a / "task.md", "Alpha", "in-progress", objective="Alpha root.")
    a1 = a / "01-model"
    a1.mkdir()
    _write_task_md(a1 / "task.md", "Alpha Model", "not-started", objective="Model.")
    a1a = a1 / "01-derive"
    a1a.mkdir()
    _write_task_md(a1a / "task.md", "Derive", "not-started", objective="Derive it.")

    # Tree B: 02-beta with a child.
    b = root / "02-beta"
    b.mkdir()
    _write_task_md(b / "task.md", "Beta", "not-started", objective="Beta root.")
    b1 = b / "01-data"
    b1.mkdir()
    _write_task_md(b1 / "task.md", "Beta Data", "not-started", objective="Data.")

    return root


class TestServeBindHost:
    """The unauthenticated server must bind loopback by default and only open up
    on an explicit ``--host`` opt-in.  Background-by-default makes an all-
    interfaces bind a long-lived ambient exposure (file reads via /files, the
    full task tree via /export, disk writes via the comment routes), so the
    default must be 127.0.0.1.  These pin the bound host without standing up a
    real socket by capturing the ``uvicorn.Config`` that ``serve()`` builds."""

    def _capture_config(self, monkeypatch, **serve_kwargs):
        pytest.importorskip("uvicorn")
        import uvicorn

        captured = {}

        class _FakeServer:
            def __init__(self, config):
                captured["host"] = config.host

            def run(self):
                pass  # do not actually bind

        monkeypatch.setattr(uvicorn, "Server", _FakeServer)
        plan_dashboard.serve(12345, **serve_kwargs)
        return captured["host"]

    def test_serve_defaults_to_loopback(self, monkeypatch):
        assert self._capture_config(monkeypatch) == "127.0.0.1"

    def test_serve_honors_explicit_host(self, monkeypatch):
        assert self._capture_config(monkeypatch, host="0.0.0.0") == "0.0.0.0"

    def test_background_spawn_forwards_host(self, tmp_path, monkeypatch):
        """serve_background must pass its --host through to the detached child so
        the background path's bind matches the foreground path's."""
        pytest.importorskip("uvicorn")
        plan_root = _serve_plan(tmp_path)
        common = tmp_path / "common.git"
        common.mkdir()
        captured = {}

        class _FakeProc:
            pid = 999999

            def poll(self):
                return None

        def _fake_popen(cmd, **kw):
            captured["cmd"] = cmd
            return _FakeProc()

        monkeypatch.setattr(plan_dashboard, "_discovered_worktree_map", lambda: {})
        monkeypatch.setattr(plan_dashboard.subprocess, "Popen", _fake_popen)
        # No pre-existing server (layer 1/2 reuse skipped), and the post-spawn
        # /healthz wait reports our fake child as the winner so no real poll runs.
        monkeypatch.setattr(plan_dashboard, "_running_pid", lambda *a, **k: None)
        monkeypatch.setattr(plan_dashboard, "_probe_dashboard", lambda *a, **k: None)
        monkeypatch.setattr(
            plan_dashboard, "_wait_for_dashboard", lambda *a, **k: (999999, False, None)
        )
        plan_dashboard.serve_background(
            plan_root, 23456, str(common), host="0.0.0.0", open_browser=False
        )
        cmd = captured["cmd"]
        assert "--host" in cmd and cmd[cmd.index("--host") + 1] == "0.0.0.0"

    def test_serve_cli_default_host_is_loopback(self):
        """The CLI surface defaults --host to loopback (string assertion on the
        argparse default, mirroring the help text)."""
        ns = plan_dashboard.parse_args(["serve"])
        assert ns.host == "127.0.0.1"

    def test_foreground_emits_and_opens_scoped_url(self, tmp_path, monkeypatch):
        plan_root = _serve_plan(tmp_path)
        port = 23457
        opened: list[str] = []
        monkeypatch.setattr(plan_dashboard, "PLAN_ROOT", plan_dashboard.PLAN_ROOT)
        monkeypatch.setattr(plan_dashboard, "DOC_MODE", plan_dashboard.DOC_MODE)
        monkeypatch.setattr(plan_dashboard, "REPO_ID", plan_dashboard.REPO_ID)
        monkeypatch.setattr(plan_dashboard, "get_git_common_dir", lambda: None)
        monkeypatch.setattr(plan_dashboard, "serve", lambda *args, **kwargs: None)
        monkeypatch.setattr(plan_dashboard, "_open_browser_async", opened.append)

        plan_dashboard.main([
            "serve", "--foreground", "--root", str(plan_root), "--port", str(port),
        ])

        expected = plan_dashboard._dashboard_url(port, plan_root)
        assert opened == [expected]


# ---------------------------------------------------------------------------
# Reproduction view: the two API routes, the export snapshot, the page wiring,
# and the client-side layout
#
# The routes are read-only projections of `_repro.graph_to_dict` and
# `_repro_state.compute_status(...).to_dict()`; these tests pin the projection
# the client depends on (including the dashboard-local `log_tail`) and the
# invariant that reading them never creates runner state in the project.
# ---------------------------------------------------------------------------

REPRO_CONFIG = """\
reproduction:
  vars:
    OUT: build
  env_deps:
    - env.lock
"""

REPRO_INGEST = """\
---
title: "Ingest"
status: in-progress
depends_on: []
---

## Objective

Read the vendor extract.

## Reproduction

```yaml
steps:
  - name: fetch-crsp
    cmd: sh code/fetch.sh
    deps:
      - code/fetch.sh
    outs:
      - "${OUT}/crsp.csv"
  - name: check-ingest
    kind: check
    cmd: sh code/check.sh
    deps:
      - "${OUT}/crsp.csv"
```
"""

REPRO_PANEL = """\
---
title: "Panel"
status: in-progress
depends_on: []
---

## Objective

Build the panel.

## Reproduction

```yaml
steps:
  - name: merge-panel
    cmd: sh code/merge.sh
    deps:
      - "${OUT}/crsp.csv"
      - code/merge.sh
    outs:
      - "${OUT}/panel.csv"
```
"""


@pytest.fixture
def repro_plan(tmp_path):
    """A tree declaring three steps across two owner tasks: a pair (one a check
    step) and a third step consuming the first task's out, so the payload
    carries a cross-task edge and both step kinds."""
    root = tmp_path / "superRA"
    root.mkdir()
    (root / "config.yaml").write_text(REPRO_CONFIG, encoding="utf-8")
    _write_task_md(root / "task.md", "Repro Project", "in-progress",
                   objective="Root.")
    (root / "01-ingest").mkdir()
    (root / "01-ingest" / "task.md").write_text(REPRO_INGEST, encoding="utf-8")
    (root / "02-panel").mkdir()
    (root / "02-panel" / "task.md").write_text(REPRO_PANEL, encoding="utf-8")
    code = tmp_path / "code"
    code.mkdir()
    for name in ("fetch.sh", "check.sh", "merge.sh"):
        (code / name).write_text("#!/bin/sh\n", encoding="utf-8")
    (tmp_path / "env.lock").write_text("sh 5.2\n", encoding="utf-8")
    return root


def _repro_client(plan_root):
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient
    plan_dashboard.PLAN_ROOT = plan_root
    return TestClient(plan_dashboard.app)


class TestReproRoutes:
    def test_parallel_graph_and_status_build_once(self, repro_plan, monkeypatch):
        state = plan_dashboard._build_worktree_state("parallel", repro_plan)
        original = plan_dashboard.build_graph
        started = threading.Barrier(2)

        def request(route):
            started.wait(timeout=5)
            return route(state)

        def slow_build(*args, **kwargs):
            time.sleep(0.05)
            return original(*args, **kwargs)

        async def pair():
            return await asyncio.gather(
                asyncio.to_thread(request, plan_dashboard._repro_graph_payload),
                asyncio.to_thread(request, plan_dashboard._repro_status_payload),
            )

        with patch.object(plan_dashboard, "build_graph", side_effect=slow_build) as build:
            graph, status = asyncio.run(pair())
            assert len(graph["steps"]) == len(status["steps"]) == 3
            assert build.call_count == 1
            monkeypatch.setattr(plan_dashboard, "REPRO_GRAPH_TTL", 0)
            plan_dashboard._repro_graph_payload(state)
            assert build.call_count == 2

    def test_graph_route_serves_the_declared_graph(self, repro_plan):
        with _repro_client(repro_plan) as c:
            body = c.get("/api/repro/graph").json()
        assert [s["name"] for s in body["steps"]] == [
            "fetch-crsp", "check-ingest", "merge-panel",
        ]
        assert [t["path"] for t in body["tasks"]] == ["01-ingest", "02-panel"]
        # Step edges are inferred from files, including across owner tasks.
        assert {(e["from"], e["to"]) for e in body["step_edges"]} == {
            ("fetch-crsp", "check-ingest"), ("fetch-crsp", "merge-panel"),
        }
        merge = [s for s in body["steps"] if s["name"] == "merge-panel"][0]
        assert merge["task"] == "02-panel"
        assert [o["path"]["logical"] for o in merge["outs"]] == ["${OUT}/panel.csv"]
        assert [s["kind"] for s in body["steps"]] == ["build", "check", "build"]

    def test_status_route_serves_the_runner_contract(self, repro_plan):
        with _repro_client(repro_plan) as c:
            c.get("/api/repro/graph")
            body = c.get("/api/repro/status").json()
        # A dashboard GET writes no runner state into the project.
        assert not (repro_plan.parent / ".superra-repro").exists() and not (repro_plan / ".repro").exists()
        assert not (repro_plan.parent / ".gitignore").exists()
        assert body["summary"] == {
            "fresh": 0, "stale": 0, "missing": 3, "failed": 0, "unverified": 0,
            "total": 3, "producers": {
                "fresh": 0, "stale": 0, "missing": 0, "failed": 0, "unverified": 0, "total": 0},
        }
        assert body["ok"] is False
        entry = body["steps"][0]
        assert entry["name"] == "fetch-crsp"
        assert entry["status"] == "missing" and entry["reason"] == "never built"
        # The dashboard's own addition: the node detail panel's log tail rides
        # the status payload, so the view needs no third route.
        assert entry["log_tail"] == ""
        for key in ("task", "kind", "cmd", "deps", "outs", "duration"):
            assert key in entry

    @pytest.mark.parametrize("route", ["/api/repro/graph", "/api/repro/status"])
    def test_payload_is_compressed_only_for_a_client_that_accepts_gzip(self, repro_plan, route):
        with _repro_client(repro_plan) as c:
            packed = c.get(route, headers={"Accept-Encoding": "gzip, br"})
            plain = c.get(route, headers={"Accept-Encoding": "identity"})
        assert packed.headers["content-encoding"] == "gzip"
        assert "content-encoding" not in plain.headers
        assert packed.headers["vary"] == plain.headers["vary"] == "Accept-Encoding"
        assert packed.json() == plain.json() and packed.json()["steps"]

    def test_status_route_degrades_when_the_lock_cannot_be_read(
        self, repro_plan, monkeypatch
    ):
        """Without `tomllib` (Python < 3.11) the runner cannot read the lock; the
        payload keeps its shape and names the reason instead of failing."""
        def _boom(*args, **kwargs):
            raise plan_dashboard.ReproStateError("reading pytask.lock needs Python 3.11+")

        monkeypatch.setattr(plan_dashboard, "compute_status", _boom)
        with _repro_client(repro_plan) as c:
            resp = c.get("/api/repro/status")
        assert resp.status_code == 200
        body = resp.json()
        assert body["steps"] == [] and body["ok"] is False
        assert body["summary"]["total"] == 0
        assert "Python 3.11" in body["unavailable"]

    def test_tree_with_no_reproduction_sections_serves_empty_payloads(self, plan_root):
        with _repro_client(plan_root) as c:
            graph = c.get("/api/repro/graph").json()
            status = c.get("/api/repro/status").json()
        assert graph["steps"] == [] and graph["tasks"] == [] and graph["findings"] == []
        assert status["steps"] == [] and status["summary"]["total"] == 0
        assert status["ok"] is True

    def test_findings_travel_once_in_the_graph_payload(self, repro_plan):
        """The view reads findings off the graph; the status payload and the
        dependency block do not repeat them."""
        (repro_plan / "01-ingest" / "task.md").write_text(
            REPRO_INGEST.replace("sh code/fetch.sh", "[unclosed"), encoding="utf-8"
        )
        with _repro_client(repro_plan) as c:
            graph = c.get("/api/repro/graph").json()
            status = c.get("/api/repro/status").json()
        assert graph["findings"]
        assert "findings" not in status
        assert set(graph["dependencies"]) == {"tasks", "archived_tasks", "logical"}
        assert "task_edges" not in graph


# ---------------------------------------------------------------------------
# TestReproBuildRoutes — POST /api/repro/build runs `superra repro build` for a
# graph card, GET reports it, POST /api/repro/build/stop ends it, and GET
# /api/repro/explain answers the hover card.  The build route executes the
# commands the tree declares, so its refusals are pinned as tightly as its
# lifecycle.
# ---------------------------------------------------------------------------


def _read_repro_actions_flag(html: str) -> str:
    m = re.search(r"window\.REPRO_ACTIONS = (\w+);", html)
    assert m, "REPRO_ACTIONS not injected"
    return m.group(1)


def _wait_for(predicate, timeout=20.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.1)
    raise AssertionError("condition not reached in time")


class TestReproBuildRoutes:
    @pytest.fixture
    def plan(self, repro_plan, monkeypatch):
        """The repro fixture with a fetch step that writes its out after *SLOW* seconds,
        served on a loopback authority, building with this process's environment."""
        code = repro_plan.parent / "code"
        (code / "fetch.sh").write_text(
            '#!/bin/sh\nsleep "${SLOW:-0}"\nmkdir -p build\necho crsp > build/crsp.csv\n', encoding="utf-8")
        monkeypatch.setattr(plan_dashboard, "DOC_MODE", False)
        monkeypatch.setattr(plan_dashboard, "_login_env", lambda root: dict(os.environ, PWD=str(root)))
        monkeypatch.delenv("SLOW", raising=False)
        return repro_plan

    def _client(self, plan_root, base_url="http://127.0.0.1:8995"):
        return _client_for(plan_root, base_url=base_url)

    def _finish(self, c):
        return _wait_for(lambda: (lambda s: s if not s["running"] and s["job"] and "returncode" in s["job"] else None)(
            c.get("/api/repro/build").json()))

    # --- Render-time flag -------------------------------------------------

    def test_flag_true_for_live_page_even_off_loopback(self, plan, monkeypatch):
        with self._client(plan) as c:
            assert _read_repro_actions_flag(c.get("/").text) == "true"

    def test_flag_false_in_doc_mode_and_export(self, plan, monkeypatch):
        monkeypatch.setattr(plan_dashboard, "DOC_MODE", True)
        with self._client(plan) as c:
            assert _read_repro_actions_flag(c.get("/").text) == "false"
        monkeypatch.setattr(plan_dashboard, "DOC_MODE", False)
        html = plan_dashboard.generate_dashboard(plan).read_text("utf-8")
        assert _read_repro_actions_flag(html) == "false"

    # --- Refusals ---------------------------------------------------------

    def test_refuses_what_is_not_a_same_origin_request_for_a_graph_target(self, plan, monkeypatch):
        spawned = []
        monkeypatch.setattr(plan_dashboard, "_start_build_sync", lambda *a: spawned.append(a) or {})
        with self._client(plan) as c:
            ok = {"target": "01-ingest"}
            assert c.post("/api/repro/build", content=json.dumps(ok),
                          headers={"content-type": "text/plain"}).status_code == 415
            assert c.post("/api/repro/build", json=ok,
                          headers={"sec-fetch-site": "cross-site"}).status_code == 403
            assert c.post("/api/repro/build", json=ok,
                          headers={"host": "evil.example.com:8995"}).status_code == 403
            for bad in ("--force", "-j", "nope", "", " 01-ingest", "01-ingest\n", 7, None):
                assert c.post("/api/repro/build", json={"target": bad}).status_code == 400, bad
            assert not spawned
            assert c.post("/api/repro/build", json=ok).status_code == 200
            monkeypatch.setattr(plan_dashboard, "DOC_MODE", True)
            assert c.post("/api/repro/build", json=ok).status_code == 403
            assert c.post("/api/repro/build/stop", json={}).status_code == 403
        assert [a[1:] for a in spawned] == [("01-ingest", False, False)]

    def test_trusted_authority_names_this_machine_only(self, monkeypatch):
        monkeypatch.setenv(plan_dashboard.BUILD_HOSTS_ENV_VAR, "studio.tail1234.ts.net")
        own = socket.gethostname()
        for host in ("127.0.0.1:8995", "localhost", "[::1]:80", "100.64.0.7:8995",
                     own, own.split(".")[0] + ":8995", "studio.tail1234.ts.net"):
            assert plan_dashboard._is_trusted_authority(host), host
        for host in ("evil.example.com", "evil.example.com:8995", "", own + ".evil.example.com"):
            assert not plan_dashboard._is_trusted_authority(host), host

    def test_trusted_authority_includes_the_explicit_host_name(self, monkeypatch):
        """`--host <name>` prints that name in the startup URL, so the server
        must accept it as the Host of its own page."""
        assert not plan_dashboard._is_trusted_authority("mac.tailnet.example:8995")
        monkeypatch.setattr(plan_dashboard, "SERVE_HOST", "mac.tailnet.example")
        assert plan_dashboard._is_trusted_authority("mac.tailnet.example:8995")
        assert not plan_dashboard._is_trusted_authority("evil.example.com")

    def test_target_is_one_argv_element_after_the_separator(self):
        assert plan_dashboard._build_args("02-panel", True, True) == ["--only", "--force", "--", "02-panel"]
        assert plan_dashboard._build_args("01-ingest#fetch-crsp", False, False) == ["--", "01-ingest#fetch-crsp"]

    # --- Lifecycle --------------------------------------------------------

    def test_build_runs_reports_and_refreshes_state(self, plan):
        with self._client(plan) as c:
            assert c.get("/api/repro/build").json() == {"enabled": True, "running": False, "job": None, "steps": []}
            r = c.post("/api/repro/build", json={"target": "01-ingest#fetch-crsp"})
            assert r.status_code == 200, r.text
            assert r.json()["command"] == "superra repro build '01-ingest#fetch-crsp'"
            state = self._finish(c)
            status = {e["name"]: e for e in c.get("/api/repro/status").json()["steps"]}
        assert state["job"]["returncode"] == 0
        assert state["job"]["summary"] == "1 step(s): 1 executed"
        assert status["fetch-crsp"]["status"] == "fresh"
        assert status["fetch-crsp"]["duration"] is not None

    def test_only_request_scopes_the_build_and_a_blocked_build_lists_its_files(self, plan):
        """`only` reaches the runner as `--only`; a build whose step the download gate
        blocks returns the gate's file list as `detail`."""
        (plan.parent / "code" / "fetch.sh").unlink()
        with self._client(plan) as c:
            r = c.post("/api/repro/build", json={"target": "01-ingest#fetch-crsp", "only": True})
            assert r.status_code == 200, r.text
            assert r.json()["command"] == "superra repro build --only '01-ingest#fetch-crsp'"
            assert r.json()["only"] is True
            job = self._finish(c)["job"]
        assert job["returncode"] == 1
        assert job["summary"] == "1 step(s): 1 blocked"
        assert job["detail"][0].startswith("⊘ 1 step(s) cannot run here: 1 file(s) they read are not on this machine.")
        assert job["detail"][1].split()[:2] == ["code/fetch.sh", "-"]
        assert "no step produces it" in job["detail"][1]

    def test_build_summary_keeps_an_errors_lines_and_each_failed_or_blocked_block(self):
        log = "Execution scope: 1 step(s): a\nError: 2 file(s) are gone:\n  x.csv  1 B\n  y.csv  2 B\nTry --only.\n"
        assert plan_dashboard._build_summary(log) == (
            "Error: 2 file(s) are gone:", ["  x.csv  1 B", "  y.csv  2 B", "Try --only."])
        assert plan_dashboard._build_summary("✓ a  executed\n1 step(s): 1 executed\n") == ("1 step(s): 1 executed", [])
        stopped = ("✓ clean  executed\n⊘ join  blocked\n  1 input(s) not on this machine:\n"
                   "    Data/vendor.csv  2.4 MB  online-only here\n✗ report  failed\n  boom\n3 step(s): 1 executed, 1 blocked, 1 failed\n")
        assert plan_dashboard._build_summary(stopped) == ("3 step(s): 1 executed, 1 blocked, 1 failed", [
            "⊘ join  blocked", "  1 input(s) not on this machine:",
            "    Data/vendor.csv  2.4 MB  online-only here", "✗ report  failed", "  boom"])
        # The gate prints before any step runs: on a long build it is read from the log's opening lines.
        gate = ["⊘ 1 step(s) cannot run here: 1 file(s) they read are not on this machine. Steps …",
                "  Data/vendor.csv  2.4 MB  online-only here  (read by join)"]
        long_log = ["Execution scope: 42 step(s): …", *gate, *(f"✓ s{i}  executed" for i in range(41)),
                    "42 step(s): 41 executed, 1 blocked"]
        assert plan_dashboard._build_summary("\n".join(long_log[-40:]), "\n".join(long_log[:40])) == (
            "42 step(s): 41 executed, 1 blocked", gate)
        short_log = "\n".join([*gate, "1 step(s): 1 blocked"])
        assert plan_dashboard._build_summary(short_log, short_log) == ("1 step(s): 1 blocked", gate)
        many = "".join(f"✗ s{i}  failed\n  boom\n" for i in range(10)) + "10 step(s): 10 failed\n"
        detail = plan_dashboard._build_summary(many)[1]
        assert len(detail) == plan_dashboard.BUILD_DETAIL_LINES + 1 and detail[-1] == "… 8 more line(s) in the log"

    def test_running_build_reads_running_refuses_a_second_and_stops(self, plan, monkeypatch):
        monkeypatch.setenv("SLOW", "30")
        with self._client(plan) as c:
            assert c.post("/api/repro/build", json={"target": "01-ingest"}).status_code == 200
            state = _wait_for(lambda: (lambda s: s if s["steps"] else None)(c.get("/api/repro/build").json()))
            assert state["running"] and state["job"]["alive"]
            assert [s["name"] for s in state["steps"]] == ["fetch-crsp"]
            entry = {e["name"]: e for e in c.get("/api/repro/status").json()["steps"]}["fetch-crsp"]
            assert entry["running"] is True and entry["reason"] == "building now"
            assert entry["status"] != "failed"
            second = c.post("/api/repro/build", json={"target": "02-panel"})
            assert second.status_code == 409
            assert "another reproduction build" in second.json()["detail"]
            assert c.post("/api/repro/build/stop", json={}).status_code == 200
            state = self._finish(c)
            entry = {e["name"]: e for e in c.get("/api/repro/status").json()["steps"]}["fetch-crsp"]
        assert state["job"]["returncode"] != 0
        assert entry["status"] == "failed"
        with self._client(plan) as c:
            assert c.post("/api/repro/build/stop", json={}).status_code == 409

    def test_a_build_outside_the_dashboard_refuses_the_page(self, plan):
        """A CLI build holds the lock: the page cannot start or stop one, and a
        step a crashed build left in flight still reads interrupted."""
        from _repro_acceptance import mutation_lock
        from _repro_state import ensure_state_dir, runner_paths, write_run_record
        paths = runner_paths(plan.parent)
        ensure_state_dir(paths)
        write_run_record(paths, "fetch-crsp", {"outcome": "running", "started_at": 1.0, "pid": 999999})
        with mutation_lock(paths), self._client(plan) as c:
            state = c.get("/api/repro/build").json()
            assert state["running"] is True and state["steps"] == []
            entry = {e["name"]: e for e in c.get("/api/repro/status").json()["steps"]}["fetch-crsp"]
            assert entry["status"] == "failed" and entry["running"] is False
            assert c.post("/api/repro/build", json={"target": "01-ingest"}).status_code == 409
            assert c.post("/api/repro/build/stop", json={}).status_code == 409

    def test_stop_refuses_a_job_whose_pid_is_not_the_build(self, plan):
        """A job left without an exit code, whose pid now names another process,
        is not stopped."""
        from _repro_state import ensure_state_dir, runner_paths
        paths = runner_paths(plan.parent)
        ensure_state_dir(paths)
        plan_dashboard._write_job(paths, {"pid": os.getpid(), "target": "01-ingest", "started_at": 1.0})
        with self._client(plan) as c:
            assert c.get("/api/repro/build").json()["job"]["alive"] is False
            assert c.post("/api/repro/build/stop", json={}).status_code == 409

    def test_project_pages_are_served_sandboxed(self, plan):
        for name in ("page.html", "page.xht", "feed.rss", "fig.svg", "data.xml"):
            (plan.parent / name).write_text("<script>fetch('/api/repro/build')</script>", encoding="utf-8")
        (plan.parent / "fig.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        with self._client(plan) as c:
            for name in ("page.html", "page.xht", "feed.rss", "fig.svg", "data.xml"):
                policy = c.get(f"/files/{name}").headers.get("content-security-policy", "")
                assert policy.startswith("sandbox allow-scripts"), name
                assert "allow-same-origin" not in policy
            assert "content-security-policy" not in c.get("/files/fig.png").headers

    # --- Explain ----------------------------------------------------------

    def test_explain_answers_for_a_task_or_step_and_writes_nothing(self, plan):
        with self._client(plan) as c:
            task = c.get("/api/repro/explain", params={"target": "02-panel"})
            step = c.get("/api/repro/explain", params={"target": "01-ingest#fetch-crsp"})
            path = c.get("/api/repro/explain", params={"target": "code/fetch.sh"})
            unknown = c.get("/api/repro/explain", params={"target": "nope"})
        assert task.status_code == 200 and task.json()["kind"] == "task"
        assert [s["name"] for s in task.json()["steps"]] == ["merge-panel"]
        assert step.status_code == 200 and step.json()["steps"][0]["status"] == "missing"
        assert path.status_code == 200 and path.json()["kind"] == "path"
        assert path.json()["consumers"] == ["01-ingest#fetch-crsp"] and path.json()["producer"] is None
        assert path.json()["current_evidence"]
        assert unknown.status_code == 400
        assert not (plan.parent / ".superra-repro").exists() and not (plan / ".repro").exists()


    # --- Client estimate (node-backed) ------------------------------------

    @pytest.mark.skipif(_NODE is None, reason="node not available")
    def test_menu_estimate_and_command_follow_the_selection(self):
        defs = _extract_js_defs([
            "REPRO_STATES", "REPRO_GLYPHS", "REPRO_CLOUD", "_reproBuild", "reproStatusIndex", "reproStateOf",
            "reproChannels", "reproUnverifiedCause", "reproAbsentExternal", "reproWithin", "reproDuration", "reproShellWord", "reproBuildCommand", "reproBuildScope",
            "reproBuildEstimate", "reproGatedFiles", "formatArtifactBytes",
        ])
        # a (stale) -> b (fresh, stale through a) and y (unverified, stale through a); c missing; x unverified.
        # x and y read the online-only D/cloud.csv; nothing writes it.
        # `unavailable` is the server's list of a step's inputs not on this machine, each with the steps that write it.
        cloud = ("files:[{node:'D/cloud.csv',role:'dependency',outcome:'unknown',online_only:true,size:2048}],"
                 "unavailable:[{node:'D/cloud.csv',why:'not on this machine',size:2048,producers:[]}]")
        harness = (
            "var _reproData={graph:{steps:[{name:'a',task:'t1'},{name:'b',task:'t2'},{name:'c',task:'t2/sub'},{name:'x',task:'t2'},{name:'y',task:'t2'}],"
            "step_edges:[{from:'a',to:'b'},{from:'a',to:'y'}]},status:{steps:[{name:'a',status:'stale',duration:2},"
            "{name:'b',status:'stale',local_status:'fresh',origin:'a',duration:1},{name:'c',status:'missing',duration:null},"
            "{name:'x',status:'unverified',duration:3," + cloud + "},"
            "{name:'y',status:'stale',local_status:'unverified',origin:'a',duration:4," + cloud + "}]}};"
            "console.log(JSON.stringify({"
            "scope:reproBuildScope(_reproData.graph,'t2',false).sort(), up:reproBuildScope(_reproData.graph,'t2#b',true).sort(),"
            "only:reproBuildEstimate('t2#b','only'), chain:reproBuildEstimate('t2#b',''), task:reproBuildEstimate('t2',''),"
            "force:reproBuildEstimate('t2','force'), forceB:reproBuildEstimate('t2#b','force'), forceX:reproBuildEstimate('t2#x','force'),"
            "writtenFirst:reproGatedFiles([{name:'p'},{name:'c',unavailable:[{node:'o',why:'online-only here',producers:['p']}]}]),"
            "cmd:reproBuildCommand('t2#b','only'), plain:reproBuildCommand('t2',''),"
            # Last, since it rewrites a: its last run failed and it reads the online-only file.
            "failedBelow:(function(){var a=_reproData.status.steps[0];a.status='failed';"
            "a.unavailable=[{node:'D/cloud.csv',why:'not on this machine',size:2048,producers:[]}];return reproBuildEstimate('t2#b','force');})(),"
            # A never-built producer blocked on absent data: its consumer's input is absent too.
            "absentBelow:(function(){_reproData={graph:{steps:[{name:'p',task:'t'},{name:'c',task:'t'}],step_edges:[{from:'p',to:'c'}]},"
            "status:{steps:[{name:'p',status:'missing',duration:null,unavailable:[{node:'D/ext.csv',why:'not on this machine',size:null,producers:[]}],files:[{node:'D/ext.csv',role:'dependency',outcome:'unknown'},"
            "{node:'o/p.txt',role:'output',outcome:'absent'}]},{name:'c',status:'missing',duration:null,files:["
            "{node:'o/p.txt',role:'dependency',outcome:'absent'},{node:'o/c.txt',role:'output',outcome:'absent'}],"
            "unavailable:[{node:'o/p.txt',why:'missing',producers:['p']}]}]}};"
            "return reproBuildEstimate('t','');})(),"
            # --only selects A and C of A -> B -> C: A's failure reaches C only through B, which the build leaves out.
            "onlyChain:(function(){_reproData={graph:{steps:[{name:'A',task:'t1'},{name:'B',task:'t2'},{name:'C',task:'t1'}],"
            "step_edges:[{from:'A',to:'B'},{from:'B',to:'C'}]},status:{steps:[{name:'A',status:'failed',duration:1,"
            + cloud + "},{name:'B',status:'fresh',duration:1},{name:'C',status:'stale',duration:5}]}};"
            "return reproBuildEstimate('t1','only');})(),"
            # A directory out: the consumer of parts/a.csv waits on the blocked producer.
            "dirOut:(function(){_reproData={graph:{steps:[{name:'P',task:'t'},{name:'C',task:'t'}],"
            "step_edges:[{from:'P',to:'C',via:'parts/a.csv'}]},status:{steps:[{name:'P',status:'missing',duration:null,unavailable:[{node:'D/vendor.csv',why:'not on this machine',size:null,producers:[]}],files:["
            "{node:'D/vendor.csv',role:'dependency',outcome:'unknown'},{node:'parts',role:'output',outcome:'absent'}]},"
            "{name:'C',status:'missing',duration:null,files:[{node:'parts/a.csv',role:'dependency',outcome:'absent'}],"
            "unavailable:[{node:'parts/a.csv',why:'missing',producers:['P']}]}]}};"
            "return reproBuildEstimate('t','');})(),"
            # A fan-in: the blocked producer's output is online-only here, so the join cannot run either.
            "fanIn:(function(){_reproData={graph:{steps:[{name:'A',task:'t'},{name:'B',task:'t'},{name:'J',task:'t'}],"
            "step_edges:[{from:'A',to:'J',via:'o/a.txt'},{from:'B',to:'J',via:'o/b.txt'}]},status:{steps:["
            "{name:'A',status:'stale',duration:2,files:[{node:'o/a.txt',role:'output',outcome:'matches'}]},"
            "{name:'B',status:'stale',duration:1,unavailable:[{node:'D/cloud.csv',why:'not on this machine',size:2048,producers:[]}],files:[{node:'D/cloud.csv',role:'dependency',outcome:'unknown',online_only:true,size:2048},"
            "{node:'o/b.txt',role:'output',outcome:'unknown',online_only:true}]},"
            "{name:'J',status:'stale',duration:4,files:[{node:'o/a.txt',role:'dependency',outcome:'matches'},"
            "{node:'o/b.txt',role:'dependency',outcome:'unknown',online_only:true}],"
            "unavailable:[{node:'o/b.txt',why:'online-only here',producers:['B']}]}]}};"
            "return reproBuildEstimate('t','');})(),"
            # A glob reader: its own row for the literal wildcard reads absent, but the blocked producer's file is on disk.
            "globSaved:(function(){_reproData={graph:{steps:[{name:'P',task:'t'},{name:'C',task:'t'}],"
            "step_edges:[{from:'P',to:'C',via:'parts/*.csv'}]},status:{steps:[{name:'P',status:'missing',duration:null,unavailable:[{node:'D/vendor.csv',why:'not on this machine',size:null,producers:[]}],files:["
            "{node:'D/vendor.csv',role:'dependency',outcome:'unknown'},{node:'parts/a.csv',role:'output',outcome:null}]},"
            "{name:'C',status:'missing',duration:null,files:[{node:'parts/*.csv',role:'dependency',outcome:'absent'}]}]}};"
            "return reproBuildEstimate('t','');})(),"
            # Two producers behind one glob: the blocked one's file is gone, so the reader cannot run though the other can.
            "globMixed:(function(){_reproData={graph:{steps:[{name:'P1',task:'t'},{name:'P2',task:'t'},{name:'C',task:'t'}],"
            "step_edges:[{from:'P1',to:'C',via:'parts/*.csv'},{from:'P2',to:'C',via:'parts/*.csv'}]},status:{steps:["
            "{name:'P1',status:'missing',duration:null,unavailable:[{node:'D/vendor.csv',why:'not on this machine',size:null,producers:[]}],files:[{node:'D/vendor.csv',role:'dependency',outcome:'unknown'},"
            "{node:'parts/a.csv',role:'output',outcome:'absent'}]},"
            "{name:'P2',status:'stale',duration:2,files:[{node:'parts/b.csv',role:'output',outcome:'matches'}]},"
            "{name:'C',status:'stale',duration:4,files:[{node:'parts/*.csv',role:'dependency',outcome:'changed'}],"
            "unavailable:[{node:'parts/a.csv',why:'missing',producers:['P1']}]}]}};"
            "return reproBuildEstimate('t','');})(),"
            "root:reproBuildCommand('.','force')}));"
        )
        proc = subprocess.run([_NODE, "-e", defs + "\n" + harness], capture_output=True, text=True, timeout=20)
        assert proc.returncode == 0, proc.stderr
        out = json.loads(proc.stdout.strip().splitlines()[-1])
        assert out["scope"] == ["b", "c", "x", "y"] and out["up"] == ["a", "b"]
        assert out["only"] == "Nothing stale"
        assert out["chain"] == "1 step would run · ~2.0s by last runs · 1 more if their inputs change"
        assert out["task"] == ("2 steps would run · ~2.0s by last runs · 1 never ran · 1 more if their inputs change"
                               " · 1 need online-only files if their inputs change · 1 online-only, not run")
        # The runner's gate: forced x and y read D/cloud.csv, so they are blocked and the rest run.
        assert out["force"] == ("3 steps would run · ~3.0s by last runs · 1 never ran"
                                " · 2 blocked: 1 file not on this machine (2.0 KiB): D/cloud.csv")
        assert out["forceX"] == "Would run nothing: 1 file not on this machine (2.0 KiB): D/cloud.csv"
        # A blocked step whose last run failed skips the forced step below it.
        assert out["failedBelow"] == "Would run nothing: 1 file not on this machine (2.0 KiB): D/cloud.csv"
        assert out["absentBelow"] == "Would run nothing: 1 file not on this machine: D/ext.csv"
        assert out["dirOut"] == "Would run nothing: 1 file not on this machine: D/vendor.csv"
        assert out["globSaved"] == "1 step would run · 1 never ran · 1 blocked: 1 file not on this machine: D/vendor.csv"
        assert out["globMixed"] == ("1 step would run · ~2.0s by last runs"
                                    " · 2 blocked: 1 file not on this machine: D/vendor.csv")
        assert out["fanIn"] == ("1 step would run · ~2.0s by last runs"
                                " · 2 blocked: 1 file not on this machine (2.0 KiB): D/cloud.csv")
        assert out["onlyChain"] == ("1 step would run · ~5.0s by last runs"
                                    " · 1 blocked: 1 file not on this machine (2.0 KiB): D/cloud.csv")
        assert out["forceB"] == "2 steps would run · ~3.0s by last runs"
        assert out["writtenFirst"] == []
        assert out["cmd"] == "superra repro build 't2#b' --only"
        assert out["plain"] == "superra repro build t2"
        assert out["root"] == "superra repro build . --force"

class TestReproExportSnapshot:
    def _fragments(self, html):
        match = re.search(r"var STANDALONE_FRAGMENTS = (\{.*?\});\n", html, re.S)
        assert match, "standalone export carries no fragment map"
        return json.loads(match.group(1))

    def test_export_embeds_the_graph_and_status_snapshot(self, repro_plan):
        fragments = self._fragments(
            plan_dashboard.render_standalone_html(repro_plan)
        )
        graph = fragments["/api/repro/graph"]
        status = fragments["/api/repro/status"]
        assert [s["name"] for s in graph["steps"]] == [
            "fetch-crsp", "check-ingest", "merge-panel",
        ]
        assert [s["name"] for s in status["steps"]] == [
            "fetch-crsp", "check-ingest", "merge-panel",
        ]
        assert status["summary"]["missing"] == 3

class TestReproLockWatch:
    """A build rewrites the committed lock, which in a project not yet migrated
    sits at the project root, outside the watched plan root. The watcher adds
    that one file and turns a change to it into the `repro-updated` broadcast
    the view refreshes on."""

    def _reset(self):
        plan_dashboard._worktree_cache.clear()
        plan_dashboard._worktree_clients.clear()
        plan_dashboard._worktree_watchers.clear()
        plan_dashboard._worktree_locks.clear()

    def test_the_graph_cache_follows_the_state_directory(self, tmp_path):
        """A check step's stamp path is fixed when the graph is built; a moved state directory must rebuild it."""
        self._reset()
        root = tmp_path / "superRA"
        root.mkdir()
        _write_task_md(root / "task.md", "Root", "not-started", objective="seed")
        state = plan_dashboard._build_worktree_state("wt-a", root)
        before = plan_dashboard._repro_tree_signature(state)
        (tmp_path / ".superra-repro").mkdir()  # the state is now the root-level folder, until the runner moves it
        moved = plan_dashboard._repro_tree_signature(state)
        assert moved != before
        # A merge brings a root-level record in beside task-root ones: the graph carries a finding for it.
        (root / ".repro").mkdir()
        (root / ".repro" / "lock.json").write_text('{"version": 2, "steps": {}}\n', encoding="utf-8")
        (tmp_path / "repro-acceptance").mkdir()
        assert ("repro-acceptance",) in plan_dashboard._repro_tree_signature(state)

    @pytest.mark.parametrize("lock_ref", ["superRA/.repro/lock.json", "repro-lock.json"])
    def test_lock_change_broadcasts_repro_updated(self, tmp_path, lock_ref):
        import watchfiles

        loop = asyncio.new_event_loop()
        self._reset()
        root = tmp_path / "superRA"
        root.mkdir()
        _write_task_md(root / "task.md", "Root", "not-started", objective="seed")
        plan_dashboard._worktree_cache["wt-a"] = plan_dashboard._build_worktree_state(
            "wt-a", root
        )
        queue: asyncio.Queue[str] = asyncio.Queue(maxsize=256)
        plan_dashboard._worktree_clients["wt-a"] = {queue}

        async def _test():
            state = plan_dashboard._worktree_cache["wt-a"]
            lock = tmp_path / lock_ref
            lock.parent.mkdir(parents=True, exist_ok=True)
            lock.write_text('{"version": 2, "steps": {}}\n', encoding="utf-8")
            await plan_dashboard._rebuild_and_broadcast(
                state, {(watchfiles.Change.modified, str(lock))}
            )
            assert not queue.empty()
            assert "event: repro-updated" in queue.get_nowait()
            # The lock is not a task file: no tree rebuild rode along with it.
            assert queue.empty()

        try:
            loop.run_until_complete(_test())
        finally:
            self._reset()
            loop.close()


# ---------------------------------------------------------------------------
# Reproduction findings rendering (node-backed)
# ---------------------------------------------------------------------------


def _run_repro_render_node(harness_body):
    defs = _extract_js_defs([
        "REPRO_STATES", "REPRO_GLYPHS", "REPRO_CLOUD",
        "reproStatusIndex", "reproStateOf", "reproChannels", "reproUnverifiedCause", "reproAbsentExternal", "reproRollup", "reproTaskTitle", "reproHeadHTML",
        "reproProject", "reproWithin", "reproButton", "workspaceGraph", "workspaceTaskMatches", "workspaceLineage",
        "workspaceFilterCount", "workspaceStepIndex", "workspaceStepMatches", "workspaceFiltersForHash", "reproScopeHTML",
        "reproTasks", "reproStronglyConnected", "reproCycleMembers", "reproHierarchy",
        "reproHierarchyLayout", "reproGraphHTML", "reproEdgeLabel", "reproLogicalOnly", "parentPath",
        "reproLegendHTML", "reproFindingsHTML", "reproNodeId", "reproDuration",
        "reproRef", "reproTaskMark", "reproTaskStatus", "reproTaskLink", "navRowStatus", "navNodeId", "workspaceTaskTitle",
        "onReproClick", "reproNavigate", "reproHash", "fileFocusAnchor", "_projectMap",
        "_reproBuild", "reproActionsOn", "reproExplainable", "reproStepTarget", "reproTaskTarget",
        "reproIsRunning", "reproNodeMeta", "reproChipHTML", "reproBuildStatusHTML",
        "REPRO_FILE_TYPES", "REPRO_TYPE_OF", "reproLeaf", "reproFileType", "reproFileTypeTag",
        "_reproFilesMemo", "reproGlobRe", "reproFiles", "reproEdgeCarries", "_reproHiddenTypes", "reproEdgeTypes", "reproTypeFilter", "reproTypeMenuHTML", "reproStepCode",
        "escapeHtml", "escapeAttr",
    ])
    # drawReproView writes into a container and rebinds handlers; the harness
    # supplies just enough DOM and module state for the pure render path.
    shim = (
        "var _workspaceFilters={status:{neg:false,values:[]},steps:[],scope:{in:[],out:[]},lineage:[]};\n"
        "var _reproSelected='', _reproData=null, pathTitles={}, SEARCH_INDEX=[];\n"
        "var window={}; var _reproNav={selected:'',expanded:[]};\n"
        "var _reproNotice='', _reproLayoutCache=null, _reproViewNext='open', _reproPreserve='';\n"
        "var activeArtifactPath='',currentView='reproduction',activePath='', ACTIVE_WT='fixture', location={hash:''};\n"
        "var history={pushState:function(s,t,url){location.hash=url;}};\n"
        "var document={getElementById:function(id){return id==='view-reproduction'?box:null;}};\n"
        "function reproPortOwner(){return null;}\n"
        "function reproReaderControls(){}\n"
        "function reproBindViewport(){}\n"
        "function reproBindEdges(){}\n"
        "function reproSizeWorkspace(){}\n"
        "function reproFit(){}\n"
        "function reproOpen(){}\n"
        "function reproTransform(){}\n"
        "function reproBindHead(){}\n"
        "function reproBindExplain(){}\n"
        "function renderReproDetail(){}\n"
        "function reproApplySelection(){}\n"
    )
    body = _extract_js_defs(["drawReproView"])
    proc = subprocess.run(
        [_NODE, "-e", shim + defs + "\n" + body + "\n" + harness_body],
        capture_output=True, text=True, timeout=20,
    )
    assert proc.returncode == 0, f"node failed:\n{proc.stderr}"
    return json.loads(proc.stdout.strip().splitlines()[-1])


@pytest.mark.skipif(_NODE is None, reason="node not available")
class TestReproStatusBudget:
    """`/api/repro/status` shares one computation per worktree and answers
    within a time budget, since a computation with changed files to hash can
    run for minutes."""

    @pytest.fixture
    def status(self, tmp_path, monkeypatch):
        """A worktree state, the queue of one connected page, and a stand-in
        computation that counts its calls and waits while `hold` is set."""
        root = tmp_path / "superRA"
        root.mkdir()
        _write_task_md(root / "task.md", "Root", "not-started", objective="seed")
        state = plan_dashboard._build_worktree_state("wt-status", root)
        queue: asyncio.Queue[str] = asyncio.Queue(maxsize=16)
        monkeypatch.setitem(plan_dashboard._worktree_clients, "wt-status", {queue})
        monkeypatch.setattr(plan_dashboard, "_repro_status_slots", {})
        monkeypatch.setattr(plan_dashboard, "REPRO_STATUS_BUDGET", 0.05)
        calls, release = [], threading.Event()
        release.set()

        def compute(_state):
            calls.append(len(calls) + 1)
            number = calls[-1]
            assert release.wait(5)
            return {"steps": [{"name": f"run-{number}"}], "ok": True}

        monkeypatch.setattr(plan_dashboard, "_repro_status_payload", compute)
        return state, queue, calls, release

    def _run(self, coroutine):
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(coroutine)
        finally:
            loop.close()

    def test_concurrent_requests_share_one_computation(self, status):
        state, _queue, calls, _release = status

        async def scenario():
            return await asyncio.gather(*(plan_dashboard._repro_status_within_budget(state) for _ in range(3)))

        answers = self._run(scenario())
        assert calls == [1]
        assert all(a == {"steps": [{"name": "run-1"}], "ok": True} for a in answers)

    def test_a_slow_computation_answers_empty_then_announces_its_result(self, status):
        state, queue, calls, release = status

        async def scenario():
            release.clear()
            early = await plan_dashboard._repro_status_within_budget(state)
            assert early["refreshing"] is True and early["steps"] == []
            assert queue.empty()
            release.set()
            announced = await asyncio.wait_for(queue.get(), 5)
            assert "event: repro-updated" in announced
            # The refetch that announcement causes is answered without a new computation.
            return await plan_dashboard._repro_status_within_budget(state)

        late = self._run(scenario())
        assert late == {"steps": [{"name": "run-1"}], "ok": True}
        assert calls == [1]

    def test_a_slow_computation_answers_with_the_previous_result(self, status):
        state, queue, calls, release = status

        async def scenario():
            first = await plan_dashboard._repro_status_within_budget(state)
            assert "refreshing" not in first
            release.clear()
            stale = await plan_dashboard._repro_status_within_budget(state)
            release.set()
            await asyncio.wait_for(queue.get(), 5)
            return stale

        stale = self._run(scenario())
        assert stale == {"steps": [{"name": "run-1"}], "ok": True, "refreshing": True}
        assert calls == [1, 2]

    def test_a_request_after_a_state_change_does_not_join_an_older_computation(self, status):
        state, queue, calls, release = status

        async def scenario():
            release.clear()
            await plan_dashboard._repro_status_within_budget(state)  # run 1 is in flight
            plan_dashboard._invalidate_repro_status("wt-status")
            await plan_dashboard._repro_status_within_budget(state)  # starts run 2
            release.set()
            await asyncio.wait_for(queue.get(), 5)
            await asyncio.wait_for(queue.get(), 5)
            return await plan_dashboard._repro_status_within_budget(state)

        answer = self._run(scenario())
        assert calls == [1, 2]
        assert answer == {"steps": [{"name": "run-2"}], "ok": True}

    def test_state_changes_during_a_slow_computation_read_one_at_a_time(self, status, monkeypatch):
        """A run superseded while an older one reads never reads itself; the newest
        starts when the reader ends, and later requests get its result."""
        state, queue, calls, release = status
        compute = plan_dashboard._repro_status_payload
        reading, most = [0], [0]

        def counted(_state):
            reading[0] += 1
            most[0] = max(most[0], reading[0])
            try:
                return compute(_state)
            finally:
                reading[0] -= 1

        monkeypatch.setattr(plan_dashboard, "_repro_status_payload", counted)

        async def scenario():
            release.clear()
            for _ in range(3):  # run 1 reads; runs 2 and 3 wait
                stale = await plan_dashboard._repro_status_within_budget(state)
                assert stale["refreshing"] is True
                plan_dashboard._invalidate_repro_status("wt-status")
            waiting = await plan_dashboard._repro_status_within_budget(state)  # run 4
            assert waiting["refreshing"] is True
            release.set()
            for _ in range(4):
                await asyncio.wait_for(queue.get(), 5)
            return await plan_dashboard._repro_status_within_budget(state)

        answer = self._run(scenario())
        assert most == [1]
        assert calls == [1, 2]
        assert answer == {"steps": [{"name": "run-2"}], "ok": True}

    def test_a_slow_failure_is_reported_once_and_not_recomputed(self, status, monkeypatch):
        state, queue, _calls, release = status
        failures = []

        def boom(_state):
            failures.append(1)
            assert release.wait(5)
            raise RuntimeError("lock unreadable")

        monkeypatch.setattr(plan_dashboard, "_repro_status_payload", boom)

        async def scenario():
            release.clear()
            early = await plan_dashboard._repro_status_within_budget(state)
            assert early["refreshing"] is True
            release.set()
            await asyncio.wait_for(queue.get(), 5)
            return [await plan_dashboard._repro_status_within_budget(state) for _ in range(3)]

        answers = self._run(scenario())
        assert failures == [1]
        assert all("lock unreadable" in a["unavailable"] and "refreshing" not in a for a in answers)

    def test_a_late_failure_keeps_the_last_computed_result(self, status, monkeypatch):
        state, queue, calls, release = status
        good = plan_dashboard._repro_status_payload

        def boom(_state):
            assert release.wait(5)
            raise RuntimeError("lock unreadable")

        async def scenario():
            await plan_dashboard._repro_status_within_budget(state)  # run 1 computes
            monkeypatch.setattr(plan_dashboard, "_repro_status_payload", boom)
            release.clear()
            await plan_dashboard._repro_status_within_budget(state)  # fails late
            release.set()
            await asyncio.wait_for(queue.get(), 5)
            plan_dashboard._repro_status_slots["wt-status"].late_until = 0.0  # the late window has passed
            monkeypatch.setattr(plan_dashboard, "_repro_status_payload", good)
            release.clear()
            waiting = await plan_dashboard._repro_status_within_budget(state)
            release.set()
            await asyncio.wait_for(queue.get(), 5)
            return waiting

        waiting = self._run(scenario())
        assert waiting == {"steps": [{"name": "run-1"}], "ok": True, "refreshing": True}

    def test_a_poll_that_sees_a_build_end_starts_a_new_computation(self, status):
        state, _queue, calls, _release = status

        async def scenario():
            await plan_dashboard._repro_status_within_budget(state)
            slot = plan_dashboard._repro_status_slots["wt-status"]
            before = slot.generation
            plan_dashboard._note_build_state("wt-status", True)
            assert slot.generation == before
            plan_dashboard._note_build_state("wt-status", False)
            assert slot.generation == before + 1
            plan_dashboard._note_build_state("wt-status", False)
            assert slot.generation == before + 1

        self._run(scenario())
        assert calls == [1]

    def test_a_failed_computation_fails_the_request_that_waited(self, status, monkeypatch):
        state, _queue, _calls, _release = status

        def boom(_state):
            raise RuntimeError("status failed")

        monkeypatch.setattr(plan_dashboard, "_repro_status_payload", boom)
        with pytest.raises(RuntimeError, match="status failed"):
            self._run(plan_dashboard._repro_status_within_budget(state))
        assert plan_dashboard._repro_status_slots["wt-status"].run is None


class TestReproStateChannels:
    def test_cards_split_reported_and_own_state_and_the_legend_explains_both(self):
        """Border and label carry the reported state, the fill the step's own:
        tinted where they agree, empty when inherited, hatched when online-only."""
        out = _run_repro_render_node(
            "var box={innerHTML:'',querySelector:function(){return null;}};"
            "var steps=['clean','merge','join','rows','gate'].map(function(n){return {name:n,task:n==='rows'?'cloud':'est',kind:n==='gate'?'check':'build',deps:[],outs:[]};});"
            "var data={graph:{steps:steps,step_edges:[{from:'clean',to:'merge',via:'a'},{from:'clean',to:'join',via:'a'}],findings:[],"
            "  dependencies:{tasks:[{path:'est',title:'Est',status:'in-progress'},{path:'cloud',title:'Cloud',status:'in-progress'}],logical:[]}},"
            "  status:{steps:[{name:'clean',status:'stale'},{name:'merge',status:'stale',local_status:'fresh',origin:'clean'},"
            "    {name:'join',status:'stale',local_status:'unverified',origin:'clean'},{name:'rows',status:'unverified'},{name:'gate',status:'fresh'}]}};"
            "_reproNav.expanded=['est','cloud'];drawReproView(box, data);"
            "console.log(JSON.stringify({html: box.innerHTML}));"
        )
        html = out["html"]
        assert 'class="repro-node rp-stale" ' in html
        assert 'class="repro-node rp-stale rp-inherited"' in html and "stale · upstream" in html
        assert 'class="repro-node rp-stale rp-hatched"' in html and 'repro-cloud-tag' in html
        assert 'class="repro-node rp-unverified rp-hatched"' in html and "unverified · online-only" in html
        assert 'class="repro-node rp-fresh is-check"' in html
        assert 'class="rp-task rp-hatched' in html and html.count('class="rp-task rp-hatched') == 1
        assert "external" not in html
        assert "Fill · the step's own evidence" in html
        for fill in ("tinted", "empty", "hatched"):
            assert f"<strong>{fill}</strong>" in html
        assert 'repro-legend-item rp-unverified"' in html and "rp-unknown" not in html


@pytest.mark.skipif(_NODE is None, reason="node not available")
class TestReproFindingsRendering:
    def test_a_broken_task_card_is_marked_and_links_its_finding(self):
        """A task whose section failed to parse draws no steps; its card must not
        read like a task with none declared, and a depends_on-only edge must not
        read like a file edge."""
        out = _run_repro_render_node(
            "var box={innerHTML:'',querySelector:function(){return null;}};"
            "var data={graph:{steps:[],step_edges:[],"
            "  findings:[{severity:'error',task_path:'broken',message:'bad yaml'}],"
            "  dependencies:{tasks:[{path:'broken',title:'Broken',status:'in-progress'},"
            "    {path:'notes',title:'Notes',status:'in-progress'}],"
            "  logical:[{kind:'logical',from:'broken',to:'notes',declaration:'notes/task.md depends_on: broken'}]}},"
            "  status:{steps:[]}};"
            "drawReproView(box, data);"
            "console.log(JSON.stringify({html: box.innerHTML}));"
        )
        html = out["html"]
        assert 'class="rp-task is-error"' in html
        assert 'data-rp-action="finding" data-value="broken"' in html
        assert 'data-finding-task="broken"' in html
        assert 'class="rp-wire is-logical"' in html
