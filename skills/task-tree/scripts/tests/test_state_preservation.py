#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pytest", "httpx", "pyyaml", "fastapi", "jinja2"]
# ///
"""Tests for state-preservation server-side behavior.

Covers:
- rebuild_task() children_changed detection
- _render_nav_node() depth parameter behavior
- Watcher decision logic (broadcast event classification)
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SCRIPTS_DIR))

import plan_dashboard
from conftest import _launch_state, _write_task_md


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _init_dashboard(plan_root: Path):
    """Point the dashboard module at a plan root and build the tree."""
    plan_dashboard.PLAN_ROOT = plan_root
    plan_dashboard._jinja_env = None
    plan_dashboard.rebuild_tree()


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def plan_root(tmp_path):
    """Create a minimal plan tree: root + 3 leaf tasks."""
    root = tmp_path / "superRA"
    root.mkdir()

    _write_task_md(root / "task.md", "Test Project", "not-started",
                   objective="A test plan.")

    d1 = root / "01-first"
    d1.mkdir()
    _write_task_md(d1 / "task.md", "First Task", "approved",
                   review_status="approved", tags=["data"],
                   objective="Complete step 1.",
                   results="### Key Findings\n- Found 100 rows")

    d2 = root / "02-second"
    d2.mkdir()
    _write_task_md(d2 / "task.md", "Second Task", "not-started",
                   depends_on=["01-first"], tags=["analysis"],
                   objective="Complete step 2.")

    d3 = root / "03-third"
    d3.mkdir()
    _write_task_md(d3 / "task.md", "Third Task", "not-started",
                   depends_on=["02-second"],
                   objective="Complete step 3.")

    return root


@pytest.fixture
def dashboard(plan_root):
    """Initialize dashboard state for plan_root. Yields plan_root for convenience."""
    _init_dashboard(plan_root)
    return plan_root


# ---------------------------------------------------------------------------
# TestRebuildTaskChildrenChanged
# ---------------------------------------------------------------------------


class TestRebuildTaskChildrenChanged:
    """Test rebuild_task() return values for children_changed flag."""

    def test_content_only_change_returns_false(self, dashboard):
        """Editing task.md text without adding/removing children: children_changed=False."""
        task_md = dashboard / "01-first" / "task.md"
        content = task_md.read_text()
        task_md.write_text(content.replace("First Task", "Edited First Task"))

        updated, children_changed = plan_dashboard.rebuild_task("01-first")
        assert updated is not None
        assert updated.title == "Edited First Task"
        assert children_changed is False

    def test_new_child_added_returns_true(self, dashboard):
        """Adding a new child directory: children_changed=True."""
        child = dashboard / "01-first" / "sub-a"
        child.mkdir()
        _write_task_md(child / "task.md", "New Sub", "not-started")

        updated, children_changed = plan_dashboard.rebuild_task("01-first")
        assert updated is not None
        assert children_changed is True
        assert any(c.path == "01-first/sub-a" for c in updated.children)

    def test_child_removed_returns_true(self, dashboard):
        """Removing a child directory: children_changed=True."""
        # First add a child
        child = dashboard / "01-first" / "sub-a"
        child.mkdir()
        _write_task_md(child / "task.md", "Doomed Sub", "not-started")
        plan_dashboard.rebuild_tree()  # re-initialize to know about the child

        # Remove it
        (child / "task.md").unlink()
        child.rmdir()

        updated, children_changed = plan_dashboard.rebuild_task("01-first")
        assert updated is not None
        assert children_changed is True
        assert len(updated.children) == 0

    def test_child_removed_cleans_index(self, dashboard):
        """Removing a child also removes it from the flat index."""
        child = dashboard / "02-second" / "nested"
        child.mkdir()
        _write_task_md(child / "task.md", "Nested", "not-started")
        plan_dashboard.rebuild_tree()
        assert "02-second/nested" in _launch_state(plan_dashboard).task_index

        (child / "task.md").unlink()
        child.rmdir()
        plan_dashboard.rebuild_task("02-second")
        assert "02-second/nested" not in _launch_state(plan_dashboard).task_index

    def test_deleted_task_returns_none(self, dashboard):
        """When task.md itself is deleted, rebuild_task returns (None, False)."""
        (dashboard / "01-first" / "task.md").unlink()
        result, children_changed = plan_dashboard.rebuild_task("01-first")
        assert result is None
        assert children_changed is False
        assert "01-first" not in _launch_state(plan_dashboard).task_index

    def test_same_children_returns_false(self, dashboard):
        """rebuild_task with unchanged children: children_changed=False."""
        child = dashboard / "03-third" / "sub"
        child.mkdir()
        _write_task_md(child / "task.md", "Stable Sub", "not-started")
        plan_dashboard.rebuild_tree()

        # Rebuild without changing structure
        updated, children_changed = plan_dashboard.rebuild_task("03-third")
        assert updated is not None
        assert children_changed is False

    def test_new_child_added_to_flat_index(self, dashboard):
        """A newly discovered child appears in the flat index."""
        child = dashboard / "02-second" / "new-child"
        child.mkdir()
        _write_task_md(child / "task.md", "Fresh Child", "not-started")

        plan_dashboard.rebuild_task("02-second")
        assert "02-second/new-child" in _launch_state(plan_dashboard).task_index
        assert _launch_state(plan_dashboard).task_index["02-second/new-child"].title == "Fresh Child"


# ---------------------------------------------------------------------------
# TestRenderNavNodeDepth
# ---------------------------------------------------------------------------


class TestRenderNavNodeDepth:
    """Test _render_nav_node() depth parameter and depth inference."""

    def test_render_with_explicit_depth(self, dashboard):
        """Passing an explicit depth renders correctly."""
        task = _launch_state(plan_dashboard).task_index["01-first"]
        html_depth0 = plan_dashboard._render_nav_node(task, depth=0)
        html_depth5 = plan_dashboard._render_nav_node(task, depth=5)
        # Both should render the task node with data-path
        assert 'data-path="01-first"' in html_depth0
        assert 'data-path="01-first"' in html_depth5

    def test_render_with_default_depth(self, dashboard):
        """Default depth (None) infers from the task's path."""
        task = _launch_state(plan_dashboard).task_index["01-first"]
        html = plan_dashboard._render_nav_node(task)
        assert 'data-path="01-first"' in html
        assert "task-node" in html

    def test_children_inline_at_low_depth(self, dashboard):
        """At depth < 3, children are rendered inline in the HTML."""
        child_dir = dashboard / "01-first" / "sub"
        child_dir.mkdir()
        _write_task_md(child_dir / "task.md", "Sub Task", "not-started",
                       objective="Child objective.")
        plan_dashboard.rebuild_tree()

        parent = _launch_state(plan_dashboard).task_index["01-first"]
        html = plan_dashboard._render_nav_node(parent, depth=0)
        # At depth 0, children rendered at depth 1 (< 3) should be inline
        assert 'data-path="01-first/sub"' in html

    def test_children_lazy_at_high_depth(self, dashboard):
        """At depth >= 3, children are lazy-loaded (not rendered inline)."""
        # Build a 4-level deep structure
        current = dashboard / "01-first"
        for level_name in ["level2", "level3", "level4"]:
            current = current / level_name
            current.mkdir()
            _write_task_md(current / "task.md", f"Task {level_name}", "not-started")
        plan_dashboard.rebuild_tree()

        # Render from depth 3 — the task at level 3 has a child at level 4
        task_l3 = _launch_state(plan_dashboard).task_index["01-first/level2/level3"]
        html = plan_dashboard._render_nav_node(task_l3, depth=3)
        assert 'data-needs-load="true"' in html
        assert 'data-path="01-first/level2/level3/level4"' not in html


