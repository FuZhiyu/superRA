#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pytest", "httpx", "pyyaml", "fastapi", "jinja2", "playwright"]
# ///
"""Attachment-tree and full-width reading-pane regressions."""

from __future__ import annotations

import asyncio
import base64
import json
import socket
import sys
import threading
import time
from pathlib import Path
from urllib.parse import quote, unquote

import pytest

SCRIPTS_DIR = Path(__file__).parent
sys.path.insert(0, str(SCRIPTS_DIR))

import _artifacts
import _dashboard_export
import _dashboard_files
import _dashboard_launch
import _dashboard_live
import _dashboard_render
import _dashboard_state
import plan_dashboard
from _worktree_discovery import WorktreeInfo
from conftest import REF_TEXT, _write_task_md, _write_tiny_png


def _sample_pdf(browser, pages="1-2"):
    book = browser.new_page()
    book.set_content("""
        <style>@page { size: 240px 160px; margin:0 } body { margin:0 }
        div { height:160px; break-after:page; background:blue }
        div + div { background:red }</style><div>Sample A</div><div>Sample B</div>
    """)
    pdf = book.pdf(prefer_css_page_size=True, print_background=True, page_ranges=pages)
    book.close()
    return pdf


def _attachment_tree(tmp_path: Path, *, label: str = "A") -> Path:
    root = tmp_path / "superRA"
    root.mkdir(parents=True)
    _write_task_md(root / "task.md", f"Attachment project {label}", "in-progress")
    task = root / "01-reader"
    task.mkdir()
    _write_task_md(
        task / "task.md",
        f"Attachment reader {label}",
        "in-progress",
        objective="Read task-local attachments in the normal detail pane.",
        results="- The [explorer](attachments/explorer.html) is interactive.",
    )
    attachments = task / "attachments"
    (attachments / "notes").mkdir(parents=True)
    (attachments / "images").mkdir()
    (attachments / "note.md").write_text(
        "# Main note\n\n[report](notes/report.md)\n\n"
        "![tiny](images/tiny.png)\n\n<script>window.noteEvil=1</script>\n",
        encoding="utf-8",
    )
    (attachments / "notes" / "report.md").write_text(
        "# Nested report\n\n![tiny](../images/tiny.png)\n",
        encoding="utf-8",
    )
    (attachments / "model.py").write_text(
        "def answer(value: int) -> int:\n    return value + 42\n",
        encoding="utf-8",
    )
    (attachments / "solver.jl").write_text(
        "function twice(x)\n    2x\nend\n", encoding="utf-8"
    )
    (attachments / "ANALYSIS.R").write_text(
        "estimate <- lm(y ~ x, data = d)\n", encoding="utf-8"
    )
    png = _write_tiny_png(attachments / "images" / "tiny.png")
    (attachments / "paper.pdf").write_bytes(
        b"%PDF-1.4\n1 0 obj<</Type/Catalog>>endobj\n%%EOF\n"
    )
    (attachments / "readme.txt").write_text(
        f"attachment from {label}\n", encoding="utf-8"
    )
    _write_explorer(attachments / "explorer.html", "v1")

    notebook = {
        "nbformat": 4,
        "nbformat_minor": 5,
        "metadata": {"kernelspec": {"language": "python", "name": "python3"}},
        "cells": [
            {
                "cell_type": "markdown",
                "metadata": {},
                "source": ["## Notebook\n\n$x^2$ ![tiny](attachment:tiny.png)"],
                "attachments": {
                    "tiny.png": {
                        "image/png": base64.b64encode(png).decode("ascii")
                    }
                },
            },
            {"cell_type": "raw", "metadata": {}, "source": ["<b>raw text</b>"]},
            {
                "cell_type": "code",
                "metadata": {},
                "execution_count": 1,
                "source": ["print('hello')"],
                "outputs": [
                    {"output_type": "stream", "name": "stdout", "text": "hello\n"},
                    {
                        "output_type": "error",
                        "ename": "ValueError",
                        "evalue": "bad",
                        "traceback": ["ValueError: bad"],
                    },
                    {
                        "output_type": "display_data",
                        "metadata": {},
                        "data": {
                            "text/html": (
                                "<b id='safe-html'>safe</b>"
                                "<script>window.notebookEvil=1</script>"
                            )
                        },
                    },
                    {
                        "output_type": "display_data",
                        "metadata": {},
                        "data": {"text/markdown": "**markdown output**"},
                    },
                    {
                        "output_type": "display_data",
                        "metadata": {},
                        "data": {"text/latex": r"\alpha + \beta"},
                    },
                    {
                        "output_type": "display_data",
                        "metadata": {},
                        "data": {
                            "image/svg+xml": (
                                "<svg xmlns='http://www.w3.org/2000/svg' "
                                "onload='window.svgEvil=1'><script>"
                                "window.svgEvil=2</script><circle r='3'/></svg>"
                            )
                        },
                    },
                    {
                        "output_type": "display_data",
                        "metadata": {},
                        "data": {"application/javascript": "window.outputEvil=1"},
                    },
                ],
            },
        ],
    }
    (attachments / "model.ipynb").write_text(
        json.dumps(notebook), encoding="utf-8"
    )
    following = root / "02-following"
    following.mkdir()
    _write_task_md(
        following / "task.md",
        "Following task",
        "not-started",
        objective="Verify attachment navigation exits to the following task.",
    )
    return root


# A themed page that probes its sandbox: parent DOM, a same-origin API fetch, a
# pinned-CDN script, and an off-allowlist script.
EXPLORER_HTML = """<!-- generated -->
<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Explorer</title>
<style>
:root { --bg: #ffffff; --fg: #111111; }
@media (prefers-color-scheme: dark) { :root:not([data-theme="light"]) { --bg: #101010; --fg: #eeeeee; } }
:root[data-theme="dark"] { --bg: #101010; --fg: #eeeeee; }
body { background: var(--bg); color: var(--fg); }
</style>
<script>
window.violations = [];
document.addEventListener('securitypolicyviolation', function (e) { window.violations.push(e.blockedURI); });
</script>
<script src="https://cdn.jsdelivr.net/npm/stub-lib@1.0.0/stub.js"></script>
<script src="https://evil.example.com/x.js"></script>
</head><body><h1 id="title">Explorer VERSION</h1>
<script>
window.probe = {};
try { window.probe.parent = window.parent === window ? 'top' : !!window.parent.document.body; } catch (e) { window.probe.parent = 'blocked'; }
fetch('/api/artifacts?task=01-reader').then(
  function () { window.probe.fetch = 'ok'; }, function () { window.probe.fetch = 'blocked'; });
</script></body></html>
"""
CDN_STUB = "window.cdnLoaded = true;"


def _write_explorer(path: Path, version: str) -> None:
    path.write_text(EXPLORER_HTML.replace("VERSION", version), encoding="utf-8")


# A page exactly as tall as #box, so an embed's frame height reads against it.
SIZED_HTML = """<!doctype html>
<html><head><meta charset="utf-8"><title>Sized</title>
<style>body { margin: 0; } #box { height: 300px; overflow: hidden; }</style></head>
<body><div id="box"><span id="title">Sized VERSION</span></div>
<script>window.setBox = function (px) { document.getElementById('box').style.height = px + 'px'; };</script>
</body></html>
"""
# The same page with its root pinned to the frame's viewport.
PINNED_HTML = SIZED_HTML.replace("body { margin: 0; }", "html, body { height: 100%; margin: 0; }")
SIZED_FRAME = '#active-node iframe.artifact-embed-frame[data-artifact-path="attachments/sized.html"]'
POSTER_FRAME = '#active-node iframe.artifact-embed-frame[data-artifact-path="attachments/explorer.html"]'
PINNED_FRAME = '#active-node iframe.artifact-embed-frame[data-artifact-path="attachments/pinned.html"]'
LATE_SLOT = '#active-node .artifact-embed[data-artifact-path="attachments/late.html"]'


def _write_sized(path: Path, version: str) -> None:
    path.write_text(SIZED_HTML.replace("VERSION", version), encoding="utf-8")


def _embed_tree(tmp_path: Path) -> Path:
    """The attachment tree plus a task whose Results embed a sized page by a
    text link, the sandbox probe by a poster link, a viewport-pinned page, and
    a page not written yet, beside an authored copy of a slot's markup."""
    root = _attachment_tree(tmp_path)
    task = root / "03-embeds"
    attachments = task / "attachments"
    attachments.mkdir(parents=True)
    _write_task_md(
        task / "task.md",
        "Embedded pages",
        "in-progress",
        objective="Show attachment pages inline.",
        results=(
            'The [sized page](attachments/sized.html "embed") sizes to its content.\n\n'
            '[![Tiny poster](attachments/tiny.png)](attachments/explorer.html "embed")\n\n'
            'A [pinned page](attachments/pinned.html "embed") pins its root to the frame.\n\n'
            'A [late page](attachments/late.html "embed") is written later.\n\n'
            '<div class="artifact-embed" data-artifact-owner="01-reader"'
            ' data-artifact-path="attachments/explorer.html">forged</div>\n\n'
            "- A [plain explorer](attachments/explorer.html) link opens the pane.\n"
            '- An `embed` title on [notes](attachments/notes.md "embed") stays a link.\n'
        ),
    )
    _write_tiny_png(attachments / "tiny.png")
    _write_explorer(attachments / "explorer.html", "v1")
    _write_sized(attachments / "sized.html", "v1")
    (attachments / "pinned.html").write_text(PINNED_HTML.replace("VERSION", "v1"), encoding="utf-8")
    (attachments / "notes.md").write_text(
        '# Notes\n\n[Sized again](sized.html "embed")\n', encoding="utf-8"
    )
    return root


def _wait_frame_height(page, selector: str, px: int) -> None:
    page.wait_for_function(
        "([s, px]) => { const f = document.querySelector(s); return f && f.clientHeight === px; }",
        arg=[selector, px],
    )


def _route_scripts(context) -> None:
    """Serve the allowlisted CDN script locally, and the off-allowlist one too,
    so only the CSP can keep the latter from running."""
    context.route("https://cdn.jsdelivr.net/**", lambda route: route.fulfill(
        status=200, content_type="application/javascript", body=CDN_STUB))
    context.route("https://evil.example.com/**", lambda route: route.fulfill(
        status=200, content_type="application/javascript", body="window.evilLoaded = true;"))


def _assert_sandboxed(frame, *, top: bool = False) -> None:
    frame.wait_for_function("() => window.probe && window.probe.fetch")
    probe = frame.evaluate(
        "() => ({probe: window.probe, cdn: window.cdnLoaded === true,"
        " evil: window.evilLoaded === true, violations: window.violations,"
        " origin: window.origin, mode: document.compatMode})"
    )
    assert probe["mode"] == "CSS1Compat"  # the injected theme script kept the doctype first
    assert probe["probe"] == {"parent": "top" if top else "blocked", "fetch": "blocked"}
    assert probe["cdn"] and not probe["evil"]
    assert any("evil.example.com" in uri for uri in probe["violations"])
    assert probe["origin"] == "null"


def _frame_theme(frame) -> list:
    return frame.evaluate(
        "() => [document.documentElement.getAttribute('data-theme'),"
        " getComputedStyle(document.body).backgroundColor]"
    )


def _have_chromium() -> bool:
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            browser.close()
        return True
    except Exception:
        return False


def _start_server(task_root: Path):
    import uvicorn

    _dashboard_state.TASK_ROOT = task_root
    _dashboard_render._jinja_env = None
    _dashboard_state._worktree_cache.clear()
    # Each test server uses its own event loop.
    _dashboard_state._worktree_locks.clear()
    _dashboard_state.rebuild_tree()
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    loop = asyncio.new_event_loop()
    server = uvicorn.Server(
        uvicorn.Config(
            plan_dashboard.app,
            host="127.0.0.1",
            port=port,
            log_level="warning",
        )
    )
    _dashboard_live._server = server

    def run():
        asyncio.set_event_loop(loop)
        loop.run_until_complete(server.serve())

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    assert _dashboard_launch._wait_for_bind(port, timeout=5)
    return port, server, loop, thread


def _stop_server(server, thread):
    server.should_exit = True
    thread.join(timeout=5)
    _dashboard_state._worktree_cache.clear()


def _broadcast_manifest(loop, task_path):
    async def broadcast():
        state = _dashboard_state._worktree_cache[_dashboard_state._launch_wt_id]
        manifest = _artifacts.build_manifest(
            state.task_root, state.task_index[task_path]
        )
        await _dashboard_state._broadcast(
            f"artifacts:{task_path}",
            json.dumps(manifest, separators=(",", ":")),
            state.wt_id,
        )

    asyncio.run_coroutine_threadsafe(broadcast(), loop).result(timeout=5)


def _broadcast_task(loop, task_path):
    async def broadcast():
        state = _dashboard_state._worktree_cache[_dashboard_state._launch_wt_id]
        await _dashboard_state._broadcast(
            f"task:{task_path}",
            _dashboard_render._render_nav_node(state.task_index[task_path]),
            state.wt_id,
        )

    asyncio.run_coroutine_threadsafe(broadcast(), loop).result(timeout=5)


class TestAttachmentSurfaceServer:
    def test_shell_has_one_reading_surface_and_offline_payload(self, tmp_path):
        from starlette.testclient import TestClient

        root = _attachment_tree(tmp_path)
        _dashboard_state.TASK_ROOT = root
        _dashboard_render._jinja_env = None
        _dashboard_state.rebuild_tree()
        with TestClient(plan_dashboard.app) as client:
            page = client.get("/").text
            assert 'id="artifact-sidecar"' not in page
            assert "artifact-toggle-btn" not in page
            assert page.index("/static/purify.min.js") < page.index(
                "/static/notebook.min.js"
            )
            manifest = client.get(
                "/api/artifacts", params={"task": "01-reader"}
            ).json()
            assert manifest["files"]
            assert all(
                entry["path"].startswith("attachments/")
                and "placement" not in entry
                for entry in manifest["files"]
            )
            assert "model.py" not in client.get("/kanban").text
        standalone = _dashboard_export.render_standalone_html(root)
        assert "var STANDALONE_ARTIFACTS =" in standalone
        assert "notebook.min.js" not in standalone
        assert "0.8.3" in standalone


