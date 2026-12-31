"""Tests for the watchers, the event stream and the idle shutdown."""

from __future__ import annotations

import asyncio
import os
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

import _dashboard_export
import _dashboard_launch
import _dashboard_live
import _dashboard_render
import _dashboard_repro
import _dashboard_state
import plan_dashboard
from _repro_store import runner_paths
from conftest import _write_task_md, _serve_tree
from dashboard_fixtures import task_root, client, _free_port, _reset_worktrees


# ---------------------------------------------------------------------------
# TestSSEBroadcast
# ---------------------------------------------------------------------------

class TestSSEBroadcast:
    """Broadcast framing, scoped to a worktree's client set (task 02)."""

    @staticmethod
    def _register(wt: str, queue: asyncio.Queue) -> None:
        _dashboard_state._worktree_clients.setdefault(wt, set()).add(queue)

    @staticmethod
    def _cleanup(wt: str) -> None:
        _dashboard_state._worktree_clients.pop(wt, None)

    @pytest.mark.parametrize("data, frame", [
        ("hello", "data: hello\n\n"),
        ("first\nsecond\nthird", "data: first\ndata: second\ndata: third\n\n"),
    ])
    def test_task_event_framing(self, data, frame):
        queue = asyncio.Queue()
        self._register("wt-a", queue)
        try:
            asyncio.run(_dashboard_state._broadcast("task:my/nested/path", data, "wt-a"))
            assert queue.get_nowait() == "event: task:my/nested/path\n" + frame
        finally:
            self._cleanup("wt-a")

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
            loop.run_until_complete(_dashboard_state._broadcast("e", "data", "wt-a"))
            # Still registered: `_broadcast` never removes a client itself.
            assert queue in _dashboard_state._worktree_clients.get("wt-a", set())
            assert queue.get_nowait() is _dashboard_state._QUEUE_CLOSE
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
                _dashboard_state._broadcast("task:01-first", "<div>a</div>", "wt-a")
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
        asyncio.run(_dashboard_state._broadcast("full-reload", "{}", "gone"))
        assert "gone" not in _dashboard_state._worktree_clients


# ---------------------------------------------------------------------------
# TestWatcherLifecycle
# ---------------------------------------------------------------------------

