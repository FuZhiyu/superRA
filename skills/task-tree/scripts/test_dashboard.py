#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pytest", "httpx", "pyyaml", "fastapi", "jinja2"]
# ///
"""Tests for the dashboard page, its task and comment routes, documentation mode and search."""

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
from pathlib import Path
from unittest.mock import patch

import pytest

SCRIPTS_DIR = Path(__file__).parent
sys.path.insert(0, str(SCRIPTS_DIR))

import _dashboard_access
import _dashboard_export
import _dashboard_files
import _dashboard_launch
import _dashboard_live
import _dashboard_render
import _dashboard_state
import plan_dashboard
import cli
from _comments import (
    add_comment,
    delete_comment,
    load_comments,
    resolve_anchors,
    resolve_comment,
    split_into_blocks,
)
from conftest import _launch_state, _write_task_md, _write_tiny_png
from dashboard_fixtures import (
    task_root,
    client,
    require_chromium,
    _serve_live,
    _stop_live,
    _live_page,
    _export_page,
    _NODE,
    _extract_js_defs,
    _nested_tree,
    _client_for,
)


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


def _reader_error(worker, path):
    """What the reader process printed; the dashboard shows only a general message."""
    run = subprocess.run(["uv", "run", "--locked", "--no-build", "--script", str(worker), str(path), path.suffix],
                         capture_output=True, text=True, timeout=45)
    return f"reader exit {run.returncode}\n{run.stderr[-3000:]}"