@pytest.mark.skipif(not _have_chromium(), reason="playwright+chromium unavailable")
class TestAttachmentSurfaceBrowser:
    def test_only_attachment_owners_fetch_manifests_and_empty_rows_stay_live(self, tmp_path):
        from playwright.sync_api import sync_playwright

        root = _attachment_tree(tmp_path)
        port, server, loop, thread = _start_server(root)
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch()
                page = browser.new_page()
                requests = []
                page.on("request", lambda r: requests.append(r.url) if "/api/artifacts?" in r.url else None)
                page.goto(f"http://127.0.0.1:{port}/#/01-reader?attachment=attachments/note.md")
                page.wait_for_function("window._sseOpened && document.querySelector('#task-01-reader .attachment-branch')")
                assert len(requests) == 1 and "task=01-reader" in requests[0]
                folder = root / "02-following/attachments"
                folder.mkdir()
                (folder / "first.txt").write_text("New")
                _broadcast_manifest(loop, "02-following")
                item = page.locator("#task-02-following .attachment-file-row")
                item.wait_for(state="attached", timeout=5000)
                assert item.get_attribute("data-artifact-path") == "attachments/first.txt"
                assert len(requests) == 1
                browser.close()
        finally:
            _stop_server(server, thread)

    def test_tree_routing_renderers_history_and_hot_reload(self, tmp_path):
        from playwright.sync_api import sync_playwright

        root = _attachment_tree(tmp_path)
        port, server, loop, thread = _start_server(root)
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch()
                page = browser.new_page(viewport={"width": 1440, "height": 900})
                page.goto(
                    f"http://127.0.0.1:{port}/#/01-reader",
                    wait_until="domcontentloaded",
                )
                branch = page.locator(
                    '.task-node[data-path="01-reader"] > .attachment-branch'
                )
                branch.wait_for()
                assert page.locator("#artifact-sidecar").count() == 0
                assert page.locator(".artifact-toggle-btn").count() == 0
                assert branch.locator(".attachment-branch-toggle").count() == 1
                assert branch.locator(".attachment-file-row").count() == 10
                assert branch.locator(".attachment-branch-children").is_hidden()
                assert branch.locator(".attachment-branch-toggle").get_attribute(
                    "role"
                ) == "treeitem"
                assert branch.locator(".attachment-branch-children").get_attribute(
                    "role"
                ) == "group"
                page.wait_for_function(
                    "() => document.querySelector("
                    "'.task-node[data-path=\"01-reader\"] > .task-row')"
                    ".getAttribute('tabindex') === '0'"
                )
                page.locator("#pin-toggle").focus()
                page.keyboard.press("Tab")
                assert page.evaluate(
                    "document.activeElement === document.querySelector("
                    "'.task-node[data-path=\"01-reader\"] > .task-row')"
                )
                page.keyboard.press("ArrowRight")
                assert page.evaluate(
                    "document.activeElement.classList.contains("
                    "'attachment-branch-toggle')"
                )
                assert page.locator(
                    "#nav-tree [tabindex='0']"
                ).count() == 1
                page.keyboard.press("ArrowRight")
                assert branch.locator(".attachment-branch-children").is_visible()
                page.keyboard.press("ArrowRight")
                assert page.evaluate(
                    "document.activeElement.classList.contains("
                    "'attachment-directory-row')"
                )
                page.keyboard.press("ArrowDown")
                assert page.evaluate(
                    "document.activeElement.classList.contains('attachment-file-row')"
                )
                page.keyboard.press("ArrowDown")
                assert page.evaluate(
                    "document.activeElement.textContent.trim().includes('notes')"
                )
                page.keyboard.press("ArrowRight")
                assert page.evaluate(
                    "document.activeElement.dataset.artifactPath"
                    " === 'attachments/notes/report.md'"
                )
                page.keyboard.press("ArrowLeft")
                page.keyboard.press("ArrowLeft")
                page.keyboard.press("ArrowLeft")
                assert page.evaluate(
                    "document.activeElement.classList.contains("
                    "'attachment-branch-toggle')"
                )
                page.keyboard.press("ArrowLeft")
                assert branch.locator(".attachment-branch-children").is_hidden()
                page.keyboard.press("ArrowLeft")
                assert page.evaluate(
                    "document.activeElement === document.querySelector("
                    "'.task-node[data-path=\"01-reader\"] > .task-row')"
                )
                page.keyboard.press("ArrowRight")
                assert page.evaluate(
                    "document.activeElement.classList.contains("
                    "'attachment-branch-toggle')"
                )
                page.keyboard.press("ArrowDown")
                assert page.evaluate(
                    "document.activeElement === document.querySelector("
                    "'.task-node[data-path=\"02-following\"] > .task-row')"
                )
                branch.locator(".attachment-branch-toggle").click()
                assert branch.locator(".attachment-branch-children").is_visible()
                assert branch.locator(".attachment-directory-label").all_inner_texts() == [
                    "images",
                    "notes",
                ]

                task_html = page.inner_html("#active-node")
                branch.locator(
                    '.attachment-file-row[data-artifact-path="attachments/note.md"]'
                ).click()
                page.wait_for_selector("#active-node .artifact-markdown-preview h1")
                assert page.inner_text("#active-node h1") == "Main note"
                assert "?attachment=attachments%2Fnote.md" in page.evaluate(
                    "location.hash"
                )
                assert page.locator("#active-node script").count() == 0
                report_href = page.get_attribute(
                    "#active-node .artifact-markdown-preview a", "href"
                )
                image_src = page.get_attribute(
                    "#active-node .artifact-markdown-preview img[src]", "src"
                )
                assert report_href == "#/01-reader?attachment=attachments%2Fnotes%2Freport.md"
                assert "path=attachments%2Fimages%2Ftiny.png" in image_src
                assert page.locator("#task-subtasks").is_hidden()
                assert page.locator(
                    '.attachment-file-row[data-artifact-path="attachments/note.md"].nav-active'
                ).count() == 1

                for artifact_path, language in (
                    ("attachments/model.py", "python"),
                    ("attachments/solver.jl", "julia"),
                    ("attachments/ANALYSIS.R", "r"),
                ):
                    branch.locator(
                        f'.attachment-file-row[data-artifact-path="{artifact_path}"]'
                    ).click()
                    code = page.locator(
                        f"#active-node code.language-{language}"
                    )
                    code.wait_for()
                    assert "hljs-" in code.inner_html()
                    assert code.locator("[class*='hljs-']").evaluate_all(
                        "els => els.some(el => getComputedStyle(el).color"
                        " !== getComputedStyle(el.parentElement).color)"
                    )

                branch.locator(
                    '.attachment-file-row[data-artifact-path="attachments/model.ipynb"]'
                ).click()
                page.wait_for_selector("#active-node .notebook-preview .nb-code-cell")
                page.wait_for_selector("#active-node #safe-html")
                page.locator("#active-node .katex").nth(1).wait_for()
                assert page.locator("#active-node .nb-markdown-cell").count() == 1
                assert page.locator("#active-node section.nb-raw-cell").count() == 1
                assert page.locator("#active-node .nb-stream-output").count() == 1
                assert page.locator("#active-node .nb-error-output").count() == 1
                assert page.locator("#active-node #safe-html").count() == 1
                assert page.locator("#active-node .katex").count() >= 2
                assert page.locator("#active-node .nb-unsupported-output").count() == 1
                assert page.locator("#active-node script").count() == 0
                assert page.locator("#active-node [onload]").count() == 0
                assert page.evaluate(
                    "typeof window.notebookEvil === 'undefined'"
                    " && typeof window.svgEvil === 'undefined'"
                    " && typeof window.outputEvil === 'undefined'"
                )

                page.go_back()
                page.wait_for_selector("#active-node code.language-r")
                page.go_back()
                page.wait_for_selector("#active-node code.language-julia")
                page.locator(".attachment-owner-action").click()
                page.wait_for_function(
                    "() => !location.hash.includes('attachment=')"
                )
                page.wait_for_function(
                    "() => document.querySelector('#active-node')"
                    ".textContent.includes('Read task-local attachments')"
                )
                assert "Read task-local attachments" in page.inner_text("#active-node")
                assert page.inner_html("#active-node") != task_html or task_html

                branch.locator(
                    '.attachment-file-row[data-artifact-path="attachments/note.md"]'
                ).click()
                page.wait_for_selector("#active-node .artifact-markdown-preview h1")
                deadline = time.monotonic() + 5
                while (
                    not _dashboard_state._worktree_clients.get(
                        _dashboard_state._launch_wt_id
                    )
                    and time.monotonic() < deadline
                ):
                    time.sleep(0.02)
                original_hash = page.evaluate("location.hash")
                _broadcast_task(loop, "01-reader")
                page.wait_for_function(
                    "() => document.querySelector("
                    "'.task-node[data-path=\"01-reader\"] > .attachment-branch')"
                )
                page.wait_for_selector("#active-node .artifact-markdown-preview h1")
                assert page.evaluate("location.hash") == original_hash
                assert page.inner_text("#active-node h1") == "Main note"
                assert page.locator(
                    '.task-node[data-path="01-reader"] '
                    "> .attachment-branch.expanded"
                ).count() == 1
                (root / "01-reader" / "attachments" / "note.md").write_text(
                    "# Updated attachment\n", encoding="utf-8"
                )
                _broadcast_manifest(loop, "01-reader")
                page.wait_for_function(
                    "() => document.querySelector('#active-node h1')"
                    " && document.querySelector('#active-node h1').textContent"
                    ".includes('Updated attachment')"
                )
                assert "?attachment=attachments%2Fnote.md" in page.evaluate(
                    "location.hash"
                )
                browser.close()
        finally:
            _stop_server(server, thread)

    @pytest.mark.parametrize("width,touch,filename", [
        (1280, False, "note.md"), (390, True, "note.md"),
        (320, True, "note.md"), (320, True, "explorer.html"),
    ])
    def test_file_action_preset(self, tmp_path, width, touch, filename):
        """The button and the two links share the reader preset at every width."""
        from playwright.sync_api import sync_playwright

        root = _attachment_tree(tmp_path)
        child = root / "01-reader" / "01-sample"
        child.mkdir()
        _write_task_md(child / "task.md", "Check sample coverage", "in-progress")
        port, server, _, thread = _start_server(root)
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch()
                page = browser.new_page(viewport={"width": width, "height": 780}, has_touch=touch)
                page.goto(
                    f"http://127.0.0.1:{port}/#/01-reader?attachment=attachments%2F{filename}",
                    wait_until="domcontentloaded",
                )
                row = page.get_by_role("group", name="File actions", exact=True)
                row.wait_for()
                # The initial sidebar mode must be settled before the first file renders.
                assert page.evaluate("""[...document.querySelectorAll('.sidebar-spacer, #sidebar')]
                    .every(el => !el.getAnimations().length)""")
                controls = row.locator(":scope > *")
                assert len(set(controls.evaluate_all("els => els.map(el => el.offsetTop)"))) == 1
                page.evaluate("document.fonts.ready")
                # A direct file URL should show the same header as a click from the task.
                assert page.locator("#task-subtasks").is_hidden()
                assert page.locator("#dag-task-relations").is_hidden()
                label = "Open in new tab" if filename.endswith(".html") else "Open"
                assert controls.all_text_contents() == ["Back to task", label, "Download"]
                for theme in ("light", "dark"):
                    if theme == "dark":
                        page.locator(".theme-toggle").click()
                    assert page.locator("html").get_attribute("data-theme") == theme
                    styles = controls.evaluate_all("""els => els.map(el => {
                        const s = getComputedStyle(el);
                        const r = el.getBoundingClientRect();
                        return [r.height, r.top, s.font, s.padding, s.border, s.borderRadius,
                                s.backgroundColor, s.color, r.left >= 0 && r.right <= innerWidth];
                    })""")
                    assert styles[0] == styles[1] == styles[2]
                    assert styles[0][0] == (40 if touch else 30)
                    assert styles[0][-1]
                if not touch:
                    title = page.locator(".attachment-active-head h2").bounding_box()
                    assert styles[0][1] <= title["y"] < styles[0][1] + styles[0][0]
                if touch:
                    controls.first.tap()
                else:
                    controls.first.focus()
                    for index in (1, 2):
                        page.keyboard.press("Tab")
                        assert controls.nth(index).evaluate(
                            "el => el.matches(':focus-visible') && getComputedStyle(el).outlineStyle !== 'none'"
                        )
                    controls.first.press("Enter")
                page.wait_for_url("**/#/01-reader")
                page.locator("#task-subtasks").get_by_text("Check sample coverage").wait_for()
                browser.close()
        finally:
            _stop_server(server, thread)

    def test_artifact_pane_open_hands_the_file_to_the_host(self, tmp_path, monkeypatch):
        """The pane's Open button behaves like the card head's task.md button: a
        plain click runs /api/open on the server's host and the page stays put,
        while the /api/artifact href remains for a modifier click.  Driven in a
        real browser — the delegated handler, the hit area, and the fetch are all
        seam behavior a source assertion cannot reach."""
        from playwright.sync_api import sync_playwright

        root = _attachment_tree(tmp_path)
        spawned: list[list[str]] = []
        monkeypatch.setattr(_dashboard_files, "_spawn", spawned.append)
        port, server, loop, thread = _start_server(root)
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch()
                page = browser.new_page(viewport={"width": 1200, "height": 800})
                page.goto(
                    f"http://127.0.0.1:{port}/#/01-reader",
                    wait_until="domcontentloaded",
                )
                branch = page.locator(
                    '.task-node[data-path="01-reader"] > .attachment-branch'
                )
                branch.wait_for()
                branch.locator(".attachment-branch-toggle").click()
                branch.locator(
                    '.attachment-file-row[data-artifact-path="attachments/readme.txt"]'
                ).click()
                page.wait_for_selector("#active-node .attachment-active-body pre")
                open_btn = page.locator(
                    "#active-node .artifact-action", has_text="Open"
                )
                assert open_btn.count() == 1
                assert open_btn.get_attribute("data-open-path") == (
                    "superRA/01-reader/attachments/readme.txt"
                )
                assert "/api/artifact" in open_btn.get_attribute("href")
                open_btn.click()
                for _ in range(100):
                    if spawned:
                        break
                    time.sleep(0.05)
                # Plain click ran the route, not a navigation: the pane still
                # holds the same attachment.
                assert page.evaluate("location.hash") == (
                    "#/01-reader?attachment=attachments%2Freadme.txt"
                )
                browser.close()
        finally:
            _stop_server(server, thread)
        assert len(spawned) == 1
        assert spawned[0][-1] == str(
            (root / "01-reader" / "attachments" / "readme.txt").resolve()
        )

    def test_pdf_export_respects_the_attachment_limit(self, tmp_path, monkeypatch):
        from playwright.sync_api import expect, sync_playwright

        root = _attachment_tree(tmp_path)
        _write_task_md(root / "01-reader/task.md", "Limited export", "in-progress",
                       results='[Chart](attachments/paper.pdf "embed")')
        monkeypatch.setattr(_artifacts, "DEFAULT_ARTIFACT_LIMITS",
                            _artifacts.ArtifactLimits(max_export_total_bytes=0))
        export = _dashboard_export.generate_dashboard(root, tmp_path / "limited.html")
        assert "window.STANDALONE_PDF =" not in export.read_text()
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(offline=True)
            page.goto(export.as_uri() + "#/01-reader")
            expect(page.locator("inline-pdf")).to_contain_text("total size limit")
            page.get_by_role("link", name="Chart").click()
            expect(page.locator(".attachment-active-body")).to_contain_text("total size limit")
            assert not page.locator(".artifact-pdf-preview").count()
            browser.close()

    @pytest.mark.parametrize("offline, declared", [(False, False), (True, False), (True, True)])
    def test_pdf_pages_in_reader_and_export(self, tmp_path, offline, declared):
        """Compare painted pixels on both pages, including in a disconnected export."""
        from playwright.sync_api import expect, sync_playwright

        root = _attachment_tree(tmp_path)
        task = root / "01-reader"
        (task / "attachments/note.md").write_text(
            "Closing prices in the sample.\n\n" * 45 + "[Two samples](paper.pdf)\n\n"
        )
        if declared:
            # A declared output can also be a bundled attachment in a scoped export.
            _write_task_md(
                task / "task.md", "Read the results", "in-progress",
                reproduction="steps:\n  - name: plot\n    cmd: python3 plot.py\n"
                             "    deps: [plot.py]\n    outs: [superRA/01-reader/attachments/paper.pdf]",
            )
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            pdf = _sample_pdf(browser)
            (task / "attachments/paper.pdf").write_bytes(pdf)
            if offline:
                url = _dashboard_export.generate_dashboard(
                    root, tmp_path / "offline.html", root="01-reader" if declared else None
                ).as_uri()
            else:
                port, server, loop, thread = _start_server(root)
                url = f"http://127.0.0.1:{port}/"
            try:
                page = browser.new_page(viewport={"width": 390 if offline else 1200, "height": 760},
                                        offline=offline, has_touch=offline)
                page.set_default_timeout(6000)
                reads = []
                page.on("request", lambda r: reads.append(r.url) if "paper.pdf" in r.url else None)
                owner = "" if declared else "01-reader"
                page.goto(url + f"#/{owner}?attachment=attachments%2Fnote.md", wait_until="domcontentloaded")
                link = page.get_by_role("link", name="Two samples")
                if declared:
                    expect(link).to_have_attribute("data-ref-file", "superRA/01-reader/attachments/paper.pdf")
                link.scroll_into_view_if_needed()
                pane = page.locator("#task-preview")
                origin = pane.evaluate("p => p.scrollTop")
                assert origin > 100
                link.tap() if offline else link.press("Enter")
                slot = page.locator(".repro-file-preview" if declared else ".artifact-pdf-preview")
                canvas = slot.locator("canvas")

                def check_page(number, color):
                    expect(slot.get_by_role("group", name="PDF pages")).to_contain_text(f"Page {number} of 2")
                    assert canvas.evaluate("""c => Array.from(c.getContext('2d').getImageData(
                        c.width / 2, c.height / 2, 1, 1).data)""") == color
                    assert canvas.evaluate("""c => {
                        const pane = c.closest('#task-preview');
                        return pane.scrollTop === 0 && pane.scrollWidth <= pane.clientWidth
                          && c.getBoundingClientRect().bottom <= pane.getBoundingClientRect().bottom + 1;
                    }""")

                prev = slot.get_by_role("button", name="Previous page")
                next_page = slot.get_by_role("button", name="Next page")
                check_page(1, [0, 0, 255, 255])
                if declared:
                    expect(page.locator("#repro-detail .reader-head .reader-state")).to_have_text("no saved run")
                    expect(page.locator(".repro-file-connections")).to_contain_text("plot")
                else:
                    assert "paper.pdf" in page.title()
                expect(prev).to_be_disabled()
                next_page.tap() if offline else next_page.press("Enter")
                check_page(2, [255, 0, 0, 255])
                expect(next_page).to_be_disabled()
                if not offline:
                    page.wait_for_function("window._sseOpened")
                    (task / "attachments/new.txt").write_text("Notes")
                    _broadcast_manifest(loop, "01-reader")
                    page.locator('[data-artifact-path="attachments/new.txt"]').first.wait_for(state="attached")
                    check_page(2, [255, 0, 0, 255])
                    expect(next_page).to_be_focused()
                prev.tap() if offline else prev.press("Space")
                check_page(1, [0, 0, 255, 255])
                assert len(reads) == (0 if offline else 1)
                if not offline:
                    (task / "attachments/paper.pdf").write_bytes(b"invalid")
                    _broadcast_manifest(loop, "01-reader")
                    expect(slot).to_contain_text("PDF preview failed.")
                    assert not canvas.count() and not next_page.count()
                page.go_back()
                expect(link).to_be_in_viewport()
                assert abs(pane.evaluate("p => p.scrollTop") - origin) <= 1
                assert not slot.count()
            finally:
                browser.close()
                if not offline:
                    _stop_server(server, thread)

    @pytest.mark.parametrize("offline", [False, True])
    def test_attachment_links_keep_section_in_reader(self, tmp_path, offline, monkeypatch):
        """Reading a section works with the keyboard, touch, history and reload."""
        from playwright.sync_api import sync_playwright

        root = _attachment_tree(tmp_path)
        task = root / "01-reader"
        page_md = task / "task.md"
        page_md.write_text(page_md.read_text(encoding="utf-8").replace(
            "is interactive.", "is interactive. [Read the sample](attachments/field%20notes.md#sample-rules)"
        ), encoding="utf-8")
        (task / "attachments" / "field notes.md").write_text(
            "# Survey\n\n" + "Price and volume for the monthly sample.\n\n" * 45
            + "## Sample rules\n\n[Survey](#survey) · [Report](notes/report.md)\n\n"
            + "The survey uses closing prices.\n\n" * 30,
            encoding="utf-8",
        )
        source = "x = 1\n" * 100
        (task / "attachments" / "model.py").write_text(source, encoding="utf-8")
        (task / "attachments" / "notes" / "report.md").write_text(
            "# Nested report\n\n[Estimate](../model.py#L60C2)\n", encoding="utf-8"
        )
        spawned = []
        monkeypatch.setattr(_dashboard_files, "_spawn", spawned.append)
        if offline:
            export = tmp_path / "dashboard.html"
            export.write_text(_dashboard_export.render_standalone_html(root), encoding="utf-8")
            url = export.as_uri()
        else:
            port, server, _, thread = _start_server(root)
            url = f"http://127.0.0.1:{port}/"
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch()
                page = browser.new_page(
                    viewport={"width": 390 if offline else 1200, "height": 760},
                    has_touch=offline,
                )
                page.goto(url + "#/01-reader", wait_until="domcontentloaded")
                link = page.get_by_role("link", name="Read the sample")
                route = "#/01-reader?attachment=attachments%2Ffield%20notes.md&anchor=sample-rules"
                assert link.get_attribute("href") == route
                assert link.get_attribute("data-open-path") is None
                if offline:
                    link.tap()
                else:
                    link.focus()
                    page.wait_for_selector("#file-peek")
                    link.press("Enter")
                heading = page.get_by_role("heading", name="Sample rules")
                page.wait_for_function("document.activeElement.textContent === 'Sample rules'")
                assert page.locator("#file-peek").count() == 0
                assert page.url.endswith(route)
                page.reload(wait_until="domcontentloaded")
                heading.wait_for()
                page.evaluate("document.fonts.ready")
                page.wait_for_function("""() => {
                    const h = document.querySelector('.artifact-markdown-preview h2');
                    const bar = document.querySelector('.reader-topline');
                    return h && h.getBoundingClientRect().top > bar.getBoundingClientRect().bottom
                        && h.getBoundingClientRect().bottom < innerHeight;
                }""")
                page.get_by_role("link", name="Survey", exact=True).click()
                page.wait_for_function("document.activeElement.textContent === 'Survey'")
                assert page.url.endswith("&anchor=survey")
                page.go_back()
                heading.wait_for()
                assert page.url.endswith(route)
                page.get_by_role("link", name="Report", exact=True).click()
                page.get_by_role("heading", name="Nested report").wait_for()
                page.get_by_role("link", name="Estimate", exact=True).click()
                page.wait_for_function("document.activeElement.getAttribute('aria-label') === 'Line 60'")
                target = page.locator('code [aria-label="Line 60"]')
                # A queued view switch must not restore the previous file's scroll.
                page.evaluate("new Promise(resolve => requestAnimationFrame(resolve))")
                assert 0 < target.bounding_box()["y"] < 760
                assert page.locator(".attachment-active-body code").text_content() == source
                assert len(page.context.pages) == 1
                assert not spawned
                browser.close()
        finally:
            if not offline:
                _stop_server(server, thread)

    def test_dotdot_file_links_open_inside_the_project(self, tmp_path, monkeypatch):
        """Task and nested attachment paths open in the reader. Only Open launches the host."""
        from playwright.sync_api import sync_playwright

        root = _attachment_tree(tmp_path)
        (tmp_path / "data").mkdir()
        (tmp_path / "data" / "raw.csv").write_text("id\n1\n", encoding="utf-8")
        task_md = root / "01-reader" / "task.md"
        task_md.write_text(
            task_md.read_text(encoding="utf-8").replace(
                "is interactive.", "is interactive; [raw](../../data/raw.csv#usage)."
            ),
            encoding="utf-8",
        )
        (root / "01-reader" / "attachments" / "links.md").write_text(
            "# Links\n\n[raw](../../../data/raw.csv)\n", encoding="utf-8"
        )
        spawned: list[list[str]] = []
        monkeypatch.setattr(_dashboard_files, "_spawn", spawned.append)
        port, server, loop, thread = _start_server(root)
        target = str((tmp_path / "data" / "raw.csv").resolve())
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch()
                page = browser.new_page(viewport={"width": 1200, "height": 800})
                for hash_ in ("#/01-reader", "#/01-reader?attachment=attachments%2Flinks.md"):
                    page.goto(f"http://127.0.0.1:{port}/{hash_}", wait_until="domcontentloaded")
                    link = page.locator("#active-node a[data-file-page='data/raw.csv']")
                    assert link.get_attribute("data-peek") == "data/raw.csv"
                    assert link.get_attribute("data-open-path") is None
                    before = len(spawned)
                    link.click()
                    row = page.get_by_role("group", name="File actions", exact=True)
                    row.wait_for()
                    assert row.locator(".reader-btn").all_text_contents() == ["Back to task", "Open", "Download"]
                    assert "file=data%2Fraw.csv" in page.url
                    assert len(spawned) == before
                    with page.expect_download() as download:
                        row.get_by_text("Download").click()
                    assert download.value.suggested_filename == "raw.csv"
                    assert len(spawned) == before
                    with page.expect_response(lambda r: "/api/open" in r.url):
                        row.get_by_text("Open", exact=True).click()
                    assert spawned[-1][-1] == target
                    row.get_by_text("Back to task").click()
                    page.wait_for_url("**/#/01-reader")
                browser.close()
        finally:
            _stop_server(server, thread)
        assert len(spawned) == 2

    def test_standalone_attachment_tree_and_download(self, tmp_path):
        from playwright.sync_api import sync_playwright

        root = _attachment_tree(tmp_path)
        export = tmp_path / "dashboard.html"
        export.write_text(
            _dashboard_export.render_standalone_html(root), encoding="utf-8"
        )
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": 1200, "height": 800})
            page.goto(export.as_uri() + "#/01-reader")
            branch = page.locator(
                '.task-node[data-path="01-reader"] > .attachment-branch'
            )
            branch.wait_for()
            branch.locator(".attachment-branch-toggle").click()
            branch.locator(
                '.attachment-file-row[data-artifact-path="attachments/readme.txt"]'
            ).click()
            page.wait_for_selector("#active-node .attachment-active-body pre")
            assert "attachment from A" in page.inner_text(
                "#active-node .attachment-active-body"
            )
            download = page.locator("#active-node .artifact-action", has_text="Download")
            assert download.get_attribute("href").startswith("data:text/plain")
            browser.close()

    def test_html_attachment_runs_sandboxed_follows_theme_and_hot_reloads(self, tmp_path, monkeypatch):
        from playwright.sync_api import sync_playwright

        spawned = []
        monkeypatch.setattr(_dashboard_files, "_spawn", spawned.append)
        root = _attachment_tree(tmp_path)
        port, server, loop, thread = _start_server(root)
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch()
                context = browser.new_context(viewport={"width": 1200, "height": 700})
                _route_scripts(context)
                page = context.new_page()
                page.goto(f"http://127.0.0.1:{port}/#/01-reader", wait_until="domcontentloaded")
                branch = page.locator('.task-node[data-path="01-reader"] > .attachment-branch')
                branch.wait_for()
                branch.locator(".attachment-branch-toggle").click()

                page.locator('#active-node a', has_text="explorer").click()
                page.wait_for_function("() => location.hash.includes('attachment=attachments%2Fexplorer.html')")
                frame_el = page.locator("#active-node iframe.artifact-html-frame")
                frame_el.wait_for()
                sandbox = frame_el.get_attribute("sandbox").split()
                assert set(sandbox) == {"allow-scripts", "allow-popups",
                                        "allow-popups-to-escape-sandbox", "allow-downloads"}
                assert "/api/artifact-frame?" in frame_el.get_attribute("src")
                page.wait_for_function("() => !document.querySelector('.sidebar-spacer').getAnimations().length")
                # A font swap can resize the 100ch reader between browser calls.
                pane, width = frame_el.evaluate("""frame => [
                    frame.closest('#active-node').getBoundingClientRect().width,
                    frame.getBoundingClientRect().width,
                ]""")
                assert width >= pane - 2
                frame = frame_el.element_handle().content_frame()
                _assert_sandboxed(frame)

                # Theme: serve-time light, then the live toggle.
                assert _frame_theme(frame) == ["light", "rgb(255, 255, 255)"]
                page.click(".theme-toggle")
                frame.wait_for_function("() => document.documentElement.getAttribute('data-theme') === 'dark'")
                assert _frame_theme(frame) == ["dark", "rgb(16, 16, 16)"]

                # Open in new tab: the same route, sandboxed at top level too.
                # A click never hands the page to the default application.
                with context.expect_page() as opened:
                    page.locator("#active-node .artifact-action", has_text="Open in new tab").click()
                tab = opened.value
                tab.wait_for_load_state()
                assert "/api/artifact-frame?" in tab.url and "theme=dark" in tab.url
                assert not spawned
                _assert_sandboxed(tab.main_frame, top=True)
                assert _frame_theme(tab.main_frame)[0] == "dark"
                tab.close()

                # Hot reload swaps only the frame src: route, scroll, branch stay.
                deadline = time.monotonic() + 5
                while (not _dashboard_state._worktree_clients.get(_dashboard_state._launch_wt_id)
                       and time.monotonic() < deadline):
                    time.sleep(0.02)
                scroller = (
                    "(() => { let e = document.getElementById('active-node');"
                    " while (e && !(e.scrollHeight > e.clientHeight"
                    " && /auto|scroll/.test(getComputedStyle(e).overflowY))) e = e.parentElement;"
                    " return e || document.scrollingElement; })()"
                )
                # Mid-range, so late layout settling cannot clamp it.
                page.evaluate(f"(e => e.scrollTop = Math.floor((e.scrollHeight - e.clientHeight) / 2))({scroller})")
                before = page.evaluate(f"{scroller}.scrollTop")
                assert before > 0
                page.evaluate("document.querySelector('iframe.artifact-html-frame').__kept = true")
                hash_before = page.evaluate("location.hash")
                _write_explorer(root / "01-reader" / "attachments" / "explorer.html", "v2")
                _broadcast_manifest(loop, "01-reader")
                page.frame_locator("iframe.artifact-html-frame").locator("#title", has_text="Explorer v2").wait_for()
                assert page.evaluate("document.querySelector('iframe.artifact-html-frame').__kept === true")
                assert page.evaluate(f"{scroller}.scrollTop") == before
                assert page.evaluate("location.hash") == hash_before
                assert branch.locator(".attachment-branch-children").is_visible()
                frame = frame_el.element_handle().content_frame()
                assert _frame_theme(frame)[0] == "dark"
                _assert_sandboxed(frame)

                # The serve-time theme follows a reload into dark mode.
                page.reload(wait_until="domcontentloaded")
                frame_el.wait_for()
                assert "theme=dark" in frame_el.get_attribute("src")
                frame = frame_el.element_handle().content_frame()
                frame.wait_for_selector("#title")
                assert _frame_theme(frame) == ["dark", "rgb(16, 16, 16)"]
                browser.close()
        finally:
            _stop_server(server, thread)

    def test_standalone_html_attachment_renders_in_a_srcdoc_sandbox(self, tmp_path, monkeypatch):
        from playwright.sync_api import sync_playwright

        root = _attachment_tree(tmp_path)
        # Leading comments HTML closes early: a script after one must still
        # come after the injected CSP.
        for name, opener in (("abrupt.html", "<!-->"), ("abrupt-dash.html", "<!--->"),
                             ("bang.html", "<!-- a --!>")):
            (root / "01-reader" / "attachments" / name).write_text(
                f'{opener}<script src="https://evil.example.com/{name}.js"></script><!-- -->'
                "<!doctype html><body><script>window.done = true;</script></body>",
                encoding="utf-8",
            )
        export = tmp_path / "dashboard.html"
        export.write_text(_dashboard_export.render_standalone_html(root), encoding="utf-8")
        monkeypatch.setattr(_artifacts, "DEFAULT_ARTIFACT_LIMITS", _artifacts.ArtifactLimits(
            max_preview_bytes=1024, max_export_file_bytes=1024))
        oversized = tmp_path / "oversized.html"
        oversized.write_text(_dashboard_export.render_standalone_html(root), encoding="utf-8")
        hash_ = "#/01-reader?attachment=attachments%2Fexplorer.html"
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            context = browser.new_context()
            _route_scripts(context)
            page = context.new_page()
            page.goto(export.as_uri() + hash_)
            frame_el = page.locator("#active-node iframe.artifact-html-frame")
            frame_el.wait_for()
            assert frame_el.get_attribute("src") is None
            assert "allow-same-origin" not in frame_el.get_attribute("sandbox")
            srcdoc = frame_el.get_attribute("srcdoc")
            assert srcdoc.startswith('<meta http-equiv="Content-Security-Policy"')
            assert srcdoc.endswith(_artifacts.HTML_THEME_SCRIPT.split("__THEME__")[1]
                                   + EXPLORER_HTML.replace("VERSION", "v1"))
            frame = frame_el.element_handle().content_frame()
            frame.wait_for_selector("#title")
            _assert_sandboxed(frame)
            csp = frame.evaluate(
                "() => document.head.querySelector('meta[http-equiv=\"Content-Security-Policy\"]').content")
            assert csp == _artifacts.HTML_FRAME_CSP
            assert _frame_theme(frame) == ["light", "rgb(255, 255, 255)"]
            page.click(".theme-toggle")
            frame.wait_for_function("() => document.documentElement.getAttribute('data-theme') === 'dark'")
            actions = page.locator("#active-node .artifact-action")
            assert actions.all_inner_texts() == ["Download"]

            for name in ("abrupt.html", "abrupt-dash.html", "bang.html"):
                page.goto(export.as_uri() + "#/01-reader?attachment=attachments%2F" + name)
                tricky = page.locator(f'#active-node iframe[data-artifact-path="attachments/{name}"]')
                tricky.wait_for()
                inner = tricky.element_handle().content_frame()
                inner.wait_for_function("() => window.done === true")
                assert inner.evaluate("() => window.evilLoaded === true") is False, name

            page.goto(oversized.as_uri() + hash_)
            page.wait_for_selector("#active-node .artifact-state-unavailable")
            assert "exceeds the preview limit" in page.inner_text("#active-node")
            assert page.locator("#active-node iframe").count() == 0
            browser.close()

    @pytest.mark.parametrize("offline", [False, True])
    def test_pdf_embeds(self, tmp_path, offline):
        """Inline pages and the full reader have independent controls and lifetimes."""
        from playwright.sync_api import expect, sync_playwright

        root = _attachment_tree(tmp_path)
        task = root / "01-reader"
        files = task / "attachments"
        _write_task_md(
            task / "task.md", "Sample comparisons", "in-progress",
            results='See [Both samples](attachments/paper.pdf "embed") and [source](attachments/paper.pdf).\n\n'
                    '[Page](attachments/paper.pdf#page=2 "embed") and [web](https://example.org/sample.pdf "embed").',
        )
        (files / "notes/report.md").write_text('[Single page](../chart%20one.PDF "embed")')
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            book = files / "paper.pdf"
            book.write_bytes(_sample_pdf(browser))
            single = _sample_pdf(browser, "2")
            (files / "chart one.PDF").write_bytes(single)
            if offline:
                url = _dashboard_export.generate_dashboard(root, tmp_path / "task.html", root="01-reader").as_uri() + "#/"
            else:
                port, server, loop, thread = _start_server(root)
                url = f"http://127.0.0.1:{port}/#/01-reader"
            try:
                page = browser.new_page(offline=offline, has_touch=offline,
                                        viewport={"width": 390 if offline else 1280, "height": 800})
                page.set_default_timeout(7000)
                requests = []
                page.on("request", lambda r: requests.append(r.url) if r.url.startswith("http")
                        and r.resource_type not in {"font", "stylesheet"} else None)
                page.goto(url, wait_until="domcontentloaded")
                slot = page.locator("#active-node .artifact-embed")
                expect(slot).to_have_count(1)
                link = page.get_by_role("link", name="Both samples")
                assert link.get_attribute("href") == page.get_by_role("link", name="source", exact=True).get_attribute("href")

                def painted(color):
                    canvas = slot.locator("canvas")
                    expect(canvas).to_be_visible()
                    assert canvas.evaluate("""c => Array.from(c.getContext('2d').getImageData(
                        c.width / 2, c.height / 2, 1, 1).data)""") == color
                    assert canvas.evaluate("""c => c.clientWidth <= c.closest('.artifact-embed').clientWidth
                        && c.clientHeight <= c.closest('#task-preview').clientHeight""")

                painted([0, 0, 255, 255])
                nav = slot.get_by_role("group", name="PDF pages")
                expect(nav).to_contain_text("Page 1 of 2")
                advance = nav.get_by_role("button", name="Next page")
                advance.tap() if offline else advance.press("Enter")
                expect(nav).to_contain_text("Page 2 of 2")
                painted([255, 0, 0, 255])
                previous = nav.get_by_role("button", name="Previous page")
                previous.tap() if offline else previous.press("Space")
                expect(nav).to_contain_text("Page 1 of 2")
                painted([0, 0, 255, 255])
                advance.tap() if offline else advance.press("Enter")
                expect(nav).to_contain_text("Page 2 of 2")
                if not offline:
                    page.wait_for_function("window._sseOpened")
                    (files / "unrelated.txt").write_text("Unrelated")
                    _broadcast_manifest(loop, "01-reader")
                    page.locator('[data-artifact-path="attachments/unrelated.txt"]').first.wait_for(state="attached")
                    expect(advance).to_be_focused()
                    expect(nav).to_contain_text("Page 2 of 2")
                    book.write_bytes(single)
                    _broadcast_manifest(loop, "01-reader")
                    expect(nav).to_have_count(0)
                    painted([255, 0, 0, 255])
                link.tap() if offline else link.press("Enter")
                expect(page.locator(".artifact-pdf-preview canvas")).to_be_visible()
                expect(slot).to_have_count(0)
                page.goto(url + "?attachment=attachments%2Fnotes%2Freport.md")
                painted([255, 0, 0, 255])
                expect(nav).to_have_count(0)
                if offline:
                    assert not requests
            finally:
                browser.close()
                if not offline:
                    _stop_server(server, thread)

    def test_pdf_embeds_watch_only_active_files_and_refresh_in_place(self, tmp_path, monkeypatch):
        from playwright.sync_api import expect, sync_playwright
        import watchfiles

        root = _attachment_tree(tmp_path)
        task = root / "01-reader"
        _write_task_md(task / "task.md", "Monthly samples", "in-progress", results=(
            "Read the [method](../../notes.csv).\n\n"
            "![Chart](../../sample%20plot.svg)\n\n"
            '[Estimates](../../panel.csv "embed") and [second view](../../panel.csv "embed").\n\n'
            '[Spread](../../sample.pdf "embed")\n\n'
            '[Unchanged](attachments/guide.pdf "embed")\n\n'
            '[Summary](../../summary.tex "embed")\n\n' + "Closing paragraph.\n\n" * 15))
        plot, table, source = tmp_path / "sample plot.svg", tmp_path / "panel.csv", tmp_path / "summary.tex"
        plot.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="125" height="30"/>')
        table.write_text("Code,Estimate\nA,42\n")
        source.write_text(r"\begin{tabular}{lr}Sample & 17 \\ \end{tabular}")
        watched, stops = [], []
        original = watchfiles.awatch

        def trace(*paths, **kwargs):
            if kwargs.get("recursive") is False:
                watched.append(set(map(Path, paths)))
                stops.append(kwargs["stop_event"])
            return original(*paths, **kwargs)

        monkeypatch.setattr(watchfiles, "awatch", trace)
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            pdf = tmp_path / "sample.pdf"
            pdf.write_bytes(_sample_pdf(browser))
            (task / "attachments/guide.pdf").write_bytes(pdf.read_bytes())
            port, server, _, thread = _start_server(root)
            try:
                page = browser.new_page(viewport={"width": 1220, "height": 1080})
                page.set_default_timeout(7000)
                errors, requests = [], []
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.on("request", lambda req: requests.append(req.url))
                url = f"http://127.0.0.1:{port}/#/01-reader"
                page.goto(url, wait_until="domcontentloaded")
                views = page.locator("#active-node inline-pdf")
                keep = views.last
                keep.scroll_into_view_if_needed()
                expect(views.first.locator("canvas")).to_be_visible()
                expect(keep).to_contain_text("Page 1 of 2")
                keep.get_by_role("button", name="Next page").press("Enter")
                expect(keep).to_contain_text("Page 2 of 2")
                grid = page.locator("#active-node data-table-preview tbody")
                expect(grid).to_have_count(2)
                expect(grid.first).to_contain_text("42")
                latex = page.locator("#active-node .latex-table")
                expect(latex).to_contain_text("17")
                page.wait_for_function("window._sseOpened && document.querySelector('[data-embed-file]')._embedVersion")
                offset = page.evaluate("""() => {
                    window.originalPage = document.querySelector('.active-node-body');
                    window.unchanged = document.querySelector('inline-pdf[aria-label="Unchanged"] canvas');
                    const pane = document.getElementById('task-preview');
                    pane.scrollTop = 160;
                    return pane.scrollTop;
                }""")
                assert offset > 0
                expected = {p.resolve() for p in (table, plot, source, pdf)}
                assert watched and watched[-1] == expected
                requests.clear()
                # No task edit, build, explicit browser update or simulated event.
                (tmp_path / "notes.csv").write_text("ordinary link")
                source.write_text(source.read_text().replace("17", "29"))
                plot.write_text(plot.read_text().replace("125", "154"))
                for value in ("58", "71"):
                    replacement = tmp_path / "new.csv"
                    replacement.write_text(f"Code,Estimate\nA,{value}\n")
                    replacement.replace(table)
                    expect(grid.first).to_contain_text(value)
                    expect(grid.last).to_contain_text(value)
                expect(latex).to_contain_text("29")
                page.wait_for_function("document.querySelector('img[alt=Chart]').naturalWidth === 154")
                assert page.evaluate("document.getElementById('task-preview').scrollTop") == offset
                assert not any("/node/" in req or "notes.csv" in req for req in requests)
                assert not any("panel.csv" in req and "/events" in req for req in requests)
                assert all(paths <= expected for paths in watched)
                pdf.write_bytes(_sample_pdf(browser, "1"))
                expect(views.first.locator(".pdf-pages")).to_have_count(0)
                expect(views.first.locator("canvas")).to_be_visible()
                expect(keep).to_contain_text("Page 2 of 2")
                assert page.evaluate("originalPage.isConnected && unchanged.isConnected")
                assert page.url == url
                # A real attachment save updates the current page, even in a two-page PDF.
                keep.scroll_into_view_if_needed()
                guide = task / "attachments/guide.pdf"
                guide.write_bytes(guide.read_bytes() + b"\n")
                page.wait_for_function("!unchanged.isConnected")
                expect(keep).to_contain_text("Page 2 of 2")
                assert page.evaluate("originalPage.isConnected")
                grid.first.scroll_into_view_if_needed()
                # The tab may be hidden when the user switches devices or apps.
                page.evaluate("""() => {
                    Object.defineProperty(document, 'hidden', {configurable:true, value:true});
                    document.dispatchEvent(new Event('visibilitychange'));
                }""")
                assert page.evaluate("!watchedEmbeds.length")
                table.write_text("Code,Estimate\nA,82\n")
                page.evaluate("delete document.hidden; document.dispatchEvent(new Event('visibilitychange'))")
                expect(grid.first).to_contain_text("82")
                expect(keep).to_contain_text("Page 2 of 2")
                table.unlink()
                expect(page.locator("data-table-preview").first).to_contain_text("unavailable")
                table.write_text("Code,Estimate\nA,99\n")
                expect(grid.last).to_contain_text("99")
                # An online-only image shows the reader's note in its place until it is local again.
                cloud, local = [True], _dashboard_files._online_only.is_online_only
                monkeypatch.setattr(_dashboard_files._online_only, "is_online_only",
                                    lambda path, *args: (cloud[0] and path.name == plot.name) or local(path, *args))
                chart, note = page.locator("img[alt=Chart]"), page.locator("#active-node .embed-online-note")
                plot.write_text(plot.read_text())
                expect(note).to_contain_text("Chart: ")
                expect(note).to_contain_text("Online-only here. Preview unavailable until downloaded.")
                expect(chart).to_be_hidden()
                cloud[0] = False
                plot.write_text(plot.read_text().replace("154", "160"))
                page.wait_for_function("document.querySelector('img[alt=Chart]').naturalWidth === 160")
                expect(note).to_have_count(0)
                page.evaluate("setActive('')")
                page.wait_for_function("document.querySelector('.active-node-body')?.dataset.path === '' && !watchedEmbeds.length")
                deadline = time.monotonic() + 5
                while not all(s.is_set() for s in stops) and time.monotonic() < deadline:
                    time.sleep(.02)
                assert all(s.is_set() for s in stops) and not errors
            finally:
                browser.close()
                _stop_server(server, thread)

    @pytest.mark.parametrize("offline", [False, True])
    def test_pdf_embeds_project_files_and_fallbacks(self, tmp_path, offline, monkeypatch):
        from playwright.sync_api import expect, sync_playwright

        root = _attachment_tree(tmp_path)
        task = root / "01-reader"
        _write_task_md(
            task / "task.md", "Figure availability", "in-progress",
            results=(
                'Paragraph.\n\n' * 45
                + '[Project plot](../../figures/plot%20A.pdf "embed")\n\n'
                '[Missing](attachments/absent.pdf "embed")\n\n'
                '[Invalid](attachments/paper.pdf "embed")\n\n'
                '[Large](attachments/large.pdf "embed")\n\n'
                '[Cloud](../../figures/cloud.pdf "embed")\n\n'
                '[Ordinary](attachments/ordinary.pdf)'
            ),
        )
        (task / "attachments/large.pdf").write_bytes(b"x" * (_artifacts.DEFAULT_ARTIFACT_LIMITS.max_preview_bytes + 1))
        (tmp_path / "figures").mkdir()
        (tmp_path / "figures/cloud.pdf").write_bytes(b"cloud")
        monkeypatch.setattr(_dashboard_files._online_only, "is_online_only", lambda path, *args: path.name == "cloud.pdf")
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            plot = tmp_path / "figures/plot A.pdf"
            plot.write_bytes(_sample_pdf(browser))
            if offline:
                url = _dashboard_export.generate_dashboard(root, tmp_path / "files.html").as_uri()
            else:
                port, server, _, thread = _start_server(root)
                url = f"http://127.0.0.1:{port}/"
            try:
                page = browser.new_page(offline=offline, viewport={"width": 1060, "height": 740})
                requests = []
                page.on("request", lambda r: requests.append(unquote(r.url)))
                page.goto(url + "#/01-reader", wait_until="domcontentloaded")
                pdfs = page.locator("#active-node inline-pdf")
                expect(pdfs).to_have_count(5)
                assert not any("plot A.pdf" in url or "pdf.min.mjs" in url for url in requests)
                # Scroll the reader once Results has finished expanding and no longer clips its children.
                page.locator('#active-node [data-section="Results"] .section-content.uncapped').wait_for()
                chart = pdfs.first
                chart.scroll_into_view_if_needed()
                if offline:
                    expect(chart).to_contain_text("outside the export")
                else:
                    expect(chart.locator("canvas")).to_be_visible()
                    chart.get_by_role("button", name="Next page").click()
                    expect(chart).to_contain_text("Page 2 of 2")
                    plot.write_bytes(_sample_pdf(browser, "1"))
                    page.evaluate("() => { onReproUpdated(true); }")
                    expect(chart.locator(".pdf-pages")).to_have_count(0)
                    expect(chart.locator("canvas")).to_be_visible()
                reasons = ["unavailable", "PDF preview failed", "preview limit",
                           "outside the export" if offline else "Online-only"]
                for pdf, reason in zip(pdfs.all()[1:], reasons):
                    pdf.scroll_into_view_if_needed()
                    expect(pdf).to_contain_text(reason)
                    expect(pdf.locator("canvas, .pdf-pages")).to_have_count(0)
                reads = [url for url in requests if "/files/" in url or "/api/artifact?" in url]
                assert not any(name in url for url in reads for name in ("absent", "large", "cloud", "ordinary"))
                if offline:
                    assert not reads
            finally:
                browser.close()
                if not offline:
                    _stop_server(server, thread)

    @pytest.mark.parametrize("offline", [False, True])
    def test_latex_table_embeds(self, tmp_path, offline, monkeypatch):
        from playwright.sync_api import sync_playwright

        root = _attachment_tree(tmp_path)
        task = root / "01-reader"
        _write_task_md(
            task / "task.md", "Table reader", "in-progress",
            objective="Read estimates alongside the analysis.",
            results=(
                'See [Baseline](attachments/models.tex "embed") and [source](attachments/models.tex).\n\n'
                '[External](../tables/monthly%20returns.tex "embed")\n\n'
                '[Missing](attachments/missing.tex "embed")\n\n'
                '[Unsupported](attachments/unsupported.tex "embed")\n\n'
                '[Oversized](attachments/large.tex "embed")\n\n'
                '[Cloud](../tables/cloud.tex "embed")\n\n'
                '[Line](attachments/models.tex#L2 "embed") and [web](https://example.org/x.tex "embed").\n'
            ),
        )
        source = r"""{
\begin{table}
\caption{Monthly returns}
\begin{tabular}{l*{2}{c}}
\toprule
 & \multicolumn{2}{c}{Excess return} \\
\cmidrule(lr){2-3}
 & (1) & (2) \\
\midrule
\multicolumn{3}{l}{\textbf{Panel A}} \\
$\widehat{\beta}$ & 0.45\sym{***} & $0.29\sym{**}$ \\
\multicolumn{3}{l}{$\sqrt{x}$} \\
 & (0.11) & (0.12) \\
\bottomrule
\end{tabular}
\begin{tablenotes}
\item Robust standard errors. <script>window.tableEvil=1</script>
\end{tablenotes}
\end{table}
}"""
        table = task / "attachments" / "models.tex"
        table.write_text(source)
        (task / "attachments" / "unsupported.tex").write_text(r"\input{private.tex}")
        (task / "attachments" / "large.tex").write_text("x" * 131073)
        (root / "tables").mkdir()
        (root / "tables" / "monthly returns.tex").write_text("% padded\n" * 500 + source)
        (root / "tables" / "cloud.tex").write_text(source)
        monkeypatch.setattr(_dashboard_files._online_only, "is_online_only",
                            lambda path, *args: path.name == "cloud.tex")

        if offline:
            export = tmp_path / "dashboard.html"
            export.write_text(_dashboard_export.render_standalone_html(root), encoding="utf-8")
            url = export.as_uri()
        else:
            port, server, loop, thread = _start_server(root)
            url = f"http://127.0.0.1:{port}/"
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch()
                page = browser.new_page(offline=offline, viewport={"width": 390, "height": 800})
                requests = []
                page.on("request", lambda req: requests.append(req.url))
                page.goto(url + "#/01-reader", wait_until="domcontentloaded")
                slots = page.locator("#active-node .artifact-embed[data-table-source]")
                page.wait_for_function("""() => document.querySelectorAll(
                    '#active-node .artifact-embed[data-table-source]:is([data-embed-state=shown],[data-embed-state=failed])'
                    ).length === 6""", timeout=10000)
                baseline = slots.first
                assert baseline.get_attribute("data-embed-state") == "shown", slots.all_inner_texts()
                assert baseline.locator("th[colspan='2']").inner_text() == "Excess return"
                assert baseline.locator("td[colspan='3']").first.inner_text() == "Panel A"
                assert baseline.locator(".cline").count() == 2
                assert baseline.locator("sup").inner_text() == "***"
                assert baseline.locator(".katex").count() == 3
                for symbol in (".sqrt", ".accent"):
                    svg = baseline.locator(f".katex {symbol} svg")
                    assert svg.get_attribute("viewBox") and svg.locator("path").get_attribute("d")
                    assert svg.evaluate("e => e.getBoundingClientRect().height > 0")
                assert baseline.locator(".artifact-state").count() == 0
                assert "∗∗" in baseline.locator(".katex").nth(1).inner_text()
                assert baseline.locator("figcaption").inner_text().strip() == "Monthly returns"
                assert "Robust standard errors" in baseline.inner_text() and "(0.11)" in baseline.inner_text()
                assert baseline.locator("script,iframe,img,a,[onclick]").count() == 0
                assert page.evaluate("typeof window.tableEvil === 'undefined' && typeof HaTeX === 'undefined'")
                assert baseline.evaluate("e => e.getBoundingClientRect().right <= innerWidth")
                assert page.locator('#active-node a', has_text="Baseline").first.get_attribute("href").endswith(
                    "?attachment=attachments%2Fmodels.tex")
                assert "unavailable" in slots.nth(2).inner_text()
                assert "Cannot render" in slots.nth(3).inner_text()
                assert "128 KiB" in slots.nth(4).inner_text()
                assert not any("/files/superRA/tables/cloud.tex" in r for r in requests)
                if offline:
                    assert "outside the export" in slots.nth(1).inner_text()
                else:
                    assert "0.45" in slots.nth(1).inner_text()
                    assert "Online-only" in slots.nth(5).inner_text()
                    page.locator('#active-node a', has_text="External").first.hover()
                    hover = page.locator("#file-peek .latex-table")
                    assert hover.inner_html(timeout=5000) == baseline.locator(".latex-table").inner_html()
                    page.mouse.move(2, 2)
                    table.write_text(source.replace("0.45", r"0.52\customMacro{a}"))
                    _broadcast_manifest(loop, "01-reader")
                    baseline.get_by_text("0.52", exact=False).first.wait_for(timeout=6000)
                    assert "incomplete" in baseline.inner_text()
                rendered = baseline.locator(".latex-table").inner_html()
                page.locator('#active-node a', has_text="Baseline").first.click()
                preview = page.locator(".artifact-preview-body")
                assert preview.locator(".latex-table").inner_html(timeout=5000) == rendered
                assert preview.locator("figcaption").inner_text().strip() == "Monthly returns"
                page.goto(url + "#/01-reader?attachment=attachments%2Funsupported.tex")
                assert preview.locator("pre").inner_text(timeout=5000) == r"\input{private.tex}"
                if not offline:
                    page.goto(url + "#/01-reader?file=superRA%2Ftables%2Fmonthly%20returns.tex")
                    preview.locator(".latex-table").wait_for(timeout=5000)
                    assert preview.locator(".latex-table .katex").count() == 3
                browser.close()
        finally:
            if not offline:
                _stop_server(server, thread)

    @pytest.mark.parametrize("offline", [False, True])
    def test_data_preview_inline_embeds(self, tmp_path, offline):
        from playwright.sync_api import sync_playwright

        root = _attachment_tree(tmp_path)
        task = root / "01-reader"
        _write_task_md(
            task / "task.md", "Data reader", "in-progress",
            objective="Check the estimates.",
            results=(
                'See [Monthly returns](attachments/monthly%20returns(1).csv "embed").\n\n'
                '[Panel][data]\n\n[data]: attachments/panel.arrow "embed"\n\n'
                '`[Example](attachments/plain.csv "embed")`\n\n'
                '```markdown\n[Example](attachments/plain.csv "embed")\n```\n\n'
                '[Project data](../out.csv "embed")\n\n'
                '[Source](attachments/plain.csv) and [line](attachments/plain.csv#L3 "embed").\n'
            ),
        )
        files = task / "attachments"
        monthly = files / "monthly returns(1).csv"
        monthly.write_text("Code,Return,Label\n0040,0.3140,\"<b>literal</b>\"\n0042,-0.1700,\"a,b\"\n")
        (files / "plain.csv").write_text("column\n1\n")
        fixture = SCRIPTS_DIR.parents[2] / "tests/fixtures/data-preview/panel.arrow"
        (files / "panel.arrow").write_bytes(fixture.read_bytes())
        (root / "out.csv").write_text("n\n" + "012\n" * 100)
        if offline:
            export = tmp_path / "dashboard.html"
            export.write_text(_dashboard_export.render_standalone_html(root))
            url = export.as_uri()
        else:
            port, server, loop, thread = _start_server(root)
            url = f"http://127.0.0.1:{port}/"
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch()
                page = browser.new_page(offline=offline, viewport={"width": 390, "height": 840})
                page.goto(url + "#/01-reader", wait_until="domcontentloaded")
                slots = page.locator("#active-node data-table-preview")
                slots.first.locator("table").wait_for(timeout=7000)
                assert slots.count() == 3
                csv = slots.first
                assert csv.get_by_role("region", name="Monthly returns").is_visible()
                assert csv.locator("thead tr").last.inner_text() == "text\tnumber\ttext"
                assert csv.locator("tbody tr").first.locator("td").all_text_contents() == [
                    "0040", "0.3140", "<b>literal</b>"]
                assert csv.locator("td b").count() == 0
                assert csv.locator("td").nth(1).evaluate("e => getComputedStyle(e).textAlign") == "right"
                assert "CSV · First 2 rows · 3 columns · Inferred types" in csv.inner_text()
                arrow = slots.nth(1)
                arrow.scroll_into_view_if_needed()
                arrow.locator("table").wait_for(timeout=12000)
                assert arrow.locator("tbody tr").count() == 50
                assert arrow.locator("td.data-null").first.inner_text() == "null"
                assert "Inferred" not in arrow.inner_text()
                assert arrow.locator(".data-preview-scroll").evaluate(
                    "e => e.scrollHeight > e.clientHeight && e.getBoundingClientRect().right <= innerWidth")
                project = slots.last
                project.scroll_into_view_if_needed()
                if offline:
                    project.get_by_text("outside the export", exact=False).wait_for()
                    assert page.evaluate("""() => !STANDALONE_ARTIFACTS.contents['01-reader']['attachments/plain.csv'].table""")
                else:
                    project.locator("table").wait_for()
                    assert project.locator("tbody tr").count() == 50
                    monthly.write_text("Code,Return\n0040,0.1212\n")
                    _broadcast_manifest(loop, "01-reader")
                    csv.scroll_into_view_if_needed()
                    csv.get_by_text("0.1212").wait_for(timeout=7000)
                browser.close()
        finally:
            if not offline:
                _stop_server(server, thread)

    def test_data_preview_deferred_and_cancelled_on_navigation(self, tmp_path, monkeypatch):
        from playwright.sync_api import sync_playwright

        root = _attachment_tree(tmp_path)
        _write_task_md(
            root / "01-reader" / "task.md", "Panel", "in-progress",
            objective="Read the data.",
            results=('Paragraph.\n\n' * 60 + '[Panel](../panel.arrow "embed")'),
        )
        (root / "panel.arrow").write_bytes(b"fixture")
        started, released = threading.Event(), threading.Event()

        def slow_read(path, extension, cancelled):
            started.set()
            if cancelled.wait(6):
                released.set()
            raise _dashboard_files._data_preview.PreviewError("Cancelled")

        monkeypatch.setattr(_dashboard_files._data_preview, "read_binary", slow_read)
        port, server, _, thread = _start_server(root)
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch()
                page = browser.new_page(viewport={"width": 960, "height": 600})
                page.goto(f"http://127.0.0.1:{port}/#/01-reader")
                slot = page.locator("#active-node data-table-preview")
                slot.wait_for(state="attached")
                assert not started.wait(0.2)
                slot.scroll_into_view_if_needed()
                assert started.wait(3)
                assert slot.locator(".preview-loading").is_visible()
                page.evaluate("location.hash = '#/'")
                assert released.wait(4)
                browser.close()
        finally:
            _stop_server(server, thread)

    def test_html_embeds_render_inline_size_to_their_page_and_hot_reload(self, tmp_path):
        from playwright.sync_api import sync_playwright

        root = _embed_tree(tmp_path)
        port, server, loop, thread = _start_server(root)
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch()
                context = browser.new_context(viewport={"width": 1200, "height": 700})
                _route_scripts(context)
                page = context.new_page()
                page.goto(f"http://127.0.0.1:{port}/#/03-embeds", wait_until="domcontentloaded")
                # The watcher starts with this page's event stream, and FSEvents
                # can hand it the fixture's own writes: that batch rebuilds the
                # card once, within watchfiles' 1.6s debounce plus 0.2s.
                deadline = time.monotonic() + 5
                while (not _dashboard_state._worktree_clients.get(_dashboard_state._launch_wt_id)
                       and time.monotonic() < deadline):
                    time.sleep(0.02)
                time.sleep(2.5)
                page.locator(POSTER_FRAME).wait_for()
                page.locator(SIZED_FRAME).wait_for()
                page.locator(PINNED_FRAME).wait_for()
                assert page.locator("#active-node iframe.artifact-embed-frame").count() == 3
                for selector in (SIZED_FRAME, POSTER_FRAME, PINNED_FRAME):
                    frame_el = page.locator(selector)
                    assert set(frame_el.get_attribute("sandbox").split()) == {
                        "allow-scripts", "allow-popups",
                        "allow-popups-to-escape-sandbox", "allow-downloads"}
                    assert "/api/artifact-frame?" in frame_el.get_attribute("src")

                # The text link stays, its frame after the paragraph; the poster's
                # frame takes the image's place. Plain and non-HTML links stay links.
                slots = page.evaluate("""() => [...document.querySelectorAll('#active-node .artifact-embed')]
                  .map(s => ({path: s.dataset.artifactPath, tag: s.tagName, parent: s.parentElement.tagName,
                    before: (s.previousElementSibling && s.previousElementSibling.querySelector('a') || {}).textContent,
                    images: s.querySelectorAll('img').length}))""")
                assert slots == [
                    {"path": "attachments/sized.html", "tag": "DIV", "parent": "DIV",
                     "before": "sized page", "images": 0},
                    {"path": "attachments/explorer.html", "tag": "SPAN", "parent": "P",
                     "before": None, "images": 0},
                    {"path": "attachments/pinned.html", "tag": "DIV", "parent": "DIV",
                     "before": "pinned page", "images": 0},
                    {"path": "attachments/late.html", "tag": "DIV", "parent": "DIV",
                     "before": "late page", "images": 0},
                ]
                # Authored markup cannot forge a slot; a missing page names itself.
                assert page.locator('#active-node [data-artifact-owner="01-reader"]').get_attribute("class") in ("", None)
                page.locator(LATE_SLOT).get_by_text("This attachment is unavailable.").wait_for()
                assert page.locator("#active-node a", has_text="sized page").get_attribute("title") is None
                assert page.locator("#active-node a", has_text="plain explorer").get_attribute("href") \
                    == "#/03-embeds?attachment=attachments%2Fexplorer.html"
                _assert_sandboxed(page.locator(POSTER_FRAME).element_handle().content_frame())

                # Height follows the page between the floor and 80% of the window.
                sized = page.locator(SIZED_FRAME).element_handle().content_frame()
                sized.wait_for_selector("#title")
                _wait_frame_height(page, SIZED_FRAME, 300)
                for box, expected in ((480, 480), (150, 150), (5000, 560), (10, 120), (300, 300)):
                    sized.evaluate(f"setBox({box})")
                    _wait_frame_height(page, SIZED_FRAME, expected)

                # A viewport-pinned root sizes to its content too, offscreen included.
                assert page.eval_on_selector(PINNED_FRAME, "f => f.getBoundingClientRect().top > innerHeight")
                pinned = page.locator(PINNED_FRAME).element_handle().content_frame()
                _wait_frame_height(page, PINNED_FRAME, 300)
                for box in (480, 150):
                    pinned.evaluate(f"setBox({box})")
                    _wait_frame_height(page, PINNED_FRAME, box)

                # Only a frame's own finite report sizes it.
                poster = page.locator(POSTER_FRAME).element_handle().content_frame()
                page.evaluate("window.postMessage({type: 'superra-height', height: 900}, '*')")
                sized.evaluate("window.parent.postMessage({type: 'superra-height', height: '900'}, '*')")
                poster.evaluate("window.parent.postMessage({type: 'superra-height', height: Infinity}, '*')")
                poster.evaluate("window.parent.postMessage({type: 'superra-height', height: 200}, '*')")
                _wait_frame_height(page, POSTER_FRAME, 200)
                assert page.eval_on_selector(SIZED_FRAME, "f => f.clientHeight") == 300

                # Theme: the toggle reaches every embed.
                page.click(".theme-toggle")
                for frame in (sized, poster):
                    frame.wait_for_function("() => document.documentElement.getAttribute('data-theme') === 'dark'")

                # Hot reload swaps the embed's src in place.
                page.locator('.task-node[data-path="03-embeds"] > .attachment-branch').first.wait_for()
                page.eval_on_selector(SIZED_FRAME, "f => { f.__kept = true; }")
                _write_sized(root / "03-embeds" / "attachments" / "sized.html", "v2")
                _broadcast_manifest(loop, "03-embeds")
                page.frame_locator(SIZED_FRAME).locator("#title", has_text="Sized v2").wait_for()
                assert page.eval_on_selector(SIZED_FRAME, "f => f.__kept === true")
                assert "theme=dark" in page.locator(SIZED_FRAME).get_attribute("src")
                _wait_frame_height(page, SIZED_FRAME, 300)

                # A slot whose page appears later loads it; a removed page leaves a note.
                late = root / "03-embeds" / "attachments" / "late.html"
                _write_sized(late, "late")
                _broadcast_manifest(loop, "03-embeds")
                page.frame_locator(f"{LATE_SLOT} iframe").locator("#title", has_text="Sized late").wait_for()
                assert page.locator(f"{LATE_SLOT} .artifact-state").count() == 0
                late.unlink()
                _broadcast_manifest(loop, "03-embeds")
                page.locator(LATE_SLOT).get_by_text("This attachment is unavailable.").wait_for()
                assert page.locator(f"{LATE_SLOT} iframe").count() == 0

                # Expand opens the side pane; a markdown attachment embeds too.
                actions = page.get_by_role("group", name="Embedded file actions").first
                assert actions.locator(".reader-btn").all_text_contents() == ["Expand", "Open in new tab"]
                actions.get_by_text("Expand").click()
                page.wait_for_function("() => location.hash.includes('attachment=attachments%2Fsized.html')")
                page.locator("#active-node iframe.artifact-html-frame:not(.artifact-embed-frame)").wait_for()
                page.goto(f"http://127.0.0.1:{port}/#/03-embeds?attachment=attachments%2Fnotes.md")
                page.locator("#active-node .artifact-markdown-preview iframe.artifact-embed-frame").wait_for()
                browser.close()
        finally:
            _stop_server(server, thread)

    def test_standalone_html_embeds_use_srcdoc_and_fall_back_to_the_poster(self, tmp_path, monkeypatch):
        from playwright.sync_api import sync_playwright

        root = _embed_tree(tmp_path)
        export = tmp_path / "dashboard.html"
        export.write_text(_dashboard_export.render_standalone_html(root), encoding="utf-8")
        monkeypatch.setattr(_artifacts, "DEFAULT_ARTIFACT_LIMITS",
                            _artifacts.ArtifactLimits(max_export_file_bytes=256))
        omitted = tmp_path / "omitted.html"
        omitted.write_text(_dashboard_export.render_standalone_html(root), encoding="utf-8")
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            context = browser.new_context(viewport={"width": 1200, "height": 700})
            _route_scripts(context)
            page = context.new_page()
            page.goto(export.as_uri() + "#/03-embeds")
            page.locator(POSTER_FRAME).wait_for()
            page.locator(SIZED_FRAME).wait_for()
            for selector in (SIZED_FRAME, POSTER_FRAME):
                frame_el = page.locator(selector)
                assert frame_el.get_attribute("src") is None
                assert "allow-same-origin" not in frame_el.get_attribute("sandbox")
                assert frame_el.get_attribute("srcdoc").startswith('<meta http-equiv="Content-Security-Policy"')
            _assert_sandboxed(page.locator(POSTER_FRAME).element_handle().content_frame())
            _wait_frame_height(page, SIZED_FRAME, 300)
            actions = page.locator("#active-node .artifact-embed-actions").first
            assert actions.locator(".artifact-action").all_inner_texts() == ["Expand"]
            page.click(".theme-toggle")
            page.locator(SIZED_FRAME).element_handle().content_frame().wait_for_function(
                "() => document.documentElement.getAttribute('data-theme') === 'dark'")

            # An export that omitted the pages keeps the poster and names the reason.
            page.goto(omitted.as_uri() + "#/03-embeds")
            text_slot = page.locator('#active-node .artifact-embed[data-artifact-path="attachments/sized.html"]')
            text_slot.locator(".artifact-state-unavailable").wait_for()
            assert text_slot.inner_text() == "This file was not embedded in the export."
            poster_slot = page.locator('#active-node .artifact-embed[data-artifact-path="attachments/explorer.html"]')
            assert poster_slot.locator("img").count() == 1
            assert page.locator("#active-node iframe").count() == 0
            browser.close()

    def test_an_export_says_when_it_left_an_image_out(self, tmp_path, monkeypatch):
        from playwright.sync_api import sync_playwright

        root = _attachment_tree(tmp_path)
        monkeypatch.setattr(_artifacts, "DEFAULT_ARTIFACT_LIMITS",
                            _artifacts.ArtifactLimits(max_export_file_bytes=1))
        export = tmp_path / "dashboard.html"
        export.write_text(_dashboard_export.render_standalone_html(root), encoding="utf-8")
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page()
            page.goto(export.as_uri() + "#/01-reader?attachment=attachments%2Fimages%2Ftiny.png")
            pane = page.locator("#active-node")
            pane.get_by_text("This file was not embedded in the export.").wait_for()
            assert pane.locator("img").count() == 0
            browser.close()

    @pytest.mark.parametrize("shared", [True, False])
    def test_worktree_switch_keeps_attachment_route_isolated(
        self, tmp_path, monkeypatch, shared
    ):
        from playwright.sync_api import sync_playwright

        root_a = _attachment_tree(tmp_path / "wt-a", label="A")
        root_b = _attachment_tree(tmp_path / "wt-b", label="B")

        def info(root, branch):
            return WorktreeInfo(
                path=str(root.parent),
                branch=branch,
                head="a" * 40,
                task_root=str(root),
                tree_title=branch,
                is_current=branch == "main",
                is_locked=False,
                is_prunable=False,
                is_agent=False,
                last_activity=1.0,
            )

        monkeypatch.setattr(
            _dashboard_state,
            "discover_worktrees",
            lambda: [info(root_a, "main"), info(root_b, "other")],
        )
        port, server, _loop, thread = _start_server(root_a)
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch()
                page = browser.new_page()
                if not shared:
                    page.add_init_script("window.SharedWorker = undefined")
                page.add_init_script("""
                    window.__streams = [];
                    document.addEventListener('htmx:sseOpen', e => __streams.push(e.detail.source));
                """)
                page.goto(f"http://127.0.0.1:{port}/#/01-reader")
                branch = page.locator(
                    '.task-node[data-path="01-reader"] > .attachment-branch'
                )
                branch.wait_for()
                page.wait_for_function("window.__streams.length === 1")
                assert page.evaluate("__streams[0] instanceof EventSource") is not shared
                branch.locator(".attachment-branch-toggle").click()
                branch.locator(
                    '[data-artifact-path="attachments/readme.txt"]'
                ).click()
                page.wait_for_selector("#active-node .attachment-active-body pre")
                assert "attachment from A" in page.inner_text("#active-node")
                page.select_option("#worktree-select", "wt-b")
                page.wait_for_function(
                    "() => document.querySelector('#active-node')"
                    ".textContent.includes('attachment from B')"
                )
                assert "attachment=attachments%2Freadme.txt" in page.evaluate(
                    "location.hash"
                )
                # The switch closes the first worktree's event stream: left open,
                # it would keep delivering that worktree's updates to this page.
                page.wait_for_function(
                    "() => window.__streams.length === 2 && window.__streams.filter(s => s.readyState !== 2).length === 1"
                )
                live = page.evaluate(
                    "window.__streams.filter(s => s.readyState !== 2).map(s => s.url)"
                )
                assert len(live) == 1 and "wt=wt-b" in live[0]
                assert page.evaluate("window.__streams.length") == 2
                # Identical embed paths in different worktrees get independent file watches.
                page.evaluate("setActive('01-reader', 'attachments/notes/report.md')")
                page.wait_for_function("document.querySelector('#active-node img[data-embed-file]')?._embedVersion")
                page.evaluate("window.previousWatch = _sseSource")
                page.select_option("#worktree-select", "")
                page.wait_for_function("""() => previousWatch.readyState === 2 &&
                    document.querySelector('#active-node img[data-embed-file]')?._embedVersion &&
                    !!_sseSource && !new URL(_sseSource.url).searchParams.has('wt')""")
                assert page.evaluate("previousWatch.url.includes('wt=wt-b')")
                browser.close()
        finally:
            _stop_server(server, thread)


