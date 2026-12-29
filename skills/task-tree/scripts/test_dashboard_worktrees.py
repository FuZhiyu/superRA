"""Tests for serving several worktrees: the one a request reads, the page following it, and its cached tree."""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

import _task_io
import _dashboard_access
import _dashboard_files
import _dashboard_launch
import _dashboard_live
import _dashboard_render
import _dashboard_state
import plan_dashboard
from _comments import add_comment
from _worktree_discovery import WorktreeInfo
from conftest import _launch_state, _write_task_md
from dashboard_fixtures import (
    task_root,
    client,
    require_chromium,
    _live_page,
    _NODE,
    _extract_js_defs,
    _render_markdown_image_src,
    _nested_tree,
)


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

    Each worktree's task root lives at ``tmp_path/<wt-id>/superRA`` so the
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
                       objective=f"Tree {title_suffix}.")
        d1 = root / "01-first"
        d1.mkdir()
        _write_task_md(d1 / "task.md", f"First {title_suffix}", "approved",
                       objective=f"Step one in {title_suffix}.")
        return root

    root_a = _make_tree("wt-a", "A")
    root_b = _make_tree("wt-b", "B")

    _dashboard_render._jinja_env = None
    _dashboard_state._worktree_cache.clear()

    # Launch worktree = wt-a (the default when no ?wt= is given).
    _dashboard_state.TASK_ROOT = root_a
    _dashboard_state.rebuild_tree()
    wt_a_id = _dashboard_state._launch_wt_id

    # Seed wt-b into the cache directly (a second discovered worktree).
    wt_b_id = _dashboard_state._worktree_id_for_task_root(root_b)
    _dashboard_state._worktree_cache[wt_b_id] = _dashboard_state._build_worktree_state(
        wt_b_id, root_b
    )

    # Run without the lifespan watcher (no need; cache is seeded manually).
    c = TestClient(plan_dashboard.app, raise_server_exceptions=True)
    try:
        yield c, wt_a_id, wt_b_id
    finally:
        _dashboard_state._worktree_cache.clear()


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
        _dashboard_state, "_discovered_worktree_map", lambda: discovered
    )
    monkeypatch.setattr(_dashboard_state, "TASK_ROOT", root_a)
    _dashboard_render._jinja_env = None
    _dashboard_state._worktree_cache.clear()
    _dashboard_state.rebuild_tree()

    client = TestClient(plan_dashboard.app, raise_server_exceptions=True)
    try:
        yield client, root_a, root_b
    finally:
        _dashboard_state._worktree_cache.clear()


class TestPerWorktreeResolution:
    def test_collision_safe_dashboard_url_routes_to_invoking_worktree(
        self, collision_worktree_client
    ):
        """The emitted canonical URL for B must route back to B's task tree."""
        client, _root_a, root_b = collision_worktree_client

        url = _dashboard_launch._dashboard_url(8123, root_b)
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
        wt_b = _dashboard_state._worktree_id_for_task_root(root_b)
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
        a_state = _dashboard_state._worktree_cache[wt_a]
        b_state = _dashboard_state._worktree_cache[wt_b]
        add_comment(a_state.task_root / "01-first", "Objective", 0, "p", "ba", author="u")
        add_comment(b_state.task_root / "01-first", "Objective", 0, "p", "bb", author="u")
        add_comment(b_state.task_root / "01-first", "Objective", 1, "p2", "bb2", author="u")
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

        first = asyncio.run(_dashboard_state.resolve_worktree(_req(f"wt={wt_a}")))
        second = asyncio.run(_dashboard_state.resolve_worktree(_req(f"wt={wt_a}")))
        assert first is second  # cache hit, not rebuilt

        # Edit the launch worktree's task on disk, then invalidate via the hook.
        task_md = first.task_root / "01-first" / "task.md"
        task_md.write_text(task_md.read_text().replace("First A", "Edited A"))
        # Pre-invalidation: cached state still shows the old title.
        assert first.task_index["01-first"].title == "First A"
        rebuilt = _dashboard_live.rebuild_worktree_state(wt_a)
        assert rebuilt is first  # same object, refreshed in place
        assert first.task_index["01-first"].title == "Edited A"


# ---------------------------------------------------------------------------
# TestDataLayer
# ---------------------------------------------------------------------------