@pytest.fixture
def postponed_task_root(tmp_path):
    """Task tree exercising postponed rendering: a postponed leaf, a sibling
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
def flow_task_root(tmp_path):
    """A task tree with one parent whose direct children form a branching
    dependency chain (a -> b, a -> c, b -> d) and a second parent whose
    children have no inter-child dependency.

    Statuses are deliberately varied so per-child fill colors are testable.
    """
    root = tmp_path / "superRA"
    root.mkdir()
    _write_task_md(root / "task.md", "Test Project", "not-started",
                   objective="A test tree.")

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
def flow_client(flow_task_root):
    """TestClient pointed at the branching-dependency task tree."""
    from starlette.testclient import TestClient

    _dashboard_state.TASK_ROOT = flow_task_root
    _dashboard_render._jinja_env = None
    _dashboard_state.rebuild_tree()
    with TestClient(plan_dashboard.app, raise_server_exceptions=True) as c:
        yield c


# ---------------------------------------------------------------------------
# TestServerRoutes
# ---------------------------------------------------------------------------

class TestServerRoutes:
    @pytest.mark.parametrize("doc_mode", [False, True])
    def test_healthz_reports_dashboard_identity(self, client, monkeypatch, doc_mode):
        """The launcher's reuse probe relies on this identity payload."""
        monkeypatch.setattr(_dashboard_state, "DOC_MODE", doc_mode)
        monkeypatch.setattr(_dashboard_state, "REPO_ID", "abc123repoid")
        resp = client.get("/healthz")
        assert resp.status_code == 200
        body = resp.json()
        assert body["service"] == "superra-dashboard"
        assert body["pid"] == os.getpid()
        assert body["doc_mode"] is doc_mode
        assert body["repo_id"] == "abc123repoid"
        assert re.fullmatch(r"\d+\.\d+\.\d+\S*", body["version"])

    def test_index_contains_workspace_shell(self, client):
        # The master-detail workspace renders an empty shell server-side; the
        # nav-tree and active-node regions are filled client-side from
        # /nav and /node, so the index no longer embeds the task-node tree.
        resp = client.get("/")
        assert resp.status_code == 200
        text = resp.text
        assert "Test Project" in text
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
        # Re-based subtree children (consumed by the shared search index)
        # present; out-of-subtree sibling absent.
        m = re.search(r"var SEARCH_INDEX = (\[.*?\]);", html)
        assert m is not None
        paths = {record["path"] for record in json.loads(m.group(1))}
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

    def test_share_downloads_the_open_tasks_subtree(self, task_root, require_chromium):
        with _live_page(task_root, "#/01-first") as page:
            with page.expect_download() as download:
                page.locator(".active-node-actions").get_by_role("button", name="Share").click()
            html = Path(download.value.path()).read_text("utf-8")
        assert "<title>First Task</title>" in html and "Second Task" not in html

    def test_page_links_the_current_script_and_style(self, client):
        """The page names the script and stylesheet by content version, so an edit
        reaches a browser holding a cached copy."""
        html = client.get("/").text
        version = _dashboard_render._asset_version()
        assert f'<script src="/static/dashboard.js?v={version}"></script>' in html
        assert f'<link rel="stylesheet" href="/static/dashboard.css?v={version}">' in html
        # The page may draw under a notch; the CSS insets keep controls clear of it.
        assert re.search(r'<meta name="viewport" content="[^"]*viewport-fit=cover', html)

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

    def test_an_edit_to_any_client_script_reaches_the_page_and_the_export(self, client, tmp_path, monkeypatch):
        shutil.copytree(SCRIPTS_DIR / "templates", tmp_path / "templates")
        monkeypatch.setattr(_dashboard_render, "_TEMPLATES_DIR", tmp_path / "templates")
        parts = sorted((tmp_path / "templates").glob("*.js"))
        assert parts
        for part in parts:
            before = client.get("/static/dashboard.js")
            cached = {"If-None-Match": before.headers["etag"]}
            assert client.get("/static/dashboard.js", headers=cached).status_code == 304
            version, marker = _dashboard_render._asset_version(), f"/* edited {part.name} </script> */"
            with part.open("a") as handle:
                handle.write(marker)
            after = client.get("/static/dashboard.js", headers=cached)
            assert after.status_code == 200 and after.text.count(marker) == 1, part.name
            assert _dashboard_render._asset_version() != version, part.name
            embedded = _dashboard_export._build_standalone_assets()["dashboard_js"]
            assert embedded == after.text.replace("</script", r"<\/script")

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
            ("hatex.js", "text/javascript"),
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

    def test_files_serves_existing_file(self, client, task_root):
        # Create a test file in the project root
        project_root = task_root.parent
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

    def test_file_peek_answers_kind_size_and_bounded_head(self, client, task_root):
        """The hover preview reads a stat plus at most PEEK_HEAD_BYTES, marks an
        image or PDF previewable only under the preview limit, and answers a
        missing output as not built rather than an error."""
        root = task_root.parent
        (root / "out").mkdir()
        (root / "out" / "table.csv").write_text("a,b\n" + "1,2\n" * 5000)
        _write_tiny_png(root / "out" / "fig.png")
        (root / "out" / "big.pdf").write_bytes(b"%PDF-1.4\n" + b"0" * (2 * 1024 * 1024 + 1))
        (root / "out" / "panel.parquet").write_bytes(b"PAR1\0\0")

        csv = client.get("/api/file-peek", params={"path": "out/table.csv"}).json()
        assert csv["kind"] == "text" and csv["truncated"]
        assert csv["head"].startswith("a,b\n1,2") and len(csv["head"]) == _dashboard_files.PEEK_HEAD_BYTES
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

    def test_file_peek_answers_an_online_only_file_from_its_stat(self, client, task_root, monkeypatch):
        """An `SF_DATALESS` file or folder, or a legacy Dropbox placeholder, is
        never opened or listed: the route returns `online_only` and the size the
        stat knows."""
        import builtins
        import _online_only
        root = task_root.parent
        (root / "cloud").mkdir()
        (root / "cloud" / "vendor.csv").write_text("v\n" * 1000)
        (root / "cloud" / "folder").mkdir()
        (root / "cloud" / "placeholder.csv").write_bytes(b"")
        dataless = {(i.st_dev, i.st_ino) for i in (os.stat(root / "cloud" / name) for name in ("vendor.csv", "folder"))}
        placeholder = os.path.realpath(root / "cloud" / "placeholder.csv")
        monkeypatch.setattr(_online_only, "file_flags",
                            lambda info: _online_only.SF_DATALESS if (info.st_dev, info.st_ino) in dataless else 0)
        monkeypatch.setattr(_online_only, "has_placeholder_xattr", lambda path: os.path.realpath(path) == placeholder)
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

    def test_data_preview_limits_csv_rows_columns_and_cells(self, client, task_root):
        columns = [f"col{i}" for i in range(40)]
        sample = '"<b>quoted, text</b>","line one\nline two",' + "x" * 500
        path = task_root.parent / "table.csv"
        path.write_text(",".join(columns) + "\n" + (sample + "\n") * 60)

        response = client.post("/api/data-preview", json={"path": "table.csv"})
        assert response.status_code == 200
        data = response.json()
        assert data["column_count"] == len(columns)
        assert data["columns"] == columns[:24]
        assert len(data["rows"]) == 50
        assert data["rows"][0][:2] == ["<b>quoted, text</b>", "line one\nline two"]
        assert len(data["rows"][0][2]) == 160 and data["rows"][0][2].endswith("…")

        path.write_text((",".join(columns) + "\n") * 10)
        hover = client.post("/api/data-preview", json={"path": "table.csv", "hover": True}).json()
        assert hover["column_count"] == len(columns)
        assert hover["columns"] == columns[:5] and len(hover["types"]) == 5
        assert hover["rows"] == [columns[:5]] * 5

        path.write_text('a,b\n1,"unclosed\n')
        assert client.post("/api/data-preview", json={"path": "table.csv"}).status_code == 422

    def test_data_preview_csv_types_and_bounded_records(self, client, task_root):
        import _data_preview

        path = task_root.parent / "table.csv"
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

    def test_data_preview_caps_input_and_response_bytes(self, client, task_root, monkeypatch):
        import _data_preview

        path = task_root.parent / "table.csv"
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
        monkeypatch.setattr(_dashboard_files, "_project_path", unexpected)
        url = "/api/data-preview"
        assert client.get(url).status_code == 405
        assert client.post(url, data={"path": "panel.arrow"}).status_code == 415
        for headers in ({"host": "untrusted.invalid"}, {"sec-fetch-site": "cross-site"}):
            assert client.post(url, json={"path": "panel.arrow"}, headers=headers).status_code == 403

    @pytest.mark.parametrize("extension", [".parquet", ".arrow", ".arrows", ".feather", ".dta"])
    def test_data_preview_real_binary_readers(self, client, task_root, extension):
        fixtures = SCRIPTS_DIR.parents[2] / "tests" / "fixtures" / "data-preview"
        # Format comes from the project entry, while authorization follows the link.
        target = task_root.parent / "data"
        shutil.copyfile(fixtures / ("panel" + extension), target)
        link = task_root.parent / ("table" + extension)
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

    def test_data_preview_arrow_large_batches_and_partial_results(self, client, task_root, tmp_path, monkeypatch):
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
                        "--fixtures", str(task_root.parent)], check=True, timeout=45)
        monkeypatch.setattr(_data_preview, "__file__", str(tmp_path / "_data_preview.py"))

        def sample(name):
            response = client.post("/api/data-preview", json={"path": name})
            assert response.status_code == 200, response.text + _reader_error(worker, task_root.parent / name)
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

    def test_data_preview_serves_requests_during_native_decode(self, client, task_root, tmp_path, monkeypatch):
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
        shutil.copyfile(fixtures / "groups.feather", task_root.parent / "groups.feather")
        (task_root.parent / "status.csv").write_text("ok\n1\n")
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

    def test_symlinked_folders_and_declared_external_paths_are_readable(self, task_root, tmp_path_factory):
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
        (task_root.parent / "data").symlink_to(outside, target_is_directory=True)
        task = task_root / "05-external"
        task.mkdir()
        (task / "task.md").write_text(
            "---\ntitle: External output\nstatus: in-progress\n---\n\n## Objective\n\nWrite outside.\n\n"
            f"## Reproduction\n\n```yaml\nsteps:\n  - name: ext\n    cmd: echo hi\n    outs: [{external / 'result.csv'}]\n```\n"
        )
        with _client_for(task_root) as c:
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
            wt = _dashboard_state._launch_wt_id
            gen = _dashboard_live.sse_events(_req())
            resp = await gen
            body_iter = resp.body_iterator
            first = await body_iter.__anext__()
            assert "heartbeat" in first
            assert resp.media_type == "text/event-stream"
            # The client registered itself and started the launch watcher.
            assert wt in _dashboard_state._worktree_clients
            assert wt in _dashboard_state._worktree_watchers
            # Closing the stream removes the queue and stops the watcher.
            await body_iter.aclose()
            assert wt not in _dashboard_state._worktree_clients
            assert wt not in _dashboard_state._worktree_watchers

        try:
            loop.run_until_complete(_test())
        finally:
            _dashboard_state._worktree_clients.clear()
            _dashboard_state._worktree_watchers.clear()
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
            wt = _dashboard_state._launch_wt_id
            gen = _dashboard_live.sse_events(_req())
            resp = await gen
            body_iter = resp.body_iterator
            await body_iter.__anext__()  # initial heartbeat

            queue = next(iter(_dashboard_state._worktree_clients[wt]))
            for _ in range(queue.maxsize):
                queue.put_nowait("filler")
            assert _dashboard_live._open_connection_count() == 1

            # Overflow it exactly the way production broadcasts do.
            await _dashboard_state._broadcast("full-reload", "{}", wt)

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
            assert wt not in _dashboard_state._worktree_clients
            assert _dashboard_live._open_connection_count() == 0

        try:
            loop.run_until_complete(_test())
        finally:
            _dashboard_state._worktree_clients.clear()
            _dashboard_state._worktree_watchers.clear()
            loop.close()

    def test_comment_api_crud(self, client, task_root):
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

    def test_comments_summary_counts_unresolved(self, client, task_root):
        """GET /api/comments/summary returns counts of unresolved comments per task."""
        # Add comments to different tasks
        add_comment(task_root / "01-first", "Objective", 0, "p1", "body1", author="u")
        add_comment(task_root / "01-first", "Results", 0, "p2", "body2", author="u")
        add_comment(task_root / "02-second", "Objective", 0, "p3", "body3", author="u")

        resp = client.get("/api/comments/summary")
        assert resp.status_code == 200
        data = resp.json()
        assert data["01-first"] == 2
        assert data["02-second"] == 1
        assert "03-third" not in data  # no comments

    def test_comments_summary_excludes_resolved(self, client, task_root):
        """Resolved comments are not counted in the summary."""
        c = add_comment(task_root / "01-first", "Objective", 0, "p", "body", author="u")
        resolve_comment(task_root / "01-first", c.id)

        resp = client.get("/api/comments/summary")
        assert resp.status_code == 200
        data = resp.json()
        # c is resolved, so 01-first should not appear (count == 0)
        assert "01-first" not in data

    def test_comments_summary_nested_tasks(self, client, task_root):
        """Summary includes comments on nested child tasks."""
        child = task_root / "01-first" / "sub"
        child.mkdir()
        _write_task_md(child / "task.md", "Sub Task", "not-started",
                       objective="A child.")
        _dashboard_state.rebuild_tree()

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

    def test_comment_create_refuses_a_blind_or_cross_site_post(self, client, task_root):
        """A sandboxed project page from /files/ can send a text/plain POST
        without a preflight; create takes same-origin JSON only."""
        url = "/api/task/01-first/comment"
        body = json.dumps({"section": "Objective", "block_index": 0, "body": "forged"})
        json_type = {"content-type": "application/json"}
        assert client.post(url, content=body, headers={"content-type": "text/plain"}).status_code == 415
        assert client.post(url, content=body, headers={**json_type, "sec-fetch-site": "cross-site"}).status_code == 403
        assert client.post(url, content=body, headers={**json_type, "host": "evil.example.com:8995"}).status_code == 403
        assert load_comments(task_root / "01-first") == []

    @pytest.mark.parametrize("method", ["PATCH", "DELETE"])
    def test_comment_edit_resolve_delete_refuse_cross_site(self, client, task_root, method):
        """Edit, resolve, and delete need a trusted Host and a same-origin
        Sec-Fetch-Site; a body-less same-origin request still works."""
        c = add_comment(task_root / "01-first", "Objective", 0, "p", "keep", author="u")
        url = f"/api/task/01-first/comment/{c.id}"
        edit = {"content": json.dumps({"body": "forged"})} if method == "PATCH" else {}
        for headers in ({"sec-fetch-site": "cross-site"}, {"sec-fetch-site": "same-site"},
                        {"host": "evil.example.com:8995"}):
            assert client.request(method, url, headers=headers, **edit).status_code == 403
        [kept] = load_comments(task_root / "01-first")
        assert (kept.body, kept.resolved) == ("keep", False)
        assert client.request(method, url, headers={"sec-fetch-site": "same-origin"}).status_code == 200


