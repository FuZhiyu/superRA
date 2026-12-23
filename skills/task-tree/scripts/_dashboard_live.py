"""Live updates: the event stream, the file watchers behind it, and idle shutdown."""

from __future__ import annotations

import asyncio
import json
import os
import stat
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import AsyncGenerator

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response, StreamingResponse

import _dashboard_access
import _dashboard_files
import _dashboard_render
import _dashboard_repro
import _dashboard_state
from _dashboard_state import WorktreeState
import _artifacts as artifacts
import _config
import _online_only
from _repro import CONFIG_FILENAME, reproduction_sources
from _repro_layout import LOCAL_DIRNAME, REPRO_DIRNAME, ROOT_STATE_DIRNAME, RUNS_DIRNAME
from _repro_store import lock_holder, runner_paths
from _task_io import ATTACHMENTS_DIRNAME

router = APIRouter()

# Default idle timeout: exit after this many continuous seconds with zero open
# SSE connections.  Tests inject a sub-second value either by passing ``timeout``
# straight to ``_idle_monitor`` or by setting ``IDLE_TIMEOUT`` before launch (it is
# read by ``lifespan`` when it creates the monitor task).
IDLE_TIMEOUT: float = 12 * 3600.0  # a working day away from the page

# How often an open page's task files and declared files are checked, and how soon a declared file that
# keeps changing may refresh the page again. Neither the checks nor those refreshes may take more than
# this share of the time, so very many files are checked less often, and a large file that keeps
# growing is hashed less often.
FILE_CHECK_INTERVAL: float = 1.5  # seconds
FILE_REPEAT_INTERVAL: float = 5.0  # seconds
FILE_CHECK_SHARE = 0.1

# Heartbeat interval for periodic SSE keep-alive messages.  Must be well under
# IDLE_TIMEOUT so dead connections are pruned before they hold the server open.
HEARTBEAT_INTERVAL: float = 20.0  # seconds

# Cooperative watchfiles shutdown normally completes promptly after its stop
# event is set.  Bound that grace period so a stuck native watcher cannot hold
# Uvicorn's ASGI response/lifespan shutdown open forever; after this interval
# _stop_watcher falls back to task cancellation.
WATCHER_STOP_TIMEOUT: float = 2.0
WATCHER_CANCEL_TIMEOUT: float = 0.5
WATCHER_PROCESS_EXIT_TIMEOUT: float = 0.5

# Handle to the running uvicorn.Server instance so the idle monitor can request
# shutdown by setting server.should_exit = True.  Set in serve().
_server: "uvicorn.Server | None" = None  # type: ignore[name-defined]

# Whether this process exists only to serve the dashboard. plan_dashboard.py sets it.
_standalone_process_owner = False


# ---------------------------------------------------------------------------
# Watcher rebuild-and-render-fragment hook (per-worktree)
# ---------------------------------------------------------------------------
# The watcher rebuilds/evicts a worktree's WorktreeState and renders the
# broadcast fragments from that state, not from module globals.


def _is_lock(path: Path, lock_file: Path) -> bool:
    """Whether a watched change is the committed lock, however the watcher spells the project root."""
    return path.name == lock_file.name and path.parent.name == lock_file.parent.name


def _is_run_record(path: Path) -> bool:
    """Whether a watched change is a step's run record, which every run writes when it starts and when it ends."""
    return path.suffix == ".json" and path.parent.name == RUNS_DIRNAME