class TestDataLayer:
    def test_concurrent_worktree_switch_walks_once(self, task_root, monkeypatch):
        monkeypatch.setattr(_dashboard_state, "_worktree_cache", {})
        monkeypatch.setattr(_dashboard_state, "_worktree_locks", {})
        monkeypatch.setattr(_dashboard_state, "_discovered_worktree_map", lambda: {"other": task_root})
        request = plan_dashboard.Request({"type": "http", "query_string": b"wt=other"})

        async def switch():
            return await asyncio.gather(*(_dashboard_state.resolve_worktree(request) for _ in range(3)))

        with patch.object(_dashboard_state, "_build_worktree_state", wraps=_dashboard_state._build_worktree_state) as walk:
            first, second, third = asyncio.run(switch())
            assert first is second is third
            assert walk.call_count == 1

    def test_rebuild_tree_populates_index(self, task_root):
        _dashboard_state.TASK_ROOT = task_root
        _dashboard_state.rebuild_tree()
        assert "" in _launch_state().task_index  # root
        assert "01-first" in _launch_state().task_index
        assert "02-second" in _launch_state().task_index
        assert "03-third" in _launch_state().task_index

    def test_rebuild_task_updates_single(self, task_root):
        _dashboard_state.TASK_ROOT = task_root
        _dashboard_state.rebuild_tree()

        # Modify the task on disk
        task_md = task_root / "01-first" / "task.md"
        content = task_md.read_text()
        content = content.replace("First Task", "Updated First Task")
        task_md.write_text(content)

        updated, children_changed = _dashboard_state.rebuild_task("01-first")
        assert updated is not None
        assert updated.title == "Updated First Task"
        assert _launch_state().task_index["01-first"].title == "Updated First Task"
        assert children_changed is False

    def test_rebuild_task_reorders_siblings_when_depends_on_changes(self, task_root):
        _dashboard_state.TASK_ROOT = task_root
        _dashboard_state.rebuild_tree()

        _write_task_md(task_root / "03-third" / "task.md", "Third Task", "not-started")
        assert _dashboard_state.rebuild_task("03-third")[1] is False
        _write_task_md(task_root / "02-second" / "task.md", "Second Task", "not-started",
                       depends_on=["03-third"])
        assert _dashboard_state.rebuild_task("02-second")[1] is True
        assert [c.path for c in _launch_state().root_task.children] == ["01-first", "03-third", "02-second"]

    def test_rebuild_task_discovers_existing_children(self, task_root):
        # Add a child to 01-first
        child = task_root / "01-first" / "sub"
        child.mkdir()
        _write_task_md(child / "task.md", "Sub Task", "not-started")
        _dashboard_state.TASK_ROOT = task_root
        _dashboard_state.rebuild_tree()

        original = _launch_state().task_index["01-first"]
        assert len(original.children) == 1

        updated, children_changed = _dashboard_state.rebuild_task("01-first")
        assert updated is not None
        assert updated.children[0] is original.children[0]
        assert len(updated.children) == 1
        assert updated.children[0].title == "Sub Task"
        assert children_changed is False

    def test_rebuild_task_discovers_new_children(self, task_root):
        """A new child created after the initial tree build is discovered."""
        _dashboard_state.TASK_ROOT = task_root
        _dashboard_state.rebuild_tree()

        original = _launch_state().task_index["01-first"]
        assert len(original.children) == 0

        # Create a new child directory after the tree was built
        child = task_root / "01-first" / "sub"
        child.mkdir()
        _write_task_md(child / "task.md", "New Child", "not-started")

        updated, children_changed = _dashboard_state.rebuild_task("01-first")
        assert updated is not None
        assert children_changed is True
        assert len(updated.children) == 1
        assert updated.children[0].title == "New Child"
        # New child should be in the flat index
        assert "01-first/sub" in _launch_state().task_index

    def test_rebuild_task_removes_deleted_children(self, task_root):
        """A child removed from disk is dropped from the tree and index."""
        child = task_root / "01-first" / "sub"
        child.mkdir()
        _write_task_md(child / "task.md", "Doomed Child", "not-started")
        _dashboard_state.TASK_ROOT = task_root
        _dashboard_state.rebuild_tree()

        assert "01-first/sub" in _launch_state().task_index
        assert len(_launch_state().task_index["01-first"].children) == 1

        # Remove the child's task.md (simulating directory deletion)
        (child / "task.md").unlink()
        child.rmdir()

        updated, children_changed = _dashboard_state.rebuild_task("01-first")
        assert updated is not None
        assert children_changed is True
        assert len(updated.children) == 0
        assert "01-first/sub" not in _launch_state().task_index

    def test_rebuild_task_returns_none_for_deleted(self, task_root):
        _dashboard_state.TASK_ROOT = task_root
        _dashboard_state.rebuild_tree()
        # Remove the task.md
        (task_root / "01-first" / "task.md").unlink()
        result, children_changed = _dashboard_state.rebuild_task("01-first")
        assert result is None
        assert "01-first" not in _launch_state().task_index

    def test_rebuild_task_surfaces_parse_error(self, task_root):
        """A task.md broken during a watcher rebuild logs an error and returns
        the last-good task flagged with `parse_error`, instead of silently
        continuing to serve the last-good parse with no signal."""
        _dashboard_state.TASK_ROOT = task_root
        _dashboard_state.rebuild_tree()
        assert _launch_state().task_index["01-first"].parse_error == ""

        task_md = task_root / "01-first" / "task.md"
        # Invalid UTF-8 (0xC3 without a valid continuation byte): parse_task's
        # `read_text(encoding="utf-8")` raises UnicodeDecodeError.
        task_md.write_bytes(b"---\ntitle: Broken\xc3\x28---\nBody\n")

        updated, children_changed = _dashboard_state.rebuild_task("01-first")

        assert children_changed is False
        assert updated is not None
        assert updated.parse_error != ""
        # Last-good content is preserved; only the error flag is new.
        assert updated.title == "First Task"
        assert _launch_state().task_index["01-first"].parse_error != ""

    def test_build_index_creates_flat_dict(self, task_root):
        _dashboard_state.TASK_ROOT = task_root
        _dashboard_state.rebuild_tree()
        root = _launch_state().root_task
        idx: dict[str, _task_io.Task] = {}
        _dashboard_state._build_index(root, idx)
        assert "" in idx
        assert "01-first" in idx
        assert "02-second" in idx
        assert "03-third" in idx
        assert len(idx) == 4  # root + 3 children