# ---------------------------------------------------------------------------
# TestComments
# ---------------------------------------------------------------------------

class TestComments:
    def test_load_comments_empty_for_missing(self, tmp_path):
        assert load_comments(tmp_path) == []

    def test_a_comment_on_a_removed_task_fails(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            add_comment(tmp_path / "gone", "Objective", 0, "p", "text", author="u")
        assert not (tmp_path / "gone").exists()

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

    @pytest.mark.parametrize("body, index", [
        ("## Objective\n\nOriginal.\n\nSecond.\n", 0),
        ("## Objective\n\nNew first.\n\nOriginal.\n", 1),
        ("## Objective\n\nChanged.\n", None),
        ("## Results\n\nOriginal.\n", None),
    ])
    def test_comment_follows_its_block_only_within_the_same_section(self, body, index):
        from _comments import Comment, CommentAnchor
        anchor = CommentAnchor(section="Objective", block_index=0, text_preview="Original.")
        comment = Comment(id=1, author="u", timestamp="2026-01-01", resolved=False,
                          anchor=anchor, body="test")
        resolved, = resolve_anchors([comment], body)
        assert resolved.orphaned is (index is None)
        if index is not None:
            assert resolved.anchor.block_index == index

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
# TestTemplateRendering
# ---------------------------------------------------------------------------

class TestTemplateRendering:
    def setup_method(self):
        """Reset the Jinja env so each test gets a clean state."""
        _dashboard_render._jinja_env = None

    def test_nav_row_carries_task_status_and_update_target(self, task_root):
        _dashboard_state.TASK_ROOT = task_root
        _dashboard_state.rebuild_tree()
        task = _launch_state().task_index["01-first"]
        html = _dashboard_render._render_nav_node(task)
        assert 'sse-swap="task:01-first"' in html
        assert 'hx-swap="outerHTML settle:0ms"' in html  # a later settle folds the reopened branches
        assert "badge-approved" in html
        assert 'data-path="01-first"' in html

    def test_render_nav_node_shows_parse_error(self, task_root):
        """A task carrying `parse_error` renders a visible error badge, so a
        broken task.md is a loud client-side signal, not silent staleness."""
        import dataclasses

        _dashboard_state.TASK_ROOT = task_root
        _dashboard_state.rebuild_tree()
        task = _launch_state().task_index["01-first"]
        errored = dataclasses.replace(task, parse_error="UnicodeDecodeError: boom")
        html = _dashboard_render._render_nav_node(errored)
        assert 'data-parse-error="true"' in html
        assert "badge-error" in html

        # A task with no parse error renders neither.
        clean_html = _dashboard_render._render_nav_node(task)
        assert "data-parse-error" not in clean_html
        assert "badge-error" not in clean_html

    def test_postponed_renders_badge_and_status(self, postponed_task_root):
        _dashboard_state.TASK_ROOT = postponed_task_root
        _dashboard_state.rebuild_tree()
        task = _launch_state().task_index["01-postponed-leaf"]
        html = _dashboard_render._render_nav_node(task)
        assert "badge-postponed" in html
        assert 'data-status="postponed"' in html

    def test_root_or_children_template_is_shared_and_precompiled(self, task_root):
        """`/nav` and the standalone export render the root-or-children
        fragment from one cached compiled Template, not a fresh
        `from_string` recompile per call."""
        _dashboard_state.TASK_ROOT = task_root
        _dashboard_state.rebuild_tree()
        state = _launch_state()

        html = _dashboard_render._render_root_or_children(state.root_task)
        tmpl_after_first_call = _dashboard_render._root_or_children_tmpl
        assert tmpl_after_first_call is not None
        assert "01-first" in html

        _dashboard_render._render_root_or_children(state.root_task)
        # Second call reuses the same compiled Template object.
        assert _dashboard_render._root_or_children_tmpl is tmpl_after_first_call

    def test_vscode_link_filter(self, task_root):
        _dashboard_state.TASK_ROOT = task_root
        env = _dashboard_render._get_jinja_env()
        result = env.filters["vscode_link"]("src/main.py", "/project")
        assert result == "vscode://file//project/src/main.py"

    def test_file_url_filter(self, task_root):
        _dashboard_state.TASK_ROOT = task_root
        env = _dashboard_render._get_jinja_env()
        result = env.filters["file_url"]("images/fig1.png")
        assert result == "/files/images/fig1.png"

    def test_script_payload_escapes_closing_script_tag(self, task_root):
        """</script> in markdown content must be escaped so it cannot break out
        of the <script type="text/x-markdown"> payload container.

        (The payload used to live in a <template> element — hence the old test
        name — but was moved to a <script type="text/x-markdown"> tag, whose
        only breakout sequence is </script>.)
        """
        _dashboard_state.TASK_ROOT = task_root

        # Write a task whose body contains a literal </script>
        task_md = task_root / "01-first" / "task.md"
        content = task_md.read_text()
        content = content.replace("Complete step 1.", "Use </script> tag in code.")
        task_md.write_text(content)
        _dashboard_state.rebuild_tree()

        state = _launch_state()
        task = state.task_index["01-first"]
        html = _dashboard_render._render_node_body(task, state.project_root)
        # The content's </script> is backslash-escaped to <\/script> so it does
        # not prematurely close the payload container.
        assert "<\\/script>" in html


@pytest.mark.usefixtures("require_chromium")
class TestTouchPolishRendered:
    """Touch controls rendered by the live server."""

    _serve = staticmethod(_serve_live)
    _stop = staticmethod(_stop_live)

    @pytest.mark.parametrize("touch", [True, False])
    def test_tap_targets_and_press_feedback_follow_the_pointer(self, task_root, touch):
        """A finger gets 44px targets and a press colour in place of the browser's
        gray flash; a mouse keeps the dense layout."""
        with _live_page(task_root, viewport={"width": 1024, "height": 768}, has_touch=touch, is_mobile=touch) as page:
            page.wait_for_selector(".task-row > .task-toggle:not(.leaf)")
            sizes = page.evaluate("""() => {
                const box = s => { const r = document.querySelector(s).getBoundingClientRect(); return Math.min(r.width, r.height); };
                return [box('.task-row > .task-toggle:not(.leaf)'), box('.theme-toggle'),
                        parseFloat(getComputedStyle(document.querySelector('#pin-toggle'), '::before').width) || 0];
            }""")
            assert all(size >= 43.5 for size in sizes) if touch else all(size < 40 for size in sizes), sizes
            flash = page.locator('.task-node[data-path="01-first"] > .task-row').evaluate(
                "row => getComputedStyle(row).webkitTapHighlightColor")
            assert (flash == "rgba(0, 0, 0, 0)") is touch, flash
            # Scrolling past the end of either region leaves the page still.
            assert page.evaluate("['#nav-tree', '#task-preview'].map(s => "
                                 "getComputedStyle(document.querySelector(s)).overscrollBehaviorY)") == ["contain"] * 2
            if touch:
                row = page.locator('.task-node[data-path="01-first"] > .task-row')
                row.hover()
                resting = row.evaluate("row => getComputedStyle(row).backgroundColor")
                page.mouse.down()
                page.wait_for_function("""before => getComputedStyle(document.querySelector(
                    '.task-node[data-path="01-first"] > .task-row')).backgroundColor !== before""", arg=resting)
                page.mouse.up()

    def test_controls_stay_inside_the_safe_area(self, task_root):
        """A notch or a home indicator covers no control."""
        with _live_page(task_root, viewport={"width": 844, "height": 390}, has_touch=True, is_mobile=True) as page:
            page.wait_for_selector("#nav-tree .task-row", state="attached")
            page.context.new_cdp_session(page).send(
                "Emulation.setSafeAreaInsetsOverride",
                {"insets": {"top": 31, "right": 47, "bottom": 21, "left": 59}})
            page.wait_for_function("""() => {
                const header = getComputedStyle(document.querySelector('.header'));
                return header.paddingTop === '31px' && header.paddingRight === '47px' && header.paddingLeft === '59px'
                    && getComputedStyle(document.body).paddingBottom === '21px';
            }""")

    def test_drawer_hides_its_resizer_until_opened(self, task_root):
        with _live_page(task_root, viewport={"width": 390, "height": 780}, has_touch=True, is_mobile=True) as page:
            page.wait_for_selector("#nav-tree .task-row", state="attached")
            assert page.locator("#sidebar-resizer").is_hidden()
            assert page.locator("#sidebar-rail").is_hidden()
            page.click("#nav-hamburger")
            page.locator("#sidebar-resizer").wait_for()

    def test_caret_hit_box_is_44_tall_on_touch(self, task_root):
        """On a coarse/touch render the non-leaf `.task-toggle` caret must measure
        >=44px tall — the regression that caught the shadowed coarse rule (the
        caret was stuck at 16x16 because the later base rule won on source
        order)."""
        from playwright.sync_api import sync_playwright
        port, t = self._serve(task_root)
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

    def test_touch_header_and_drawer_across_rotation(self, task_root):
        from playwright.sync_api import sync_playwright
        port, t = self._serve(task_root)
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
                assert page.locator("#project-info .project-title").is_visible()
                assert page.locator("#summary-bar, .task-progress").count() == 0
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


@pytest.mark.usefixtures("require_chromium")
class TestCommentActionsRendered:
    """Resolve and delete send a body-less PATCH and DELETE; the header-only
    same-origin guard must still pass the page's own requests."""

    _serve = staticmethod(_serve_live)
    _stop = staticmethod(_stop_live)

    def test_resolve_and_delete_from_the_page(self, task_root):
        from playwright.sync_api import sync_playwright
        add_comment(task_root / "01-first", "Objective", 0, "Complete step 1.", "check this", author="u")
        port, t = self._serve(task_root)
        try:
            with sync_playwright() as p:
                b = p.chromium.launch()
                pg = b.new_page()
                pg.goto(f"http://127.0.0.1:{port}/#/01-first", wait_until="domcontentloaded")
                item = pg.locator(".comment-item", has_text="check this")
                item.wait_for(timeout=5000)
                item.locator("button", has_text="Resolve").click()
                pg.wait_for_selector(".comment-item.comment-resolved", timeout=5000)
                assert load_comments(task_root / "01-first")[0].resolved
                pg.locator(".comment-item button", has_text="Delete").click()
                pg.wait_for_function("() => !document.querySelector('.comment-item')", timeout=5000)
                b.close()
            assert load_comments(task_root / "01-first") == []
        finally:
            self._stop(t)

    def test_refused_write_shows_its_reason(self, task_root, monkeypatch):
        from playwright.sync_api import sync_playwright
        add_comment(task_root / "01-first", "Objective", 0, "Complete step 1.", "check this", author="u")
        monkeypatch.setattr(_dashboard_access, "_is_trusted_authority", lambda authority: False)
        port, t = self._serve(task_root)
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
            assert not load_comments(task_root / "01-first")[0].resolved
        finally:
            self._stop(t)


@pytest.mark.usefixtures("require_chromium")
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

    def _serve(self, task_root):
        import threading

        import uvicorn

        _dashboard_state.TASK_ROOT = task_root
        _dashboard_render._jinja_env = None
        _dashboard_state.rebuild_tree()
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
        _dashboard_live._server = server

        def _run():
            asyncio.set_event_loop(loop)
            loop.run_until_complete(server.serve())

        t = threading.Thread(target=_run, daemon=True)
        t.start()
        assert _dashboard_launch._wait_for_bind(port, timeout=5.0), "server did not bind"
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
            state = _dashboard_state._worktree_cache[_dashboard_state._launch_wt_id]
            updated = dc_replace(state.task_index[task_path], title=new_title)
            _dashboard_state._replace_node_in_tree(state, updated)
            fragment = _dashboard_render._render_nav_node(updated)
            await _dashboard_state._broadcast(f"task:{task_path}", fragment, state.wt_id)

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


@pytest.mark.usefixtures("require_chromium")
class TestSidebarStatePreservation:
    # Whether the active row, or the open file's, is inside the sidebar's view.
    IN_VIEW = """() => { const nav = document.getElementById('nav-tree'), box = nav.getBoundingClientRect(),
        row = nav.querySelector('.attachment-file-row.nav-active') || nav.querySelector('.task-row.nav-active');
        const r = row && row.getBoundingClientRect();
        return !!r && r.height > 0 && r.top >= box.top - 1 && r.bottom <= box.bottom + 1; }"""
    # Sidebar rows arrive late, as over a remote connection.
    SLOW_ROWS = """() => { const load = window.fetch; window._rowLoads = 0; window.fetch = async (url, options) => {
        if (/^\\/nav/.test(String(url))) { _rowLoads++; await new Promise(done => setTimeout(done, 150)); }
        return load(url, options); }; }"""

    @staticmethod
    def _tall_tree(tmp_path):
        root = _nested_tree(tmp_path)
        for name in (*(f"0{i:02}" for i in range(30)), *(f"z{i:02}" for i in range(30))):
            (root / name).mkdir()
            _write_task_md(root / name / "task.md", f"Leaf {name}", "not-started", objective="Text.")
        return root

    def test_deep_link_opens_every_level_down_to_the_children(self, tmp_path):
        with _live_page(_nested_tree(tmp_path), "#/a/b/c") as page:
            page.wait_for_selector("#task-a-b-c .nav-active")
            page.wait_for_selector("#task-a-b-c-d > .task-row")
            assert not page.locator("#task-x-b-c-d").count()

    def test_added_task_leaves_open_branches_open(self, tmp_path):
        """A rebuild reopens a lazy branch away from the selected task, one level
        at a time, and leaves a folded branch folded."""
        root = _nested_tree(tmp_path)
        with _live_page(root, "#/") as page:
            for path in ("x", "x-b", "x-b-c", "x-b-c-d", "x-b-c-d-e"):
                caret = page.locator(f"#task-{path} > .task-row > .task-toggle")
                caret.wait_for()
                if not page.locator(f"#task-{path} > .task-children > .task-node").first.is_visible():
                    caret.click()
            page.wait_for_selector("#task-x-b-c-d-e-f > .task-row")
            assert not page.locator("#task-a-b").is_visible()
            page.wait_for_function("_sseSource && _sseSource.readyState === 1")
            (root / "z").mkdir()
            _write_task_md(root / "z/task.md", "Added", "not-started")
            page.wait_for_selector("#task-z > .task-row")
            page.wait_for_selector("#task-x-b-c-d-e-f > .task-row")
            assert not page.locator("#task-a-b").is_visible()

    def test_saved_ancestors_leave_open_branches_on_screen(self, tmp_path):
        """A status change saves a task and every task above it, while a deep
        branch reloads in several requests."""
        root = _nested_tree(tmp_path)
        with _live_page(root, "#/a/b/c/d/e") as page:
            page.wait_for_selector("#task-a-b-c-d-e-f > .task-row")
            page.wait_for_function("_sseSource && _sseSource.readyState === 1")
            page.evaluate(self.SLOW_ROWS)
            paths = ("a/b/c/d/e", "a/b/c/d", "a/b/c", "a/b", "a", "")
            for path in paths:
                _write_task_md(root / path / "task.md", f"Saved {path or 'root'}", "in-progress", objective="Text.")
                page.wait_for_timeout(100)
            for path in paths:
                page.wait_for_function("path => pathTitles[path || 'a'].startsWith('Saved')", arg=path)
            page.wait_for_timeout(1200)
            for path in (*paths, "a/b/c/d/e/f"):
                assert page.locator(f"#task-{path.replace('/', '-') or 'root'} > .task-row").is_visible(), path
            assert page.locator("#task-a-b-c-d-e > .task-row.nav-active").count() == 1
            assert not page.locator("#task-x-b").is_visible()

    def test_saved_ancestor_leaves_a_folded_branch_folded(self, tmp_path):
        root = _nested_tree(tmp_path)
        with _live_page(root, "#/a/b/c/d/e") as page:
            page.wait_for_selector("#task-a-b-c-d-e-f > .task-row")
            page.wait_for_function("_sseSource && _sseSource.readyState === 1")
            page.locator("#task-a-b-c-d > .task-row > .task-toggle").click()
            _write_task_md(root / "a/task.md", "Saved", "in-progress", objective="Text.")
            page.wait_for_function("pathTitles['a'] === 'Saved'")
            page.wait_for_timeout(300)
            assert page.locator("#task-a-b-c-d > .task-row").is_visible()
            assert not page.locator("#task-a-b-c-d-e > .task-row").is_visible()
            # Unfolding it shows the branches that were open below.
            page.locator("#task-a-b-c-d > .task-row > .task-toggle").click()
            page.wait_for_selector("#task-a-b-c-d-e-f > .task-row")

    def test_saved_task_leaves_filtered_subtasks_hidden(self, tmp_path):
        root = _nested_tree(tmp_path)
        with _live_page(root, "#/a/b") as page:
            page.wait_for_selector("#task-a-b-c > .task-row")
            page.wait_for_function("_sseSource && _sseSource.readyState === 1 && SEARCH_INDEX.length")
            page.evaluate("_workspaceFilters.scope.out = ['a/b/c']; applyWorkspaceFilters(true)")
            page.wait_for_selector("#task-a-b-c", state="hidden")
            _write_task_md(root / "a/task.md", "Saved", "not-started", objective="Text.")
            page.wait_for_function("pathTitles['a'] === 'Saved'")
            page.wait_for_timeout(300)
            assert page.locator("#task-a-b > .task-row").is_visible()
            assert page.locator("#task-a-b-c").evaluate("el => el.style.display") == "none"

    def test_active_row_stays_put_while_the_tree_changes_above_it(self, tmp_path):
        """Tasks, attachments and saves above the active row must not push it
        out of the sidebar, including where the browser has no scroll anchoring."""
        root = self._tall_tree(tmp_path)
        with _live_page(root, "#/a/b/c", viewport={"width": 1200, "height": 420}) as page:
            page.add_style_tag(content="#nav-tree { overflow-anchor: none }")
            page.wait_for_selector("#task-a-b-c-d > .task-row")
            page.wait_for_function("_sseSource && _sseSource.readyState === 1")
            page.wait_for_timeout(300)
            row = page.locator(".task-row.nav-active")
            before = row.bounding_box()["y"]

            def assert_in_place(change):
                assert page.evaluate(self.IN_VIEW), change
                assert abs(row.bounding_box()["y"] - before) <= 1, change

            assert_in_place("opened")

            (root / "00-new").mkdir()
            _write_task_md(root / "00-new/task.md", "New", "not-started", objective="Text.")
            page.wait_for_selector("#task-00-new > .task-row", state="attached")
            page.wait_for_timeout(300)
            assert_in_place("a new task above")

            for i in range(6):
                (root / f"0{i:02}/attachments").mkdir()
                (root / f"0{i:02}/attachments/note.md").write_text("Note.")
            page.wait_for_function("document.querySelectorAll('#nav-tree .attachment-branch').length === 6")
            assert_in_place("attachments above")

            _write_task_md(root / "a/task.md", "Saved", "not-started", objective="Text.")
            page.wait_for_function("pathTitles['a'] === 'Saved'")
            page.wait_for_timeout(300)
            assert_in_place("a saved ancestor")

            # A reader who scrolled away to look elsewhere stays there.
            page.evaluate("document.getElementById('nav-tree').scrollTop = 0")
            _write_task_md(root / "a/task.md", "Saved again", "not-started", objective="Text.")
            page.wait_for_function("pathTitles['a'] === 'Saved again'")
            page.wait_for_timeout(300)
            assert page.evaluate("document.getElementById('nav-tree').scrollTop") == 0

            # Selecting a task brings its row back, with room around it.
            page.evaluate("setActive('a/b')")
            page.wait_for_function(self.IN_VIEW)
            room = page.evaluate("""() => { const box = document.getElementById('nav-tree').getBoundingClientRect(),
                row = document.querySelector('.task-row.nav-active').getBoundingClientRect();
                return Math.min(row.top - box.top, box.bottom - row.bottom); }""")
            assert room > 60

    def test_clearing_a_filter_or_showing_the_sidebar_shows_the_active_row(self, tmp_path):
        root = self._tall_tree(tmp_path)
        with _live_page(root, "#/x", viewport={"width": 1200, "height": 420}) as page:
            page.add_style_tag(content="#nav-tree { overflow-anchor: none }")
            page.wait_for_function("SEARCH_INDEX.length")
            page.evaluate("_workspaceFilters.scope.in = ['x']; applyWorkspaceFilters(true)")
            page.wait_for_selector("#task-a", state="hidden")
            page.evaluate("clearWorkspaceFilters()")
            page.wait_for_timeout(300)
            assert page.evaluate(self.IN_VIEW)

            # A task opened while the sidebar was hidden is in view once it shows.
            toggle = page.locator("#navigation-toggle")
            toggle.click()
            page.evaluate("setActive('000')")
            page.wait_for_function("document.querySelector('#task-000 > .nav-active')")
            page.wait_for_timeout(200)
            assert not page.evaluate(self.IN_VIEW)
            toggle.click()
            assert page.evaluate(self.IN_VIEW)

    @pytest.mark.parametrize("action", ["switch to Tree", "show the sidebar", "clear a filter", "open a task"])
    def test_row_shown_during_an_update_is_in_view_after_it(self, tmp_path, action):
        root = self._tall_tree(tmp_path)
        with _live_page(root, "#/a/b/c/d/e", viewport={"width": 1200, "height": 520}) as page:
            page.wait_for_selector("#task-a-b-c-d-e-f > .task-row")
            page.wait_for_function("_sseSource && _sseSource.readyState === 1 && SEARCH_INDEX.length")
            page.wait_for_timeout(300)
            before, act = {
                "switch to Tree": ("showView('reproduction')", "showView('workspace')"),
                "show the sidebar": ("toggleNavigationPane()", "toggleNavigationPane()"),
                "clear a filter": ("_workspaceFilters.scope.in = ['a']; applyWorkspaceFilters(true)", "clearWorkspaceFilters()"),
                "open a task": ("setActive('000')", "setActive('x/b/c/d/e')"),
            }[action]
            page.evaluate(before)
            page.wait_for_timeout(300)
            page.evaluate("document.getElementById('nav-tree').scrollTop = 0")
            page.evaluate(self.SLOW_ROWS)
            (root / "00-new").mkdir()
            _write_task_md(root / "00-new/task.md", "New", "not-started", objective="Text.")
            page.wait_for_function("_rowLoads")
            page.evaluate(act)
            page.wait_for_selector("#task-00-new > .task-row", state="attached")
            page.wait_for_timeout(1800)
            assert page.evaluate(self.IN_VIEW)

    def test_link_opened_after_a_change_shows_its_row(self, tmp_path):
        """The server sends an update to a page that loads after the tree changed,
        so the rows are replaced while the page opens the branches to the task."""
        root = self._tall_tree(tmp_path)
        with _live_page(root, "#/", viewport={"width": 1200, "height": 520}) as page:
            page.wait_for_function("_sseSource && _sseSource.readyState === 1")
            url, browser = page.url.split("#")[0], page.context.browser
            page.close()
            for i in range(3):
                time.sleep(1.5)
                _write_task_md(root / "005/task.md", f"Changed {i}", "approved", objective="Text.")
                page = browser.new_page(viewport={"width": 1200, "height": 520})
                page.add_init_script(f"({self.SLOW_ROWS})()")
                page.goto(url + "#/a/b/c/d/e", wait_until="domcontentloaded")
                page.wait_for_timeout(3000)
                assert page.evaluate(self.IN_VIEW), i
                assert page.locator("#task-a-b-c-d-e > .task-row.nav-active").count() == 1
                page.close()

    def test_scrolling_during_an_update_is_kept(self, tmp_path):
        root = self._tall_tree(tmp_path)
        with _live_page(root, "#/a/b/c/d/e", viewport={"width": 1200, "height": 520}) as page:
            page.wait_for_selector("#task-a-b-c-d-e-f > .task-row")
            page.wait_for_function("_sseSource && _sseSource.readyState === 1")
            page.wait_for_timeout(300)
            page.evaluate(self.SLOW_ROWS)
            box = page.locator("#nav-tree").bounding_box()
            page.mouse.move(box["x"] + 60, box["y"] + 200)
            _write_task_md(root / "a/task.md", "Saved", "in-progress", objective="Text.")
            page.wait_for_function("_rowLoads")
            page.mouse.wheel(0, 600)
            page.wait_for_timeout(1800)
            assert page.locator("#task-a-b-c-d-e-f > .task-row").count()
            assert not page.evaluate(self.IN_VIEW)

    def test_clicked_file_stays_in_view_in_a_long_attachment_list(self, tmp_path):
        root = self._tall_tree(tmp_path)
        (root / "a/attachments").mkdir()
        for i in range(40):
            (root / f"a/attachments/n{i:02}.md").write_text("Note.")
        with _live_page(root, "#/a", viewport={"width": 1200, "height": 520}) as page:
            page.locator("#task-a > .attachment-branch > .attachment-branch-toggle").click()
            for name in ("n30", "n10"):
                page.locator(f"#task-a .attachment-file-row[data-artifact-path='attachments/{name}.md']").click()
                page.wait_for_selector(f".attachment-file-row.nav-active[data-artifact-path='attachments/{name}.md']")
                page.wait_for_timeout(300)
                assert page.evaluate(self.IN_VIEW), name

    def test_top_task_shows_its_title_and_follows_a_change(self, tmp_path):
        root = _nested_tree(tmp_path)
        with _live_page(root, "#/") as page:
            heading = "title => document.querySelector('#active-node .active-node-title')?.textContent.trim() === title"
            page.wait_for_function(heading, arg="Title x", timeout=5000)
            page.wait_for_function("_sseSource && _sseSource.readyState === 1")
            _write_task_md(root / "task.md", "Saved", "in-progress", objective="Text.")
            page.wait_for_function(heading, arg="Saved", timeout=5000)
            # The graph brings the titles of all tasks, which must not outlive a change either.
            page.evaluate("showView('reproduction')")
            page.wait_for_function("!!_reproData")
            page.evaluate("showView('workspace')")
            _write_task_md(root / "task.md", "Saved again", "in-progress", objective="Text.")
            page.wait_for_function(heading, arg="Saved again", timeout=5000)

    def test_late_sidebar_response_leaves_the_tab_title_alone(self, tmp_path):
        with _live_page(_nested_tree(tmp_path), "#/") as page:
            page.wait_for_selector("#task-x > .task-row")
            held = []
            page.route("**/nav/a**", lambda route: held.append(route))
            page.evaluate("setActive('a/b/c/d/e/f')")
            page.wait_for_function("document.title.startsWith('f')")
            deadline = time.monotonic() + 10
            while not held and time.monotonic() < deadline:
                page.wait_for_timeout(20)
            assert held
            page.evaluate("setActive('x')")
            page.wait_for_function("document.title.startsWith('Title xx')")
            page.unroute("**/nav/a**")
            for route in held:
                route.continue_()
            page.wait_for_function("pathTitles['a/b/c/d/e/f']")
            page.wait_for_timeout(200)
            assert page.title().startswith("Title xx")


# ---------------------------------------------------------------------------
# Dual-use dashboard features: doc-mode, code highlighting, client search
# ---------------------------------------------------------------------------

def _docs_tree(tmp_path):
    """A two-node tree: a root landing page and one child doc page, each with a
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


def _docs_client(task_root):
    """A TestClient serving *task_root* — mirrors the `client` fixture setup so
    doc-mode/highlight/search tests can serve the docs tree directly."""
    from starlette.testclient import TestClient

    _dashboard_state.TASK_ROOT = task_root
    _dashboard_render._jinja_env = None
    _dashboard_state.rebuild_tree()
    return TestClient(plan_dashboard.app, raise_server_exceptions=True)


class TestDocMode:
    """Opt-in doc-mode renders the tree as documentation: task-workflow chrome is
    suppressed, while a default (no-flag) export stays unchanged."""

    def test_doc_mode_sets_attribute_and_flag(self, tmp_path):
        """--doc-mode marks <html data-doc-mode> and sets window.DOC_MODE true."""
        tree = _docs_tree(tmp_path)
        out = tree / "doc.html"
        _dashboard_export.generate_dashboard(tree, out, doc_mode=True)
        html = out.read_text("utf-8")
        assert 'data-doc-mode="true"' in html
        assert "window.DOC_MODE = true" in html

    def test_default_export_is_not_doc_mode(self, tmp_path):
        """Without the flag the export carries no doc-mode attribute and the flag
        is false — the default dashboard is unchanged."""
        tree = _docs_tree(tmp_path)
        out = tree / "default.html"
        _dashboard_export.generate_dashboard(tree, out)
        html = out.read_text("utf-8")
        assert 'data-doc-mode="true"' not in html
        assert "window.DOC_MODE = false" in html

    @pytest.mark.parametrize("doc_mode", [True, False])
    def test_doc_mode_hides_workflow_controls(self, tmp_path, require_chromium, doc_mode):
        """A documentation site shows no status, task list, open or share control;
        the same tree exported as a dashboard shows its status and task list."""
        with _export_page(_docs_tree(tmp_path), "#/", doc_mode=doc_mode) as page:
            page.wait_for_selector(".active-node-title")
            assert page.locator("#task-subtasks").is_visible() is not doc_mode
            page.evaluate("location.hash = '#/01-merge-guide'")
            page.wait_for_selector('#active-node [data-path="01-merge-guide"] p')
            assert page.locator("#active-node .badge").is_visible() is not doc_mode
            assert (page.locator(".open-btn:visible, .active-node-actions [data-rp-action=lineage-task]:visible").count() == 0) is doc_mode
            assert not page.locator(".share-btn").count(), "sharing needs a server"

    def test_doc_mode_default_off_in_render(self, tmp_path):
        """generate_dashboard defaults doc_mode off (explicit-opt-in invariant)."""
        tree = _docs_tree(tmp_path)
        out = tree / "default.html"
        _dashboard_export.generate_dashboard(tree, out)
        assert 'data-doc-mode' not in out.read_text("utf-8").split("\n")[1]

    def test_serve_index_carries_doc_mode_flag(self, tmp_path, monkeypatch):
        """The live index route honors the module DOC_MODE flag set by
        `serve --doc-mode`."""
        tree = _docs_tree(tmp_path)
        monkeypatch.setattr(_dashboard_state, "DOC_MODE", True)
        with _docs_client(tree) as client:
            html = client.get("/").text
        assert 'data-doc-mode="true"' in html
        assert "window.DOC_MODE = true" in html

    def test_serve_index_default_not_doc_mode(self, tmp_path, monkeypatch):
        """With DOC_MODE off (default) the served page carries no doc-mode."""
        tree = _docs_tree(tmp_path)
        monkeypatch.setattr(_dashboard_state, "DOC_MODE", False)
        with _docs_client(tree) as client:
            html = client.get("/").text
        assert 'data-doc-mode="true"' not in html
        assert "window.DOC_MODE = false" in html

    def test_cli_generate_doc_mode_flag(self, tmp_path):
        """`generate --doc-mode` reaches generate_dashboard."""
        tree = _docs_tree(tmp_path)
        out = tree / "cli-doc.html"
        plan_dashboard.main(
            ["generate", "--task-root", str(tree), "--output", str(out), "--doc-mode"]
        )
        assert 'data-doc-mode="true"' in out.read_text("utf-8")

    @pytest.mark.parametrize("argv", [["export", "--doc-mode"], ["--doc-mode", "export"]])
    def test_cli_dashboard_export_doc_mode(self, tmp_path, argv):
        """--doc-mode works before and after the `export` subcommand."""
        tree = _docs_tree(tmp_path)
        cli.main(["dashboard", *argv, "--root", str(tree), "--output", str(tmp_path / "docs.html")])
        assert 'data-doc-mode="true"' in (tmp_path / "docs.html").read_text("utf-8")

    def test_doc_local_links_embedded(self, tmp_path):
        """--doc-local-link basenames land in the embedded DOC_LOCAL_LINKS so the
        client leaves those sibling-artifact links relative; default is empty."""
        tree = _docs_tree(tmp_path)
        out = tree / "doc.html"
        _dashboard_export.generate_dashboard(
            tree, out, doc_mode=True,
            doc_local_links=["demo-tree.html", "superra-dev-tree.html"],
        )
        html = out.read_text("utf-8")
        assert ('var DOC_LOCAL_LINKS = ["demo-tree.html", "superra-dev-tree.html"];'
                in html)

    def test_doc_local_links_default_empty(self, tmp_path):
        """Without --doc-local-link the embedded list is empty (no regression)."""
        tree = _docs_tree(tmp_path)
        out = tree / "doc.html"
        _dashboard_export.generate_dashboard(tree, out, doc_mode=True)
        assert "var DOC_LOCAL_LINKS = [];" in out.read_text("utf-8")

    @pytest.mark.parametrize("command", [
        ["generate", "--task-root"], ["dashboard", "export", "--root"],
    ])
    def test_cli_doc_local_link_repeatable(self, tmp_path, command):
        """--doc-local-link is repeatable and reaches the export."""
        tree = _docs_tree(tmp_path)
        out = tree / "cli-doc.html"
        plan_dashboard.main([
            *command, str(tree), "--output", str(out),
            "--doc-mode",
            "--doc-local-link", "demo-tree.html",
            "--doc-local-link", "superra-dev-tree.html",
        ])
        assert ('var DOC_LOCAL_LINKS = ["demo-tree.html", "superra-dev-tree.html"];'
                in out.read_text("utf-8"))

    @pytest.mark.skipif(_NODE is None, reason="node not available")
    def test_doc_mode_link_rewrite_behavioral(self):
        """Run renderMarkdown under node and assert the doc-mode link branch:
        a repo-relative authority link resolves repo-root-relative against the
        blob base (not against the doc node dir), a sibling-export link stays a
        plain relative href, and with doc-mode off the link is task-relative."""
        defs = _extract_js_defs([
            "encodeRepoPath", "decodePathHref", "normalizeProjectPath",
            "repoFileHref",
            "isRelativeResource",
            "workspaceTaskIndex", "resolveInternalTaskPath",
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
            _attrs: attrs, dataset: {}, querySelector: function () { return null; },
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
                + "var SEARCH_INDEX = [], _reproData = null;\n"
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


@pytest.mark.usefixtures("require_chromium")
class TestCodeHighlighting:
    def test_keywords_stand_out_in_both_themes(self, tmp_path):
        root = tmp_path / "superRA"
        root.mkdir()
        _write_task_md(root / "task.md", "Code", "not-started", objective="```python\nreturn total\n```")
        with _export_page(root) as page:
            page.wait_for_selector("#active-node .hljs-keyword")
            colors = "() => ['.hljs-keyword', 'pre code'].map(s => getComputedStyle(document.querySelector('#active-node ' + s)).color)"
            first = page.evaluate(colors)
            page.click(".theme-toggle")
            page.wait_for_function(f"before => ({colors})()[0] !== before", arg=first[0])
            for keyword, text in (first, page.evaluate(colors)):
                assert keyword != text


class TestServerSideEscaping:
    """Jinja autoescape is the one trust boundary for agent-written task
    content: titles and section previews render as literal text everywhere the
    server embeds them; the text/x-markdown payload stays raw (server-side)
    because it is sanitized client-side by DOMPurify
    (test_every_markdown_render_is_sanitized).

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
    def adversarial_task_root(self, tmp_path):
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
    def adv_client(self, adversarial_task_root):
        from starlette.testclient import TestClient

        _dashboard_state.TASK_ROOT = adversarial_task_root
        _dashboard_render._jinja_env = None
        _dashboard_state.rebuild_tree()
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

    def test_every_markdown_render_is_sanitized(self):
        """The two ways to render a page feed one DOMPurify call, which keeps authored inline styling.
        A task preview renders its opening lines through a call of its own."""
        script = "\n".join(p.read_text("utf-8") for p in (SCRIPTS_DIR / "templates").glob("*.js"))
        assert script.count("md.render(") == 1 and script.count(".renderer.render(") == 2
        assert script.count("DOMPurify.sanitize(md.renderer.render(kept, md.options, env),") == 1
        assert script.count("renderWithSources(") == script.count("function renderWithSources(") + 1 == 2
        assert ("DOMPurify.sanitize(commentable ? renderWithSources(text, env) : md.render(text, env), "
                "{ ADD_ATTR: ['style', 'class'] })") in script

    def test_agent_written_html_never_runs(self, adversarial_task_root, require_chromium):
        """The page sanitizes a task's raw HTML before it reaches the document."""
        with _live_page(adversarial_task_root) as page:
            dialogs = []
            page.on("dialog", lambda dialog: (dialogs.append(dialog.message), dialog.dismiss()))
            page.wait_for_selector("#task-subtasks [data-value='01-adversarial']")
            # Its preview, opened from the parent's page, holds text alone.
            page.locator("#task-subtasks [data-value='01-adversarial']").hover()
            page.wait_for_function("() => { const t = document.querySelector('#file-peek .record-peek-text'); return t && !t.textContent.includes('Loading'); }")
            assert page.locator("#file-peek :is(img, script, a, iframe)").count() == 0
            assert page.evaluate("""() => sectionOpening('Read <img src=x onerror="alert(1)"> <a href="javascript:alert(1)">this</a> <b onclick="alert(1)">now</b>.')""").strip() == "<p>Read  this <b>now</b>.</p>"
            page.evaluate("location.hash = '#/01-adversarial'")
            image = page.locator('#active-node [data-path="01-adversarial"] img')
            image.wait_for(state="attached")
            assert not image.evaluate("img => img.hasAttribute('onerror')")
            assert page.locator(".active-node-title").inner_text() == self.LEAF_TITLE
            page.wait_for_timeout(200)
            assert dialogs == []

    def test_comments_load_under_a_heading_with_quotes(self, task_root, require_chromium):
        """Both an anchored comment and one whose paragraph is gone."""
        task, section = task_root / "01-first", 'The "null" result'
        with (task / "task.md").open("a") as handle:
            handle.write(f"\n## {section}\n\nNothing moved.\n")
        add_comment(task, section, 0, "Nothing moved.", "anchored note", author="u")
        add_comment(task, section, 9, "Removed text", "orphaned note", author="u")
        with _live_page(task_root, "#/01-first") as page:
            page.locator(".section-label", has_text="null").wait_for()
            if not page.locator(".commentable-block", has_text="Nothing moved.").is_visible():
                page.locator(".section-toggle", has_text="null").click()
                page.evaluate("loadComments('01-first')")
            page.locator(".commentable-block .comment-body", has_text="anchored note").wait_for()
            page.locator(".comment-orphan-warning + .comment-thread", has_text="orphaned note").wait_for()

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
        self, adversarial_task_root, tmp_path
    ):
        """The same escaping holds in a standalone export. The root title
        renders directly (server-escaped as in the live page); per-task nav
        rows are delivered as pre-rendered HTML fragments
        embedded via `| tojson` for client-side swap-in, so their HTML-escaped
        text is additionally JSON-string-encoded (`<` -> `\\u003c` etc.)
        rather than appearing as a literal `&lt;` substring."""
        out = tmp_path / "export.html"
        _dashboard_export.generate_dashboard(adversarial_task_root, out)
        html = out.read_text("utf-8")

        assert "<script>alert(1)</script>" not in html
        assert "<script>alert(2)</script>" not in html
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html  # <title>, literal

        # The visible title, its tooltip and the accessible row label must be escaped.
        # (the search-index "title" field is a separate, inert JSON payload
        # escaped by the client's escapeHtml at display time, per
        # TestClientSearch — not asserted here).
        escaped_leaf_title = "\\u0026lt;script\\u0026gt;alert(2)\\u0026lt;/script\\u0026gt;"
        assert html.count(escaped_leaf_title) == 3

        # The x-markdown payload (client DOMPurify gate) stays raw even inside
        # the JSON-embedded fragment — only JSON-string-encoded, not
        # HTML-escaped.
        assert "\\u003cimg src=x onerror=alert(3)\\u003e" in html
        assert "\\u0026lt;img src=x onerror=alert(3)" in html  # section preview