async def _rebuild_and_broadcast(state: WorktreeState, changes) -> None:
    """Apply one ``watchfiles`` change set to *state* and broadcast the
    ``full-reload``, ``summary-updated`` and ``task:<path>`` events it causes.
    """
    structural = False
    changed_paths: set[str] = set()
    artifact_changed_paths: set[str] = set()
    repro_lock_changed = False
    repro_graph_changed = False
    _dashboard_repro._invalidate_repro_status(state.wt_id)
    lock_file = runner_paths(Path(state.project_root), state.task_root).lock_file

    for change, file_path_str in changes:
        fp = Path(file_path_str)
        name = fp.name

        # A build rewrote the committed lock, an acceptance record changed, or a
        # run started or ended, so step freshness moved.
        if _is_lock(fp, lock_file) or REPRO_DIRNAME in fp.parts or ROOT_STATE_DIRNAME in fp.parts:
            repro_lock_changed = True
            continue

        # The project's reproduction config (variables, runners, env deps)
        # shapes every step, so an edit moves the whole graph.
        if name == CONFIG_FILENAME and fp in _config.config_paths(state.task_root):
            repro_graph_changed = True
            continue

        artifact_owner = artifacts.artifact_owner_for_change(
            state.task_root, state.task_index, fp
        )
        if artifact_owner is not None:
            artifact_changed_paths.add(artifact_owner)
            continue

        # Linux watches a new folder only after reporting it, so a task.md
        # written at once inside gets no event of its own.
        if change == 1 and fp.is_dir():  # watchfiles.Change.added
            for task_md in fp.rglob("task.md"):
                try:
                    rel = task_md.parent.relative_to(state.task_root)
                except ValueError:
                    break
                if "attachments" not in rel.parts and ("" if rel == Path() else rel.as_posix()) not in state.task_index:
                    structural = True
                    break
            continue

        if name not in ("task.md", "comments.yaml"):
            continue

        task_dir = fp.parent
        try:
            rel = task_dir.relative_to(state.task_root)
            task_path = str(rel) if str(rel) != "." else ""
        except ValueError:
            continue

        # Editors often save by renaming a new file over the old one. The
        # final membership, not the sequence of file events, defines the tree.
        known = task_path in state.task_index
        if name == "task.md" and known != fp.is_file():
            structural = True
        elif known:
            changed_paths.add(task_path)

    if not structural:
        for task_path in changed_paths:
            # Snapshot declarations before the reparse, including the last
            # fence a deletion may remove. Prose edits need no graph refetch.
            previous = _dashboard_state._find_task(state, task_path)
            before = reproduction_sources(previous.body) if previous else []
            dependency_before = (previous.title, previous.status, tuple(previous.depends_on), previous.parse_error) if previous else None
            updated, children_changed = _dashboard_state.rebuild_state_task(state, task_path)
            dependency_after = (updated.title, updated.status, tuple(updated.depends_on), updated.parse_error) if updated else None
            after = reproduction_sources(updated.body) if updated else []
            if before != after or dependency_before != dependency_after:
                repro_graph_changed = True
            if children_changed:
                structural = True
                break
            if updated is not None and state.root_task is not None:
                fragment = await asyncio.to_thread(_dashboard_render._render_nav_node, updated)
                await _dashboard_state._broadcast(f"task:{task_path}", fragment, state.wt_id)

    if structural:
        fresh = await asyncio.to_thread(_dashboard_state._build_worktree_state, state.wt_id, state.task_root)
        rebuild_worktree_state(state.wt_id, fresh)
        await _dashboard_state._broadcast("full-reload", "{}", state.wt_id)

    if (structural or changed_paths) and state.root_task is not None:
        await _dashboard_state._broadcast("summary-updated", _dashboard_render._render_summary(state.root_task), state.wt_id)

    # full-reload already requests both graph and status.
    if not structural and (repro_lock_changed or repro_graph_changed):
        await _dashboard_state._broadcast("repro-updated", "{}", state.wt_id)

    # Companion changes never rebuild the task tree or active card. Emit one
    # bounded, current manifest for each owner so a Files view can refresh only
    # that task while hash/navigation/fold/scroll/worktree state stays untouched.
    for task_path in sorted(artifact_changed_paths):
        owner = _dashboard_state._find_task(state, task_path)
        if owner is None:
            continue
        manifest = await asyncio.to_thread(
            artifacts.build_manifest, state.task_root, owner
        )
        await _dashboard_state._broadcast(
            f"artifacts:{task_path}",
            json.dumps(manifest, separators=(",", ":")),
            state.wt_id,
        )


def rebuild_worktree_state(wt_id: str, refreshed: WorktreeState | None = None) -> WorktreeState | None:
    """Refresh the cached state of *wt_id* in place and return it, or ``None``
    when it is no longer cached. *refreshed* is a walk the caller already made.
    """
    existing = _dashboard_state._worktree_cache.get(wt_id)
    if existing is None:
        return None
    if refreshed is None:
        refreshed = _dashboard_state._build_worktree_state(wt_id, existing.task_root)
    # Refresh in place so any handler/watcher holding the same object sees it.
    existing.root_task = refreshed.root_task
    existing.task_index = refreshed.task_index
    existing.project_root = refreshed.project_root
    existing.invalidate_tree()
    _dashboard_repro._invalidate_repro_status(wt_id)
    return existing