def _worktree(root, branch, title=None):
    return WorktreeInfo(path=str(root.parent), branch=branch, head="a" * 40, task_root=str(root),
                        tree_title=title, is_current=False, is_locked=False, is_prunable=False,
                        is_agent=False, last_activity=1.0)


@pytest.mark.usefixtures("require_chromium")
class TestWorktreeSelectorLiveRefresh:
    def test_opening_the_selector_lists_a_new_worktree_and_otherwise_leaves_it_alone(self, task_root, tmp_path, monkeypatch):
        """Rewriting the options of an open native picker would close it."""
        found = [_worktree(task_root, "main")]
        for name in ("second", "third"):
            shutil.copytree(task_root, tmp_path / name / "superRA")
            found.append(_worktree(tmp_path / name / "superRA", name))
        listed = found[:2]
        monkeypatch.setattr(_dashboard_state, "discover_worktrees", lambda: list(listed))
        with _live_page(task_root) as page:
            select, options = page.locator("#worktree-select"), page.locator("#worktree-select option")
            select.wait_for()
            assert options.all_text_contents() == ["main", "second"]
            page.evaluate("window.kept = document.querySelector('#worktree-select option')")
            with page.expect_response("**/api/worktrees*") as unchanged:
                select.hover()
            unchanged.value.finished()
            page.wait_for_timeout(200)
            assert page.evaluate("kept.isConnected")
            # A keyboard user gets a new list on arrival. The next key opens the picker,
            # and then a slow answer must not replace the choices in it.
            listed.append(found[2])
            select.focus()
            page.wait_for_function("document.querySelectorAll('#worktree-select option').length === 3")
            listed.pop()
            page.evaluate("window.kept = document.querySelector('#worktree-select option')")
            page.evaluate("document.activeElement.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown' }))")
            page.evaluate("fetchWorktrees()")
            assert page.evaluate("kept.isConnected") and options.count() == 3
            select.blur()
            page.wait_for_function("document.querySelectorAll('#worktree-select option').length === 2")

    def test_a_phone_names_the_worktree_it_switched_to_without_waiting_for_the_list(self, task_root, tmp_path, monkeypatch):
        shutil.copytree(task_root, tmp_path / "second" / "superRA")
        found = [_worktree(task_root, "main"), _worktree(tmp_path / "second" / "superRA", "side-branch")]
        monkeypatch.setattr(_dashboard_state, "discover_worktrees", lambda: found)
        with _live_page(task_root, viewport={"width": 390, "height": 844}) as page:
            name, menu = page.locator("#header-worktree"), page.locator("#project-toggle")
            page.wait_for_function("document.getElementById('header-worktree').textContent === '⎇ main'")
            menu.click()
            page.route("**/api/worktrees*", lambda route: route.abort())
            page.select_option("#worktree-select", label="side-branch")
            assert name.text_content() == "⎇ side-branch"
            page.wait_for_function("document.title.endsWith('side-branch')")
            assert menu.get_attribute("aria-expanded") == "false"
            assert page.evaluate("document.activeElement.id") == "project-toggle"
            page.go_back()
            page.wait_for_function("document.getElementById('header-worktree').textContent === '⎇ main'")

    @pytest.mark.parametrize("left", [1, 2])
    def test_a_page_on_a_worktree_that_left_the_list_can_switch_away(self, task_root, tmp_path, monkeypatch, left):
        found = [_worktree(task_root, "main")]
        for name in ("second", "third"):
            shutil.copytree(task_root, tmp_path / name / "superRA")
            found.append(_worktree(tmp_path / name / "superRA", name))
        listed = [found[0], *found[3 - left:]]  # the last one leaves
        gone = listed[-1].branch
        monkeypatch.setattr(_dashboard_state, "discover_worktrees", lambda: list(listed))
        with _live_page(task_root, f"?wt={gone}") as page:
            page.wait_for_function("document.title.includes('·')")
            listed.pop()
            page.evaluate("fetchWorktrees()")
            page.wait_for_function("document.querySelector('#worktree-select option:checked').disabled")
            select, options = page.locator("#worktree-select"), page.locator("#worktree-select option")
            assert select.is_visible()
            assert options.all_text_contents() == [f"Not available: {gone}", *(wt.branch for wt in listed)]
            page.select_option("#worktree-select", label="main")
            page.wait_for_function("document.title.endsWith('main')")
            assert "wt=" not in page.url
            select.wait_for(state="visible" if left > 1 else "hidden")
            assert left == 1 or options.all_text_contents() == [wt.branch for wt in listed]

    def test_the_documentation_site_names_no_worktree(self, task_root, tmp_path, monkeypatch):
        shutil.copytree(task_root, tmp_path / "second" / "superRA")
        found = [_worktree(task_root, "main"), _worktree(tmp_path / "second" / "superRA", "second")]
        monkeypatch.setattr(_dashboard_state, "discover_worktrees", lambda: found)
        monkeypatch.setattr(_dashboard_state, "DOC_MODE", True)
        with _live_page(task_root, viewport={"width": 390, "height": 844}) as page:
            page.wait_for_function("document.querySelectorAll('#worktree-select option').length === 2")
            assert page.locator("#header-worktree").count() == 0


