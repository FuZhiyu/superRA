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

import _dashboard_live
import _dashboard_render
import _dashboard_state
from conftest import _launch_state, _write_task_md


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _init_dashboard(task_root: Path):
    """Point the dashboard module at a task root and build the tree."""
    _dashboard_state.TASK_ROOT = task_root
    _dashboard_render._jinja_env = None
    _dashboard_state.rebuild_tree()


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def task_root(tmp_path):
    """Create a minimal task tree: root + 3 leaf tasks."""
    root = tmp_path / "superRA"
    root.mkdir()

    _write_task_md(root / "task.md", "Test Project", "not-started",
                   objective="A test tree.")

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
def dashboard(task_root):
    """Initialize dashboard state for task_root. Yields task_root for convenience."""
    _init_dashboard(task_root)
    return task_root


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

        updated, children_changed = _dashboard_state.rebuild_task("01-first")
        assert updated is not None
        assert updated.title == "Edited First Task"
        assert children_changed is False

    def test_new_child_added_returns_true(self, dashboard):
        """Adding a new child directory: children_changed=True."""
        child = dashboard / "01-first" / "sub-a"
        child.mkdir()
        _write_task_md(child / "task.md", "New Sub", "not-started")

        updated, children_changed = _dashboard_state.rebuild_task("01-first")
        assert updated is not None
        assert children_changed is True
        assert any(c.path == "01-first/sub-a" for c in updated.children)

    def test_child_removed_returns_true(self, dashboard):
        """Removing a child directory: children_changed=True."""
        # First add a child
        child = dashboard / "01-first" / "sub-a"
        child.mkdir()
        _write_task_md(child / "task.md", "Doomed Sub", "not-started")
        _dashboard_state.rebuild_tree()  # re-initialize to know about the child

        # Remove it
        (child / "task.md").unlink()
        child.rmdir()

        updated, children_changed = _dashboard_state.rebuild_task("01-first")
        assert updated is not None
        assert children_changed is True
        assert len(updated.children) == 0

    def test_child_removed_cleans_index(self, dashboard):
        """Removing a child also removes it from the flat index."""
        child = dashboard / "02-second" / "nested"
        child.mkdir()
        _write_task_md(child / "task.md", "Nested", "not-started")
        _dashboard_state.rebuild_tree()
        assert "02-second/nested" in _launch_state().task_index

        (child / "task.md").unlink()
        child.rmdir()
        _dashboard_state.rebuild_task("02-second")
        assert "02-second/nested" not in _launch_state().task_index

    def test_deleted_task_returns_none(self, dashboard):
        """When task.md itself is deleted, rebuild_task returns (None, False)."""
        (dashboard / "01-first" / "task.md").unlink()
        result, children_changed = _dashboard_state.rebuild_task("01-first")
        assert result is None
        assert children_changed is False
        assert "01-first" not in _launch_state().task_index

    def test_same_children_returns_false(self, dashboard):
        """rebuild_task with unchanged children: children_changed=False."""
        child = dashboard / "03-third" / "sub"
        child.mkdir()
        _write_task_md(child / "task.md", "Stable Sub", "not-started")
        _dashboard_state.rebuild_tree()

        # Rebuild without changing structure
        updated, children_changed = _dashboard_state.rebuild_task("03-third")
        assert updated is not None
        assert children_changed is False

    def test_new_child_added_to_flat_index(self, dashboard):
        """A newly discovered child appears in the flat index."""
        child = dashboard / "02-second" / "new-child"
        child.mkdir()
        _write_task_md(child / "task.md", "Fresh Child", "not-started")

        _dashboard_state.rebuild_task("02-second")
        assert "02-second/new-child" in _launch_state().task_index
        assert _launch_state().task_index["02-second/new-child"].title == "Fresh Child"


# ---------------------------------------------------------------------------
# TestRenderNavNodeDepth
# ---------------------------------------------------------------------------