# ---------------------------------------------------------------------------
# Filesystem watcher (watchfiles + debounce)
# ---------------------------------------------------------------------------


def _signature(path: Path | str) -> tuple | None:
    try:
        info = os.stat(path)
    except OSError:
        return None
    return (info.st_ino, info.st_mtime_ns, info.st_size)


def _tree_marks(state: WorktreeState) -> dict[str, tuple]:
    """When each task file, comment file, attachment, acceptance record and the project settings last changed. Opens no file."""
    root = str(state.task_root)
    files = [f"{root}/{CONFIG_FILENAME}",
             *map(str, runner_paths(Path(state.project_root), state.task_root).acceptance_dir.glob("*.json"))]
    folders = [(root, False)]
    while folders:  # a listing tells folders from files, which `iter_task_markdown_files` asks about one by one
        folder, attached = folders.pop()
        if attached and _online_only.path_online_only(folder):
            continue  # listing it would download it
        try:
            with os.scandir(folder) as listing:
                entries = {entry.name: entry for entry in listing}
        except OSError:
            continue
        if not attached and folder != root and "task.md" not in entries:
            continue
        inside = {name for name, entry in entries.items() if entry.is_dir(follow_symlinks=False)}
        files += [entries[name].path for name in (entries.keys() - inside if attached else ("task.md", "comments.yaml")) if name in entries]
        folders += [(entries[name].path, attached or name == ATTACHMENTS_DIRNAME) for name in inside]
    return {path: mark for path in files if (mark := _signature(path))}


def _check_files(state: WorktreeState) -> tuple[list, dict, float]:
    """The declared files that changed, the marks of the task tree, and the processor seconds both took."""
    changed, took = _dashboard_repro._changed_files(state)
    started = time.thread_time()
    marks = _tree_marks(state)
    return changed, marks, took + time.thread_time() - started