@pytest.mark.skipif(not _have_chromium(), reason="playwright+chromium unavailable")
class TestSidebarResizeBrowser:
    def test_touch_drag_and_drawer_clamp_keep_the_preference(self, tmp_path):
        """A finger drag on the handle resizes the pinned touch sidebar and
        persists it; a viewport narrow enough to force the drawer shows the
        86vw-capped width without overwriting the preference, which returns
        intact once the viewport widens again."""
        from playwright.sync_api import sync_playwright

        root = _attachment_tree(tmp_path)
        export = tmp_path / "dashboard.html"
        export.write_text(
            _dashboard_export.render_standalone_html(root), encoding="utf-8"
        )
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            ctx = browser.new_context(
                viewport={"width": 1024, "height": 768},
                is_mobile=True, has_touch=True,
            )
            page = ctx.new_page()
            page.goto(export.as_uri())
            page.wait_for_selector("#nav-tree .task-row")
            page.wait_for_timeout(300)
            box = page.eval_on_selector(
                "#sidebar-resizer",
                "e => { const r = e.getBoundingClientRect(); return {x: r.x, w: r.width}; }",
            )
            assert box["w"] >= 24, "touch hit area too narrow"
            cx = box["x"] + box["w"] / 2
            page.mouse.move(cx, 400)
            page.mouse.down()
            page.mouse.move(cx + 120, 400, steps=6)
            page.mouse.up()
            width = page.eval_on_selector(
                "#sidebar", "e => e.getBoundingClientRect().width"
            )
            assert abs(width - 400) < 1.5, f"pinned drag landed at {width}px"
            assert page.evaluate("localStorage.getItem('dashboard-sidebar-width')") == "400"

            # Narrow to a viewport whose 86vw cap (344) binds: drawer shows the
            # capped width, aria-valuemax follows, the preference is untouched.
            page.set_viewport_size({"width": 400, "height": 768})
            page.wait_for_timeout(300)
            page.click("#nav-hamburger")
            page.wait_for_timeout(300)
            drawer = page.eval_on_selector(
                "#sidebar", "e => e.getBoundingClientRect().width"
            )
            assert abs(drawer - 344) < 1.5, f"drawer width {drawer}px, expected 344"
            assert page.get_attribute("#sidebar-resizer", "aria-valuemax") == "344"
            assert page.evaluate("sbWidth") == 400

            page.set_viewport_size({"width": 1024, "height": 768})
            page.wait_for_timeout(300)
            restored = page.eval_on_selector(
                "#sidebar", "e => e.getBoundingClientRect().width"
            )
            assert abs(restored - 400) < 1.5, f"width after widening {restored}px"
            # The pinned cap leaves 360px of task content: 1024 - 360.
            assert page.get_attribute("#sidebar-resizer", "aria-valuemax") == "664"
            browser.close()