# ---------------------------------------------------------------------------
# TestWorktreeRootFollowing — RESOLVED_ROOT / ROOT_PREFIX follow the active
# worktree (each worktree's root may sit at a different path / basename), like
# PROJECT_ROOT, so file links stay correct after a ?wt= switch.
# ---------------------------------------------------------------------------

class TestWorktreeRootFollowing:
    def test_worktrees_endpoint_exposes_task_root(self, two_worktree_client):
        """/api/worktrees carries each worktree with a task tree's absolute task_root
        so the client can re-point RESOLVED_ROOT per ?wt= (file links follow the
        active tab).  The endpoint enumerates the real git worktrees; the contract
        under test is the per-entry task_root field, not the seeded fixture ids."""
        client, _wt_a, _wt_b = two_worktree_client
        data = client.get("/api/worktrees").json()
        with_tree = [e for e in data["worktrees"] if e.get("has_plan")]
        assert with_tree, "expected at least one worktree with a task tree"
        for e in with_tree:
            assert "plan_root" in e, "each entry with a task tree carries plan_root"
            assert Path(e["plan_root"]).is_absolute()
            # task_root is the resolved task root, distinct from the worktree path.
            assert e["plan_root"] != e["path"]


# ---------------------------------------------------------------------------
# TestTabTitle — the browser tab names the active page, then where it lives (the
# worktree live, the site's own name in a doc site or export), so several tabs of
# several worktrees of one repo are tellable apart.  The composition runs under
# node against the extracted functions; TestWorktreeFollowing drives the page.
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