async def _watch_worktree(wt: str, stop_event: asyncio.Event, marks: dict[str, tuple]) -> None:
    """Watch worktree *wt* and broadcast its changes until *stop_event* is set.

    *marks* are those of the tree that the clients have. The system can leave a change
    unreported, so a regular check compares them with the files.

    Stop it through the event. ``task.cancel()`` skips watchfiles'
    ``RustNotify.__exit__``, and the orphaned native watch keeps the event loop's
    kqueue readable, spinning it at full CPU.
    """
    import watchfiles

    state = _dashboard_state._worktree_cache.get(wt)
    if state is None:
        return

    # A build changes the committed lock and the run records of its steps; one
    # that fails, is stopped, or reproduces the same results changes only the
    # latter. A project that keeps its records at its root has both outside the
    # watched task root, so each is watched on its own once it exists. A watch
    # set is fixed for the life of an ``awatch``, and a build replaces the lock
    # by rename, which a watch on the old file may not see again, so both cases
    # re-enter. Closing a watch drops a write that lands before the next one
    # opens, so every tick also compares both with what the last refresh read.
    # The mark of the last run is compared too, for a run that executed no step.
    # The tick detects edits to the user config too, without watching unrelated
    # home files.
    def _records() -> tuple[Path, ...]:
        paths = runner_paths(Path(state.project_root), state.task_root)  # `repro migrate` moves them
        return paths.lock_file, paths.runs_dir, paths.last_run_file

    def _apart() -> list[Path]:
        return [path for path in _records() if path.exists() and not path.is_relative_to(state.task_root)]

    default_filter = watchfiles.DefaultFilter()
    local_state = f"{os.sep}{REPRO_DIRNAME}{os.sep}{LOCAL_DIRNAME}{os.sep}"

    def _watch_filter(change, path: str) -> bool:
        """Of this machine's reproduction state, only the run records: a status check rewrites the rest."""
        return (local_state not in path + os.sep or _is_run_record(Path(path))) and default_filter(change, path)

    user_config = _config.user_config_path()
    user_signature = _signature(user_config)
    seen = tuple(map(_signature, _records()))
    # A declared file can lie anywhere, so its size and time are compared with what the last status
    # read found. Each file counts by itself: a change refreshes the page at once, unless that file did
    # so less than the repeat interval ago; `announced` holds when.
    announced: dict[tuple[str, bool], float] = {}
    reported: dict[str, tuple | None] = {}  # what the system reported since the last check, as it was then
    next_check = 0.0
    while not stop_event.is_set():
        lock_file, apart, rearm = _records()[0], _apart(), False
        watcher = watchfiles.awatch(
            state.task_root, *apart, stop_event=stop_event, watch_filter=_watch_filter,
            yield_on_timeout=True, rust_timeout=1000,
        )
        try:
            async for changes in watcher:
                now_at = {path: _signature(path) for _, path in changes}
                changes = {(kind, path) for kind, path in changes  # a late report can name what the clients already have
                           if reported.get(path, marks.get(path, False)) != now_at[path]}
                reported.update(now_at)
                now = tuple(map(_signature, _records()))
                if now != seen:
                    changes = set(changes) | {(watchfiles.Change.modified, str(lock_file))}
                    rearm = _apart() != apart or lock_file in apart and now[0] != seen[0]
                    seen = now
                current = _signature(user_config)
                if current != user_signature:
                    user_signature = current
                    changes = set(changes) | {(watchfiles.Change.modified, str(user_config))}
                if (started := time.monotonic()) >= next_check:
                    changed, found, took = await asyncio.to_thread(_check_files, state)
                    missed = [path for path in marks.keys() | found.keys() if reported.get(path, marks.get(path)) != found.get(path)]
                    changes = set(changes) | {(watchfiles.Change.modified, path) for path in missed
                                              if _watch_filter(watchfiles.Change.modified, path)}
                    marks, reported = found, {}
                    next_check = started + max(FILE_CHECK_INTERVAL, took / FILE_CHECK_SHARE)
                    repeat = max(FILE_REPEAT_INTERVAL, state.status_seconds / FILE_CHECK_SHARE)
                    if any(key not in announced or started - announced[key] >= repeat for key in changed):
                        announced.update(dict.fromkeys(changed, started))
                        changes = set(changes) | {(watchfiles.Change.modified, str(lock_file))}
                if changes:
                    await _rebuild_and_broadcast(state, changes)
                if rearm:
                    break
        finally:
            # Close the generator explicitly: breaking out of the `async for`
            # only suspends it, and leaving it to the garbage collector is what
            # orphans the native fsevents thread (see this function's docstring).
            await watcher.aclose()
        if not rearm:
            return


# ---------------------------------------------------------------------------
# Per-worktree watcher lifecycle
# ---------------------------------------------------------------------------
# A watcher for a worktree runs only while that worktree has at least one
# connected client.  ``_ensure_watcher`` is called by ``/events`` after the new
# client's queue is registered (so no early change event is lost to a
# watcher-init race, including the refresh a changed tree emits below);
# ``_stop_watcher`` is called when the last client leaves.  Both run under that
# worktree's ``_worktree_locks`` entry so a concurrent connect and disconnect
# cannot spawn a duplicate watcher or tear a live one down.


async def _ensure_watcher(wt: str) -> None:
    """Start the watcher for *wt* unless one is running.

    A finished or crashed watcher counts as absent. Before each start the tree is
    walked again, since ``awatch`` reports only later changes; registered clients are
    told to reload only when that walk differs from the cached tree.
    """
    async with _dashboard_state._worktree_lock(wt):
        existing = _dashboard_state._worktree_watchers.get(wt)
        if existing is not None and not existing.done():
            return
        state = _dashboard_state._worktree_cache.get(wt)
        marks = await asyncio.to_thread(_tree_marks, state) if state is not None else {}  # before the walk, so no edit falls between
        fresh = await asyncio.to_thread(_dashboard_state._build_worktree_state, wt, state.task_root) if state is not None else None
        changed = fresh is not None and _tree_snapshot(fresh) != _tree_snapshot(state)
        if changed:
            rebuild_worktree_state(wt, fresh)
        # Fresh stop event per spawn: a respawn after a crashed/finished watcher
        # must start with an unset event so the new watch loop is not torn down
        # by a stale signal from the prior generation.
        stop_event = asyncio.Event()
        _dashboard_state._worktree_stop_events[wt] = stop_event
        _dashboard_state._worktree_watchers[wt] = asyncio.create_task(_watch_worktree(wt, stop_event, marks))
        if changed:
            await _dashboard_state._broadcast("full-reload", "{}", wt)