FILE_TRACING_STEPS = """
steps:
  - name: make-data
    cmd: sh code/make.sh
    deps: [code/make.sh, raw/in.csv]
    outs: [out/a.parquet, out/b.csv, out/f1.pdf, out/f2.pdf, out/f3.pdf, out/f4.pdf, out/notes.md]
  - name: use-a
    cmd: python code/use.py
    deps: [code/use.py, out/a.parquet]
    outs: [out/table.tex]
  - name: use-b
    cmd: sh code/use_b.sh
    deps: [code/use_b.sh, out/a.parquet, out/b.csv]
    outs: [out/b_summary.csv]
  - name: gen-code
    cmd: sh code/gen.sh
    deps: [code/gen.sh]
    outs: [code/generated.py]
  - name: run-generated
    cmd: python code/generated.py
    deps: [code/generated.py]
    outs: [out/final.csv]
  - name: plot-a
    cmd: sh code/plot_a.sh
    deps: [code/plot_a.sh]
    outs: [figs/a.pdf]
  - name: plot-b
    cmd: sh code/plot_b.sh
    deps: [code/plot_b.sh]
    outs: [figs/b.pdf]
  - name: compile
    cmd: sh code/compile.sh
    deps: [code/compile.sh, figs]
    outs: [paper.pdf]
"""