@pytest.mark.usefixtures("require_chromium")
class TestWorktreeFollowing:
    """The header button, the file links and the tab title follow the open page
    and the worktree the tab shows."""

    @pytest.fixture
    def opened(self, monkeypatch):
        """What each open request would start on this machine."""
        argv = []
        monkeypatch.setattr(_dashboard_files, "_spawn", argv.append)
        monkeypatch.setattr(_dashboard_files, "_editor_executable", lambda: "/usr/bin/code")
        return argv

    def test_page_follows_a_worktree_switch(self, task_root, tmp_path, monkeypatch, opened):
        other = tmp_path / "checkout" / "tasks"
        shutil.copytree(task_root, other)
        _write_task_md(other / "02-second" / "task.md", "Second Elsewhere", "not-started")
        monkeypatch.setattr(_dashboard_state, "discover_worktrees",
                            lambda: [_worktree(task_root, "main"), _worktree(other, "side-branch", "Copy")])
        with _live_page(task_root) as page:
            button, title = page.locator("#worktree-open-btn"), "title => document.title === title"
            page.wait_for_function(title, arg="Test Project · main")
            assert button.inner_text() == "VS Code"
            assert button.get_attribute("data-open-path") == "superRA/task.md"
            page.locator("#nav-tree .task-node[data-path='02-second'] > .task-row").click()
            page.wait_for_function(title, arg="Second Task · main")
            assert button.get_attribute("data-open-path") == "superRA/02-second/task.md"
            page.select_option("#worktree-select", label="side-branch — Copy")
            page.wait_for_function(title, arg="Second Elsewhere · side-branch")
            with page.expect_response("**/api/open*") as response:
                button.click()
            assert response.value.ok
        assert opened == [["/usr/bin/code", str(other.parent), str(other / "02-second" / "task.md")]]

    def test_single_worktree_keeps_the_button_without_a_selector(self, task_root, monkeypatch):
        monkeypatch.setattr(_dashboard_state, "discover_worktrees", lambda: [_worktree(task_root, "main")])
        with _live_page(task_root) as page:
            page.wait_for_function("document.title === 'Test Project · main'")
            assert page.locator("#worktree-open-btn").is_visible()
            assert page.locator("#worktree-selector").is_hidden()

    def test_browser_on_another_machine_gets_no_open_button(self, task_root, monkeypatch):
        """Its editor cannot reach this machine's files."""
        monkeypatch.setattr(_dashboard_access, "_is_local_viewer", lambda request: False)
        with _live_page(task_root, "#/01-first") as page:
            page.locator(".active-node-actions .share-btn", has_text="Share").wait_for()
            assert page.locator(".open-btn:visible").count() == 0

    def test_tab_names_an_attachment_and_drops_a_page_that_failed(self, task_root, monkeypatch):
        monkeypatch.setattr(_dashboard_state, "discover_worktrees", lambda: [_worktree(task_root, "main")])
        notes = task_root / "01-first" / "attachments"
        notes.mkdir()
        (notes / "note.md").write_text("Note.\n")
        with _live_page(task_root, "#/01-first") as page:
            def visit(route, title):
                page.evaluate("route => { location.hash = route; }", route)
                page.wait_for_function("title => document.title === title", arg=title)
            page.wait_for_function("document.title === 'First Task · main'")
            visit("#/01-first?attachment=attachments/note.md", "note.md · main")
            visit("#/01-first?attachment=attachments/gone.md", "Test Project · main")
            visit("#/03-third", "Third Task · main")
            page.route("**/node/02-second*", lambda route: route.fulfill(status=500))
            visit("#/02-second", "Test Project · main")
            visit("#/03-third", "Third Task · main")
            page.route("**/node/01-first*", lambda route: route.abort())
            visit("#/01-first", "Test Project · main")

    def test_tab_takes_the_title_of_a_row_that_arrives_after_the_page(self, tmp_path, monkeypatch):
        monkeypatch.setattr(_dashboard_state, "discover_worktrees", lambda: [])
        with _live_page(_nested_tree(tmp_path)) as page:
            page.wait_for_selector("#nav-tree .task-row")
            held = []
            page.route("**/nav/**", lambda route: held.append(route))
            page.evaluate("location.hash = '#/a/b/c/d'")
            page.wait_for_function("document.title.startsWith('d')")
            page.unroute("**/nav/**")
            for route in held:
                route.continue_()
            page.wait_for_function("document.title.startsWith('Title ad')")