class TestRenderNavNodeDepth:
    """Test _render_nav_node() depth parameter and depth inference."""

    def test_render_with_explicit_depth(self, dashboard):
        """Passing an explicit depth renders correctly."""
        task = _launch_state().task_index["01-first"]
        html_depth0 = _dashboard_render._render_nav_node(task, depth=0)
        html_depth5 = _dashboard_render._render_nav_node(task, depth=5)
        # Both should render the task node with data-path
        assert 'data-path="01-first"' in html_depth0
        assert 'data-path="01-first"' in html_depth5

    def test_render_with_default_depth(self, dashboard):
        """Default depth (None) infers from the task's path."""
        task = _launch_state().task_index["01-first"]
        html = _dashboard_render._render_nav_node(task)
        assert 'data-path="01-first"' in html
        assert "task-node" in html

    def test_children_inline_at_low_depth(self, dashboard):
        """At depth < 3, children are rendered inline in the HTML."""
        child_dir = dashboard / "01-first" / "sub"
        child_dir.mkdir()
        _write_task_md(child_dir / "task.md", "Sub Task", "not-started",
                       objective="Child objective.")
        _dashboard_state.rebuild_tree()

        parent = _launch_state().task_index["01-first"]
        html = _dashboard_render._render_nav_node(parent, depth=0)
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
        _dashboard_state.rebuild_tree()

        # Render from depth 3 — the task at level 3 has a child at level 4
        task_l3 = _launch_state().task_index["01-first/level2/level3"]
        html = _dashboard_render._render_nav_node(task_l3, depth=3)
        assert 'data-needs-load="true"' in html
        assert 'data-path="01-first/level2/level3/level4"' not in html


# ---------------------------------------------------------------------------
# TestWatcherDecisionLogic
# ---------------------------------------------------------------------------