def _file_tracing_export(tmp_path: Path, report: bool = False) -> Path:
    root = tmp_path / "superRA"
    root.mkdir(parents=True)
    _write_task_md(root / "task.md", "File tracing project", "in-progress")
    task = root / "01-build"
    task.mkdir()
    _write_task_md(
        task / "task.md", "Build", "in-progress",
        objective="Build the outputs.", reproduction=FILE_TRACING_STEPS,
    )
    if report:
        (root / "02-report").mkdir()
        _write_task_md(
            root / "02-report" / "task.md", "Report", "in-progress", objective="Report.",
            reproduction="steps:\n  - name: report\n    cmd: sh code/report.sh\n    deps: [code/report.sh, out/table.tex]\n    outs: [report.pdf]\n",
        )
    export = tmp_path / "dashboard.html"
    export.write_text(_dashboard_export.render_standalone_html(root), encoding="utf-8")
    return export


def _graph_url(export: Path, selected: str = "") -> str:
    state = {"expanded": ["01-build"], "selected": selected, "layout": "graph", "filters": None}
    return f"{export.as_uri()}#/01-build?repro={quote(json.dumps(state))}"


@pytest.mark.skipif(not _have_chromium(), reason="playwright+chromium unavailable")
class TestFileTracingBrowser:
    def test_step_reader_file_previews_latex_table(self, tmp_path):
        from playwright.sync_api import sync_playwright

        _file_tracing_export(tmp_path)
        table = tmp_path / "out" / "table.tex"
        table.parent.mkdir()
        # The tabular starts beyond the text head returned by file-peek.
        source = r"\begin{tabular}{lr}Return & $0.45$ \\\end{tabular}"
        table.write_text("% padded\n" * 500 + source)
        port, server, _, thread = _start_server(tmp_path / "superRA")
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch()
                page = browser.new_page(viewport={"width": 1400, "height": 900})
                requests = []
                page.on("request", lambda request: requests.append(request.url))
                state = {"layout": "graph", "file": "out/table.tex"}
                page.goto(f"http://127.0.0.1:{port}/#/01-build?repro={quote(json.dumps(state))}")
                preview = page.locator(".repro-file-preview")
                assert preview.locator(".latex-table .katex").inner_text(timeout=5000) == "0.45"
                assert preview.locator("pre").count() == 0
                assert sum("/api/file-peek" in url for url in requests) == 1
                assert sum("/files/out/table.tex" in url for url in requests) == 1
                table.write_text(r"\documentclass{article}")
                page.reload()
                assert preview.locator("pre").inner_text(timeout=5000) == r"\documentclass{article}"
                table.write_text(source + "\n%" + "x" * 131072)
                page.reload()
                assert preview.locator("pre").inner_text(timeout=5000).startswith(source)
                assert sum("/files/out/table.tex" in url for url in requests) == 1
                browser.close()
        finally:
            _stop_server(server, thread)

    def test_data_preview_scrolls_in_file_inspector(self, tmp_path):
        from playwright.sync_api import sync_playwright

        export = _file_tracing_export(tmp_path)
        root = tmp_path / "superRA"
        names = [f"column_{i:02}" for i in range(28)]
        record = ",".join(["<b>literal</b>", "0040", "0.3140"] + ["long value"] * 25)
        (tmp_path / "out").mkdir()
        (tmp_path / "out" / "b.csv").write_text(",".join(names) + "\n" + (record + "\n") * 60)
        port, server, _, thread = _start_server(root)
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch()
                page = browser.new_page(viewport={"width": 430, "height": 850}, has_touch=True)
                requests = []
                page.on("request", lambda request: requests.append(request.url))
                fragment = _graph_url(export, "make-data").partition("#")[2]
                page.goto(f"http://127.0.0.1:{port}/#{fragment}")
                pane = page.locator('#task-preview')
                if not pane.is_visible():
                    page.get_by_role("button", name="Show details", exact=True).click()
                row = pane.locator('.rp-port-row').filter(has=page.locator(
                    '.rp-port[data-value="out/b.csv"]'))
                row.locator('.rp-port[data-rp-action="file-open"]').tap()
                table = page.get_by_role("region", name="Data preview")
                table.wait_for()
                assert page.get_by_role("button", name="Preview out/b.csv").count() == 0
                assert sum("/api/data-preview" in url for url in requests) == 1
                assert table.locator("tbody tr").count() == 50
                headings = table.locator("thead tr")
                assert headings.count() == 2
                assert headings.first.locator("th").all_text_contents() == names[:24]
                assert headings.last.locator("th").all_text_contents()[:3] == ["text", "text", "number"]
                assert table.locator("tbody tr").first.locator("td").all_text_contents()[:3] == [
                    "<b>literal</b>", "0040", "0.3140"]
                status = page.get_by_text("Types inferred from preview rows", exact=False)
                assert "First 24 of 28 columns" in status.inner_text()
                assert table.locator("td").first.inner_text() == "<b>literal</b>"
                assert table.evaluate("(el) => el.scrollHeight > el.clientHeight && el.scrollWidth > el.clientWidth")
                positions = table.evaluate("""el => {
                    el.scrollTop = 200; el.scrollLeft = 80;
                    const [names, types] = [...el.querySelectorAll("thead tr")].map(r => r.getBoundingClientRect());
                    return [el.scrollTop, el.scrollLeft, names.top - el.getBoundingClientRect().top,
                            types.top - names.bottom, types.height];
                }""")
                assert positions[:2] == [200, 80]
                assert abs(positions[2]) < 3 and abs(positions[3]) < 1 and positions[4] > 0

                page.route("**/api/data-preview", lambda route: route.fulfill(json={
                    "columns": ["column_00"], "types": ["string"], "column_count": 1, "rows": [],
                    "limit_reason": "This file exceeds the 64 MiB preview input budget.",
                }))
                page.reload()
                page.get_by_text("Showing column schema", exact=False).wait_for()
                assert page.get_by_text("64 MiB preview input budget", exact=False).is_visible()
                assert table.locator("thead th").all_text_contents() == ["column_00", "string"]
                assert table.locator("tbody tr").count() == 0
                browser.close()
        finally:
            _stop_server(server, thread)

    @pytest.mark.parametrize("width,height", [(1400, 900), (390, 844), (360, 740)])
    def test_selected_task_shows_independent_file_folds_on_the_step_graph(self, tmp_path, width, height):
        from playwright.sync_api import expect, sync_playwright

        export = _file_tracing_export(tmp_path)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            phone = width < 600
            page = browser.new_page(viewport={"width": width, "height": height}, has_touch=phone, offline=True)
            page.goto(export.as_uri() + "#/01-build?step=make-data")
            reads = page.locator(".rp-map-ports.rp-ports-in")
            writes = page.locator(".rp-map-ports.rp-ports-out")
            expect(reads.locator(".file-type-label")).to_have_text(["Data", "Code"])
            expect(writes.locator(".file-type-label")).to_have_text(["Data", "Figure"])
            expect(writes.locator(".rp-port:visible")).to_have_count(5)
            for card in (reads, writes):
                expect(card).to_be_in_viewport(ratio=0.999)

            viewport = page.evaluate("_reproViewport")
            data = reads.locator("summary", has_text="Data")
            data.tap() if phone else data.click()
            expect(reads.locator(".rp-port-name:visible")).to_have_text(["make.sh"])
            expect(writes.locator(".rp-port:visible")).to_have_count(5)
            figure = writes.locator("summary", has_text="Figure")
            figure.tap() if phone else figure.press("Space")
            for side in (reads, writes):
                head = side.locator(".rp-ports-head")
                head.tap() if phone else head.press("Space")
                expect(side.locator(".rp-port:visible")).to_have_count(0)
                head.tap() if phone else head.press("Enter")

            page.evaluate("drawReproView(document.getElementById('view-reproduction'), _reproData)")
            expect(reads.locator(".rp-port-name:visible")).to_have_text(["make.sh"])
            expect(writes.locator(".rp-port-name:visible")).to_have_text(["a.parquet", "b.csv"])
            assert page.evaluate("_reproViewport") == viewport
            data.tap() if phone else data.press("Enter")
            expect(reads.locator(".rp-port-name:visible")).to_have_text(["in.csv", "make.sh"])
            writes.locator(".rp-port-more").click()
            expect(page.locator("#repro-detail [data-outputs] .rp-port:visible")).to_have_count(7)
            browser.close()

    @pytest.mark.parametrize("width,height,shared", [
        (375, 667, False), (844, 390, False), (844, 390, True), (360, 740, False), (390, 844, False),
    ])
    def test_selected_task_shows_both_view_all_controls_on_phone_entry(self, tmp_path, width, height, shared):
        from playwright.sync_api import expect, sync_playwright

        root = tmp_path / "superRA"
        (root / "compare").mkdir(parents=True)
        _write_task_md(root / "task.md", "Study", "in-progress")
        inputs = ["a.csv", "a.pdf", "a.txt", "a.py", "a.bin"] + [f"part-{i}.csv" for i in range(7)]
        sources = "".join(f"  - name: source-{i}\n    cmd: echo source\n    outs: [{path}]\n"
                          for i, path in enumerate(inputs))
        _write_task_md(
            root / "compare/task.md", "Compare samples", "in-progress",
            reproduction=f"steps:\n{sources}  - name: compare\n    cmd: echo compare\n"
                         f"    deps: [{', '.join(inputs)}]\n"
                         "    outs: [b.csv, b.pdf, b.txt, b.py, b.bin, other.csv]",
        )
        export = _dashboard_export.generate_dashboard(root, tmp_path / "graph.html")
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": width, "height": height}, has_touch=True, offline=True)
            state = {"layout": "graph", "selected": "compare", "expanded": ["compare"]}
            query = "repro=" + quote(json.dumps(state)) if shared else "step=compare"
            page.goto(export.as_uri() + "#/compare?" + query)
            back = page.get_by_role("button", name="Back to graph")
            page.locator('#repro-detail[data-step="compare"]').wait_for()
            if height < 700:
                close = back if height < width else page.get_by_role("button", name="Hide details")
                close.tap()
            # Check before tapping a file control, since the browser can scroll it into view.
            step = page.locator("#repro-node-compare")
            expect(step).to_be_in_viewport(ratio=0.999)
            for side in ("in", "out"):
                files = page.locator(f".rp-map-ports.rp-ports-{side}")
                expect(files.locator(".file-type-label")).to_have_count(5)
                expect(files).to_be_in_viewport(ratio=0.999)
                expect(files.locator(".rp-port-more")).to_be_in_viewport(ratio=0.999)
                if width < 760:
                    box = step.bounding_box()
                    assert files.bounding_box()["y"] >= box["y"] + box["height"]
            if height < 700:
                canvas = page.locator("#view-reproduction .repro-canvas")
                canvas.press("ArrowDown")
                canvas.press("-")
                moved = page.evaluate("_reproViewport")
                page.get_by_role("button", name="Show details").tap()
                close.tap()
                assert page.evaluate("_reproViewport") == moved
            browser.close()

    def test_step_reader_lists_files_and_hover_highlights_only_their_wires(self, tmp_path):
        from playwright.sync_api import sync_playwright

        export = _file_tracing_export(tmp_path)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": 1400, "height": 900})
            page.goto(_graph_url(export, "make-data"))
            row = page.locator('#repro-detail .rp-port[data-value="out/a.parquet"]')
            row.wait_for()
            assert page.locator(".repro-canvas .rp-map-ports").count() == 2
            assert page.inner_text('.repro-node[data-step="make-data"] .rp-kind').split() == ['STEP', 'make.sh']
            assert page.locator('#repro-detail [data-outputs] .file-type-label').all_inner_texts() == ['Data', 'Figure', 'Text']
            row.hover()
            page.wait_for_selector(".rp-wire.is-file-lit")
            assert page.locator(".rp-wire.is-file-lit").count() == 2
            assert page.locator(".is-file-end").count() == 3
            assert page.inner_text("#repro-connection-label") == ""
            assert "used by 2 steps" in row.get_attribute("aria-label")
            assert row.get_attribute('title') == 'out/a.parquet'
            assert page.locator('#repro-detail [data-outputs] .rp-port:visible').count() == 7
            browser.close()


    def test_open_file_shows_direct_connections_and_preserves_overview(self, tmp_path):
        from playwright.sync_api import sync_playwright

        export = _file_tracing_export(tmp_path, report=True)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": 1400, "height": 900})
            page.goto(_graph_url(export, "make-data"))
            page.wait_for_selector('#repro-detail .rp-port')
            viewport = page.evaluate('({..._reproViewport})')
            projection = page.locator('[data-node-id]').evaluate_all('els => els.map(e=>e.dataset.nodeId)')
            page.locator('#repro-detail .rp-port[data-value="out/a.parquet"]').click()
            assert page.locator('.repro-canvas').is_visible()
            assert page.locator('#repro-detail .repro-file-connections').is_visible()
            assert page.locator('.wf-chip.is-lineage').count() == 0
            assert page.locator('[data-node-id]').evaluate_all('els => els.map(e=>e.dataset.nodeId)') == projection
            assert page.evaluate('_reproViewport') == viewport
            assert page.locator('.rp-wire.is-file-lit').count() == 2
            page.locator('.repro-canvas').click(position={"x": 1, "y": 1})
            assert page.locator('.is-file-end').count() == 3
            assert page.locator('.fn-in .fn-step code').all_text_contents() == ['make-data']
            assert page.locator('.fn-out .fn-step code').all_text_contents() == ['use-a', 'use-b']
            assert page.locator('.fn-out .record-task .record-title').all_inner_texts() == ['Build']
            assert page.locator('.fn-out .record-step').count() == 2
            page.locator('.fn-step[data-value="use-a"]').click()
            inputs = page.locator('#repro-detail [data-detail-section=inputs]')
            assert inputs.get_attribute('open') is not None
            assert inputs.locator('.rp-port').first.get_attribute('data-value') == 'out/a.parquet'
            page.go_back()
            page.wait_for_selector('#repro-detail[data-file="out/a.parquet"]')
            page.get_by_role('button', name='Back from file inspection').click()
            page.wait_for_selector('#repro-detail[data-step="make-data"]')
            assert page.evaluate('_reproViewport') == viewport
            assert page.evaluate('_reproNav.expanded') == ['01-build']
            browser.close()


    def test_file_neighborhood_remembers_connection_and_distinguishes_other_readers(self, tmp_path):
        from playwright.sync_api import sync_playwright

        export = _file_tracing_export(tmp_path, report=True)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": 1400, "height": 900})
            page.goto(_graph_url(export, "use-b"))
            file = "out/a.parquet"
            reader = page.locator('#repro-detail')
            primary = page.locator('.repro-node.is-file-primary')
            main_wires = page.locator('.rp-wire.is-file-primary')
            def names():
                return sorted(primary.evaluate_all('els=>els.map(e=>e.dataset.step)'))

            def choose_global(query):
                page.locator('#btn-find').click()
                page.fill('#search-palette-input', query)
                page.wait_for_selector('.search-result[aria-selected="true"]:has-text("' + query + '")')
                page.keyboard.press('Enter')

            inputs = reader.locator('[data-detail-section="inputs"]')
            if inputs.get_attribute('open') is None:
                inputs.locator('summary').click()
            inputs.locator(f'.rp-port[data-value="{file}"]').click()
            assert names() == ['make-data', 'use-b']
            assert main_wires.get_attribute('data-to') == 'use-b'
            assert page.locator('.rp-wire.is-file-lit:not(.is-file-primary)').get_attribute('data-to') == 'use-a'
            assert page.locator('#repro-node-use-a').evaluate('e=>getComputedStyle(e).opacity') == '1'
            assert 0.5 < page.locator('#repro-node-plot-a').evaluate('e=>Number(getComputedStyle(e).opacity)') < 1
            page.locator('.fn-step[data-value="make-data"]').click()
            assert reader.get_attribute('data-step') == 'make-data'
            assert names() == ['make-data', 'use-b']
            selected_url = page.url
            page.go_back()
            assert reader.get_attribute('data-file') == file
            assert names() == ['make-data', 'use-b']
            page.go_forward()
            assert reader.get_attribute('data-step') == 'make-data'
            assert main_wires.get_attribute('data-to') == 'use-b'
            page.goto(selected_url)
            assert reader.get_attribute('data-step') == 'make-data'
            assert main_wires.get_attribute('data-to') == 'use-b'

            reader.locator(f'[data-port-side="out"] .rp-port[data-value="{file}"]').click()
            assert names() == ['make-data']
            assert main_wires.count() == 0
            assert page.locator('.repro-node.is-file-end:not(.is-file-primary)').count() == 2
            page.locator('.fn-step[data-value="use-a"]').click()
            assert names() == ['make-data', 'use-a']
            assert main_wires.get_attribute('data-to') == 'use-a'
            choose_global(file)
            assert names() == ['make-data', 'use-a', 'use-b']
            assert main_wires.count() == 2
            assert 'a.parquet · 3 of 9 steps' == page.locator('#repro-step-count').text_content()
            assert page.locator('.offline-copy').is_visible()
            choose_global("out/table.tex")
            page.wait_for_selector('#repro-detail[data-file="out/table.tex"]')
            page.get_by_role("button", name="Back from file inspection").click()
            page.wait_for_selector('#repro-detail[data-file="out/a.parquet"]')
            assert names() == ['make-data', 'use-a', 'use-b']
            page.locator('#repro-node-use-a').press('Space')
            assert reader.get_attribute('data-step') == 'use-a'
            assert page.locator('.has-file-focus').count() == 0
            assert page.locator('.repro-node.in-lineage').count() == 2
            browser.close()

    def test_file_neighborhood_hidden_navigation_keeps_filters_until_reveal(self, tmp_path):
        from playwright.sync_api import sync_playwright

        export = _file_tracing_export(tmp_path, report=True)
        filters = {"scope": {"in": ["02-report"], "out": []}}
        state = {"layout": "graph", "expanded": [], "selected": "", "filters": filters}
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": 1400, "height": 900})
            page.goto(f"{export.as_uri()}#/02-report?repro={quote(json.dumps(state))}")
            page.locator('.rp-task').first.wait_for()
            page.locator('#btn-find').click()
            page.fill('#search-palette-input', 'use-b')
            page.locator('.search-result').filter(has=page.locator('.search-result-path', has_text="Step ·")).first.click()
            page.wait_for_selector('#repro-detail[data-step="use-b"]')
            assert page.evaluate('_workspaceFilters.scope') == filters["scope"]
            assert page.locator('#repro-node-use-b').count() == 0
            notice = page.locator('#repro-notice')
            assert 'Filters hide this step' in notice.inner_text()
            notice.get_by_role('button', name='Clear filters and reveal').click()
            assert page.locator('#repro-node-use-b.is-selected').is_visible()
            assert page.locator('.wf-chip').count() == 0
            page.go_back()
            assert 'Filters hide this step' in notice.inner_text()
            assert page.evaluate('_workspaceFilters.scope') == filters["scope"]
            browser.close()


    def test_file_filter_shows_both_and_keeps_transitive_branch_available(self, tmp_path):
        from playwright.sync_api import sync_playwright

        export = _file_tracing_export(tmp_path, report=True)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": 1400, "height": 900})
            page.goto(_graph_url(export, "make-data"))
            page.locator('#repro-detail .rp-port[data-value="out/a.parquet"]').click()
            page.wait_for_selector('.repro-file-detail')
            assert page.locator('.wf-chip.is-lineage').count() == 0
            page.get_by_role('button',name='What this affects').click()
            assert '"file":"out/a.parquet","direction":"down"' in unquote(page.url)
            assert page.evaluate('[...workspaceLineage().steps].sort()') == ['report', 'use-a', 'use-b']
            page.locator('.fn-step[data-value="use-a"]').click()
            page.get_by_role('button', name='What this affects').click()
            assert page.evaluate('[...workspaceLineage().steps].sort()') == ['report', 'use-a']
            assert page.locator('.file-relationships').count() == 0
            page.go_back()
            page.wait_for_selector('#repro-detail[data-step="use-a"]')
            assert 'Back to file' in page.locator('#reader-back').inner_text()
            browser.close()

    def test_filter_popover_lists_files_and_filters_to_one(self, tmp_path):
        """The Filter popover offers files as a facet and as typed matches;
        picking one adds the same file chip as a file row's Filter button."""
        from playwright.sync_api import sync_playwright

        export = _file_tracing_export(tmp_path)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": 1400, "height": 900})
            page.goto(_graph_url(export, ""))
            page.wait_for_selector(".repro-node")
            page.click("#filter-trigger")
            page.click('.wf-option:has-text("Dependencies of a file")')
            page.wait_for_selector('.wf-pick[data-wf-pick^="file|"]')
            assert page.get_attribute(".wf-pop-search", "placeholder") == "Find a file…"
            page.fill(".wf-pop-search", "a.parquet")
            page.wait_for_function("() => document.querySelectorAll('.wf-pick').length === 1")
            page.click('.wf-pick[data-wf-pick="file|out/a.parquet"]')
            page.wait_for_selector(".wf-chip")
            assert "a.parquet" in page.inner_text(".wf-chip")
            assert page.locator(".fn-step code").all_text_contents() == ["make-data", "use-a", "use-b"]

            # Typing in the first view finds files beside tasks and steps.
            page.evaluate("() => { _workspaceFilters.lineage = []; applyWorkspaceFilters(true); }")
            page.click("#filter-trigger")
            page.fill(".wf-pop-search", "b.csv")
            page.wait_for_selector('.wf-sec:has-text("Files")')
            page.keyboard.press("Enter")
            page.wait_for_selector(".wf-chip")
            assert "b.csv" in page.inner_text(".wf-chip")
            browser.close()


    def test_a_file_inside_a_read_folder_traces_to_the_folder_reader(self, tmp_path):
        from playwright.sync_api import sync_playwright

        export = _file_tracing_export(tmp_path)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": 1400, "height": 900})
            page.goto(_graph_url(export, "plot-a"))
            page.locator('#repro-detail .rp-port[data-value="figs/a.pdf"]').click()
            assert page.locator('.fn-out .fn-step code').inner_text() == 'compile'
            page.locator('.fn-out .fn-step').click()
            inputs = page.locator('#repro-detail [data-detail-section="inputs"]')
            if inputs.get_attribute("open") is None:
                inputs.locator("summary").click()
            inputs.locator('[data-rp-action="port-fold"][data-value="figs"]').click()
            assert inputs.locator('.rp-port-members .rp-port').evaluate_all('els=>els.map(e=>e.dataset.value)') == ['figs/a.pdf', 'figs/b.pdf']
            browser.close()

    def test_a_wire_lists_the_files_it_carries(self, tmp_path):
        """Clicking a wire lists each file as an actionable row; a wire
        that names a folder lists the files its writer puts there."""
        from playwright.sync_api import sync_playwright

        export = _file_tracing_export(tmp_path)
        click = "el => el.dispatchEvent(new MouseEvent('click', {bubbles: true}))"
        rows = "rows => rows.map(r => r.querySelector('[data-rp-action=file-open]').dataset.value)"
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": 1400, "height": 900})
            page.goto(_graph_url(export))
            page.wait_for_selector(".rp-wire")
            page.eval_on_selector('.rp-wire[data-from="make-data"][data-to="use-b"]', click)
            assert page.locator("#repro-edge-detail .rp-port-row").evaluate_all(rows) == [
                "out/a.parquet", "out/b.csv",
            ]
            page.eval_on_selector('.rp-wire[data-from="plot-a"][data-to="compile"]', click)
            assert page.locator("#repro-edge-detail .rp-port-row").evaluate_all(rows) == ["figs/a.pdf"]
            browser.close()

    @pytest.mark.parametrize('width', [1400, 390])
    def test_many_file_wire_keeps_tasks_clickable_and_focus_recoverable(self, tmp_path, width):
        from playwright.sync_api import sync_playwright

        root = tmp_path / "superRA"
        root.mkdir()
        _write_task_md(root / "task.md", "Connections", "in-progress")
        paths = ", ".join(["raw/prices.csv", "adjusted/prices.csv"] + [f"out/f{i}.csv" for i in range(2, 26)])
        for name, declarations, prerequisites in [
            ("write", f"outs: [{paths}]", []),
            ("read", f"deps: [{paths}]\n    outs: [report.txt]", ["write"]),
        ]:
            task = root / name
            task.mkdir()
            _write_task_md(task / "task.md", name.title(), "in-progress",
                           depends_on=prerequisites,
                           reproduction=f"steps:\n  - name: {name}\n    cmd: echo {name}\n    {declarations}")
        export = tmp_path / "graph.html"
        export.write_text(_dashboard_export.render_standalone_html(root), encoding="utf-8")
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": width, "height": 900})
            page.goto(f"{export.as_uri()}#/write?repro=" + quote(json.dumps({"layout": "graph"})))
            wire = page.locator(".rp-wire").first
            wire.focus()
            wire.press("Enter")
            evidence = page.locator("#task-preview #repro-edge-detail")
            assert evidence.locator(".rp-port").count() == 26
            for path in ("raw/prices.csv", "adjusted/prices.csv"):
                assert evidence.locator(f'.rp-port[data-value="{path}"] .rp-port-name').inner_text() == path
            assert "Link between tasks, no file" in evidence.inner_text()
            assert wire.get_attribute("aria-pressed") == "true"
            assert page.locator(".repro-stage #repro-edge-detail").count() == 0
            canvas = page.locator(".repro-canvas")
            canvas.click(position={"x": 2, "y": 2})
            canvas.press("ArrowRight")
            assert evidence.is_visible()
            evidence.get_by_role("button", name="Close connection").press("Escape")
            assert evidence.is_hidden()
            assert wire.evaluate("e => e === document.activeElement")
            wire.press("Space")
            task = page.locator('.rp-task-title[data-value="read"]')
            task.click()
            assert evidence.is_hidden()
            assert page.locator("#crumbs .crumb.active").inner_text() == "Read"
            reader = page.locator('#task-preview')
            title = reader.locator('.active-node-title')
            assert title.inner_text() == 'Read'
            assert page.locator('#crumbs .crumb.active').is_hidden()
            locate = reader.get_by_role('button', name='Locate in graph')
            assert locate.is_hidden()
            zoom = page.evaluate('_reproViewport.zoom')
            canvas.evaluate('() => { _reproViewport.x -= 5000; reproTransform(); }')
            locate.press('Enter')
            assert locate.is_hidden()
            assert page.evaluate('_reproViewport.zoom') == zoom
            dep = reader.locator('#dag-task-relations')
            dep.locator('> summary').press('Enter')
            assert dep.get_by_role('heading', name='What this needs').is_visible()
            assert dep.get_by_role('button', name='Task: Write', exact=True).is_visible()
            route = dep.locator('.rp-dep-evidence:not(.rp-dep-rest)')
            toolbar_height = reader.locator('.reader-topline').bounding_box()['height']
            route.locator('> summary').press('Enter')
            assert '26 files' in route.locator('> summary').inner_text()
            assert 'Link between tasks, no file' in route.locator('> summary').inner_text()
            assert route.locator('.rp-dep-file').count() == 26
            assert route.locator('.rp-dep-file[data-value="raw/prices.csv"] small').inner_text() == 'raw/'
            assert route.locator('.rp-dep-file[data-value="adjusted/prices.csv"] small').inner_text() == 'adjusted/'
            assert reader.locator('.reader-topline').bounding_box()['height'] == toolbar_height
            reader.evaluate('el => el.scrollTop = 250')
            page.wait_for_selector('#crumbs .crumb.active')
            assert page.locator('#crumbs .crumb.active').inner_text() == 'Read'
            route.get_by_role('button', name='Inspect raw/prices.csv').press('Enter')
            assert page.locator('.repro-detail-name').inner_text() == 'raw/prices.csv'
            assert page.locator('.rp-file-context').evaluate(REF_TEXT) == 'Output of write · Used by read'
            assert page.locator('.fn-step[aria-pressed=true]').count() == 2
            page.locator('.fn-step[data-value="read"]').press('Enter')
            assert page.locator('.rp-file-context').evaluate(REF_TEXT) == 'Input: prices.csv'
            assert page.locator('.is-context-file > .rp-port').first.get_attribute('data-value') == 'raw/prices.csv'
            page.get_by_role('button', name='← Back to file').click()
            page.locator('[data-rp-action=file-close]').click()
            reader.get_by_role('button', name='Open in Tree', exact=True).click()
            assert page.locator('.repro-canvas').is_hidden()
            assert page.locator('#btn-workspace.active').count() == 1
            assert title.inner_text() == 'Read'
            page.locator('#btn-reproduction').click()
            page.wait_for_selector('.repro-canvas', state='visible')
            wire.press("Enter")
            evidence.locator('.rp-port[data-value="out/f25.csv"]').click()
            assert evidence.is_hidden()
            assert page.locator(".repro-file-detail .repro-detail-title").inner_text() == "f25.csv"
            browser.close()

    @pytest.mark.parametrize("width", [1400, 390])
    def test_a_selected_task_shows_distinct_files_and_flags_hidden_exceptions(self, tmp_path, width):
        from playwright.sync_api import expect, sync_playwright

        root = tmp_path / "superRA"
        task = root / "study"
        task.mkdir(parents=True)
        _write_task_md(root / "task.md", "Compare two samples", "in-progress")
        outputs = [f"out/sample-{i}.csv" for i in range(10)]
        (tmp_path / "out").mkdir()
        for path in outputs[:3]:
            (tmp_path / path).write_text("id\n1\n")
        _write_task_md(
            task / "task.md", "Calculate returns", "in-progress",
            reproduction="steps:\n  - name: estimate\n    cmd: echo estimate\n"
                         "    deps: [raw/a/returns.csv, raw/b/returns.csv]\n"
                         f"    outs: [{', '.join(outputs)}]",
        )
        export = _dashboard_export.generate_dashboard(root, tmp_path / "graph.html")
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": width, "height": 844}, has_touch=width < 600, offline=True)
            page.goto(export.as_uri() + "#/study")
            expect(page.get_by_text("Offline copy", exact=True)).to_be_visible()
            connections = page.locator("#dag-task-relations")
            connections.locator("> summary").click()
            expect(connections.locator(".rp-ports-in .rp-port-name")).to_have_text(["a/returns.csv", "b/returns.csv"])
            expect(connections.locator(".rp-ports-out .rp-port")).to_have_count(7)
            expect(connections.locator('[data-side="in"] > h3')).to_have_text("What this needs")
            expect(connections.locator('[data-side="in"] summary')).to_have_text("Inputs · 2")
            page.locator("#btn-reproduction").click()
            expect(page.get_by_text("Offline copy", exact=True)).to_be_visible()
            expect(page.locator(".rp-map-ports.rp-ports-in .rp-port-name")).to_have_text(["a/returns.csv", "b/returns.csv"])
            events = page.locator(".rp-map-ports.rp-ports-out")
            expect(events.locator(".file-type-label")).to_have_count(0)
            expect(events.locator(".rp-port")).to_have_count(5)
            more = events.locator(".rp-port-more")
            expect(more).to_have_text("View all · +2 missing")
            assert more.evaluate("e => e.scrollWidth <= e.clientWidth && e.scrollHeight <= e.clientHeight + 2")
            more.tap() if width < 600 else more.press("Enter")
            expect(connections.locator(".rp-ports-out .rp-port:visible")).to_have_count(10)
            browser.close()

    def test_a_selected_task_shows_the_files_crossing_its_boundary(self, tmp_path):
        """A task's inputs are the files no step inside it writes; its outputs
        are the files no step inside it is the only reader of."""
        from playwright.sync_api import sync_playwright

        export = _file_tracing_export(tmp_path)
        state = {"expanded": [], "selected": "", "layout": "graph", "filters": None}
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": 1400, "height": 900})
            page.goto(f"{export.as_uri()}#/01-build?repro={quote(json.dumps(state))}")
            page.locator('.rp-map-ports.rp-ports-out [data-rp-action="port-reader"]').click()
            assert page.locator("#dag-task-relations").get_attribute("open") is not None
            assert page.locator(".repro-canvas .rp-map-ports").count() == 2
            shown = '#task-files [data-side="{}"] [data-rp-action="file-open"]'
            page.wait_for_selector(shown.format("out"))
            assert page.inner_text("#dag-task-relations > summary").strip() == 'Dependencies'
            assert page.locator("#task-files h3").all_inner_texts() == ["What this needs", "What this affects"]
            assert page.locator("#task-files details > summary").all_inner_texts() == ["Inputs · 8", "Outputs · 9"]
            inputs = page.locator(".rp-map-ports.rp-ports-in")
            assert inputs.locator(".file-type-label").all_inner_texts() == ["Data", "Code"]
            inputs.locator("summary", has_text="Data").click()
            inputs.locator('[data-rp-action="port-reader"]').click()
            assert inputs.locator(".rp-port:visible").count() == 4
            values = "ports => ports.map(p => p.dataset.value)"
            reads = page.locator(shown.format("in")).evaluate_all(values)
            writes = page.locator(shown.format("out")).evaluate_all(values)
            assert len(set(reads)) == 8 and len(set(writes)) == 9
            assert "raw/in.csv" in reads and "code/generated.py" not in reads and "figs" not in reads
            assert "paper.pdf" in writes and "out/a.parquet" not in writes
            browser.close()

    def test_type_filter_hides_wires_that_carry_only_unticked_types(self, tmp_path):
        from playwright.sync_api import sync_playwright

        export = _file_tracing_export(tmp_path)
        pairs = "() => _reproLayoutCache.layout.edges.map(e => e.from + '>' + e.to).sort()"
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": 1400, "height": 900})
            page.goto(_graph_url(export))
            page.wait_for_selector(".rp-files-menu")
            assert page.evaluate(pairs) == [
                "gen-code>run-generated", "make-data>use-a", "make-data>use-b",
                "plot-a>compile", "plot-b>compile",
            ]
            page.click(".rp-files-menu > summary")
            # A wire naming the figs folder counts as the figures it carries.
            assert page.locator("#rp-type-folder").count() == 0
            assert page.inner_text('.rp-type-row:has(#rp-type-figure) b') == "2"
            page.click("#rp-type-code")
            page.wait_for_function("() => _reproLayoutCache.layout.edges.length === 4")
            assert "gen-code>run-generated" not in page.evaluate(pairs)
            assert page.evaluate("document.querySelector('.rp-files-menu').open")
            assert '"types":["code"]' in unquote(page.evaluate("location.href"))
            page.click("#rp-type-figure")
            page.wait_for_function("() => _reproLayoutCache.layout.edges.length === 2")
            assert page.evaluate(pairs) == ["make-data>use-a", "make-data>use-b"]
            browser.close()

    def test_step_reader_lists_files_as_rows_naming_the_connected_step(self, tmp_path):
        """The step's details pane lists its inputs and outputs as file rows that
        name the writer or the readers and carry Filter and Open; the Connected
        steps list is gone."""
        from playwright.sync_api import sync_playwright

        export = _file_tracing_export(tmp_path)
        rows = f"rows => rows.map(r => r.firstChild.dataset.value + ' ' + ({REF_TEXT})(r.querySelector('.rp-port-meta')))"
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": 1400, "height": 900})
            page.goto(_graph_url(export, "use-b"))
            page.wait_for_selector("#repro-detail .repro-file-rows")
            assert "Connected steps" not in page.inner_text("#repro-detail")
            assert page.locator("#repro-detail .repro-file-rows").first.locator(".rp-port-row").evaluate_all(rows) == ["out/b_summary.csv final"]
            page.click('#repro-detail [data-detail-section="inputs"] > summary')
            assert page.locator('#repro-detail [data-detail-section="inputs"] .rp-port-row').evaluate_all(rows) == [
                "out/a.parquet make-data", "out/b.csv make-data", "code/use_b.sh script",
            ]

            page.goto(_graph_url(export, "make-data"))
            page.reload()
            page.wait_for_selector("#repro-detail .repro-file-rows")
            first = page.locator("#repro-detail .rp-port-row").first
            assert first.locator('.rp-port-meta [data-rp-action="related"] .ref-name').inner_text() == "use-a"
            assert first.locator(".rp-port-more-steps").inner_text() == "+1"
            assert "out/" in page.locator("#repro-detail .rp-port-note").first.inner_text()
            # Graph and reader share one hover delay.
            delays = page.evaluate("""() => { window.STANDALONE = false; const f = reproFiles()['out/a.parquet'];
                const delay = html => { const d = document.createElement('div'); d.innerHTML = html; return d.querySelector('.rp-port').dataset.peekDelay || null; };
                const both = [delay(reproPortHTML(f, 'out', false, {})), delay(reproPortHTML(f, 'out'))]; window.STANDALONE = true; return both; }""")
            assert delays == [None, None] and page.evaluate("FILE_PEEK_DELAY_MS") == 300

            first.locator('.rp-port').click()
            page.wait_for_selector(".repro-file-detail")
            assert page.inner_text(".repro-file-detail .repro-detail-name") == "out/a.parquet"
            page.click('#reader-back [data-rp-action="file-close"]')
            page.wait_for_selector("#repro-detail .repro-file-rows")

            # A step name in a row selects that step.
            page.locator('#repro-detail .rp-port-row').first.locator('[data-rp-action="related"]').click()
            page.wait_for_selector('#repro-detail[data-step="use-a"]')
            browser.close()

    def test_step_reader_marks_a_connected_step_hidden_by_filters(self, tmp_path):
        from playwright.sync_api import sync_playwright

        export = _file_tracing_export(tmp_path, report=True)
        state = {"expanded": [], "selected": "use-a", "layout": "tree",
                 "filters": {"scope": {"in": [], "out": ["02-report"]}}}
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": 1400, "height": 900})
            page.goto(f"{export.as_uri()}#/01-build?repro={quote(json.dumps(state))}")
            page.wait_for_selector("#repro-detail .repro-file-rows")
            out = page.locator("#repro-detail .repro-file-rows").first.locator(".rp-port-row").first
            assert out.locator('[data-rp-action="related"] .ref-name').inner_text() == "report"
            assert "Hidden from navigation" in out.locator(".rp-port-meta").inner_text()
            browser.close()


    def test_header_search_opens_an_external_input_in_graph_from_tree(self, tmp_path):
        from playwright.sync_api import sync_playwright

        export = _file_tracing_export(tmp_path)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": 1400, "height": 900})
            page.goto(export.as_uri()+'#/01-build')
            page.evaluate('openSearchPalette()')
            page.fill('#search-palette-input', 'raw/in.csv')
            page.wait_for_selector('.search-result[aria-selected="true"]:has-text("raw/in.csv")')
            page.keyboard.press('Enter')
            page.wait_for_selector('.repro-file-detail')
            assert 'external input' in page.locator('.repro-file-detail .reader-state').inner_text()
            assert page.locator('.fn-in').count() == 0
            assert page.locator('.fn-out .fn-step code').all_text_contents() == ['make-data']
            page.get_by_role('button', name='Back from file inspection').click()
            assert page.evaluate('currentView') == 'workspace'
            browser.close()

    def test_the_open_file_is_part_of_the_url(self, tmp_path):
        """A reload or a shared link reopens the file shown in the details pane;
        Back to step drops it from the URL."""
        from playwright.sync_api import sync_playwright

        export = _file_tracing_export(tmp_path)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": 1400, "height": 900})
            page.goto(_graph_url(export, "make-data"))
            page.locator('#repro-detail .rp-port[data-value="out/a.parquet"]').click()
            page.wait_for_selector(".repro-file-detail")
            url = page.evaluate("location.href")
            assert '"file":"out/a.parquet"' in unquote(url)

            again = browser.new_page(viewport={"width": 1400, "height": 900})
            again.goto(url)
            again.wait_for_selector(".repro-file-detail")
            assert again.inner_text(".repro-file-detail .repro-detail-name") == "out/a.parquet"
            assert again.locator('.repro-file-detail .repro-detail-title').inner_text() == 'a.parquet'
            again.click('#reader-back [data-rp-action="file-close"]')
            again.wait_for_selector(".repro-canvas")
            assert '"file"' not in unquote(again.url)

            # A file the graph no longer declares leaves the URL.
            state = {"expanded": ["01-build"], "selected": "make-data", "layout": "graph", "filters": None, "file": "out/gone.csv"}
            stale = browser.new_page(viewport={"width": 1400, "height": 900})
            stale.goto(f"{export.as_uri()}#/01-build?repro={quote(json.dumps(state))}")
            stale.wait_for_selector('#repro-detail[data-step="make-data"]')
            stale.wait_for_function("() => decodeURIComponent(location.href).indexOf('gone.csv') === -1")
            browser.close()

    @pytest.mark.parametrize(("width", "search_label"), [(1400, "Find a task, step, or file…"), (390, "Find")])
    def test_reader_context_matches_the_inspected_file_or_step(self, tmp_path, width, search_label):
        from playwright.sync_api import sync_playwright

        export = _file_tracing_export(tmp_path, report=True)
        state = {"layout": "graph", "filters": {"lineage": [{"file": "out/table.tex", "direction": "both"}]}}
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": width, "height": 900})
            # The link's task differs from the producer. Its breadcrumb would suggest the wrong owner.
            page.goto(f"{export.as_uri()}#/02-report?repro={quote(json.dumps(state))}")
            page.wait_for_selector('#repro-detail[data-file="out/table.tex"]')
            assert page.locator('#btn-find').inner_text() == search_label
            assert page.locator('.wf-count').inner_text().startswith('Full lineage · ')
            assert page.locator('#crumbs').is_hidden()
            assert page.locator('#task-files').is_hidden()
            assert page.locator('.rp-task-deps').is_hidden()
            assert page.locator('#dag-reader-controls [data-rp-action=show-selected]').is_hidden()

            assert page.locator('.fn-in').is_visible()
            assert page.locator('.repro-canvas').is_visible()
            page.locator('.fn-in [data-value="use-a"]').click()
            page.wait_for_selector('#repro-detail[data-step="use-a"]')
            assert page.locator('#crumbs .crumb.active').inner_text() == 'Build'
            page.get_by_role('button', name='← Back to file', exact=True).click()
            assert page.locator('#crumbs').is_hidden()
            browser.close()

    def test_file_neighborhood_scales_and_finds_readers_in_collapsed_tasks(self, tmp_path):
        from playwright.sync_api import sync_playwright

        export = _file_tracing_export(tmp_path)
        root = tmp_path / "superRA"
        for i in range(10):
            folder = root / f"consumer-{i}"
            folder.mkdir()
            steps = []
            for j in reversed(range(2 if i == 1 else 4)):
                deps = "out/a.parquet, raw/four.csv" if i in (0, 2) and j in (1, 3) else "out/a.parquet"
                steps.append(f"  - name: read-{i}-{j}\n    cmd: sh code/run.sh\n"
                             f"    deps: [{deps}]\n    outs: [tables/table-{i}-{j}.csv]")
            title = "A study" if i in (1, 2) else f"Consumer {i}"
            _write_task_md(folder / "task.md", title, "in-progress",
                           reproduction="steps:\n" + "\n".join(steps))
        export.write_text(_dashboard_export.render_standalone_html(root), encoding="utf-8")
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": 1400, "height": 900})
            page.goto(_graph_url(export, "make-data"))
            canvas = page.locator('.repro-canvas')
            def pan_off_map():
                canvas.hover(position={"x": 5, "y": 5})
                page.mouse.wheel(20000, 20000)
                page.wait_for_function("_reproViewport.x < -10000 && _reproViewport.y < -10000")
            def appears_on_map(selector):
                return page.locator(selector).evaluate("""el => {
                    const r = el.getBoundingClientRect(), c = el.closest('.repro-canvas').getBoundingClientRect();
                    return r.right > c.left && r.left < c.right && r.bottom > c.top && r.top < c.bottom;
                }""")

            pan_off_map()
            zoom = page.evaluate('_reproViewport.zoom')
            page.locator('#btn-find').click()
            page.fill('#search-palette-input', 'out/a.parquet')
            page.wait_for_selector('.search-result[aria-selected="true"]:has-text("out/a.parquet")')
            page.keyboard.press('Enter')
            assert page.locator('.fn-out h4').inner_text() == "Used by"
            assert appears_on_map('#repro-node-make-data')
            assert page.evaluate('_reproViewport.zoom') == zoom
            first_groups = page.locator('.fn-out .fn-group').evaluate_all("els => els.map(e => e.dataset.group)")
            assert first_groups == ["out|consumer-1", "out|consumer-2", "out|01-build",
                                    "out|consumer-0", "out|consumer-3", "out|consumer-4"]
            assert page.locator('.fn-out .fn-step:visible').count() == 0
            assert page.locator('#repro-detail .repro-file-connections [data-rp-action="related"]').count() == 0
            assert page.locator('#repro-detail .repro-freshness .fn-out').count() == 1
            search = page.get_by_role("searchbox", name="Find a connected step or task")
            search.fill("Consumer 9")
            assert page.locator('.fn-step:visible code').all_text_contents() == [f"read-9-{j}" for j in range(4)]
            search.fill("read-9-2")
            page.locator('.repro-canvas').press('ArrowLeft')
            viewport = page.evaluate('({..._reproViewport})')
            transform = page.locator('.repro-plot').evaluate('el=>el.style.transform')
            folds = page.evaluate('_reproNav.expanded')
            assert "consumer-9" not in folds
            page.locator('.fn-step[data-value="read-9-2"]').click()
            assert page.locator('#repro-detail .repro-detail-name').inner_text() == "read-9-2"
            assert page.evaluate('_reproViewport.zoom') == viewport['zoom']
            chosen = page.locator('.repro-node.is-file-primary[data-step="read-9-2"]')
            assert chosen.evaluate("""el => {
                const rect = el.getBoundingClientRect(), canvas = el.closest('.repro-canvas').getBoundingClientRect();
                return rect.left >= canvas.left && rect.top >= canvas.top &&
                       rect.right <= canvas.right && rect.bottom <= canvas.bottom;
            }""")
            assert page.locator('.rp-task[data-task="consumer-0"].is-file-end:not(.is-file-primary)').count() == 1
            page.go_back()
            assert search.input_value() == "read-9-2"
            assert page.evaluate('_reproNav.expanded') == folds
            assert page.evaluate('history.state.rpViewport') == viewport
            assert page.locator('.repro-plot').evaluate('el=>el.style.transform') == transform
            search.fill("")
            page.get_by_role("button", name="View all 11 tasks").click()
            assert page.locator('.fn-out .fn-group').count() == 11
            page.locator('.fn-out summary').last.click()
            visible = page.locator('.fn-out .fn-step:visible')
            assert visible.count() == 4
            # Place the last reader well below the fold in a short split pane.
            page.set_viewport_size({"width": 940, "height": 800})
            visible.last.scroll_into_view_if_needed()
            scroll = page.locator('#task-preview').evaluate('pane => pane.scrollTop')
            assert scroll > 0
            for back in ("browser", "button"):
                visible.last.focus()
                visible.last.press("Enter")
                page.wait_for_selector('#repro-detail[data-step="read-9-3"]')
                if back == "button":
                    page.get_by_role("button", name="← Back to file").click()
                else:
                    page.go_back()
                assert page.locator('.fn-out .fn-group[open]').last.get_attribute('data-group') == "out|consumer-9"
                page.wait_for_function("top => Math.abs(document.getElementById('task-preview').scrollTop - top) < 1", arg=scroll)
            page.get_by_role("button", name="Back from file inspection").click()

            # A second file feeds exactly four steps: no group expansion or search needed.
            pan_off_map()
            page.evaluate("openSearchPalette()")
            page.fill("#search-palette-input", "raw/four.csv")
            page.wait_for_selector('.search-result[aria-selected="true"]:has-text("raw/four.csv")')
            page.keyboard.press("Enter")
            expected = ["read-2-1", "read-2-3", "read-0-1", "read-0-3"]
            assert page.locator('.fn-out .fn-step:visible code').all_text_contents() == expected
            assert appears_on_map('.rp-task[data-task="consumer-2"] .rp-task-name')
            assert "consumer-2" not in page.evaluate('_reproNav.expanded')
            assert page.evaluate('_reproViewport.zoom') == zoom
            page.reload()
            page.wait_for_selector('.fn-out .fn-step')
            assert page.locator('.fn-out .fn-step:visible code').all_text_contents() == expected
            assert 'external input' in page.locator('.repro-file-detail .reader-state').inner_text()
            # A task can contribute several direct readers of the same external file.
            nav = {"layout": "graph", "expanded": ["consumer-0", "consumer-2"], "selected": ""}
            page.goto(f"{export.as_uri()}#/consumer-0?repro={quote(json.dumps(nav))}")
            port = '.rp-port[data-value="raw/four.csv"]'
            for location in ('.rp-map-ports', '#task-files'):
                if location == '#task-files':
                    page.locator('#dag-task-relations > summary').click()
                    page.locator('#task-files [data-side="in"] .rp-dep-rest > summary').click()
                page.locator(location + ' ' + port).click()
                assert page.locator('.rp-file-context').evaluate(REF_TEXT) == "Used by Consumer 0"
                assert sorted(page.locator('.repro-node.is-file-primary').evaluate_all(
                    'els=>els.map(e=>e.dataset.step)')) == ['read-0-1', 'read-0-3']
                assert page.locator('.fn-out .fn-step[aria-pressed=true] code').all_text_contents() == ['read-0-1', 'read-0-3']
                page.reload()
                assert page.locator('.rp-file-context').evaluate(REF_TEXT) == "Used by Consumer 0"
                page.locator('.fn-step[data-value="read-2-3"]').click()
                assert page.locator('.repro-node.is-file-primary').get_attribute('data-step') == 'read-2-3'
                page.go_back()
                page.get_by_role("button", name="Back from file inspection").click()
            browser.close()

    def test_file_neighborhood_respects_saved_direction_scope_and_other_file_chips(self, tmp_path):
        from playwright.sync_api import sync_playwright

        export = _file_tracing_export(tmp_path, report=True)
        state = {"layout": "graph", "expanded": ["01-build"], "selected": "",
                 "filters": {"scope": {"out": ["02-report"]},
                             "lineage": [{"file": "out/table.tex", "direction": "down"}]}}
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": 1400, "height": 900})
            page.goto(f"{export.as_uri()}#/01-build?repro={quote(json.dumps(state))}")
            page.wait_for_selector('.file-relationships')
            assert page.locator('.fn-in').count() == 0
            assert "1 hidden by filters" in page.locator('.fn-out').inner_text()
            page.evaluate("openSearchPalette()")
            page.fill("#search-palette-input", "paper.pdf")
            page.wait_for_selector('.search-result[aria-selected="true"]:has-text("paper.pdf")')
            page.keyboard.press("Enter")
            assert page.locator('.repro-file-detail .repro-detail-title').inner_text() == "paper.pdf"
            assert page.locator('.fn-out').count() == 0
            page.get_by_role("button", name="Back from file inspection").click()
            assert page.locator('.repro-file-detail .repro-detail-title').inner_text() == "table.tex"
            assert page.locator('.fn-in').count() == 0
            page.get_by_role("button", name="Back from file inspection").click()
            page.wait_for_selector(".repro-canvas")
            assert page.evaluate("_workspaceFilters.scope.out") == ["02-report"]
            browser.close()

    def test_file_neighborhood_global_navigation_and_downstream_keep_other_chips(self, tmp_path):
        from playwright.sync_api import sync_playwright

        export = _file_tracing_export(tmp_path, report=True)
        base = {"step": "plot-a", "direction": "both"}
        file = {"file": "out/a.parquet", "direction": "both"}
        older = {"file": "out/b.csv", "direction": "both"}
        state = {"layout": "graph", "expanded": [], "selected": "",
                 "filters": {"lineage": [base, older, file]}}
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": 1400, "height": 900})
            page.goto(f"{export.as_uri()}#/01-build?repro={quote(json.dumps(state))}")
            page.wait_for_selector('.file-relationships')
            page.locator('.fn-step[data-value="use-a"]').click()
            page.get_by_role('button', name='What this affects').click()
            assert page.evaluate('_workspaceFilters.lineage') == [base, older, {"step": "use-a", "direction": "down"}]
            page.go_back()
            page.wait_for_selector('#repro-detail[data-step="use-a"]')
            page.evaluate('openSearchPalette()')
            page.fill('#search-palette-input', 'plot-a')
            page.locator('.search-result').filter(has=page.locator('.search-result-path', has_text="Step ·")).first.dispatch_event('mousedown')
            page.wait_for_selector('.repro-node.is-selected[data-step="plot-a"]')
            assert page.locator('.file-relationships').count() == 0
            assert page.evaluate('_workspaceFilters.lineage') == [base, older, file]
            page.reload()
            page.wait_for_selector('.repro-node.is-selected[data-step="plot-a"]')
            page.go_back()
            page.wait_for_selector('#repro-detail[data-step="use-a"]')
            page.evaluate('openSearchPalette()')
            page.fill('#search-palette-input', 'Report')
            page.locator('.search-result').filter(has=page.locator('.search-result-path', has_text="Task · 02-report")).first.dispatch_event('mousedown')
            page.wait_for_selector('#active-node h2:has-text("Report")')
            assert page.locator('.file-relationships').count() == 0
            assert page.evaluate('_workspaceFilters.lineage') == [base, older, file]
            browser.close()

    def test_file_neighborhood_compact_back_restores_sidebar_and_keeps_graph_visible(self, tmp_path):
        from playwright.sync_api import sync_playwright

        export = _file_tracing_export(tmp_path)
        state = {"layout": "graph", "filters": {"lineage": [{"file": "out/a.parquet", "direction": "both"}]}}
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": 420, "height": 550}, has_touch=True)
            page.goto(f"{export.as_uri()}#/01-build?repro={quote(json.dumps(state))}")
            reader = page.locator('.fn-out .fn-step[data-value="use-a"]')
            reader.tap()
            assert page.locator('#repro-detail[data-step="use-a"]').is_visible()
            page.get_by_role('button', name='← Back to file').tap()
            assert reader.is_visible()
            assert page.locator('#repro-detail[data-file="out/a.parquet"]').is_visible()
            assert page.locator('.repro-canvas').is_visible()
            reader.tap()
            page.go_back()
            assert reader.is_visible()
            browser.close()

    def test_file_neighborhood_shared_inspection_highlights_collapsed_owners(self, tmp_path):
        from playwright.sync_api import sync_playwright

        export = _file_tracing_export(tmp_path, report=True)
        state = {"layout": "graph", "expanded": [], "file": "out/table.tex",
                 "filters": {"status": {"neg": True, "values": ["archived"]}}}
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": 1400, "height": 900})
            page.goto(f"{export.as_uri()}#/02-report?repro={quote(json.dumps(state))}")
            page.wait_for_selector('.rp-wire.is-file-lit')
            for _ in range(2):
                assert page.locator('#repro-detail[data-file="out/table.tex"]').is_visible()
                assert page.locator('.fn-in .fn-step code').inner_text() == 'use-a'
                assert page.locator('.fn-out .fn-step code').inner_text() == 'report'
                assert page.locator('.rp-task.is-file-end').evaluate_all(
                    'els=>els.map(e=>e.dataset.task).sort()') == ['01-build', '02-report']
                assert page.locator('.rp-expanded').count() == 0
                assert page.locator('.wf-chip.is-lineage').count() == 0
                assert page.locator('.wf-chip').count() == 1
                headings = page.locator('.repro-file-detail :is(h2, h3, h4)').all_inner_texts()
                assert headings[:5] == ['table.tex', 'Preview', 'Steps and checks', 'Output of', 'Used by']
                page.locator('.repro-canvas').click(position={'x': 2, 'y': 2})
                assert page.locator('.rp-wire.is-file-lit').count() == 1
                page.reload()
                page.wait_for_selector('.rp-wire.is-file-lit')
            browser.close()