class TestWatcherLifecycle:
    """Per-worktree watcher spawn/teardown (task 02).

    These exercise ``_ensure_watcher`` / ``_stop_watcher`` and the ``/events``
    register-then-ensure ordering directly, since TestClient disables lifespan
    and a live HTTP stream would block.  Each test runs on a fresh event loop and
    seeds a real on-disk task root so ``watchfiles.awatch`` has a valid dir to
    watch; the watcher is cancelled before it ever needs a real fs event.
    """

    def _seed(self, tmp_path, wt_id: str):
        """Create a minimal task tree and cache a WorktreeState for *wt_id*."""
        root = tmp_path / wt_id / "superRA"
        root.mkdir(parents=True)
        _write_task_md(root / "task.md", f"Root {wt_id}", "not-started",
                       objective="seed")
        _dashboard_state._worktree_cache[wt_id] = _dashboard_state._build_worktree_state(
            wt_id, root
        )

    def test_first_client_starts_exactly_one_watcher(self, tmp_path):
        loop = asyncio.new_event_loop()
        _reset_worktrees()
        self._seed(tmp_path, "wt-a")

        async def _test():
            queue: asyncio.Queue[str] = asyncio.Queue()
            _dashboard_state._worktree_clients["wt-a"] = {queue}
            await _dashboard_live._ensure_watcher("wt-a")
            task = _dashboard_state._worktree_watchers.get("wt-a")
            assert task is not None and not task.done()
            # Nothing changed since the page was rendered: no reload.
            assert queue.empty()
            # A second ensure for the same worktree does not start a second.
            await _dashboard_live._ensure_watcher("wt-a")
            assert _dashboard_state._worktree_watchers["wt-a"] is task
            assert queue.empty()
            await _dashboard_live._stop_watcher("wt-a")

        try:
            loop.run_until_complete(_test())
        finally:
            _reset_worktrees()
            loop.close()

    @pytest.mark.parametrize("layout", ["task root", "project root"])
    def test_a_run_that_changes_no_committed_record_reaches_the_page(self, tmp_path, layout):
        """A failed, stopped or unchanged run writes only its run record; a status check's cache is no news."""
        from _repro_store import ensure_state_dir, runner_paths, write_run_record
        loop = asyncio.new_event_loop()
        _reset_worktrees()
        self._seed(tmp_path, "wt-a")
        project = tmp_path / "wt-a"
        if layout == "project root":
            (project / "repro-lock.json").write_text('{"steps": {}, "version": 2}\n')
        paths = runner_paths(project, project / "superRA")
        assert paths.runs_dir.is_relative_to(project / "superRA") is (layout == "task root")
        ensure_state_dir(paths)

        async def _test():
            queue: asyncio.Queue[str] = asyncio.Queue()
            _dashboard_state._worktree_clients["wt-a"] = {queue}
            await _dashboard_live._ensure_watcher("wt-a")
            await asyncio.sleep(1.5)
            while not queue.empty():
                queue.get_nowait()
            paths.cache_file.write_text("{}")
            with pytest.raises(asyncio.TimeoutError):
                await asyncio.wait_for(queue.get(), 1)
            for outcome in ("running", "failed"):
                write_run_record(paths, "step", {"outcome": outcome})
                assert "repro-updated" in await asyncio.wait_for(queue.get(), 10)
                await asyncio.sleep(0.5)
                while not queue.empty():
                    queue.get_nowait()
            await _dashboard_live._stop_watcher("wt-a")

        try:
            loop.run_until_complete(_test())
        finally:
            _reset_worktrees()
            loop.close()

    def test_building_the_graph_keeps_the_sidebar_order(self, tmp_path):
        """A file edge moves no task, so a page load after a graph build is not
        told to reload."""
        loop = asyncio.new_event_loop()
        _reset_worktrees()
        self._seed(tmp_path, "wt-a")
        root = _dashboard_state._worktree_cache["wt-a"].task_root
        for name, dep, out in (("a", "[mid]", "end"), ("b", "[]", "mid")):
            (root / name).mkdir()
            _write_task_md(root / name / "task.md", name.upper(), "not-started", reproduction=(
                f"steps:\n  - name: {name}\n    cmd: echo\n    deps: {dep}\n    outs: [{out}]\n"))
        state = _dashboard_live.rebuild_worktree_state("wt-a")
        assert _dashboard_repro._repro_graph(state).task_edges == [("b", "a")]
        assert [child.path for child in state.root_task.children] == ["a", "b"]

        async def _test():
            queue: asyncio.Queue[str] = asyncio.Queue()
            _dashboard_state._worktree_clients["wt-a"] = {queue}
            await _dashboard_live._ensure_watcher("wt-a")
            assert queue.empty()
            await _dashboard_live._stop_watcher("wt-a")

        try:
            loop.run_until_complete(_test())
        finally:
            _reset_worktrees()
            loop.close()

    def test_replacing_the_tree_drops_the_graph_built_from_it(self, tmp_path):
        """The refetch after a reload must not get a graph of the old tree,
        which the cache would serve: task.md mtimes match the edit already."""
        _reset_worktrees()
        self._seed(tmp_path, "wt-a")
        state = _dashboard_state._worktree_cache["wt-a"]
        _dashboard_repro._repro_graph(state)
        assert state.graph_cache is not None
        _dashboard_live.rebuild_worktree_state("wt-a")
        assert state.graph_cache is None
        _reset_worktrees()

    def test_watcher_start_reloads_after_unwatched_new_task(self, tmp_path):
        loop = asyncio.new_event_loop()
        _reset_worktrees()
        self._seed(tmp_path, "wt-a")
        state = _dashboard_state._worktree_cache["wt-a"]
        (state.task_root / "added").mkdir()
        _write_task_md(state.task_root / "added" / "task.md", "Added", "not-started")

        async def _test():
            queue: asyncio.Queue[str] = asyncio.Queue()
            _dashboard_state._worktree_clients["wt-a"] = {queue}
            await _dashboard_live._ensure_watcher("wt-a")
            assert "event: full-reload" in queue.get_nowait()
            assert "added" in state.task_index
            await _dashboard_live._stop_watcher("wt-a")

        try:
            loop.run_until_complete(_test())
        finally:
            _reset_worktrees()
            loop.close()

    @pytest.mark.parametrize("reported", [False, True])
    def test_a_change_that_the_system_does_not_report_still_reaches_the_page_once(self, tmp_path, monkeypatch, reported):
        import watchfiles
        _reset_worktrees()
        self._seed(tmp_path, "wt-a")
        state = _dashboard_state._worktree_cache["wt-a"]
        root = state.task_root
        (root / "a/empty").mkdir(parents=True)
        _write_task_md(root / "a/task.md", "A", "not-started")
        _dashboard_live.rebuild_worktree_state("wt-a")
        pending = []

        async def awatch(*paths, stop_event, **kwargs):
            while not stop_event.is_set():
                await asyncio.sleep(.05)
                yield set(pending)
                pending.clear()
        monkeypatch.setattr(watchfiles, "awatch", awatch)
        monkeypatch.setattr(_dashboard_live, "FILE_CHECK_INTERVAL", .2)
        paths = runner_paths(root.parent, root)
        review = paths.acceptance_dir / "build.json"
        paths.runs_dir.mkdir(parents=True)
        paths.run_file("build").write_text("{}")
        paths.lock_file.write_text('{"steps": {}, "version": 2}')

        def edit():
            _write_task_md(root / "a/task.md", "Renamed", "not-started")

        def comment():
            (root / "a/comments.yaml").write_text("[]")

        def fill():
            _write_task_md(root / "a/empty/task.md", "Filled", "not-started")

        def accept():
            review.parent.mkdir(parents=True)
            review.write_text("{}")

        def change_in_place():
            review.write_text('{"a": 1}')

        def attach():
            (root / "a/attachments/tables").mkdir(parents=True)
            (root / "a/attachments/tables/one.csv").write_text("a\n")

        def configure():
            (root / "config.yaml").write_text("{}")

        def remove():
            shutil.rmtree(root / "a/empty")

        async def events(queue, seconds):
            found = []
            deadline = asyncio.get_running_loop().time() + seconds
            while (left := deadline - asyncio.get_running_loop().time()) > 0:
                try:
                    found.append((await asyncio.wait_for(queue.get(), left)).split("\n")[0].removeprefix("event: "))
                except asyncio.TimeoutError:
                    break
            return found

        async def _test():
            queue: asyncio.Queue[str] = asyncio.Queue()
            _dashboard_state._worktree_clients["wt-a"] = {queue}
            await _dashboard_live._ensure_watcher("wt-a")
            await events(queue, .5)
            for change, path, event in [
                (edit, "a/task.md", "task:a"), (comment, "a/comments.yaml", "task:a"), (fill, "a/empty/task.md", "full-reload"),
                (attach, "a/attachments/tables/one.csv", "artifacts:a"),
                (accept, None, "repro-updated"), (change_in_place, None, "repro-updated"),
                (configure, None, "repro-updated"), (remove, "a/empty/task.md", "full-reload")]:
                change()
                if reported and path:
                    pending.append((watchfiles.Change.modified, str(root / path)))
                assert (await events(queue, 1)).count(event) == 1, change.__name__
            pending.extend((watchfiles.Change.added, str(path)) for path in (  # late
                root, root / "a", root / "a/task.md", review.parent.parent, review, paths.lock_file, paths.run_file("build")))
            assert await events(queue, .5) == []
            await _dashboard_live._stop_watcher("wt-a")

        try:
            asyncio.run(_test())
        finally:
            _reset_worktrees()

    def test_an_opened_file_refreshes_without_a_native_watch(self, tmp_path, monkeypatch):
        """Setting up a native watch can block the event loop, and so every page, for seconds."""
        import watchfiles
        monkeypatch.setattr(watchfiles, "awatch", lambda *a, **k: pytest.fail("native watch"))
        _reset_worktrees()
        self._seed(tmp_path, "wt-a")
        state = _dashboard_state._worktree_cache["wt-a"]
        opened = Path(state.project_root) / "panel.csv"
        opened.write_text("a\n")

        async def _test():
            queue: asyncio.Queue[str] = asyncio.Queue()
            stop = asyncio.Event()
            watch = asyncio.create_task(_dashboard_live._watch_embeds(state, ["panel.csv"], 1, stop, queue))
            first = await asyncio.wait_for(queue.get(), 5)
            opened.write_text("a\n1\n")
            assert await asyncio.wait_for(queue.get(), 5) != first
            stop.set()
            await watch

        try:
            asyncio.run(_test())
        finally:
            _reset_worktrees()

    def test_last_disconnect_stops_watcher(self, tmp_path):
        loop = asyncio.new_event_loop()
        _reset_worktrees()
        self._seed(tmp_path, "wt-a")

        async def _test():
            await _dashboard_live._ensure_watcher("wt-a")
            assert "wt-a" in _dashboard_state._worktree_watchers
            await _dashboard_live._stop_watcher("wt-a")
            # Popped, not left as a zombie entry.
            assert "wt-a" not in _dashboard_state._worktree_watchers

        try:
            loop.run_until_complete(_test())
        finally:
            _reset_worktrees()
            loop.close()

    def test_reconnect_rebuilds_edits_made_while_watcher_stopped(self, tmp_path):
        from starlette.requests import Request

        loop = asyncio.new_event_loop()
        _reset_worktrees()
        self._seed(tmp_path, "wt-a")

        request = Request({
            "type": "http",
            "method": "GET",
            "path": "/events",
            "query_string": b"wt=wt-a",
            "headers": [],
        })

        async def _test():
            await _dashboard_live._ensure_watcher("wt-a")
            await _dashboard_live._stop_watcher("wt-a")

            state = _dashboard_state._worktree_cache["wt-a"]
            _write_task_md(
                state.task_root / "task.md",
                "Root wt-a",
                "not-started",
                objective="edited while disconnected",
            )
            assert state.task_index[""].objective.strip() == "seed"

            response = await _dashboard_live.sse_events(request)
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
            assert "wt-a" not in _dashboard_state._worktree_watchers

        try:
            loop.run_until_complete(_test())
        finally:
            _reset_worktrees()
            loop.close()

    def test_stop_is_bounded_under_repeated_cancellation(self, monkeypatch):
        """A non-finishing watcher is force-cancelled after a cooperative bound."""
        loop = asyncio.new_event_loop()
        _reset_worktrees()
        monkeypatch.setattr(
            _dashboard_live, "WATCHER_STOP_TIMEOUT", 0.03, raising=False
        )
        monkeypatch.setattr(
            _dashboard_live, "WATCHER_CANCEL_TIMEOUT", 0.03, raising=False
        )
        forced_exit_delays = []
        monkeypatch.setattr(
            _dashboard_live,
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
            _dashboard_state._worktree_watchers["wt-a"] = watcher
            _dashboard_state._worktree_stop_events["wt-a"] = stop_event

            stopper = asyncio.create_task(_dashboard_live._stop_watcher("wt-a"))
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
            assert forced_exit_delays == [_dashboard_live.WATCHER_PROCESS_EXIT_TIMEOUT]
            assert not watcher.done(), "cancellation-suppressing watcher unexpectedly ended"
            never_finishes_cooperatively.set()
            await watcher
            assert watcher.done() and not watcher.cancelled()

        try:
            loop.run_until_complete(_test())
        finally:
            _reset_worktrees()
            loop.close()

    def test_late_watcher_completion_disarms_process_exit(self, monkeypatch):
        """A watcher finishing after both bounds cancels its armed watchdog."""
        loop = asyncio.new_event_loop()
        _reset_worktrees()
        monkeypatch.setattr(_dashboard_live, "WATCHER_STOP_TIMEOUT", 0.01)
        monkeypatch.setattr(_dashboard_live, "WATCHER_CANCEL_TIMEOUT", 0.01)
        forced_exits = []
        monkeypatch.setattr(_dashboard_live.os, "_exit", forced_exits.append)
        monkeypatch.setattr(_dashboard_live, "_standalone_process_owner", True)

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

        monkeypatch.setattr(_dashboard_live.threading, "Timer", FakeTimer)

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
            _dashboard_state._worktree_watchers["wt-a"] = watcher
            _dashboard_state._worktree_stop_events["wt-a"] = stop_event

            await _dashboard_live._stop_watcher("wt-a")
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
            _reset_worktrees()
            loop.close()

    def test_embedded_server_thread_cannot_arm_process_exit(self, monkeypatch):
        """An in-process server thread never owns or terminates its host process."""
        import threading

        created = []
        monkeypatch.setattr(_dashboard_live, "_standalone_process_owner", True)
        monkeypatch.setattr(
            _dashboard_live.threading,
            "Timer",
            lambda *args, **kwargs: created.append((args, kwargs)),
        )
        results = []
        thread = threading.Thread(
            target=lambda: results.append(
                _dashboard_live._schedule_forced_process_exit(0.01)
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
        monkeypatch.setattr(_dashboard_live, "_server", object())
        monkeypatch.setattr(
            _dashboard_live.threading,
            "Timer",
            lambda *args, **kwargs: created.append((args, kwargs)),
        )

        monkeypatch.setattr(_dashboard_live, "_standalone_process_owner", False)
        assert _dashboard_live._schedule_forced_process_exit(0.01) is None
        assert created == []

    def test_crashed_watcher_is_respawned(self, tmp_path):
        loop = asyncio.new_event_loop()
        _reset_worktrees()
        self._seed(tmp_path, "wt-a")

        async def _test():
            # A present-but-done() task stands in for a crashed/finished watcher.
            async def _noop():
                return None
            dead = asyncio.create_task(_noop())
            await dead
            assert dead.done()
            _dashboard_state._worktree_watchers["wt-a"] = dead
            # ensure_watcher must treat the done task as absent and respawn.
            await _dashboard_live._ensure_watcher("wt-a")
            fresh = _dashboard_state._worktree_watchers["wt-a"]
            assert fresh is not dead
            assert not fresh.done()
            await _dashboard_live._stop_watcher("wt-a")

        try:
            loop.run_until_complete(_test())
        finally:
            _reset_worktrees()
            loop.close()

    def test_content_edit_under_a_is_scoped_to_a(self, tmp_path):
        """A content edit under worktree A broadcasts a task:<path> event to A's
        clients and nothing to B's."""
        import watchfiles

        loop = asyncio.new_event_loop()
        _reset_worktrees()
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
            _dashboard_state._worktree_cache[wt] = (
                _dashboard_state._build_worktree_state(wt, root)
            )
        _dashboard_render._jinja_env = None

        qa: asyncio.Queue[str] = asyncio.Queue(maxsize=256)
        qb: asyncio.Queue[str] = asyncio.Queue(maxsize=256)
        _dashboard_state._worktree_clients["wt-a"] = {qa}
        _dashboard_state._worktree_clients["wt-b"] = {qb}

        async def _test():
            state_a = _dashboard_state._worktree_cache["wt-a"]
            edited = state_a.task_root / "01-first" / "task.md"
            # A pure content edit (no child-set change) -> task:<path> fragment.
            changes = {(watchfiles.Change.modified, str(edited))}
            await _dashboard_live._rebuild_and_broadcast(state_a, changes)
            # A saw a task-scoped event; B's queue stayed empty.
            assert not qa.empty()
            msg = qa.get_nowait()
            assert "event: task:01-first" in msg
            assert qb.empty()

        try:
            loop.run_until_complete(_test())
        finally:
            _reset_worktrees()
            _dashboard_render._jinja_env = None
            loop.close()

    def test_events_registers_queue_before_ensuring_watcher(self, tmp_path):
        """No event-loss on the init race: the client's queue is in the
        worktree's client set before its watcher can emit.

        We patch ``_ensure_watcher`` to capture whether the queue is already
        registered at the moment the watcher would be ensured.
        """
        from starlette.requests import Request

        loop = asyncio.new_event_loop()
        _reset_worktrees()
        self._seed(tmp_path, "wt-a")
        _dashboard_state._launch_wt_id = "wt-a"

        seen = {}

        async def _spy(wt):
            seen["clients_at_ensure"] = len(_dashboard_state._worktree_clients.get(wt, set()))

        def _req() -> Request:
            return Request({
                "type": "http", "method": "GET", "path": "/events",
                "query_string": b"wt=wt-a", "headers": [],
            })

        async def _test():
            with patch.object(_dashboard_live, "_ensure_watcher", _spy):
                gen = _dashboard_live.sse_events(_req())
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
            _reset_worktrees()
            loop.close()


class TestIdleShutdown:
    """Unit tests for the idle-shutdown mechanism (task 01).

    Tests drive the pure decision function and the monitor coroutine with
    sub-second timeouts so no test sleeps for real wall-clock seconds.
    """

    # ------------------------------------------------------------------
    # _should_idle_exit — pure function, no side effects
    # ------------------------------------------------------------------

    def test_should_not_exit_when_connections_present(self):
        assert _dashboard_live._should_idle_exit(3, 999.0, 5.0) is False

    def test_should_not_exit_before_timeout(self):
        assert _dashboard_live._should_idle_exit(0, 4.9, 5.0) is False

    def test_should_exit_exactly_at_timeout(self):
        assert _dashboard_live._should_idle_exit(0, 5.0, 5.0) is True

    def test_should_exit_after_timeout(self):
        assert _dashboard_live._should_idle_exit(0, 10.0, 5.0) is True

    # ------------------------------------------------------------------
    # _open_connection_count — reads _worktree_clients
    # ------------------------------------------------------------------

    def test_connection_count_empty(self):
        saved = _dashboard_state._worktree_clients.copy()
        _dashboard_state._worktree_clients.clear()
        try:
            assert _dashboard_live._open_connection_count() == 0
        finally:
            _dashboard_state._worktree_clients.clear()
            _dashboard_state._worktree_clients.update(saved)

    def test_connection_count_with_clients(self):
        import asyncio

        saved = _dashboard_state._worktree_clients.copy()
        _dashboard_state._worktree_clients.clear()
        try:
            q1: asyncio.Queue[str] = asyncio.Queue()
            q2: asyncio.Queue[str] = asyncio.Queue()
            q3: asyncio.Queue[str] = asyncio.Queue()
            _dashboard_state._worktree_clients["wt-a"] = {q1, q2}
            _dashboard_state._worktree_clients["wt-b"] = {q3}
            assert _dashboard_live._open_connection_count() == 3
        finally:
            _dashboard_state._worktree_clients.clear()
            _dashboard_state._worktree_clients.update(saved)

    # ------------------------------------------------------------------
    # _idle_monitor coroutine — driven with sub-second timeout
    # ------------------------------------------------------------------

    def test_monitor_exits_when_no_clients(self):
        """Monitor sets should_exit after idle timeout with zero connections."""
        import asyncio

        class FakeServer:
            should_exit = False

        saved_clients = _dashboard_state._worktree_clients.copy()
        saved_server = _dashboard_live._server
        _dashboard_state._worktree_clients.clear()

        fake = FakeServer()
        _dashboard_live._server = fake  # type: ignore[assignment]
        try:
            asyncio.run(_dashboard_live._idle_monitor(timeout=0.05, poll=0.01))
        finally:
            _dashboard_live._server = saved_server
            _dashboard_state._worktree_clients.clear()
            _dashboard_state._worktree_clients.update(saved_clients)

        assert fake.should_exit is True

    def test_monitor_does_not_exit_while_clients_present(self):
        """Monitor resets its timer while connections are open and does not fire."""
        import asyncio

        class FakeServer:
            should_exit = False

        saved_clients = _dashboard_state._worktree_clients.copy()
        saved_server = _dashboard_live._server

        q: asyncio.Queue[str] = asyncio.Queue()
        _dashboard_state._worktree_clients.clear()
        _dashboard_state._worktree_clients["wt-a"] = {q}

        fake = FakeServer()
        _dashboard_live._server = fake  # type: ignore[assignment]

        async def _run():
            task = asyncio.create_task(
                _dashboard_live._idle_monitor(timeout=0.05, poll=0.01)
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
            _dashboard_live._server = saved_server
            _dashboard_state._worktree_clients.clear()
            _dashboard_state._worktree_clients.update(saved_clients)

    def test_the_server_waits_for_a_running_build(self, tmp_path, monkeypatch):
        """With no page open, the idle clock starts only when the build ends."""
        import asyncio
        from types import SimpleNamespace
        from _repro_store import ensure_state_dir, mutation_lock, runner_paths

        fake = SimpleNamespace(should_exit=False)
        state = SimpleNamespace(project_root=tmp_path, task_root=tmp_path / "superRA")
        paths = runner_paths(tmp_path, state.task_root)
        ensure_state_dir(paths)
        monkeypatch.setattr(_dashboard_live, "_server", fake)
        monkeypatch.setattr(_dashboard_state, "_worktree_clients", {})
        monkeypatch.setattr(_dashboard_state, "_worktree_cache", {"wt-a": state})

        async def scenario():
            with mutation_lock(paths):
                task = asyncio.create_task(_dashboard_live._idle_monitor(timeout=0.05, poll=0.01))
                await asyncio.sleep(0.3)
                assert not fake.should_exit and not task.done()
            await asyncio.wait_for(task, 5)
        asyncio.run(scenario())
        assert fake.should_exit
        assert _dashboard_live.IDLE_TIMEOUT >= 9 * 3600

    def test_monitor_exits_after_last_client_leaves(self):
        """Timer starts (or restarts) once the last client disconnects."""
        import asyncio

        class FakeServer:
            should_exit = False

        saved_clients = _dashboard_state._worktree_clients.copy()
        saved_server = _dashboard_live._server

        q: asyncio.Queue[str] = asyncio.Queue()
        _dashboard_state._worktree_clients.clear()
        _dashboard_state._worktree_clients["wt-a"] = {q}

        fake = FakeServer()
        _dashboard_live._server = fake  # type: ignore[assignment]

        async def _run():
            task = asyncio.create_task(
                _dashboard_live._idle_monitor(timeout=0.05, poll=0.01)
            )
            # Remove the client mid-run; monitor should now count down.
            await asyncio.sleep(0.02)
            _dashboard_state._worktree_clients.clear()
            # Wait for idle window to complete.
            await asyncio.sleep(0.12)
            await task  # monitor coroutine should have returned normally

        try:
            asyncio.run(_run())
        finally:
            _dashboard_live._server = saved_server
            _dashboard_state._worktree_clients.clear()
            _dashboard_state._worktree_clients.update(saved_clients)

        assert fake.should_exit is True


class TestIdleShutdownLifespan:
    """Drive the real serve()/lifespan/SSE path with a sub-second idle timeout.

    These lock in the linchpin behavior the task-01 unit tests verify in
    isolation: the actual ``uvicorn.Server`` self-exits while idle, stays up
    while a client is connected, and the periodic heartbeat prunes a dead SSE
    connection from the open-connection count.
    """

    def test_server_self_exits_when_idle(self, tmp_path):
        """A real serve() with a sub-second IDLE_TIMEOUT and no clients exits."""
        pytest.importorskip("uvicorn")
        import threading

        task_root = _serve_tree(tmp_path)
        _dashboard_state.TASK_ROOT = task_root
        port = _free_port()

        saved_timeout = _dashboard_live.IDLE_TIMEOUT
        saved_hb = _dashboard_live.HEARTBEAT_INTERVAL
        _dashboard_live.IDLE_TIMEOUT = 0.3
        _dashboard_live.HEARTBEAT_INTERVAL = 0.1
        t = threading.Thread(target=plan_dashboard.serve, args=(port,), daemon=True)
        try:
            t.start()
            # Server must come up, then self-exit within the idle window.
            assert _dashboard_launch._wait_for_bind(port, timeout=5.0)
            t.join(timeout=5.0)
            assert not t.is_alive(), "server did not self-exit while idle"
            assert not _dashboard_launch._port_serving(port)
        finally:
            _dashboard_live.IDLE_TIMEOUT = saved_timeout
            _dashboard_live.HEARTBEAT_INTERVAL = saved_hb
            if _dashboard_live._server is not None:
                _dashboard_live._server.should_exit = True
            t.join(timeout=5.0)

    def test_server_stays_up_while_client_connected(self, tmp_path):
        """An open /events client holds the server past several idle windows."""
        pytest.importorskip("uvicorn")
        pytest.importorskip("httpx")
        import threading

        import httpx

        task_root = _serve_tree(tmp_path)
        _dashboard_state.TASK_ROOT = task_root
        port = _free_port()
        url = f"http://localhost:{port}"

        saved_timeout = _dashboard_live.IDLE_TIMEOUT
        saved_hb = _dashboard_live.HEARTBEAT_INTERVAL
        _dashboard_live.IDLE_TIMEOUT = 0.3
        _dashboard_live.HEARTBEAT_INTERVAL = 0.1
        t = threading.Thread(target=plan_dashboard.serve, args=(port,), daemon=True)
        try:
            t.start()
            assert _dashboard_launch._wait_for_bind(port, timeout=5.0)

            # Hold an SSE connection open across multiple idle windows.
            with httpx.Client(timeout=5.0) as client:
                with client.stream("GET", f"{url}/events") as resp:
                    assert resp.status_code == 200
                    it = resp.iter_lines()
                    next(it)  # initial heartbeat — connection established
                    time.sleep(1.0)  # >3 idle windows
                    assert t.is_alive(), "server exited while a client was connected"
                    assert _dashboard_launch._port_serving(port)

            # Client gone — server now self-exits within an idle window.
            t.join(timeout=5.0)
            assert not t.is_alive(), "server did not exit after client left"
        finally:
            _dashboard_live.IDLE_TIMEOUT = saved_timeout
            _dashboard_live.HEARTBEAT_INTERVAL = saved_hb
            if _dashboard_live._server is not None:
                _dashboard_live._server.should_exit = True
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

        task_root = _serve_tree(tmp_path)
        _dashboard_state.TASK_ROOT = task_root
        port = _free_port()
        url = f"http://localhost:{port}"

        saved_timeout = _dashboard_live.IDLE_TIMEOUT
        saved_hb = _dashboard_live.HEARTBEAT_INTERVAL
        # Keep the server alive long enough to observe the prune, but use a tiny
        # heartbeat so the dead-connection write happens quickly.
        _dashboard_live.IDLE_TIMEOUT = 5.0
        _dashboard_live.HEARTBEAT_INTERVAL = 0.1
        t = threading.Thread(target=plan_dashboard.serve, args=(port,), daemon=True)
        try:
            t.start()
            assert _dashboard_launch._wait_for_bind(port, timeout=5.0)

            client = httpx.Client(timeout=5.0)
            stream_cm = client.stream("GET", f"{url}/events")
            resp = stream_cm.__enter__()
            assert resp.status_code == 200
            # Keep the iterator alive until the explicit disconnect below.
            lines = resp.iter_lines()
            next(lines)

            # The connection is registered server-side.
            deadline = time.monotonic() + 3.0
            while _dashboard_live._open_connection_count() == 0 and time.monotonic() < deadline:
                time.sleep(0.05)
            assert _dashboard_live._open_connection_count() >= 1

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
            while _dashboard_live._open_connection_count() > 0 and time.monotonic() < deadline:
                time.sleep(0.05)
            assert _dashboard_live._open_connection_count() == 0, (
                "dead connection was not pruned from the count"
            )
        finally:
            _dashboard_live.IDLE_TIMEOUT = saved_timeout
            _dashboard_live.HEARTBEAT_INTERVAL = saved_hb
            if _dashboard_live._server is not None:
                _dashboard_live._server.should_exit = True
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

        task_root = _serve_tree(tmp_path)
        runner = tmp_path / "detached_dashboard_runner.py"
        runner.write_text(textwrap.dedent(f'''\
            import asyncio, runpy, sys
            from pathlib import Path

            sys.path.insert(0, {str(SCRIPTS_DIR)!r})
            import _dashboard_live as live

            task_root, port, marker = sys.argv[1], sys.argv[2], Path(sys.argv[3])
            original_watch = live._watch_worktree

            async def delayed_finish(*args):
                await original_watch(*args)
                marker.write_text("native watcher closed", encoding="utf-8")
                while True:
                    try:
                        await asyncio.Event().wait()
                    except asyncio.CancelledError:
                        # Each later cancel comes here too, and the process may end during it.
                        whole = marker.with_suffix(".part")
                        whole.write_text("native watcher closed\\nhard cancel suppressed", encoding="utf-8")
                        whole.replace(marker)

            live._watch_worktree = delayed_finish
            live.IDLE_TIMEOUT = 0.3
            live.HEARTBEAT_INTERVAL = 0.05
            # Long enough for a slow machine to close the native watcher first.
            live.WATCHER_STOP_TIMEOUT = 1.0
            live.WATCHER_CANCEL_TIMEOUT = 0.1
            live.WATCHER_PROCESS_EXIT_TIMEOUT = 0.1
            script = {str(SCRIPTS_DIR / "plan_dashboard.py")!r}
            sys.argv = [script, "serve", "--foreground", "--root", task_root, "--port", port, "--no-open"]
            runpy.run_path(script, run_name="__main__")
        '''), encoding="utf-8")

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
            port = _free_port()
            marker = tmp_path / f"native-closed-{cycle}"
            log_path = tmp_path / f"detached-{cycle}.log"
            with log_path.open("wb") as log:
                process = subprocess.Popen(
                    [
                        sys.executable,
                        str(runner),
                        str(task_root),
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
                assert _dashboard_launch._wait_for_bind(port, timeout=5.0)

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
                assert not _dashboard_launch._port_serving(port)
                assert not _dashboard_launch._pid_alive(process.pid)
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

    def test_slow_export_does_not_block_heartbeat_or_concurrent_request(
        self, tmp_path, monkeypatch
    ):
        pytest.importorskip("uvicorn")
        pytest.importorskip("httpx")
        import threading

        import httpx

        task_root = _serve_tree(tmp_path)
        _dashboard_state.TASK_ROOT = task_root
        port = _free_port()
        url = f"http://localhost:{port}"

        # Inject an artificial delay into /export's blocking core (a real OS
        # sleep — blocking the worker thread, not the event loop).
        real_render = _dashboard_export.render_standalone_html

        def _slow_render(*args, **kwargs):
            time.sleep(1.5)
            return real_render(*args, **kwargs)

        monkeypatch.setattr(_dashboard_export, "render_standalone_html", _slow_render)

        saved_hb = _dashboard_live.HEARTBEAT_INTERVAL
        _dashboard_live.HEARTBEAT_INTERVAL = 0.2
        t = threading.Thread(target=plan_dashboard.serve, args=(port,), daemon=True)
        try:
            t.start()
            assert _dashboard_launch._wait_for_bind(port, timeout=5.0)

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
            _dashboard_live.HEARTBEAT_INTERVAL = saved_hb
            if _dashboard_live._server is not None:
                _dashboard_live._server.should_exit = True
            t.join(timeout=5.0)
