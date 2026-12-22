"""Tests for file links, images and opening files in a local application."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest

import _dashboard_access
import _dashboard_export
import _dashboard_files
import _dashboard_render
import _dashboard_state
from conftest import _write_task_md
from dashboard_fixtures import (
    task_root,
    require_chromium,
    _live_page,
    _export_page,
    _NODE,
    _extract_js_defs,
    _render_markdown_image_src,
    _client_for,
)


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

    def test_server_image_src_keeps_the_worktree_before_the_fragment(self):
        out = self._run("tasks", "sample", "chart.svg#price", "second")
        assert out["src"] == "/files/tasks/sample/chart.svg?wt=second#price"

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

    @pytest.mark.parametrize("options,folder,button,line", [
        ({}, "vscode://file/{root}", "VS Code", ":5"),
        ({"repo_file_base": "https://github.com/owner/repo/blob/abc123", "repo_root_prefix": "docs/tasks"},
         "https://github.com/owner/repo/blob/abc123/docs/tasks", "GitHub", "#L5"),
    ])
    def test_export_links_files_under_the_task_root(self, nondefault_root, require_chromium, options, folder, button, line):
        """The task-file button and a body link name the same folder, whatever the
        root is called. A line anchor becomes VS Code's :line form."""
        folder = folder.format(root=nondefault_root.resolve())
        _write_task_md(nondefault_root / "01-alpha" / "task.md", "Alpha", "in-progress")
        with _export_page(nondefault_root, "#/", **options) as page:
            link = page.locator("#active-node a", has_text="code/main.py:5")
            link.wait_for()
            assert link.get_attribute("href") == f"{folder}/code/main.py{line}"
            page.evaluate("location.hash = '#/01-alpha/01-model'")
            deep = page.locator('#active-node:has([data-path="01-alpha/01-model"]) .active-node-actions .open-btn')
            deep.wait_for()
            assert deep.inner_text() == button
            assert deep.get_attribute("href") == f"{folder}/01-alpha/01-model/task.md"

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

    def test_forest_container_is_reachable_from_a_deep_task(self, forest_root, require_chromium):
        """The container has no task.md and the empty path; the first breadcrumb
        returns to it and it lists the trees."""
        with _live_page(forest_root, "#/01-alpha/01-model") as page:
            page.wait_for_selector("#task-01-alpha-01-model .nav-active")
            page.locator("#crumbs .crumb", has_text="root").click()
            page.wait_for_selector('#task-subtasks [data-value="02-beta"]')
            assert page.evaluate("location.hash") == "#/"
            assert page.locator("#crumbs .crumb.active").inner_text() == "root"

    # --- Subtree export resolved-root basis -------------------------------

    def test_subtree_export_resolved_root_is_subtree_dir(self, task_root):
        """A --root subtree export re-bases paths to the subtree, so RESOLVED_ROOT
        must be the subtree dir (not the full task root) — else re-based links
        drop the subtree segment and point at missing files."""
        _dashboard_render._jinja_env = None
        # Give the subtree a child so a re-based deep path exists.
        sub = task_root / "01-first" / "01-leaf"
        sub.mkdir()
        _write_task_md(sub / "task.md", "Leaf", "not-started", objective="x.")
        html = _dashboard_export.render_standalone_html(task_root, root="01-first")
        v = _injected_root_vars(html)
        assert v["RESOLVED_ROOT"] == str((task_root / "01-first").resolve())
        # Re-based "01-leaf/task.md" resolves under the subtree dir, on disk.
        built = Path(v["RESOLVED_ROOT"]) / "01-leaf" / "task.md"
        assert built.resolve() == (sub / "task.md").resolve()
        assert built.is_file()

    # --- Conventional layout unchanged ------------------------------------

    def test_conventional_superra_layout_unchanged(self, task_root):
        """With an umbrella superRA/task.md, RESOLVED_ROOT is the superRA dir and
        ROOT_PREFIX is `superRA` — the conventional links keep resolving exactly
        as before the delink."""
        with _client_for(task_root) as c:
            v = _injected_root_vars(c.get("/").text)
        assert v["RESOLVED_ROOT"] == str(task_root.resolve())
        assert v["ROOT_PREFIX"] == "superRA"
        built = Path(v["RESOLVED_ROOT"]) / "01-first" / "task.md"
        assert built.is_file()

    # --- Server vscode_link filter ----------------------------------------

    def test_vscode_link_filter_joins_resolved_root(self, task_root):
        """The server vscode_link filter joins whatever base it is handed with the
        path (no hardcoded `superRA/`): handed the resolved root, it yields a real
        file URI; the conventional and non-default roots behave identically."""
        _dashboard_state.TASK_ROOT = task_root
        _dashboard_render._jinja_env = None
        env = _dashboard_render._get_jinja_env()
        vscode_link = env.filters["vscode_link"]
        resolved = str(task_root.resolve())
        result = vscode_link("01-first/task.md", resolved)
        assert result == f"vscode://file/{resolved}/01-first/task.md"
        # Non-default root: same join, no `superRA/` assumption baked into the filter.
        other = "/tmp/myproject/tasks"
        assert vscode_link("01-alpha/task.md", other) == (
            "vscode://file//tmp/myproject/tasks/01-alpha/task.md"
        )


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

    def test_flag_true_for_a_browser_on_this_machine(self, task_root, monkeypatch):
        """Loopback, or the address the connection arrived on (the researcher's own
        desktop reaching an off-loopback bind through its own LAN/Tailscale IP)."""
        monkeypatch.setattr(_dashboard_state, "DOC_MODE", False)
        for base, peer in (("http://127.0.0.1:8995", "127.0.0.1"), ("http://localhost:8995", "::1"),
                           ("http://100.64.0.5:8995", "100.64.0.5")):
            with _client_for(task_root, base_url=base, peer=peer) as c:
                assert _read_local_open_flag(c.get("/").text) == "true", base

    def test_flag_false_for_another_machine(self, task_root, monkeypatch):
        """A phone or another computer has nothing here to open a file with, so its
        page opens files in the reading pane and never calls the route."""
        monkeypatch.setattr(_dashboard_state, "DOC_MODE", False)
        with _client_for(task_root, base_url="http://100.64.0.5:8995", peer="100.64.0.9") as c:
            assert _read_local_open_flag(c.get("/").text) == "false"

    def test_flag_false_behind_a_reverse_proxy(self, task_root, monkeypatch):
        """A proxy on this machine connects from loopback but forwards the public
        name, so the browser behind it is not taken for a local one."""
        monkeypatch.setattr(_dashboard_state, "DOC_MODE", False)
        with _client_for(task_root, base_url="http://127.0.0.1:8995", peer="127.0.0.1") as c:
            page = c.get("/", headers={"host": "mac.tailnet.ts.net"}).text
            assert _read_local_open_flag(page) == "false"

    def test_flag_false_in_doc_mode(self, task_root, monkeypatch):
        monkeypatch.setattr(_dashboard_state, "DOC_MODE", True)
        with _client_for(task_root, base_url="http://127.0.0.1:8995", peer="127.0.0.1") as c:
            assert _read_local_open_flag(c.get("/").text) == "false"

    def test_flag_false_in_standalone_export(self, task_root):
        html = _dashboard_export.generate_dashboard(task_root).read_text("utf-8")
        assert _read_local_open_flag(html) == "false"

    def test_loopback_host_predicate(self):
        for host in ("127.0.0.1", "127.0.0.53", "localhost", "::1", "[::1]"):
            assert _dashboard_access._is_loopback_host(host), host
        for host in ("0.0.0.0", "192.168.1.10", "100.64.0.1", "::", "", "example.com"):
            assert not _dashboard_access._is_loopback_host(host), host

    # --- Opening ----------------------------------------------------------

    def _spawns(self, monkeypatch):
        """Capture every process the route would launch, without launching one."""
        calls: list[list[str]] = []
        monkeypatch.setattr(_dashboard_files, "_spawn", calls.append)
        monkeypatch.setattr(_dashboard_state, "DOC_MODE", False)
        return calls

    def _client(self, task_root):
        """A loopback client with a loopback ``Host`` authority — what a browser on
        the researcher's own machine sends, and what the route requires."""
        return _client_for(task_root, base_url="http://127.0.0.1:8995", peer="127.0.0.1")

    def test_native_open_hands_file_to_os(self, task_root, monkeypatch):
        calls = self._spawns(monkeypatch)
        with self._client(task_root) as c:
            r = c.post("/api/open", json={"path": "superRA/01-first/task.md"})
        assert r.status_code == 200
        assert r.json() == {"status": "opened", "target": "native"}
        assert len(calls) == 1
        argv = calls[0]
        assert argv[0] in ("open", "xdg-open")  # the platform's default-app opener
        assert argv[1] == str((task_root / "01-first" / "task.md").resolve())

    def test_editor_open_passes_worktree_folder_with_the_file(self, task_root, monkeypatch):
        """`code <folder> <file>` reuses the window already holding that folder, so
        with several worktrees of one repo open the file lands in the right one."""
        calls = self._spawns(monkeypatch)
        monkeypatch.setattr(_dashboard_files, "_editor_executable", lambda: "/usr/local/bin/code")
        with self._client(task_root) as c:
            r = c.post(
                "/api/open",
                json={"path": "superRA/01-first/task.md", "target": "editor"},
            )
        assert r.status_code == 200
        assert r.json() == {"status": "opened", "target": "editor"}
        assert calls == [[
            "/usr/local/bin/code",
            str(task_root.resolve().parent),
            str((task_root / "01-first" / "task.md").resolve()),
        ]]

    def test_editor_falls_back_to_vscode_uri_without_a_cli(self, task_root, monkeypatch):
        """No editor CLI on PATH → hand the vscode:// URI back to the page (the
        pre-route behavior) rather than failing the click."""
        calls = self._spawns(monkeypatch)
        monkeypatch.setattr(_dashboard_files, "_editor_executable", lambda: None)
        with self._client(task_root) as c:
            r = c.post(
                "/api/open",
                json={"path": "superRA/01-first/task.md", "target": "editor"},
            )
        assert r.status_code == 200
        body = r.json()
        assert body["status"] == "fallback"
        assert body["uri"] == f"vscode://file/{(task_root / '01-first' / 'task.md').resolve()}"
        assert calls == []

    def test_editor_executable_is_env_overridable(self, monkeypatch):
        """VS Code forks (cursor, code-insiders, codium) ship a differently-named
        CLI, so the executable is an environment override."""
        monkeypatch.setattr(_dashboard_files.shutil, "which", lambda name: "/bin/" + name)
        monkeypatch.delenv(_dashboard_files.EDITOR_ENV_VAR, raising=False)
        assert _dashboard_files._editor_executable() == "/bin/code"
        monkeypatch.setenv(_dashboard_files.EDITOR_ENV_VAR, "cursor")
        assert _dashboard_files._editor_executable() == "/bin/cursor"

    def test_spawn_starts_no_shell(self, monkeypatch):
        """The path reaches execvp as an argv element, never a command line."""
        seen = {}

        def _fake_popen(argv, **kw):
            seen["argv"] = argv
            seen["kw"] = kw

        monkeypatch.setattr(_dashboard_files.subprocess, "Popen", _fake_popen)
        _dashboard_files._spawn(["open", "/tmp/a b; rm -rf /"])
        assert seen["argv"] == ["open", "/tmp/a b; rm -rf /"]
        assert not seen["kw"].get("shell", False)

    # --- Refusals ---------------------------------------------------------

    def test_refuses_another_machine(self, task_root, monkeypatch):
        calls = self._spawns(monkeypatch)
        with _client_for(task_root, base_url="http://100.64.0.5:8995", peer="100.64.0.9") as c:
            r = c.post("/api/open", json={"path": "superRA/01-first/task.md"})
        assert r.status_code == 403
        assert calls == []

    def test_refuses_in_doc_mode(self, task_root, monkeypatch):
        calls = self._spawns(monkeypatch)
        monkeypatch.setattr(_dashboard_state, "DOC_MODE", True)
        with self._client(task_root) as c:
            r = c.post("/api/open", json={"path": "superRA/01-first/task.md"})
        assert r.status_code == 403
        assert calls == []

    def test_refuses_non_json_content_type(self, task_root, monkeypatch):
        """Requiring application/json forces a preflight on any cross-origin fetch,
        and no CORS middleware answers it."""
        calls = self._spawns(monkeypatch)
        with self._client(task_root) as c:
            r = c.post(
                "/api/open",
                content=b'{"path": "superRA/01-first/task.md"}',
                headers={"content-type": "application/x-www-form-urlencoded"},
            )
        assert r.status_code == 415
        assert calls == []

    def test_refuses_cross_site_request(self, task_root, monkeypatch):
        """Sec-Fetch-Site closes the simple-form-POST path that would skip the
        preflight; same-origin and a direct navigation (`none`) stay allowed."""
        calls = self._spawns(monkeypatch)
        with self._client(task_root) as c:
            body = {"path": "superRA/01-first/task.md"}
            assert c.post(
                "/api/open", json=body, headers={"sec-fetch-site": "cross-site"}
            ).status_code == 403
            assert calls == []
            assert c.post(
                "/api/open", json=body, headers={"sec-fetch-site": "same-origin"}
            ).status_code == 200
        assert len(calls) == 1

    def test_refuses_path_outside_project_root(self, task_root, monkeypatch):
        calls = self._spawns(monkeypatch)
        with self._client(task_root) as c:
            for escape in ("../../../../etc/hosts", "/etc/hosts"):
                r = c.post("/api/open", json={"path": escape})
                assert r.status_code == 403, escape
        assert calls == []

    def test_missing_file_is_404(self, task_root, monkeypatch):
        calls = self._spawns(monkeypatch)
        with self._client(task_root) as c:
            r = c.post("/api/open", json={"path": "superRA/nope/task.md"})
        assert r.status_code == 404
        assert calls == []

    def test_unknown_target_is_rejected(self, task_root, monkeypatch):
        calls = self._spawns(monkeypatch)
        with self._client(task_root) as c:
            r = c.post(
                "/api/open",
                json={"path": "superRA/01-first/task.md", "target": "browser"},
            )
        assert r.status_code == 400
        assert calls == []

    def test_refuses_foreign_host_authority(self, task_root, monkeypatch):
        """DNS rebinding defeats both origin checks: a page on evil.example.com that
        rebinds the name to 127.0.0.1 is same-origin to the browser, so it needs no
        preflight and sends `Sec-Fetch-Site: same-origin` freely.  What it cannot
        change is the authority it puts in `Host`, so the route requires one naming
        this machine.  The deterministic 8100–8999 port makes the precondition cheap to meet,
        and the route starts processes."""
        calls = self._spawns(monkeypatch)
        with self._client(task_root) as c:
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
            assert _dashboard_access._authority_host(authority) == host, authority
        req = SimpleNamespace(scope={"server": ("::ffff:192.168.1.5", 8995)})
        assert _dashboard_access._names_this_machine(req, "192.168.1.5")
        assert _dashboard_access._names_this_machine(req, "::ffff:127.0.0.1")
        assert not _dashboard_access._names_this_machine(req, "192.168.1.6")

    def test_refuses_a_directory(self, task_root, monkeypatch):
        """Files only, matching /files/.  No surface sends a directory, and on macOS
        an .app bundle is a directory that `open` would execute."""
        calls = self._spawns(monkeypatch)
        with self._client(task_root) as c:
            r = c.post("/api/open", json={"path": "superRA/01-first", "target": "editor"})
        assert r.status_code == 404
        assert calls == []

    def test_non_string_path_is_rejected(self, task_root, monkeypatch):
        """A malformed body is a 400, not a coerced `"['a']"` that 404s."""
        calls = self._spawns(monkeypatch)
        with self._client(task_root) as c:
            for bad in (["a"], 7, {"a": 1}, None, ""):
                r = c.post("/api/open", json={"path": bad})
                assert r.status_code == 400, bad
        assert calls == []

    def test_route_takes_a_decoded_path(self, task_root, monkeypatch):
        """The route's `path` is a real filesystem path.  A JSON body passes through
        no decoding layer the way a URL path does, so a percent-encoded value names
        no file — which is why the client decodes markdown-it's encoding first."""
        calls = self._spawns(monkeypatch)
        spaced = task_root / "01-first" / "my memo.md"
        spaced.write_text("memo\n", encoding="utf-8")
        with self._client(task_root) as c:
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

    # --- In the page ------------------------------------------------------

    @pytest.fixture
    def memo_tree(self, task_root):
        _write_task_md(task_root / "01-first" / "task.md", "First Task", "approved",
                       objective="See [the memo](<my memo.txt>).")
        (task_root / "01-first" / "my memo.txt").write_text("Memo.\n")
        return task_root

    def test_open_buttons_hand_over_files_only_on_a_plain_click(self, memo_tree, monkeypatch, require_chromium):
        """A modified or middle click keeps the browser's own meaning, and a file
        name with a space reaches the host decoded."""
        opened = []
        monkeypatch.setattr(_dashboard_files, "_spawn", opened.append)
        with _live_page(memo_tree, "#/01-first") as page:
            def click(button):
                with page.expect_response("**/api/open*") as response:
                    button.click()
                assert response.value.ok
                return opened[-1][-1]
            button = page.locator(".active-node-actions .open-btn")
            button.wait_for()
            assert button.inner_text() == "Open task.md"
            handled = button.evaluate("""button => [{}, {ctrlKey: true}, {metaKey: true}, {shiftKey: true},
                {altKey: true}, {button: 1}].map(options => {
                    let taken;
                    window.addEventListener('click', e => { taken = e.defaultPrevented; e.preventDefault(); }, {once: true});
                    button.dispatchEvent(new MouseEvent('click', {bubbles: true, cancelable: true, ...options}));
                    return taken;
                })""")
            assert handled == [True] + [False] * 5
            folder = (memo_tree / "01-first").resolve()
            assert click(button) == str(folder / "task.md")
            page.locator("#active-node a", has_text="the memo").click()
            memo = page.get_by_role("group", name="File actions", exact=True).get_by_text("Open", exact=True)
            assert click(memo) == str(folder / "my memo.txt")

    def test_page_reports_a_refused_open_and_follows_a_fallback_link(self, task_root, require_chromium):
        with _live_page(task_root, "#/01-first") as page:
            button = page.locator(".active-node-actions .open-btn")
            page.route("**/api/open*", lambda route: route.fulfill(status=403, json={"detail": "Not this machine"}))
            button.click()
            toast = page.locator("#open-toast.visible")
            toast.wait_for()
            assert toast.inner_text() == "Could not open superRA/01-first/task.md — Not this machine"
            page.unroute("**/api/open*")
            page.route("**/api/open*", lambda route: route.fulfill(json={"status": "fallback", "uri": "#/02-second"}))
            button.click()
            page.wait_for_selector('#active-node [data-path="02-second"]')

    def test_header_and_task_buttons_look_alike(self, task_root, require_chromium):
        """Both icons are outlines, and hovering any of the buttons gives one colour."""
        with _live_page(task_root, "#/01-first") as page:
            share = page.locator(".active-node-actions .share-btn", has_text="Share")
            share.wait_for()
            icons = page.evaluate("""[...document.querySelectorAll('.open-btn svg')].map(svg => {
                const style = getComputedStyle(svg); return [style.fill, style.strokeWidth]; })""")
            assert icons == [["none", "2px"]] * 2
            accent = page.evaluate("""() => { const probe = document.body.appendChild(document.createElement('i'));
                probe.style.color = 'var(--accent)'; const color = getComputedStyle(probe).color; probe.remove(); return color; }""")
            for button in (page.locator("#worktree-open-btn"), page.locator(".active-node-actions .open-btn"), share):
                button.hover()
                page.wait_for_function("([button, color]) => getComputedStyle(button).color === color",
                                       arg=[button.element_handle(), accent])

    @pytest.mark.skipif(_NODE is None, reason="node not available")
    def test_file_paths_normalize_before_a_request(self):
        """`/api/open` refuses a written-out `..`, so a body link such as
        `../../output/fig.png` that stays inside the project reaches it collapsed;
        one that climbs above the root stays as written for the server to refuse.
        A malformed escape stays as written too."""
        script = _extract_js_defs(["normalizeProjectPath", "decodePathHref"]) + """
console.log(JSON.stringify([
  normalizeProjectPath('superRA/a/b/../../output/fig.png'),
  normalizeProjectPath('superRA/a/./b/../c.md'),
  normalizeProjectPath('superRA/../../etc/hosts'),
  decodePathHref('my%20file.md'),
  decodePathHref('100%.md'),
]));"""
        proc = subprocess.run([_NODE, "-e", script], capture_output=True, text=True, timeout=20)
        assert proc.returncode == 0, proc.stderr
        assert json.loads(proc.stdout) == [
            "superRA/output/fig.png", "superRA/a/c.md", "superRA/../../etc/hosts", "my file.md", "100%.md",
        ]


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