def _tree_snapshot(state: WorktreeState | None) -> tuple:
    """Everything a page renders from *state*'s tree, comparable across rebuilds.

    Children compare as a set, because building the reproduction graph reorders
    them in place.
    """
    if state is None:
        return ()
    return tuple(
        (path, t.title, t.status, tuple(t.depends_on), t.body, t.parse_error,
         tuple(sorted(c.path for c in t.children)))
        for path, t in sorted(state.task_index.items())
    )


def _is_benign_awatch_teardown_race(exc: BaseException) -> bool:
    """True for one error watchfiles raises while its watch is torn down.

    Stopping ``awatch`` as its awaiting context unwinds can raise
    ``UnboundLocalError: ... 'raw_changes'``. The native watch is already closed by
    then, so that error alone is safe to swallow.
    """
    return isinstance(exc, UnboundLocalError) and "raw_changes" in str(exc)


def _schedule_forced_process_exit(delay: float) -> threading.Timer | None:
    """Exit the process after a delay, for a watcher that would not stop.

    The delay lets the current response and the lifespan finish first. Only the
    foreground CLI owns its process: a direct ``serve()`` call, an embedded ASGI
    host, or a server off the main thread arms nothing.
    """
    if (
        not _standalone_process_owner
        or threading.current_thread() is not threading.main_thread()
    ):
        return None

    timer = threading.Timer(delay, os._exit, args=(0,))
    timer.daemon = True
    timer.start()
    return timer


async def _stop_watcher(wt: str) -> None:
    """Stop and remove the watcher for *wt*: its last client left, or shutdown.

    Sets the stop event and waits a bounded time, then cancels and waits once more,
    then schedules a forced process exit. A watcher crash is re-raised; only the
    benign teardown error (`_is_benign_awatch_teardown_race`) is swallowed.
    """
    async with _dashboard_state._worktree_lock(wt):
        task = _dashboard_state._worktree_watchers.pop(wt, None)
        stop_event = _dashboard_state._worktree_stop_events.pop(wt, None)
    await _finish_watcher(task, stop_event)


async def _finish_watcher(task: asyncio.Task | None, stop_event: asyncio.Event | None) -> None:
    if task is not None:
        if stop_event is not None:
            stop_event.set()

        # Give awatch a bounded cooperative grace period.  Disconnect and
        # graceful-shutdown cancellation belongs to the ASGI caller, so consume
        # repeated cancellation here without forwarding it to the watcher, then
        # propagate it after teardown.  If the stop event does not finish the
        # watcher in time, hard cancellation is the bounded fallback that lets
        # Uvicorn complete instead of waiting forever.
        caller_cancelled = False
        loop = asyncio.get_running_loop()
        deadline = loop.time() + WATCHER_STOP_TIMEOUT
        while not task.done() and loop.time() < deadline:
            remaining = deadline - loop.time()
            try:
                done, _ = await asyncio.wait({task}, timeout=remaining)
            except asyncio.CancelledError:
                caller_cancelled = True
                continue
            if done:
                break

        if not task.done():
            task.cancel()

        cancel_deadline = loop.time() + WATCHER_CANCEL_TIMEOUT
        while not task.done() and loop.time() < cancel_deadline:
            remaining = cancel_deadline - loop.time()
            try:
                done, _ = await asyncio.wait({task}, timeout=remaining)
            except asyncio.CancelledError:
                caller_cancelled = True
                continue
            if done:
                break

        if not task.done():
            # _watch_worktree does not suppress CancelledError, so real awatch
            # normally completes above.  A cancellation-suppressing replacement
            # cannot be killed by asyncio; schedule a process watchdog so it
            # cannot strand this auxiliary dashboard during loop shutdown.
            watchdog = _schedule_forced_process_exit(WATCHER_PROCESS_EXIT_TIMEOUT)

            def _observe_late_completion(done_task: asyncio.Task) -> None:
                if watchdog is not None:
                    watchdog.cancel()
                try:
                    done_task.result()
                except asyncio.CancelledError:
                    pass
                except BaseException as exc:  # noqa: BLE001 - report to loop
                    loop.call_exception_handler(
                        {
                            "message": "watcher failed after teardown timeout",
                            "exception": exc,
                            "task": done_task,
                        }
                    )

            task.add_done_callback(_observe_late_completion)
            if caller_cancelled:
                raise asyncio.CancelledError
            return

        try:
            task.result()
        except asyncio.CancelledError:
            # Intentional timeout fallback or event-loop shutdown.
            pass
        except BaseExceptionGroup as eg:
            _, rest = eg.split(_is_benign_awatch_teardown_race)
            if rest is not None:
                raise rest
        except BaseException as exc:  # noqa: BLE001 - re-raised unless benign
            if not _is_benign_awatch_teardown_race(exc):
                raise

        if caller_cancelled:
            raise asyncio.CancelledError