# ---------------------------------------------------------------------------
# TestWatcherDecisionLogic
# ---------------------------------------------------------------------------


class TestWatcherDecisionLogic:
    def events(self, *changes):
        from watchfiles import Change

        state = _launch_state(plan_dashboard)
        batch = {(Change[kind], str(path)) for kind, path in changes}
        with patch.object(plan_dashboard, "_broadcast", new_callable=AsyncMock) as send:
            asyncio.run(plan_dashboard._rebuild_and_broadcast(state, batch))
        assert all(call.args[2] == state.wt_id for call in send.await_args_list)
        return [call.args[0] for call in send.await_args_list]

    @pytest.mark.parametrize("parent", ["", "01-first"])
    def test_add_and_delete_reload_once(self, dashboard, parent):
        owner = dashboard / parent / "new"
        owner.mkdir()
        task = owner / "task.md"
        _write_task_md(task, "New", "not-started")
        key = owner.relative_to(dashboard).as_posix()
        state = _launch_state(plan_dashboard)
        # The structural refresh includes concurrent edits and refreshes the graph.
        assert self.events(("added", task), ("modified", dashboard / "03-third/task.md")) == [
            "full-reload", "summary-updated"
        ]
        assert key in state.task_index
        task.unlink()
        assert self.events(("deleted", task)) == ["full-reload", "summary-updated"]
        assert key not in state.task_index

    def test_root_without_body(self, dashboard):
        root = dashboard / "task.md"
        root.write_text("---\ntitle: Empty Root\nstatus: not-started\n---\n")
        _init_dashboard(dashboard)
        child = dashboard / "task-b"
        child.mkdir()
        _write_task_md(child / "task.md", "Task B", "not-started")
        assert self.events(("added", child / "task.md")) == ["full-reload", "summary-updated"]

    def test_atomic_save_updates_one_row(self, dashboard):
        task = dashboard / "01-first/task.md"
        replacement = task.with_suffix(".tmp")
        replacement.write_text(task.read_text() + "\nAtomic edit.\n")
        replacement.replace(task)
        assert self.events(("deleted", task), ("added", task)) == [
            "task:01-first", "summary-updated"
        ]
        assert "Atomic edit." in _launch_state(plan_dashboard).task_index["01-first"].body

    def test_parent_edit_discovers_new_child(self, dashboard):
        child = dashboard / "03-third/sub-dynamic"
        child.mkdir()
        _write_task_md(child / "task.md", "Dynamic Sub", "not-started")
        assert self.events(("modified", child.parent / "task.md")) == ["full-reload", "summary-updated"]
        assert "03-third/sub-dynamic" in _launch_state(plan_dashboard).task_index

    def test_content_batch_only_swaps_changed_rows_then_summary(self, dashboard):
        tasks = [dashboard / path / "task.md" for path in ("01-first", "02-second")]
        for task in tasks:
            task.write_text(task.read_text() + "\nMore text.\n")
        events = self.events(*[("modified", task) for task in tasks])
        assert sorted(events[:-1]) == ["task:01-first", "task:02-second"]
        assert events[-1] == "summary-updated"

    def test_ancillary_directory_changes_ignored(self, dashboard):
        assert self.events(("modified", dashboard / "01-first/scratch/notes.txt")) == []