class TestClientSearch:
    """Full-text search over node titles + body text, navigating to results in
    both the live server and the standalone export."""

    def test_search_endpoint_indexes_root_and_task_titles_and_body(self, tmp_path):
        with _docs_client(_docs_tree(tmp_path)) as client:
            index = client.get("/api/search-index").json()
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
        text = _dashboard_render._search_text(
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
        tree = _docs_tree(tmp_path)
        out = tree / "doc.html"
        _dashboard_export.generate_dashboard(tree, out)
        html = out.read_text("utf-8")
        assert "var SEARCH_INDEX =" in html
        m = re.search(r"var SEARCH_INDEX = (\[.*?\]);", html, re.DOTALL)
        assert m is not None
        index = json.loads(m.group(1))
        assert any("left join" in r["text"].lower() for r in index)

    def test_search_palette_opens_a_result_from_the_keyboard(self, tmp_path, require_chromium):
        """/ or Ctrl-K opens it, a phrase found only in a body matches, the arrows
        choose, Enter follows and Escape leaves."""
        with _live_page(_docs_tree(tmp_path)) as page:
            page.wait_for_selector(".active-node-title")
            palette, results = page.locator("#search-palette"), page.locator("#search-palette-results .search-result")
            chosen = page.locator('#search-palette-results [aria-selected="true"] .search-result-title')
            page.keyboard.press("/")
            palette.wait_for()
            page.keyboard.press("Escape")
            palette.wait_for(state="hidden")
            page.keyboard.press("Control+k")
            palette.wait_for()
            page.keyboard.type("compustat")
            assert results.count() == 1 and chosen.inner_text() == "Merging Datasets"
            page.fill("#search-palette-input", "e")
            assert results.count() == 2
            first = chosen.inner_text()
            page.keyboard.press("ArrowDown")
            second = chosen.inner_text()
            assert {first, second} == {"Quickstart Home", "Merging Datasets"}
            page.keyboard.press("ArrowUp")
            assert chosen.inner_text() == first
            page.fill("#search-palette-input", "left join")
            page.keyboard.press("Enter")
            page.wait_for_selector('#active-node [data-path="01-merge-guide"]')
            assert palette.is_hidden()

    def test_page_and_search_share_index_until_edit(self, client, task_root):
        with patch.object(_dashboard_render, "_search_text", wraps=_dashboard_render._search_text) as flatten:
            page = client.get("/", headers={"Accept-Encoding": "gzip"})
            assert page.headers["content-encoding"] == "gzip"
            before = client.get("/api/search-index", headers={"Accept-Encoding": "gzip;q=0"})
            assert "content-encoding" not in before.headers
            assert flatten.call_count == len(before.json())
            _write_task_md(task_root / "task.md", "New root", "in-progress", objective="Revised.")
            _dashboard_state.rebuild_task("")
            after = client.get("/api/search-index")
            assert after.headers["content-encoding"] == "gzip"
            assert after.json()[0]["title"] == "New root"
            assert "Revised" in after.json()[0]["text"]
            assert "New root" in client.get("/").text
            assert flatten.call_count == 2 * len(before.json())


# ---------------------------------------------------------------------------
# Master-detail server partials and lifecycle tests
# (moved from test_task_tree.py)
# ---------------------------------------------------------------------------

# --- Master-detail server partials (/nav, /nav/{path}, /node/{path}) -------

class TestMasterDetailPartials:
    """Shape checks for the additive master-detail server endpoints."""

    def _deep_tree(self, tmp_path):
        """A task tree deep enough (>=4 levels) to exercise lazy nav loading."""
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

    def _client(self, task_root):
        pytest.importorskip("httpx")
        from fastapi.testclient import TestClient
        _dashboard_state.TASK_ROOT = task_root
        return TestClient(plan_dashboard.app)

    def test_nav_is_body_free(self, tmp_path):
        with self._client(self._deep_tree(tmp_path)) as c:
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
        with self._client(self._deep_tree(tmp_path)) as c:
            r = c.get("/nav")
            assert 'data-needs-load="true"' in r.text
            assert 'id="02-b-02-y-01-deep-children"' in r.text
            assert 'id="task-02-b-02-y-01-deep-01-deeper"' not in r.text

    def test_nav_path_returns_deep_children_body_free(self, tmp_path):
        with self._client(self._deep_tree(tmp_path)) as c:
            r = c.get("/nav/02-b/02-y/01-deep")
            assert r.status_code == 200
            assert 'id="task-02-b-02-y-01-deep-01-deeper"' in r.text
            assert 'class="task-body"' not in r.text

    def test_nav_path_missing_404(self, tmp_path):
        with self._client(self._deep_tree(tmp_path)) as c:
            assert c.get("/nav/does-not-exist").status_code == 404

    def test_node_is_body_only(self, tmp_path):
        with self._client(self._deep_tree(tmp_path)) as c:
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
        with self._client(self._deep_tree(tmp_path)) as c:
            assert 'class="task-meta"' not in c.get("/node/02-b").text

    def test_node_missing_404(self, tmp_path):
        with self._client(self._deep_tree(tmp_path)) as c:
            assert c.get("/node/does-not-exist").status_code == 404