# ---------------------------------------------------------------------------
# Idle-shutdown monitor
# ---------------------------------------------------------------------------


def _open_connection_count() -> int:
    """Return the total number of live SSE connections across all worktrees."""
    return sum(len(s) for s in _dashboard_state._worktree_clients.values())


def _should_idle_exit(open_count: int, idle_seconds: float, timeout: float) -> bool:
    """Whether the server has been idle long enough to shut down."""
    return timeout > 0 and open_count == 0 and idle_seconds >= timeout


def _build_running() -> bool:
    """Whether a build or an acceptance holds the lock of any worktree this server has shown."""
    return any(lock_holder(runner_paths(Path(state.project_root), state.task_root)) is not None
               for state in list(_dashboard_state._worktree_cache.values()))


async def _idle_monitor(timeout: float = IDLE_TIMEOUT, poll: float = 1.0) -> None:
    """Request server shutdown after *timeout* seconds with no open SSE connection
    in any worktree and no build running, checking every *poll* seconds.
    """
    idle_elapsed: float = 0.0
    while True:
        await asyncio.sleep(poll)
        count = _open_connection_count()
        if count > 0:
            idle_elapsed = 0.0
        else:
            idle_elapsed += poll
        if _should_idle_exit(count, idle_elapsed, timeout):
            if await asyncio.to_thread(_build_running):
                idle_elapsed = 0.0
                continue
            if _server is not None:
                _server.should_exit = True
            return


# --- Route: GET /events (SSE) ---------------------------------------------


@router.get("/events")
async def sse_events(request: Request):
    """Live updates for the worktree ``?wt=`` names.

    The client is registered before the watcher starts, so it misses no change, and
    its worktree's watcher stops when the last client leaves.
    """
    state = await _dashboard_state.resolve_worktree(request)
    wt = state.wt_id
    remote = request.scope.get("superra.remote")

    async def event_generator() -> AsyncGenerator[str, None]:
        queue: asyncio.Queue[str] = asyncio.Queue(maxsize=256)
        channel = os.urandom(16).hex()
        subscription = _embed_channels[wt, channel] = _EmbedChannel(queue)
        # Register before ensuring the watcher so the queue cannot miss an early
        # event (watcher-init race).
        _dashboard_state._worktree_clients.setdefault(wt, set()).add(queue)
        try:
            await _ensure_watcher(wt)
            # A worktree switch or reconnect reuses the header from the old page.
            yield (": heartbeat\n\n" + _dashboard_state._sse_message("summary-updated", _dashboard_render._render_summary(state.root_task))
                   + _dashboard_state._sse_message("embed-channel", channel))
            while True:
                try:
                    # Wait up to HEARTBEAT_INTERVAL for an event; if none
                    # arrives, send a periodic heartbeat.  Writing to a dead
                    # connection raises so the generator falls through to
                    # ``finally`` and removes the queue, keeping the count
                    # accurate for the idle monitor.
                    message = await asyncio.wait_for(
                        queue.get(), timeout=1 if remote else HEARTBEAT_INTERVAL
                    )
                    if message is _dashboard_state._QUEUE_CLOSE:
                        # This client's queue overflowed (slow/stalled
                        # consumer): end the stream here instead of idling on
                        # a connection nothing will ever drain, so `finally`
                        # below removes it promptly and the idle monitor's
                        # open-connection count stays truthful.
                        return
                except asyncio.TimeoutError:
                    message = ": heartbeat\n\n"
                if remote and not await asyncio.to_thread(_dashboard_state._remote.permits, state.task_root):
                    return
                yield message
        finally:
            _embed_channels.pop((wt, channel), None)
            clients = _dashboard_state._worktree_clients.get(wt)
            if clients is not None:
                clients.discard(queue)
                if not clients:
                    _dashboard_state._worktree_clients.pop(wt, None)
            if subscription.stop:
                subscription.stop.set()
            try:
                if not clients:
                    await _stop_watcher(wt)
            finally:
                await _finish_watcher(subscription.task, subscription.stop)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@dataclass