# ---------------------------------------------------------------------------
# TestBroadcastIntegration
# ---------------------------------------------------------------------------


class TestBroadcastIntegration:
    """Verify the SSE frames delivered to each queue."""

    def test_broadcast_formats_task_event_correctly(self):
        """_broadcast produces SSE frames with event: task:{path} naming."""
        loop = asyncio.new_event_loop()
        queue: asyncio.Queue[str] = asyncio.Queue()
        plan_dashboard._worktree_clients["wt"] = {queue}
        try:
            loop.run_until_complete(
                plan_dashboard._broadcast("task:01-first", "<div>fragment</div>", "wt")
            )
            msg = loop.run_until_complete(asyncio.wait_for(queue.get(), timeout=1))
            assert msg.startswith("event: task:01-first\n")
            assert "data: <div>fragment</div>\n" in msg
        finally:
            plan_dashboard._worktree_clients.pop("wt", None)
            loop.close()

    def test_broadcast_full_reload_event(self):
        """full-reload event is properly formatted."""
        loop = asyncio.new_event_loop()
        queue: asyncio.Queue[str] = asyncio.Queue()
        plan_dashboard._worktree_clients["wt"] = {queue}
        try:
            loop.run_until_complete(
                plan_dashboard._broadcast("full-reload", "{}", "wt")
            )
            msg = loop.run_until_complete(asyncio.wait_for(queue.get(), timeout=1))
            assert msg.startswith("event: full-reload\n")
            assert "data: {}\n" in msg
        finally:
            plan_dashboard._worktree_clients.pop("wt", None)
            loop.close()

    def test_summary_updated_event(self):
        """summary-updated event is properly formatted."""
        loop = asyncio.new_event_loop()
        queue: asyncio.Queue[str] = asyncio.Queue()
        plan_dashboard._worktree_clients["wt"] = {queue}
        try:
            loop.run_until_complete(
                plan_dashboard._broadcast("summary-updated", "<span>3 tasks</span>", "wt")
            )
            msg = loop.run_until_complete(asyncio.wait_for(queue.get(), timeout=1))
            assert msg.startswith("event: summary-updated\n")
        finally:
            plan_dashboard._worktree_clients.pop("wt", None)
            loop.close()


# ---------------------------------------------------------------------------
# TestTaskDepth
# ---------------------------------------------------------------------------


class TestTaskDepth:
    """Test the _task_depth() helper used by _render_nav_node()."""

    def test_root_path_is_depth_0(self):
        assert plan_dashboard._task_depth("") == 0

    def test_top_level_task_is_depth_0(self):
        assert plan_dashboard._task_depth("my-task") == 0

    def test_nested_task_depth(self):
        assert plan_dashboard._task_depth("parent/child") == 1
        assert plan_dashboard._task_depth("a/b/c") == 2
        assert plan_dashboard._task_depth("a/b/c/d") == 3

    def test_deeply_nested(self):
        assert plan_dashboard._task_depth("a/b/c/d/e/f") == 5