class TestWatcherDecisionLogic:
    def events(self, *changes):
        from watchfiles import Change

        state = _launch_state()
        batch = {(Change[kind], str(path)) for kind, path in changes}
        with patch.object(_dashboard_state, "_broadcast", new_callable=AsyncMock) as send:
            asyncio.run(_dashboard_live._rebuild_and_broadcast(state, batch))
        assert all(call.args[2] == state.wt_id for call in send.await_args_list)
        return [call.args[0] for call in send.await_args_list]

    def test_every_row_that_is_sent_holds_the_current_subtasks(self, dashboard):
        """An approval changes a task and the parents above it at once."""
        leaves = [f"0{a}-part/0{b}-step" for a in (4, 5, 6) for b in (1, 2, 3)]
        paths = ["", *sorted({leaf.rpartition("/")[0] for leaf in leaves}), *leaves]
        for status in ("implemented", "approved"):
            for path in paths:
                (dashboard / path).mkdir(exist_ok=True)
                _write_task_md(dashboard / path / "task.md", path or "Root", status)
            if status == "implemented":
                _dashboard_state.rebuild_tree()
        from watchfiles import Change

        with patch.object(_dashboard_state, "_broadcast", new_callable=AsyncMock) as send:
            asyncio.run(_dashboard_live._rebuild_and_broadcast(
                _launch_state(), {(Change.modified, str(dashboard / path / "task.md")) for path in paths}))
        rows = {call.args[0]: call.args[1] for call in send.await_args_list if call.args[0].startswith("task:")}
        assert set(rows) == {f"task:{path}" for path in paths}
        assert [name for name, row in rows.items() if 'data-status="implemented"' in row] == []

    @pytest.mark.parametrize("parent", ["", "01-first"])
    def test_add_and_delete_reload_once(self, dashboard, parent):
        owner = dashboard / parent / "new"
        owner.mkdir()
        task = owner / "task.md"
        _write_task_md(task, "New", "not-started")
        key = owner.relative_to(dashboard).as_posix()
        state = _launch_state()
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
        assert "Atomic edit." in _launch_state().task_index["01-first"].body

    def test_parent_edit_discovers_new_child(self, dashboard):
        child = dashboard / "03-third/sub-dynamic"
        child.mkdir()
        _write_task_md(child / "task.md", "Dynamic Sub", "not-started")
        assert self.events(("modified", child.parent / "task.md")) == ["full-reload", "summary-updated"]
        assert "03-third/sub-dynamic" in _launch_state().task_index

    def test_content_batch_only_swaps_changed_rows_then_summary(self, dashboard):
        tasks = [dashboard / path / "task.md" for path in ("01-first", "02-second")]
        for task in tasks:
            task.write_text(task.read_text() + "\nMore text.\n")
        events = self.events(*[("modified", task) for task in tasks])
        assert sorted(events[:-1]) == ["task:01-first", "task:02-second"]
        assert events[-1] == "summary-updated"

    def test_saved_subtasks_are_sent_before_the_tasks_above_them(self, dashboard):
        paths = ["", "01-first"]
        for name in ("a", "b", "c"):
            paths.append(f"{paths[-1]}/{name}")
            (dashboard / paths[-1]).mkdir()
        for path in paths:
            _write_task_md(dashboard / path / "task.md", "Before", "not-started")
        _init_dashboard(dashboard)
        for path in paths:
            _write_task_md(dashboard / path / "task.md", "After", "in-progress")
        events = self.events(*[("modified", dashboard / path / "task.md") for path in paths])
        assert [event for event in events if event.startswith("task:")] == [
            f"task:{path}" for path in reversed(paths)
        ]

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
        _dashboard_state._worktree_clients["wt"] = {queue}
        try:
            loop.run_until_complete(
                _dashboard_state._broadcast("task:01-first", "<div>fragment</div>", "wt")
            )
            msg = loop.run_until_complete(asyncio.wait_for(queue.get(), timeout=1))
            assert msg.startswith("event: task:01-first\n")
            assert "data: <div>fragment</div>\n" in msg
        finally:
            _dashboard_state._worktree_clients.pop("wt", None)
            loop.close()

    def test_broadcast_full_reload_event(self):
        """full-reload event is properly formatted."""
        loop = asyncio.new_event_loop()
        queue: asyncio.Queue[str] = asyncio.Queue()
        _dashboard_state._worktree_clients["wt"] = {queue}
        try:
            loop.run_until_complete(
                _dashboard_state._broadcast("full-reload", "{}", "wt")
            )
            msg = loop.run_until_complete(asyncio.wait_for(queue.get(), timeout=1))
            assert msg.startswith("event: full-reload\n")
            assert "data: {}\n" in msg
        finally:
            _dashboard_state._worktree_clients.pop("wt", None)
            loop.close()

    def test_summary_updated_event(self):
        """summary-updated event is properly formatted."""
        loop = asyncio.new_event_loop()
        queue: asyncio.Queue[str] = asyncio.Queue()
        _dashboard_state._worktree_clients["wt"] = {queue}
        try:
            loop.run_until_complete(
                _dashboard_state._broadcast("summary-updated", "<span>3 tasks</span>", "wt")
            )
            msg = loop.run_until_complete(asyncio.wait_for(queue.get(), timeout=1))
            assert msg.startswith("event: summary-updated\n")
        finally:
            _dashboard_state._worktree_clients.pop("wt", None)
            loop.close()


# ---------------------------------------------------------------------------
# TestTaskDepth
# ---------------------------------------------------------------------------


class TestTaskDepth:
    """Test the _task_depth() helper used by _render_nav_node()."""

    def test_root_path_is_depth_0(self):
        assert _dashboard_render._task_depth("") == 0

    def test_top_level_task_is_depth_0(self):
        assert _dashboard_render._task_depth("my-task") == 0

    def test_nested_task_depth(self):
        assert _dashboard_render._task_depth("parent/child") == 1
        assert _dashboard_render._task_depth("a/b/c") == 2
        assert _dashboard_render._task_depth("a/b/c/d") == 3

    def test_deeply_nested(self):
        assert _dashboard_render._task_depth("a/b/c/d/e/f") == 5