class _EmbedChannel:
    queue: asyncio.Queue
    revision: int = 0
    task: asyncio.Task | None = None
    stop: asyncio.Event | None = None


# One subscription per existing worktree stream. A shared worker combines its
# tabs' active files, so reader count never increases the HTTP connection count.
_embed_channels: dict[tuple[str, str], _EmbedChannel] = {}


@router.post("/api/embeds")
async def subscribe_embeds(request: Request):
    body = await _dashboard_access._same_origin_json(request, _dashboard_access._is_trusted_authority)
    state = await _dashboard_state.resolve_worktree(request)
    key, revision, paths = body.get("channel"), body.get("revision"), body.get("paths")
    if (not isinstance(key, str) or type(revision) is not int or revision < 1
            or not isinstance(paths, list) or len(paths) > 4096
            or not all(isinstance(p, str) and p and not os.path.isabs(p) for p in paths)):
        raise HTTPException(status_code=400, detail="Expected relative embedded file paths.")
    channel = _embed_channels.get((state.wt_id, key))
    if channel is None:
        raise HTTPException(status_code=404, detail="Stream closed.")
    if revision > channel.revision:
        # A slower request for an earlier page must never replace a later one.
        previous = channel.task, channel.stop
        channel.revision = revision
        channel.task = channel.stop = None
        if paths:
            channel.stop = asyncio.Event()
            channel.task = asyncio.create_task(
                _watch_embeds(state, paths, revision, channel.stop, channel.queue))
        await _finish_watcher(*previous)
    return Response(status_code=204)


def _embed_files(state: WorktreeState, paths: list[str]) -> dict[Path, list[int]]:
    files: dict[Path, list[int]] = {}
    for i, path in enumerate(paths):
        try:
            _dashboard_files._project_path(state, path)
        except (HTTPException, OSError, RuntimeError):
            continue
        # Retain the name the reader used. A symlink may acquire a new target.
        files.setdefault(Path(state.project_root) / path, []).append(i)
    return files


def _embed_version(path: Path):
    try:
        info = path.stat()
    except OSError:
        return None
    if not stat.S_ISREG(info.st_mode):
        return None
    return (info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns, info.st_size,
            _online_only.is_online_only(path, info))


def _embed_snapshot(files):
    versions, targets = {}, set()
    for path in files:
        try:
            target = path.resolve()
            version = _embed_version(target)
        except (OSError, RuntimeError):
            version = None
        versions[path] = version
        if version is not None:
            targets.add(target)
    return versions, targets


async def _watch_embeds(state, paths, revision, stop, queue):
    """Rearm individual native file watches after replacement or retargeting."""
    import watchfiles

    files = await asyncio.to_thread(_embed_files, state, paths)
    versions = None
    while not stop.is_set():
        current, targets = await asyncio.to_thread(_embed_snapshot, files)
        if stop.is_set():
            return
        if current != versions:
            stamps = [None] * len(paths)
            for path, version in current.items():
                if version is not None:
                    stamp = "online" if version[-1] else "-".join(map(str, version[:-1]))
                    for index in files[path]:
                        stamps[index] = stamp
            payload = json.dumps({"revision": revision, "stamps": stamps})
            _dashboard_state._enqueue_event(queue, _dashboard_state._sse_message("embeds", payload))
            versions = current
        if not targets:
            try:
                await asyncio.wait_for(stop.wait(), timeout=1)
            except asyncio.TimeoutError:
                pass
            continue
        watcher = watchfiles.awatch(*targets, recursive=False, watch_filter=None,
                                    debounce=150, stop_event=stop, rust_timeout=1000,
                                    yield_on_timeout=True)
        try:
            # At every tick too: the system can leave a change unreported.
            async for changes in watcher:
                if await asyncio.to_thread(lambda: any(_embed_version(p) != versions[p] for p in files)):
                    break
        except FileNotFoundError:
            # A producer can remove an output just before registration.
            pass
        finally:
            await watcher.aclose()
