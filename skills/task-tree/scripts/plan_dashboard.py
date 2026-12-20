#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["fastapi", "uvicorn[standard]", "jinja2", "watchfiles", "pyyaml"]
#
# [tool.uv]
# exclude-newer = "2026-10-10T00:00:00Z"
# ///
"""Live-updating task dashboard server with backward-compatible static generation.

Usage:
    uv run plan_dashboard.py serve [--root superRA/] [--port 8080] [--no-open] [--foreground]
    uv run plan_dashboard.py stop [--root superRA/]
    uv run plan_dashboard.py generate --plan-root PATH [--output PATH]

This is the low-level interface. The user-facing `dashboard` argument delegates
here via cli.py; `generate` is the deprecated alias of `dashboard export`.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import gzip
import hashlib
import importlib.resources as resources
import ipaddress
import json
import mimetypes
import os
import posixpath
import re
import shutil
import signal
import socket
import stat
import subprocess
import sys
import threading
import time
import webbrowser
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath
from typing import AsyncGenerator
from urllib.parse import quote, unquote

# ---------------------------------------------------------------------------
# Ensure sibling modules are importable
# ---------------------------------------------------------------------------
sys.path.insert(0, str(Path(__file__).parent))

import _artifacts as artifacts
import _data_preview
import _config
import dashboard_remote
import build_plan
import dashboard_jobs
from dashboard_jobs import REPRO_LOG_TAIL_BYTES, _log_tail
import _online_only
from _repro import CONFIG_FILENAME, build_graph, covers, details_sources, graph_to_dict, reproduction_sources
from _repro_layout import LOCAL_DIRNAME, REPRO_DIRNAME, root_leftovers, state_dir as _repro_state_dir
from _repro_evidence import STATUSES, select_steps
from _repro_state import compute_status
from _repro_store import ReproStateError, lock_holder, runner_paths
from _task_io import (
    TASK_ROOT_DIRNAME,
    Task,
    _SECTION_ALIASES,
    body_sections,
    prose_lines,
    _walk_children,
    collect_all_tasks,
    has_symlink_task_component,
    is_opaque_task_path,
    iter_child_task_dirs,
    parse_task,
    walk_plan,
)
from _worktree_discovery import (
    _parse_plan_title,
    discover_worktrees,
    filter_worktrees,
    get_git_common_dir,
    sort_worktrees,
)
from task_query import tree_to_json

# ---------------------------------------------------------------------------
# Optional comment module
# ---------------------------------------------------------------------------
try:
    from _comments import (
        add_comment,
        delete_comment,
        edit_comment,
        load_comments,
        resolve_comment,
    )

    _COMMENTS_AVAILABLE = True
except ImportError:
    _COMMENTS_AVAILABLE = False

# ---------------------------------------------------------------------------
# Module-level state (configured before uvicorn.run)
# ---------------------------------------------------------------------------
PLAN_ROOT: Path = Path(TASK_ROOT_DIRNAME)

# Doc-mode: when True, the live page renders as a documentation site (task-workflow
# chrome suppressed).  Strictly opt-in via `serve --doc-mode`; default off so the
# served dashboard is unchanged.  Read by the index route at render time.
DOC_MODE: bool = False

# Executable used for a ``target: "editor"`` open, overridable for a VS Code fork
# (``cursor``, ``code-insiders``, ``codium``).
EDITOR_ENV_VAR = "SUPERRA_EDITOR"
DEFAULT_EDITOR = "code"

# Repo identity: a stable hash of the repo's git common dir (or plan root when
# there is no git), reported by /healthz so the launcher's reuse probe can tell
# *our* repo's dashboard from a different repo whose port happens to collide on
# the same hash.  Set from the launcher-supplied ``--repo-id`` (falling back to a
# fresh derivation) before serving; empty until then.
REPO_ID: str = ""
_remote = None

# Default idle timeout: exit after this many continuous seconds with zero open
# SSE connections.  Tests inject a sub-second value either by passing ``timeout``
# straight to ``_idle_monitor`` or by setting ``IDLE_TIMEOUT`` before launch (it is
# read by ``lifespan`` when it creates the monitor task).
IDLE_TIMEOUT: float = 300.0  # 5 minutes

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

# Immutable process ownership: executing this entry script owns the auxiliary
# dashboard process; importing it into pytest or another ASGI host does not.
_standalone_process_owner = __name__ == "__main__"

# Per-worktree SSE delivery and watcher lifecycle.
#
# Live-reload is scoped per worktree: a client viewing worktree A registers its
# queue under A and a watcher for A runs only while A has at least one client.
# ``_worktree_clients`` maps worktree id -> the queues of clients viewing it;
# ``_worktree_watchers`` maps worktree id -> the awatch task feeding that set;
# ``_worktree_stop_events`` maps worktree id -> the cooperative-stop Event handed
# to that task's ``awatch``; setting it lets watchfiles close its native
# fsevents thread/fd on its own terms instead of leaking it past a hard cancel;
# ``_worktree_locks`` serializes each worktree's spawn/teardown so a connect and
# a disconnect cannot race the watcher in or out from under each other.
_worktree_clients: dict[str, set[asyncio.Queue[str]]] = {}
_worktree_watchers: dict[str, asyncio.Task] = {}
_worktree_stop_events: dict[str, asyncio.Event] = {}
_worktree_locks: dict[str, asyncio.Lock] = {}


# ---------------------------------------------------------------------------
# Per-worktree state model
# ---------------------------------------------------------------------------
# The dashboard serves any discovered worktree on demand.  Each worktree's
# render state (its task tree, flat index, project root, and plan root) lives in
# a WorktreeState; a request resolves to one via its ``?wt=<name>`` query param,
# defaulting to the launch worktree.  ``_worktree_cache`` is keyed by worktree id
# (the canonical selector token returned by ``_worktree_id_for_plan_root``).


@dataclass
class WorktreeState:
    """Per-worktree render state, replacing the former module singletons."""

    wt_id: str
    plan_root: Path
    project_root: str
    root_task: Task | None = None
    task_index: dict[str, Task] = field(default_factory=dict)
    search_index: list[dict[str, str]] | None = None
    graph_lock: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)
    graph_cache: tuple[float, tuple, object] | None = None
    revision: int = 0

    def invalidate_tree(self) -> None:
        self.revision += 1
        self.search_index = self.graph_cache = None


# worktree id -> WorktreeState, built lazily on first request for a worktree.
_worktree_cache: dict[str, WorktreeState] = {}

# The launch worktree id: the worktree the server started in, used as the
# default when a request carries no ``?wt=``.
_launch_wt_id: str = ""


def _worktree_id_for_plan_root(plan_root: Path) -> str:
    """Canonical worktree id for a plan root = the id the selector addresses it by.

    The worktree dir is the plan root's parent (the plan root is ``<wt>/superRA``),
    so the id is normally that directory's basename.  But when two discovered
    worktrees share a basename, ``_discovered_worktree_map()`` registers each under
    a disambiguated longest-unique-suffix key instead of the bare basename.  To
    keep the launch worktree's cache key, its ``?wt=`` selector token, and the
    resolver's default-short-circuit all in agreement, return the same key the map
    uses for this plan root when discovery knows it; fall back to the bare basename
    when discovery has no entry (no git repo / standalone).
    """
    resolved = plan_root.resolve()
    for wt_id, mapped in _discovered_worktree_map().items():
        if mapped.resolve() == resolved:
            return wt_id
    return resolved.parent.name


def _dashboard_route(value: str) -> str:
    """Only a dashboard fragment may follow the launcher's worktree URL."""
    if not re.fullmatch(r"#/(?!/)[^\s#\\\x00-\x1f\x7f]*", value):
        raise argparse.ArgumentTypeError("Expected a dashboard fragment such as '#/01-sample'.")
    return value


def _dashboard_url(
    port: int, plan_root: Path, host: str = "127.0.0.1", route: str = ""
) -> str:
    """Return the reachable live URL scoped to *plan_root*'s selector token."""
    wt_id = quote(_worktree_id_for_plan_root(plan_root), safe="")
    return f"http://{_display_host(host)}:{port}/?wt={wt_id}{route}"


def _build_worktree_state(wt_id: str, plan_root: Path) -> WorktreeState:
    """Walk *plan_root* and return a fully populated WorktreeState."""
    state = WorktreeState(
        wt_id=wt_id,
        plan_root=plan_root,
        project_root=str(plan_root.resolve().parent),
    )
    state.root_task = walk_plan(plan_root)
    _build_index(state.root_task, state.task_index)
    return state


# ---------------------------------------------------------------------------
# Data layer
# ---------------------------------------------------------------------------


def _build_index(task: Task, index: dict[str, Task]) -> None:
    """Recursively populate a flat path -> Task index."""
    index[task.path] = task
    for child in task.children:
        _build_index(child, index)


def rebuild_tree() -> None:
    """Full re-walk of the launch plan directory; (re)seed the default worktree.

    Rebuilds the launch worktree's WorktreeState from ``PLAN_ROOT``.  Tests and
    the CLI seed the cache through here.
    """
    global _launch_wt_id
    _launch_wt_id = _worktree_id_for_plan_root(PLAN_ROOT)
    _worktree_cache[_launch_wt_id] = _build_worktree_state(_launch_wt_id, PLAN_ROOT)


def rebuild_state_task(state: WorktreeState, task_path: str) -> tuple[Task | None, bool]:
    """Re-parse a single task.md within *state* and update its index.

    Returns ``(updated_task, children_changed)``.  *updated_task* is ``None``
    when the file no longer exists.  *children_changed* is ``True`` when child
    directories were added or removed since the last index snapshot, signalling
    the caller to broadcast a full-reload instead of a single-task fragment.
    """
    task_dir = state.plan_root / task_path if task_path else state.plan_root
    if (
        is_opaque_task_path(task_dir, state.plan_root)
        or has_symlink_task_component(task_dir, state.plan_root)
    ):
        return None, False
    task_md = task_dir / "task.md"
    if not task_md.exists():
        state.task_index.pop(task_path, None)
        state.invalidate_tree()
        return None, False
    try:
        updated = parse_task(task_md, state.plan_root)
    except Exception as exc:
        # Loud failure: log server-side and surface a visible error state on the
        # node instead of silently continuing to serve the last-good parse with
        # no signal. Keep the last-good task's content but stamp parse_error so
        # nav_node.html renders an error badge; the index/tree are updated so the
        # error state also shows up on a fresh page load, not just this fragment.
        print(f"[dashboard] failed to parse {task_md}: {exc}", file=sys.stderr)
        stale = state.task_index.get(task_path)
        if stale is None:
            return None, False
        errored = replace(stale, parse_error=str(exc) or type(exc).__name__)
        _replace_node_in_tree(state, errored)
        return errored, False

    # Child edits arrive as their own events. A parent edit need only check
    # the immediate directory names, even when it is the project root.
    existing = state.task_index.get(task_path)
    previous = {child.path for child in existing.children} if existing else set()
    current = {p.relative_to(state.plan_root).as_posix() for p in iter_child_task_dirs(task_dir)}
    children_changed = previous != current
    if children_changed:
        updated.children = _walk_children(task_dir, state.plan_root)
        for gone_path in previous - current:
            _remove_from_index(state.task_index, gone_path)
        for child in updated.children:
            _build_index(child, state.task_index)
    elif existing:
        updated.children = existing.children

    _replace_node_in_tree(state, updated)
    return updated, children_changed


def rebuild_task(task_path: str) -> tuple[Task | None, bool]:
    """Re-parse a single task.md in the launch worktree's WorktreeState."""
    state = _worktree_cache.get(_launch_wt_id)
    if state is None:
        return None, False
    return rebuild_state_task(state, task_path)


def _remove_from_index(index: dict[str, Task], task_path: str) -> None:
    """Remove a task and all its descendants from a flat index."""
    task = index.pop(task_path, None)
    if task is not None:
        for child in task.children:
            _remove_from_index(index, child.path)


def _replace_node_in_tree(state: WorktreeState, replacement: Task) -> None:
    state.task_index[replacement.path] = replacement
    if replacement.is_root:
        state.root_task = replacement
    else:
        parent = state.task_index.get(replacement.path.rpartition("/")[0])
        if parent is not None:
            for i, child in enumerate(parent.children):
                if child.path == replacement.path:
                    parent.children[i] = replacement
                    break
    state.invalidate_tree()


def _find_task(state: WorktreeState, path: str) -> Task | None:
    """O(1) task lookup by path within a worktree state."""
    return state.task_index.get(path)


# ---------------------------------------------------------------------------
# SSE helpers
# ---------------------------------------------------------------------------

# Sentinel put on a client's queue in place of a message it has no room for.
# The client's own /events generator is the only place a queue is ever removed
# from `_worktree_clients` (in its `finally`), so `_open_connection_count()`
# stays truthful; `_broadcast` cannot just drop the queue itself without the
# response staying open with nothing left to read it. Seeing this sentinel
# tells the generator to end the stream instead of waiting out a slow/stalled
# client indefinitely.
_QUEUE_CLOSE = object()


def _sse_message(event: str, data: str) -> str:
    data_lines = "".join(f"data: {line}\n" for line in data.split("\n"))
    return f"event: {event}\n{data_lines}\n"


async def _broadcast(event: str, data: str, wt: str) -> None:
    """Send an SSE-formatted message to every client viewing worktree *wt*.

    Multi-line data is handled per SSE spec: each line gets a ``data:`` prefix.
    Scoped to *wt*'s client set: a broadcast for one worktree never reaches a
    client viewing another.  A broadcast for a worktree with no current clients
    (e.g. the last client left between the watcher firing and this call) is a
    safe no-op via ``dict.get(wt, set())``.

    A client whose queue is full (a slow/stalled consumer) is not silently
    unsubscribed here: dropping it from ``clients`` would undercount open
    connections while its ``/events`` response stays open with nothing left to
    wake its generator. Instead the oldest buffered message is dropped to make
    room for a ``_QUEUE_CLOSE`` sentinel, ending that connection through the
    same generator-owned teardown path as a normal disconnect.
    """
    message = _sse_message(event, data)
    clients = _worktree_clients.get(wt, set())
    for q in clients:
        _enqueue_event(q, message)


def _enqueue_event(queue: asyncio.Queue, message: str) -> None:
    try:
        queue.put_nowait(message)
    except asyncio.QueueFull:
        queue.get_nowait()
        queue.put_nowait(_QUEUE_CLOSE)


# ---------------------------------------------------------------------------
# Watcher rebuild-and-render-fragment hook (per-worktree)
# ---------------------------------------------------------------------------
# The watcher rebuilds/evicts a worktree's WorktreeState and renders the
# broadcast fragments from that state, not from module globals.  Task 02 owns
# the per-worktree watcher lifecycle and delivery; it reuses this body and just
# parameterizes which worktree it operates on.


def _is_lock(path: Path, lock_file: Path) -> bool:
    """Whether a watched change is the committed lock, however the watcher spells the project root."""
    return path.name == lock_file.name and path.parent.name == lock_file.parent.name


async def _rebuild_and_broadcast(state: WorktreeState, changes) -> None:
    """Apply a batch of filesystem *changes* to *state* and broadcast fragments.

    *changes* is a ``watchfiles`` change set scoped to ``state.plan_root``.
    Renders the ``full-reload`` / ``summary-updated`` / ``task:<path>`` fragments
    from *state* so the rebuild-and-render path is worktree-scoped throughout.
    """
    structural = False
    changed_paths: set[str] = set()
    artifact_changed_paths: set[str] = set()
    repro_lock_changed = False
    repro_graph_changed = False
    _invalidate_repro_status(state.wt_id)
    lock_file = runner_paths(Path(state.project_root), state.plan_root).lock_file

    for _, file_path_str in changes:
        fp = Path(file_path_str)
        name = fp.name

        # A build rewrote the committed lock, or an acceptance record changed,
        # so step freshness moved.
        if _is_lock(fp, lock_file) or REPRO_DIRNAME in fp.parts:
            repro_lock_changed = True
            continue

        # The project's reproduction config (variables, runners, env deps)
        # shapes every step, so an edit moves the whole graph.
        if name == CONFIG_FILENAME and fp in _config.config_paths(state.plan_root):
            repro_graph_changed = True
            continue

        artifact_owner = artifacts.artifact_owner_for_change(
            state.plan_root, state.task_index, fp
        )
        if artifact_owner is not None:
            artifact_changed_paths.add(artifact_owner)
            continue

        if name not in ("task.md", "comments.yaml"):
            continue

        task_dir = fp.parent
        try:
            rel = task_dir.relative_to(state.plan_root)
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
            previous = _find_task(state, task_path)
            before = reproduction_sources(previous.body) if previous else []
            dependency_before = (previous.title, previous.status, tuple(previous.depends_on), previous.parse_error) if previous else None
            updated, children_changed = rebuild_state_task(state, task_path)
            dependency_after = (updated.title, updated.status, tuple(updated.depends_on), updated.parse_error) if updated else None
            after = reproduction_sources(updated.body) if updated else []
            if before != after or dependency_before != dependency_after:
                repro_graph_changed = True
            if children_changed:
                structural = True
                break
            if updated is not None and state.root_task is not None:
                fragment = await asyncio.to_thread(_render_nav_node, updated)
                await _broadcast(f"task:{task_path}", fragment, state.wt_id)

    if structural:
        fresh = await asyncio.to_thread(_build_worktree_state, state.wt_id, state.plan_root)
        rebuild_worktree_state(state.wt_id, fresh)
        await _broadcast("full-reload", "{}", state.wt_id)

    if (structural or changed_paths) and state.root_task is not None:
        await _broadcast("summary-updated", _render_summary(state.root_task), state.wt_id)

    # full-reload already requests both graph and status.
    if not structural and (repro_lock_changed or repro_graph_changed):
        await _broadcast("repro-updated", "{}", state.wt_id)

    # Companion changes never rebuild the task tree or active card. Emit one
    # bounded, current manifest for each owner so a Files view can refresh only
    # that task while hash/navigation/fold/scroll/worktree state stays untouched.
    for task_path in sorted(artifact_changed_paths):
        owner = _find_task(state, task_path)
        if owner is None:
            continue
        manifest = await asyncio.to_thread(
            artifacts.build_manifest, state.plan_root, owner
        )
        await _broadcast(
            f"artifacts:{task_path}",
            json.dumps(manifest, separators=(",", ":")),
            state.wt_id,
        )


def rebuild_worktree_state(wt_id: str, refreshed: WorktreeState | None = None) -> WorktreeState | None:
    """Rebuild (or evict) the cached WorktreeState for *wt_id*.

    Re-walks the worktree's plan root and refreshes its cached state in place so
    handlers and the watcher see the new tree.  Returns the refreshed state, or
    ``None`` when the worktree is no longer cached.  This is the
    cache-invalidation hook the watcher calls; *refreshed* is a walk the caller
    already made.
    """
    existing = _worktree_cache.get(wt_id)
    if existing is None:
        return None
    if refreshed is None:
        refreshed = _build_worktree_state(wt_id, existing.plan_root)
    # Refresh in place so any handler/watcher holding the same object sees it.
    existing.root_task = refreshed.root_task
    existing.task_index = refreshed.task_index
    existing.project_root = refreshed.project_root
    existing.invalidate_tree()
    _invalidate_repro_status(wt_id)
    return existing


# ---------------------------------------------------------------------------
# Filesystem watcher (watchfiles + debounce)
# ---------------------------------------------------------------------------


async def _watch_worktree(wt: str, stop_event: asyncio.Event) -> None:
    """Background coroutine: watch worktree *wt* for task.md changes.

    Watches that worktree's ``plan_root`` and routes each change batch through
    the worktree-scoped ``_rebuild_and_broadcast`` hook, which rebuilds *wt*'s
    WorktreeState and broadcasts the fragments to *wt*'s clients only.  The
    change-detection logic itself lives in ``_rebuild_and_broadcast``; this
    coroutine only parameterizes which worktree's root it watches.

    ``stop_event`` is handed straight to ``awatch`` so teardown is cooperative:
    setting it lets the watch loop reach its clean ``return``, which runs
    watchfiles' ``RustNotify.__exit__`` and closes the native fsevents
    thread/fd.  A hard ``task.cancel()`` instead unwinds the Python generator
    without that exit, orphaning the native thread; the orphaned fsevents source
    keeps the event loop's kqueue perpetually readable and spins the loop at
    full CPU after every disconnect.
    """
    import watchfiles

    state = _worktree_cache.get(wt)
    if state is None:
        return

    # The committed reproduction lock sits at the project root, outside the
    # watched plan root, so a build would otherwise be invisible here. Watch the
    # file itself — cheap and non-recursive — but it does not exist until the
    # project's first build, and a watch set is fixed for the life of an
    # ``awatch``. So while the lock is absent, ask ``awatch`` to yield on its
    # timeout as well. The tick also detects edits to the user config without
    # watching unrelated home files. A build replaces the lock by
    # rename, so a change to it also re-enters: a watch on the old file would
    # not see the next build on an inode-based backend. Closing that watch drops
    # a write that lands before the next one opens, so the reopened watch ticks
    # once and compares the lock with what the last refresh read.
    def _lock_file() -> Path:
        return runner_paths(Path(state.project_root), state.plan_root).lock_file

    lock_file = _lock_file()
    default_filter = watchfiles.DefaultFilter()
    local_state = f"{os.sep}{REPRO_DIRNAME}{os.sep}{LOCAL_DIRNAME}{os.sep}"

    def _watch_filter(change, path: str) -> bool:
        """Drop this machine's reproduction state, which a status check itself rewrites."""
        return local_state not in path + os.sep and default_filter(change, path)

    def _signature(path):
        try:
            stat = path.stat()
        except OSError:
            return None
        return (stat.st_ino, stat.st_mtime_ns, stat.st_size)

    user_config = _config.user_config_path()
    user_signature = _signature(user_config)
    refreshed = None  # the lock's signature when a lock change last re-armed the watch
    while not stop_event.is_set():
        lock_file = _lock_file()  # `repro migrate` moves it
        watching_lock = lock_file.is_file()
        watch_paths = [state.plan_root] + ([lock_file] if watching_lock else [])
        rearm = False
        watcher = watchfiles.awatch(
            *watch_paths, stop_event=stop_event, watch_filter=_watch_filter,
            yield_on_timeout=True,
        )
        try:
            async for changes in watcher:
                if refreshed is not None:
                    if _signature(lock_file) != refreshed:
                        changes = set(changes) | {(watchfiles.Change.modified, str(lock_file))}
                    refreshed = None
                current = _signature(user_config)
                if current != user_signature:
                    user_signature = current
                    changes = set(changes) | {(watchfiles.Change.modified, str(user_config))}
                if changes:
                    lock_read = _signature(lock_file)
                    await _rebuild_and_broadcast(state, changes)
                    if watching_lock and any(_is_lock(Path(path), lock_file) for _, path in changes):
                        refreshed = lock_read
                        rearm = True
                        break
                if not watching_lock and lock_file.is_file():
                    # The first build just wrote the lock. Its write is not in
                    # this watch set, so announce it here rather than waiting
                    # for the second build.
                    _invalidate_repro_status(state.wt_id)
                    await _broadcast("repro-updated", "{}", state.wt_id)
                    rearm = True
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


def _worktree_lock(wt: str) -> asyncio.Lock:
    """Return (creating on first use) the spawn/teardown lock for *wt*."""
    lock = _worktree_locks.get(wt)
    if lock is None:
        lock = asyncio.Lock()
        _worktree_locks[wt] = lock
    return lock


async def _ensure_watcher(wt: str) -> None:
    """Start the watcher for *wt* if one is not already running.

    A present-but-``done()`` task (a watcher that finished or crashed) is treated
    as absent and respawned, so a dead watcher is never silently reused.  Before
    each spawn, rebuild the cached state to include edits made while no watcher
    was running; ``awatch`` only reports changes that happen after it starts.
    Only a walk that differs from the cached tree replaces it and tells the
    registered clients to reload: they were rendered from the cached state, so
    an unchanged tree leaves them current.
    """
    async with _worktree_lock(wt):
        existing = _worktree_watchers.get(wt)
        if existing is not None and not existing.done():
            return
        state = _worktree_cache.get(wt)
        fresh = await asyncio.to_thread(_build_worktree_state, wt, state.plan_root) if state is not None else None
        changed = fresh is not None and _tree_snapshot(fresh) != _tree_snapshot(state)
        if changed:
            rebuild_worktree_state(wt, fresh)
        # Fresh stop event per spawn: a respawn after a crashed/finished watcher
        # must start with an unset event so the new watch loop is not torn down
        # by a stale signal from the prior generation.
        stop_event = asyncio.Event()
        _worktree_stop_events[wt] = stop_event
        _worktree_watchers[wt] = asyncio.create_task(_watch_worktree(wt, stop_event))
        if changed:
            await _broadcast("full-reload", "{}", wt)


def _tree_snapshot(state: WorktreeState | None) -> tuple:
    """Everything a page renders from *state*'s tree, comparable across rebuilds.

    Children compare as a set: building the reproduction graph reorders them in
    place (``order_tree``), and a rebuild restores the filesystem order.
    """
    if state is None:
        return ()
    return tuple(
        (path, t.title, t.status, tuple(t.depends_on), t.body, t.parse_error,
         tuple(sorted(c.path for c in t.children)))
        for path, t in sorted(state.task_index.items())
    )


def _is_benign_awatch_teardown_race(exc: BaseException) -> bool:
    """True for watchfiles' benign ``awatch`` teardown-race artifact only.

    When ``awatch`` is torn down by its ``stop_event`` while the awaiting
    context is itself unwinding, watchfiles' own ``anyio`` task group can exit
    with ``UnboundLocalError: ... 'raw_changes'`` (the loop's ``raw_changes`` is
    unbound when the task group's ``__aexit__`` raises).  By the time this
    surfaces the native fd is already closed, so it is safe to swallow — but
    *only* this exact leaf, never a genuine watcher fault.
    """
    return isinstance(exc, UnboundLocalError) and "raw_changes" in str(exc)


def _schedule_forced_process_exit(delay: float) -> threading.Timer | None:
    """Guarantee exit when a cancellation-suppressing watcher cannot unwind.

    The dashboard is an auxiliary, non-persistent process.  Once both bounded
    watcher teardown phases fail, a daemon watchdog is safer than allowing an
    orphaned CPU-spinning process to survive indefinitely.  The delay lets the
    current ASGI response and lifespan make their normal exit attempt first.
    Only the foreground CLI context owns its process. Direct ``serve()`` calls,
    embedded ASGI hosts, and servers running outside the main thread must not arm
    a process-level exit.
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
    """Cooperatively stop and remove the watcher for *wt* (last client left).

    Sets the worktree's ``awatch`` stop event instead of cancelling the task, so
    the watch loop reaches its clean ``return`` and watchfiles closes the native
    fsevents thread/fd.  Cancelling instead orphaned that native thread and left
    the event loop spinning on a perpetually-readable kqueue (see
    ``_watch_worktree``).

    The stop event gets a bounded grace period to release native resources. If
    the watcher does not finish, task cancellation gets a second bounded wait so
    neither the disconnecting response nor lifespan shutdown can wait forever.
    A cancellation-suppressing task triggers a delayed process-exit watchdog.
    Genuine watcher crashes still propagate when they finish within those
    bounds; a later failure is reported through the loop's exception handler.
    The one thing swallowed is watchfiles' own *benign* teardown race: when this
    runs from inside the disconnecting SSE generator's ``finally`` (the common
    case), ``awatch`` raises
    ``UnboundLocalError: ... 'raw_changes'`` from its ``anyio`` task group as it
    exits (either bare or wrapped in a ``BaseExceptionGroup``).  By then the
    watcher is gone and its native fd is closed, so that specific leaf is not
    actionable; swallow only it (so it does not propagate into the ASGI response
    teardown as a noisy 500-style traceback on every disconnect) and re-raise
    anything else, so a real watcher crash is never hidden.
    """
    async with _worktree_lock(wt):
        task = _worktree_watchers.pop(wt, None)
        stop_event = _worktree_stop_events.pop(wt, None)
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
    return sum(len(s) for s in _worktree_clients.values())


def _should_idle_exit(open_count: int, idle_seconds: float, timeout: float) -> bool:
    """Return True when the server should shut down due to idleness.

    Keeps the shutdown decision separable from wall-clock so tests can drive
    it with a synthetic elapsed value.
    """
    return timeout > 0 and open_count == 0 and idle_seconds >= timeout


async def _idle_monitor(timeout: float = IDLE_TIMEOUT, poll: float = 1.0) -> None:
    """Monitor coroutine: request server shutdown after *timeout* idle seconds.

    "Idle" means zero open SSE connections summed across all worktrees.  The
    timer starts immediately (the server has zero connections at launch) and
    resets whenever at least one connection is open.  Once the elapsed-zero
    duration reaches *timeout*, sets ``_server.should_exit = True`` to trigger
    uvicorn's normal graceful shutdown, which runs the lifespan exit path and
    cancels all watchers.

    *poll* controls how often the count is sampled; it does not affect the
    timer's resolution beyond that granularity.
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
            if _server is not None:
                _server.should_exit = True
            return


# ---------------------------------------------------------------------------
# Jinja2 rendering helpers
# ---------------------------------------------------------------------------

_jinja_env = None


def _reader_sections(body):
    """Preserve headings while indexing repro fences across repeated Details sections."""
    index = 0
    for heading, content in body_sections(body):
        if _SECTION_ALIASES.get(heading, heading) == "Details":
            yield heading, content, index
            index += len(details_sources(content))
        else:
            yield heading, content, None


def _get_jinja_env():
    """Lazy-init and return the Jinja2 environment."""
    global _jinja_env
    if _jinja_env is not None:
        return _jinja_env

    from jinja2 import Environment, FileSystemLoader, PackageLoader

    if __package__:
        loader = PackageLoader(__package__, "templates")
    else:
        templates_dir = Path(__file__).parent / "templates"
        loader = FileSystemLoader(str(templates_dir))
    env = Environment(
        loader=loader,
        autoescape=True,
    )

    def vscode_link(path: str, project_root: str) -> str:
        """Rewrite a relative file path to a vscode:// URI."""
        abs_path = Path(project_root) / path
        return f"vscode://file/{abs_path}"

    def file_url(path: str) -> str:
        """Rewrite an image path to the /files/ route."""
        return f"/files/{path}"

    env.filters["vscode_link"] = vscode_link
    env.filters["file_url"] = file_url
    env.globals["body_sections"] = _reader_sections
    env.globals["attachment_directory"] = artifacts.attachment_directory
    env.globals["html_frame"] = {
        "sandbox": artifacts.HTML_FRAME_SANDBOX,
        "csp": artifacts.HTML_FRAME_CSP,
        "theme_script": artifacts.HTML_THEME_SCRIPT,
    }

    _jinja_env = env
    return env


def _task_depth(task_path: str) -> int:
    """Return the depth of a task in the tree (0 for root children, etc.)."""
    if not task_path:
        return 0
    return task_path.count("/")


# Ad hoc inline snippets rendered via `Environment.from_string`, compiled once
# and cached (mirroring `_get_jinja_env`'s lazy singleton) instead of being
# recompiled from source on every call.
_NAV_NODE_SNIPPET = (
    '{%- from "nav_node.html" import render_nav_node -%}'
    '{{ render_nav_node(task, depth=depth) }}'
)
_nav_node_snippet_tmpl = None

# The root-or-children fragment shared by /nav and the standalone export: the
# root's own body when it has one, else its direct children — the single
# source both `nav_fragment` and `_build_standalone_fragments` render from.
_ROOT_OR_CHILDREN_SNIPPET = (
    '{%- from "nav_node.html" import render_nav_node -%}'
    '{% if root_task.body and root_task.body.strip() %}'
    '{{ render_nav_node(root_task, depth=0) }}'
    '{% else %}'
    '{% for child in root_task.children %}'
    '{{ render_nav_node(child, depth=0) }}'
    '{% endfor %}'
    '{% endif %}'
)
_root_or_children_tmpl = None


def _get_nav_node_snippet_template():
    """Lazy-init and cache the single-node nav snippet template."""
    global _nav_node_snippet_tmpl
    if _nav_node_snippet_tmpl is None:
        _nav_node_snippet_tmpl = _get_jinja_env().from_string(_NAV_NODE_SNIPPET)
    return _nav_node_snippet_tmpl


def _get_root_or_children_template():
    """Lazy-init and cache the shared root-or-children snippet template."""
    global _root_or_children_tmpl
    if _root_or_children_tmpl is None:
        _root_or_children_tmpl = _get_jinja_env().from_string(_ROOT_OR_CHILDREN_SNIPPET)
    return _root_or_children_tmpl


def _render_root_or_children(root_task: Task) -> str:
    """Render the root-or-children fragment for *root_task* (see the snippet)."""
    return _get_root_or_children_template().render(root_task=root_task)


def _render_nav_node(task: Task, depth: int | None = None) -> str:
    """Render a single navigation-only task node (row + children, no body).

    *depth* controls how many levels of children are rendered inline vs
    lazy-loaded.  When ``None``, the depth is inferred from the task's
    position in the tree (``task.path``).
    """
    if depth is None:
        depth = _task_depth(task.path)
    return _get_nav_node_snippet_template().render(task=task, depth=depth)


def _render_nav_children(task: Task) -> str:
    """Render the nav_children.html fragment (body-free children) for a task."""
    env = _get_jinja_env()
    template = env.get_template("nav_children.html")
    return template.render(task=task)


def _render_node_body(task: Task, project_root: str) -> str:
    """Render the node_body.html fragment (body-only) for a single task."""
    env = _get_jinja_env()
    template = env.get_template("node_body.html")
    return template.render(task=task, project_root=project_root)


def _render_summary(root_task: Task | None) -> str:
    """Update the project title without walking or counting the task tree."""
    return _get_jinja_env().get_template("summary_bar.html").render(root_task=root_task)


# ---------------------------------------------------------------------------
# FastAPI application
# ---------------------------------------------------------------------------

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, Response, StreamingResponse

@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup: seed the launch worktree and start the idle monitor.
    Shutdown: cancel the monitor and every watcher.

    Watchers are no longer spawned at startup — each worktree's watcher starts on
    its first ``/events`` client and stops when the last leaves.  Shutdown cancels
    every per-worktree watcher still running, not just one.

    The idle monitor runs as a single background coroutine for the whole process;
    it sets ``_server.should_exit`` once the server has been idle for
    ``IDLE_TIMEOUT`` seconds, triggering uvicorn's normal graceful shutdown (which
    re-enters this context at the ``yield`` and cancels all watchers).
    """
    rebuild_tree()
    # Warm the lazy-init Jinja env on the loop thread before any request can
    # reach it: /export's blocking render now runs in a threadpool worker
    # (asyncio.to_thread) and would otherwise race a concurrent route handler
    # on the same check-then-set of the module-global cache.
    _get_jinja_env()
    async def supervise():
        # A launch losing the bind race must never create a Serve route.
        while not _server.started:
            await asyncio.sleep(.02)
        await _remote.run()

    remote_task = asyncio.create_task(supervise()) if _remote is not None else None
    monitor_task = asyncio.create_task(_idle_monitor(timeout=IDLE_TIMEOUT))
    try:
        yield
    finally:
        monitor_task.cancel()
        if remote_task:
            _remote.stop.set()
            if not _server.started:
                remote_task.cancel()
            await asyncio.gather(remote_task, return_exceptions=True)
        try:
            await monitor_task
        except asyncio.CancelledError:
            pass
        for wt in list(_worktree_watchers):
            await _stop_watcher(wt)


app = FastAPI(lifespan=lifespan)


async def _local_app(scope, receive, send):
    # A Serve mapping to a reused local port must not expose the local UI.
    if scope["type"] == "http" and SERVE_HOST == "127.0.0.1":
        headers = dict(scope["headers"])
        if (any(k.startswith((b"tailscale-", b"x-forwarded-")) or k == b"forwarded"
                for k in headers)
                or not _is_loopback_host(_authority_host(headers.get(b"host", b"").decode("latin1")))):
            return await Response(status_code=403)(scope, receive, send)
    await app(scope, receive, send)



@app.get("/healthz")
async def healthz():
    """Identity probe the launcher uses to reuse an already-running dashboard.

    Reuse must not depend on the PID file alone: a server started in
    ``--foreground`` console mode writes none, and a background server's file
    can be lost or stale while the process is very much alive.  This endpoint
    lets the launcher confirm a *superRA dashboard* is the thing bound to the
    repo port, recover its PID (to repair the PID file), match serve mode so a
    task-mode launch never reuses a ``--doc-mode`` site (or vice versa), and
    match repo identity so a different repo colliding on the same hashed port is
    never silently adopted (which would root its dashboard at our tree and let
    its ``stop`` kill our server).
    """
    return {
        "service": "superra-dashboard",
        "pid": os.getpid(),
        "doc_mode": DOC_MODE,
        "repo_id": REPO_ID,
    }


# ---------------------------------------------------------------------------
# Per-request worktree resolution
# ---------------------------------------------------------------------------


def _discovered_worktree_map(worktrees: list | None = None) -> dict[str, Path]:
    """Map worktree id (directory basename) -> plan root Path for every
    discovered worktree that has a task tree; *worktrees* reuses a discovery
    the caller already ran.

    On a basename collision between two discovered worktrees, neither bare
    basename is registered; the longest-unique-suffix forms are registered
    instead so a caller can still name each unambiguously.
    """
    plan_roots: list[Path] = []
    for w in discover_worktrees() if worktrees is None else worktrees:
        if w.plan_root is not None:
            plan_roots.append(Path(w.plan_root))

    by_id: dict[str, list[Path]] = {}
    for pr in plan_roots:
        by_id.setdefault(pr.resolve().parent.name, []).append(pr)

    result: dict[str, Path] = {}
    for wt_id, roots in by_id.items():
        if len(roots) == 1:
            result[wt_id] = roots[0]
        else:
            # Basename collision: register each by its longest-unique-suffix of
            # path segments so every colliding worktree stays addressable.
            for pr in roots:
                segments = pr.resolve().parent.parts
                for depth in range(1, len(segments) + 1):
                    suffix = "/".join(segments[-depth:])
                    if not any(
                        other is not pr
                        and "/".join(other.resolve().parent.parts).endswith(suffix)
                        for other in roots
                    ):
                        result[suffix] = pr
                        break
    return result


async def resolve_worktree(request: Request) -> WorktreeState:
    state = await _resolve_worktree(request)
    if request.scope.get("superra.remote"):
        if not await asyncio.to_thread(_remote.permits, state.plan_root):
            raise HTTPException(status_code=403, detail="Remote dashboard disabled")
    return state


async def _resolve_worktree(request: Request) -> WorktreeState:
    """Resolve the WorktreeState a request targets via its ``?wt=<name>`` param.

    Falls back to the launch worktree when ``?wt=`` is absent (preserving today's
    behavior and standalone export).  Builds and caches a worktree's state lazily
    on first use.  Raises 404 only when ``?wt=`` names a value that is neither the
    launch worktree nor any discovered worktree.

    The cache-hit path (the common case) is a plain dict lookup and stays on the
    event loop.  Only the cache-miss path — discovering worktrees (git
    subprocesses) and walking a new worktree's task tree — runs off-loop via
    ``asyncio.to_thread``; the ``_worktree_cache`` write happens back on the loop
    after the awaited work returns, so the cache itself is never mutated from a
    worker thread.
    """
    wt_name = request.query_params.get("wt")
    if not wt_name or wt_name == _launch_wt_id:
        state = _worktree_cache.get(_launch_wt_id)
        if state is None:
            raise HTTPException(status_code=500, detail="Task tree not initialized")
        return state

    cached = _worktree_cache.get(wt_name)
    if cached is not None:
        return cached

    plan_root = await asyncio.to_thread(lambda: _discovered_worktree_map().get(wt_name))
    if plan_root is None:
        raise HTTPException(status_code=404, detail=f"Unknown worktree: {wt_name}")

    # A worktree switch opens several routes at once. The watcher and every
    # response must share the same state, including its graph lock.
    async with _worktree_lock(wt_name):
        if wt_name not in _worktree_cache:
            _worktree_cache[wt_name] = await asyncio.to_thread(_build_worktree_state, wt_name, plan_root)
        return _worktree_cache[wt_name]


# --- Route: GET / ----------------------------------------------------------

@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    """Serve the full dashboard page."""
    state = await resolve_worktree(request)
    if state.root_task is None:
        raise HTTPException(status_code=500, detail="Task tree not initialized")
    env = _get_jinja_env()
    template = env.get_template("base.html")
    all_tasks = collect_all_tasks(state.root_task)
    # The page is bound to the resolved worktree: the client carries ``wt_id`` as
    # ``?wt=`` on every server fetch and on its SSE connect, and PROJECT_ROOT
    # (the VS Code link base) follows it.  Empty for the launch worktree so the
    # default URL stays clean (``/`` with no ``?wt=``).
    wt_id = "" if state.wt_id == _launch_wt_id else state.wt_id
    resolved_root = str(state.plan_root.resolve())
    html = template.render(
        root_task=state.root_task,
        all_tasks=all_tasks,
        asset_version=_asset_version(),
        project_root=state.project_root,
        resolved_root=resolved_root,
        root_prefix=Path(resolved_root).name,
        wt_id=wt_id,
        doc_mode=DOC_MODE,
        local_open=_is_local_viewer(request),
        remote=request.scope.get("superra.remote", False),
        repro_actions=_repro_actions_enabled(),
        search_index=_live_search_index(state, all_tasks),
    )
    return await _encoded_response(request, html, "text/html")


# --- Route: GET /static/{name} (dashboard CSS/JS + vendored render libs) ---

def _asset_bytes(directory, name: str) -> bytes:
    """One client for static responses, version hashes and offline exports."""
    sources = (("dashboard-build.js", "dashboard-tables.js", "dashboard-stream.js", "dashboard.js")
               if name == "dashboard.js" else (name,))
    return b"\n".join((directory / source).read_bytes() for source in sources)


def _asset_version() -> str:
    """Short content hash of the dashboard assets, appended as ``?v=``
    to their ``<link>``/``<script>`` URLs so a page reload always fetches the
    current assets: under ``max-age=3600`` a browser (iPad Safari in
    particular) reuses the cached file without revalidating, so an edit or a
    server relaunch on new source would otherwise not reach the page for an
    hour."""
    h = hashlib.sha256()
    for name in ("dashboard.css", "dashboard.js"):
        try:
            h.update(_asset_bytes(_TEMPLATES_DIR, name))
        except OSError:
            pass
    return h.hexdigest()[:12]


def _resource_dir(name: str):
    if __package__:
        return resources.files(__package__).joinpath(name)
    return Path(__file__).parent / name


_VENDOR_DIR = _resource_dir("vendor")
_TEMPLATES_DIR = _resource_dir("templates")

# Content-Type per served static asset; also the whitelist of servable names.
# Served from _TEMPLATES_DIR (base.html's extracted CSS/JS).
_STATIC_ASSET_TYPES = {
    "dashboard.css": "text/css; charset=utf-8",
    "dashboard.js": "text/javascript; charset=utf-8",
    "dashboard-stream.js": "text/javascript; charset=utf-8",
}

# Content-Type per vendored render-library asset; also the whitelist of names
# servable from _VENDOR_DIR. Names may include a subpath (e.g. "fonts/...",
# "languages/...") to match the on-disk vendor/ layout, since katex.min.css and
# highlight.min.js reference those siblings by relative URL. Keeps live mode
# (this route) and the standalone export (_build_standalone_assets) reading
# the same vendored files, so the dashboard needs no network access beyond the
# Google Fonts CDN link in base.html. See vendor/README.md for pinned versions.
_VENDOR_ASSET_TYPES = {
    "htmx.min.js": "text/javascript; charset=utf-8",
    "sse.js": "text/javascript; charset=utf-8",
    "markdown-it.min.js": "text/javascript; charset=utf-8",
    "hatex.js": "text/javascript; charset=utf-8",
    "katex.min.js": "text/javascript; charset=utf-8",
    "katex.min.css": "text/css; charset=utf-8",
    "texmath.min.js": "text/javascript; charset=utf-8",
    "highlight.min.js": "text/javascript; charset=utf-8",
    "languages/julia.min.js": "text/javascript; charset=utf-8",
    "notebook.min.js": "text/javascript; charset=utf-8",
    "purify.min.js": "text/javascript; charset=utf-8",
    "pdf.min.mjs": "text/javascript; charset=utf-8",
    "pdf.worker.min.mjs": "text/javascript; charset=utf-8",
    **{f"fonts/{p.name}": "font/woff2" for p in sorted(_VENDOR_DIR.glob("fonts/*.woff2"))},
}


@app.get("/static/{name:path}")
async def static_asset(name: str, request: Request):
    """Serve base.html's extracted CSS/JS and the vendored render libraries as
    cacheable static files instead of re-templating/re-fetching them on every
    page load. ETag-revalidated for a conditional request, but under the
    1-hour ``max-age`` a browser usually reuses its copy without asking, so
    ``index`` versions the CSS/JS URLs with ``_asset_version`` to pick up an
    edit on the next reload; the standalone export inlines the same files
    verbatim instead (see ``_build_standalone_assets``).
    """
    if name in _VENDOR_ASSET_TYPES:
        content_type = _VENDOR_ASSET_TYPES[name]
        source_dir = _VENDOR_DIR
    else:
        content_type = _STATIC_ASSET_TYPES.get(name)
        source_dir = _TEMPLATES_DIR
    if content_type is None:
        raise HTTPException(status_code=404, detail="Unknown static asset")
    try:
        data = _asset_bytes(source_dir, name)
    except OSError:
        raise HTTPException(status_code=404, detail="Unknown static asset")
    etag = f'"{hashlib.sha256(data).hexdigest()[:16]}"'
    headers = {"ETag": etag, "Cache-Control": "public, max-age=3600"}
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers=headers)
    return Response(content=data, media_type=content_type, headers=headers)


# --- Route: GET /nav (navigation-only tree fragment) -----------------------

@app.get("/nav", response_class=HTMLResponse)
async def nav_fragment(request: Request):
    """Return the navigation-only tree (rows, no task bodies) for the sidebar.

    Renders the root-or-children (nav_node, body-free). Children are inlined
    to depth 2; depth >=3 children are lazy-load stubs fetched via /nav/{path}.
    """
    state = await resolve_worktree(request)
    if state.root_task is None:
        raise HTTPException(status_code=500, detail="Task tree not initialized")
    html = await asyncio.to_thread(_render_root_or_children, state.root_task)
    return await _encoded_response(request, html, "text/html")


# --- Route: GET /events (SSE) ---------------------------------------------

@app.get("/events")
async def sse_events(request: Request):
    """Server-Sent Events endpoint for live updates, scoped to one worktree.

    The worktree is resolved from ``?wt=`` (``resolve_worktree``; default = launch
    worktree).  The client's queue is registered under that worktree *before* its
    watcher is ensured, so no change emitted during watcher startup is lost.  On
    disconnect the queue is removed and, if it was the worktree's last client,
    its watcher is stopped.
    """
    state = await resolve_worktree(request)
    wt = state.wt_id
    remote = request.scope.get("superra.remote")

    async def event_generator() -> AsyncGenerator[str, None]:
        queue: asyncio.Queue[str] = asyncio.Queue(maxsize=256)
        channel = os.urandom(16).hex()
        subscription = _embed_channels[wt, channel] = _EmbedChannel(queue)
        # Register before ensuring the watcher so the queue cannot miss an early
        # event (watcher-init race).
        _worktree_clients.setdefault(wt, set()).add(queue)
        try:
            await _ensure_watcher(wt)
            # A worktree switch or reconnect reuses the header from the old page.
            yield (": heartbeat\n\n" + _sse_message("summary-updated", _render_summary(state.root_task))
                   + _sse_message("embed-channel", channel))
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
                    if message is _QUEUE_CLOSE:
                        # This client's queue overflowed (slow/stalled
                        # consumer): end the stream here instead of idling on
                        # a connection nothing will ever drain, so `finally`
                        # below removes it promptly and the idle monitor's
                        # open-connection count stays truthful.
                        return
                except asyncio.TimeoutError:
                    message = ": heartbeat\n\n"
                if remote and not await asyncio.to_thread(_remote.permits, state.plan_root):
                    return
                yield message
        finally:
            _embed_channels.pop((wt, channel), None)
            clients = _worktree_clients.get(wt)
            if clients is not None:
                clients.discard(queue)
                if not clients:
                    _worktree_clients.pop(wt, None)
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


# --- Routes: GET /api/repro/graph, GET /api/repro/status --------------------
#
# Two read-only payloads behind the Reproduction view: the graph the tasks
# declare (`_repro.graph_to_dict`) and the freshness the committed lock records
# (`_repro_state.compute_status(...).to_dict()`).  Neither creates the state
# folder (`superRA/.repro/local/`, or `.superra-repro/` before `migrate`) —
# only `ensure_state_dir`, which the runner owns, does that, so a project
# that has never built stays untouched.  Both run off the event
# loop: building the graph resolves `${VAR}`, which runs any `shell:` var the
# project configured, and computing status hashes files.
#
# The status payload carries each step's log tail so the node detail panel needs
# no third route and the standalone export's snapshot of these two is complete.

REPRO_LOG_TAIL_LINES = 20

# How long one build may serve later requests. The view opens with two requests
# milliseconds apart and each build resolves `reproduction.vars`, which the
# project may point at a shell probe; the window is short so a var that reads
# the environment is still re-resolved on the next repaint.
REPRO_GRAPH_TTL = 2.0

# How long a status request waits for the computation it joined. A computation
# that has changed files to read can run for minutes; past the budget the
# request answers with the previous result, and the finished one is announced.
REPRO_STATUS_BUDGET = 1.0

# How long a result that outlasted the budget answers later requests outright,
# so the refetch its announcement causes cannot start another long computation.
REPRO_STATUS_LATE_TTL = 5.0


@dataclass
class _StatusRun:
    """One status computation; *waited_out* once a request answered without it."""

    generation: int
    task: asyncio.Task | None = None
    waited_out: bool = False
    graph: object | None = None


@dataclass
class _StatusSlot:
    """One worktree's status computation in flight and its last result.

    *generation* counts the times the watcher or a build route said runner
    state moved: a request joins a computation only of the current generation,
    since an older one may have read the state before the change.
    """

    generation: int = 0
    run: _StatusRun | None = None
    payload: dict | None = None  # the last result that was computed, shown while a later one runs
    payload_generation: int = -1
    graph: object | None = None
    late: dict | None = None  # what a run that outlasted the budget ended with: a result or its failure
    late_generation: int = -1
    late_until: float = 0.0
    reading: asyncio.Future | None = None  # the one computation reading runner state and file content


async def _status_after_reading(state: WorktreeState, slot: _StatusSlot, run: _StatusRun) -> dict:
    """Compute once no other computation of the worktree is reading.

    A run superseded while it waited never reads: it answers with the newer
    run's result.
    """
    loop = asyncio.get_running_loop()
    while slot.reading is not None and not slot.reading.done() and slot.reading.get_loop() is loop:
        await asyncio.wait({slot.reading})
    newer = slot.run
    if newer is not None and newer is not run and newer.generation > run.generation and newer.task is not None:
        return await asyncio.shield(newer.task)
    reading = slot.reading = asyncio.ensure_future(asyncio.to_thread(_repro_status_payload, state, run))
    try:
        return await asyncio.shield(reading)
    finally:
        if slot.reading is reading and reading.done():
            slot.reading = None


_repro_status_slots: dict[str, _StatusSlot] = {}


def _invalidate_repro_status(wt_id: str) -> None:
    """Runner state moved: the next status request starts its own computation."""
    slot = _repro_status_slots.get(wt_id)
    if slot is not None:
        slot.generation += 1


# worktree id -> whether its last build-state poll saw a build running
_repro_build_running: dict[str, bool] = {}


def _note_build_state(wt_id: str, running: bool) -> None:
    """A poll that sees a build end moves runner state: the page refetches the
    status at once, before the watcher has seen the lock change."""
    if _repro_build_running.get(wt_id) and not running:
        _invalidate_repro_status(wt_id)
    _repro_build_running[wt_id] = running


def _repro_tree_signature(state: WorktreeState) -> tuple:
    """Fingerprint of every file `build_graph` reads out of the tree."""
    def _mtime(path: Path) -> int:
        try:
            return path.stat().st_mtime_ns
        except OSError:
            return -1

    revision = state.revision  # The watcher may replace the tree while a graph builds.
    root = state.root_task
    tasks = [root, *collect_all_tasks(root)] if root is not None else []
    return (
        revision,
        str(state.plan_root),
        # A check step's stamp path is fixed when the graph is built, so a moved state directory rebuilds it.
        str(_repro_state_dir(Path(state.project_root), state.plan_root)),
        # Root-level records beside task-root ones are a graph finding; a merge can bring one in.
        tuple(root_leftovers(Path(state.project_root), state.plan_root)),
        *(_mtime(p) for p in _config.config_paths(state.plan_root)),
        tuple(sorted((t.path, _mtime(t.dir_path / "task.md")) for t in tasks)),
    )


def _repro_graph(state: WorktreeState):
    """Build the graph over the worktree's already-walked tree, or reuse a
    build made in the last `REPRO_GRAPH_TTL` seconds from the same files."""
    # Graph and status arrive concurrently. Serialize only the build for this
    # worktree, never status computation or requests in another worktree.
    with state.graph_lock:
        signature = _repro_tree_signature(state)
        cached = state.graph_cache
        if cached and cached[1] == signature and time.monotonic() - cached[0] < REPRO_GRAPH_TTL:
            return cached[2]
        graph = build_graph(
            state.plan_root,
            project_root=Path(state.project_root),
            root=state.root_task,
        )
        state.graph_cache = (time.monotonic(), signature, graph)
        return graph


def _repro_graph_payload(state: WorktreeState) -> dict:
    graph = _repro_graph(state)
    payload = graph_to_dict(graph)
    # An edge names a dependency, not which of the writer's outputs it reads.
    matches = {}
    for step in graph.steps:
        for dep in step.deps:
            if dep.logical in matches:
                continue
            # Only strict children belong in the reader's "files inside" list.
            matches[dep.logical] = {
                out.path.logical: out.path.resolved != dep.resolved and covers(dep.resolved, out.path.resolved, dep.glob)
                for _, out in graph.outputs.matching(dep.resolved, dep.glob)
                if out.path.logical != dep.logical
            }
    payload["file_matches"] = {key: paths for key, paths in matches.items() if paths}
    # Inherited defaults can include private values from unrelated projects.
    payload.pop("config", None)
    return payload


def _empty_status_payload(state: WorktreeState) -> dict:
    """The status payload's shape with no step entries; the view then reads
    every step as ``unknown`` off the graph."""
    summary = {name: 0 for name in STATUSES}
    summary["total"] = 0
    return {
        "root": str(state.project_root),
        "ok": False,
        "summary": summary,
        "steps": [],
        "external_inputs": [],
    }


async def _run_repro_status(state: WorktreeState, slot: _StatusSlot, run: _StatusRun) -> dict:
    """Compute the status off the event loop; announce it if a request gave up waiting."""
    try:
        failed = False
        try:
            payload = await _status_after_reading(state, slot, run)
        except Exception as exc:
            if not run.waited_out:
                raise
            # The request that would have carried this failure has answered
            # already. Keep it for the late window, so the refetch the
            # announcement causes reports it and does not start the
            # computation over; the last computed result stays as it was.
            failed = True
            payload = {**_empty_status_payload(state), "unavailable": f"status could not be computed: {exc}"}
        if not failed and run.generation >= slot.payload_generation:  # an older run may end after a newer one
            slot.payload, slot.payload_generation = payload, run.generation
            slot.graph = run.graph
        if run.waited_out and run.generation >= slot.late_generation:
            slot.late, slot.late_generation = payload, run.generation
            slot.late_until = time.monotonic() + REPRO_STATUS_LATE_TTL
        return payload
    finally:
        if slot.run is run:
            slot.run = None
        if run.waited_out:
            await _broadcast("repro-updated", "{}", state.wt_id)


async def _repro_status_within_budget(state: WorktreeState) -> dict:
    """The worktree's status, or its previous one marked ``refreshing``.

    Concurrent requests share one computation. A request that outlasts
    `REPRO_STATUS_BUDGET` answers with the last result (an empty step list when
    there is none) and ``refreshing: true``; the computation carries on and
    announces itself with ``repro-updated`` when it ends. A computation of a
    newer generation starts reading once the older one ends.
    """
    slot = _repro_status_slots.setdefault(state.wt_id, _StatusSlot())
    if (
        slot.late is not None
        and slot.late_generation == slot.generation
        and time.monotonic() < slot.late_until
    ):
        return slot.late
    run = slot.run
    if (
        run is None
        or run.generation != slot.generation
        or run.task.get_loop() is not asyncio.get_running_loop()
    ):
        run = slot.run = _StatusRun(slot.generation)
        run.task = asyncio.create_task(_run_repro_status(state, slot, run))
        # A request that gave up never reads the outcome; keep a failure from
        # being reported as a task exception nobody retrieved.
        run.task.add_done_callback(lambda task: task.cancelled() or task.exception())
    done, _ = await asyncio.wait({run.task}, timeout=REPRO_STATUS_BUDGET)
    if done:
        return run.task.result()
    run.waited_out = True
    return {**(slot.payload or _empty_status_payload(state)), "refreshing": True}


def _repro_status_payload(state: WorktreeState, run: _StatusRun | None = None) -> dict:
    """Runner state for every declared step, each with its log tail.

    Degrades instead of failing when the lock cannot be read (Python < 3.11 has
    no ``tomllib``): the payload keeps its shape with no step entries, names the
    reason in ``unavailable``, and leaves the view to read every step as
    ``unknown`` off the graph.
    """
    project_root = Path(state.project_root)
    graph = _repro_graph(state)
    if run is not None:
        # A concurrent graph refresh can replace the cache while status reads.
        run.graph = graph
    paths = runner_paths(project_root, state.plan_root)
    try:
        report = compute_status(graph, paths, upstream=True, live_build=lock_holder(paths))
        report.selected = {e.step.name for e in report.entries}
    except ReproStateError as exc:
        return {**_empty_status_payload(state), "unavailable": str(exc)}
    payload = report.to_dict()
    del payload["findings"]  # the graph payload carries them
    for entry, assessment in zip(payload["steps"], report.reported):
        # After a review expires, changes compare with the review. The individual
        # file outcomes still compare with the last successful run, if any.
        if assessment.acceptance_invalid and entry["changes"]:
            entry["review_changed"] = True
        # Address the log by step name rather than by the path the on-disk run
        # record carries, so nothing this route reads decides what it opens.
        entry["log_tail"] = _log_tail(
            paths.log_file(entry["name"]), REPRO_LOG_TAIL_LINES, REPRO_LOG_TAIL_BYTES
        )
    return payload


async def _encoded_response(request: Request, content: str, media_type: str) -> Response:
    """Compress large dashboard payloads off-loop without buffering event streams."""
    body = content.encode("utf-8")
    headers = {"Vary": "Accept-Encoding"}
    for value in request.headers.get("accept-encoding", "").lower().split(","):
        coding, _, params = value.partition(";")
        if coding.strip() == "gzip" and not re.fullmatch(r"\s*q=0(?:\.0*)?\s*", params):
            body = await asyncio.to_thread(gzip.compress, body, compresslevel=1)
            headers["Content-Encoding"] = "gzip"
            break
    return Response(body, media_type=media_type, headers=headers)


async def _json_response(request: Request, payload: dict | list) -> Response:
    return await _encoded_response(
        request, json.dumps(payload, ensure_ascii=False, separators=(",", ":")), "application/json"
    )


@app.get("/api/repro/graph")
async def repro_graph(request: Request):
    """The reproduction graph declared by the task tree."""
    state = await resolve_worktree(request)
    if state.root_task is None:
        raise HTTPException(status_code=500, detail="Task tree not initialized")
    return await _json_response(request, await asyncio.to_thread(_repro_graph_payload, state))


@app.get("/api/repro/status")
async def repro_status(request: Request):
    """Per-step freshness of every registered step."""
    state = await resolve_worktree(request)
    if state.root_task is None:
        raise HTTPException(status_code=500, detail="Task tree not initialized")
    return await _json_response(request, await _repro_status_within_budget(state))


# --- Route: GET /files/{path} ----------------------------------------------

FILES_SANDBOX = "sandbox allow-scripts allow-popups allow-forms allow-modals allow-downloads"


def _project_path(state: WorktreeState, path: str) -> Path:
    """The real file behind *path*, when the dashboard may serve or open it.

    Readable: anything reached by walking down the project tree, following the
    symlinks in it (a symlinked data folder is the researcher's own inclusion),
    or a path the reproduction graph declares, and anything inside one.  ``..``
    is refused outright: written out it can climb back through a symlinked
    folder that the OS resolves somewhere else.
    """
    if "\0" in path:
        raise HTTPException(status_code=400, detail="Invalid path")
    if ".." in PurePosixPath(path).parts:
        raise HTTPException(status_code=403, detail="Access denied")
    root = Path(state.project_root)
    target = Path(os.path.normpath(root / path))
    if not (target.is_relative_to(root) or any(
        target == declared or target.is_relative_to(declared)
        for declared in _declared_repro_paths(state)
    )):
        raise HTTPException(status_code=403, detail="Access denied")
    return target.resolve()


def _declared_repro_paths(state: WorktreeState) -> set[Path]:
    """Absolute paths the reproduction graph names outside the project root."""
    try:
        graph = _repro_graph(state)
    except Exception:
        return set()
    refs = [ref for step in graph.steps for ref in (
        *step.deps, *(o.path for o in step.outs), *(o.sidecar for o in step.outs if o.sidecar),
    )]
    return {Path(os.path.normpath(ref.resolved)) for ref in refs if os.path.isabs(ref.resolved)}


@app.get("/files/{path:path}")
async def serve_file(path: str, request: Request):
    """Serve files from the project root (for image embeds in markdown)."""
    state = await resolve_worktree(request)
    resolved = await asyncio.to_thread(_project_path, state, path)
    if not resolved.is_file():
        raise HTTPException(status_code=404, detail="File not found")

    # A project page that runs scripts gets an opaque origin, so it cannot pass
    # the same-origin gate of the routes that start processes or write files.
    media_type = mimetypes.guess_type(resolved.name)[0] or ""
    renders = media_type == "text/html" or media_type.endswith("xml")  # HTML, SVG, XHTML, any XML
    return FileResponse(str(resolved), headers={"Content-Security-Policy": FILES_SANDBOX} if renders else None)


# --- Route: GET /api/file-peek ---------------------------------------------
#
# The step-file hover card and in-page file view.  Answers from one stat plus a
# bounded head read, so the cost is flat in file size; the entry carries the same
# ``previewable`` / ``download_only`` policy as a task attachment, and the page
# loads the file itself from /files/ only when it is previewable.  An online-only
# file or folder (Dropbox, Box, iCloud...) answers from the stat alone: reading
# or listing it would download it.

PEEK_HEAD_BYTES = 4096
PEEK_DIR_ENTRIES = 1000
_PEEK_TEXT_KINDS = {"text", "markdown", "python", "julia", "r"}


def _file_peek(resolved: Path, path: str) -> dict:
    try:
        info = resolved.stat()
    except OSError:
        return {"exists": False}
    if _online_only.is_online_only(resolved, info):
        return {"exists": True, "online_only": True, "kind": "directory" if resolved.is_dir() else "file",
                # A legacy Dropbox placeholder reports size 0, so only SF_DATALESS knows its size.
                "size": info.st_size if _online_only.file_flags(info) & _online_only.SF_DATALESS and not resolved.is_dir() else None,
                "mtime_ns": info.st_mtime_ns}
    if resolved.is_dir():
        with os.scandir(resolved) as entries:
            count = sum(1 for _, _ in zip(range(PEEK_DIR_ENTRIES + 1), entries))
        return {"exists": True, "kind": "directory", "entries": min(count, PEEK_DIR_ENTRIES),
                "entries_capped": count > PEEK_DIR_ENTRIES, "mtime_ns": info.st_mtime_ns}
    if not resolved.is_file():
        return {"exists": True, "kind": "special", "mtime_ns": info.st_mtime_ns}
    try:
        entry = artifacts.describe_resolved(resolved, path)
    except FileNotFoundError:
        return {"exists": False}
    peek = {"exists": True, **entry.as_dict(),
            "max_preview_bytes": artifacts.DEFAULT_ARTIFACT_LIMITS.max_preview_bytes}
    if peek["kind"] == "html":  # only an attachment renders in the artifact frame
        peek.update(kind="text", previewable=False, download_only=True)
    if peek["kind"] in _PEEK_TEXT_KINDS:
        try:
            with open(resolved, "rb") as fh:
                head = fh.read(PEEK_HEAD_BYTES)
        except OSError:
            return peek
        if b"\0" not in head:
            peek["head"] = head.decode("utf-8", errors="replace")
            peek["truncated"] = info.st_size > len(head)
    return peek


@app.get("/api/file-peek")
async def file_peek(request: Request, path: str = ""):
    """One project file as an attachment-shaped entry plus its opening bytes."""
    state = await resolve_worktree(request)
    resolved = await asyncio.to_thread(_project_path, state, path)
    return await asyncio.to_thread(_file_peek, resolved, path)


@dataclass
class _EmbedChannel:
    queue: asyncio.Queue
    revision: int = 0
    task: asyncio.Task | None = None
    stop: asyncio.Event | None = None


# One subscription per existing worktree stream. A shared worker combines its
# tabs' active files, so reader count never increases the HTTP connection count.
_embed_channels: dict[tuple[str, str], _EmbedChannel] = {}


@app.post("/api/embeds")
async def subscribe_embeds(request: Request):
    body = await _same_origin_json(request, _is_trusted_authority)
    state = await resolve_worktree(request)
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
            _project_path(state, path)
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
    versions, targets, indirect = {}, set(), set()
    for path in files:
        try:
            target = path.resolve()
            version = _embed_version(target)
        except (OSError, RuntimeError):
            version = None
        versions[path] = version
        if version is not None:
            targets.add(target)
        # A native watch cannot follow a missing file or a reassigned symlink.
        if version is None or path != target:
            indirect.add(path)
    return versions, targets, indirect


async def _watch_embeds(state, paths, revision, stop, queue):
    """Rearm individual native file watches after replacement or retargeting."""
    import watchfiles

    files = await asyncio.to_thread(_embed_files, state, paths)
    versions = None
    while not stop.is_set():
        current, targets, indirect = await asyncio.to_thread(_embed_snapshot, files)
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
            _enqueue_event(queue, _sse_message("embeds", payload))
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
            # Catch a write between the snapshot and native registration once.
            armed = False
            async for changes in watcher:
                check = files if changes or not armed else indirect
                armed = True
                if check and await asyncio.to_thread(
                        lambda: any(_embed_version(p) != versions[p] for p in check)):
                    break
        except FileNotFoundError:
            # A producer can remove an output just before registration.
            pass
        finally:
            await watcher.aclose()


def _preview_data_file(path: Path, extension: str, cancelled=None, *, hover=False):
    try:
        info = path.stat()
    except OSError:
        raise HTTPException(status_code=404, detail="File unavailable.") from None
    if _online_only.is_online_only(path, info):
        raise HTTPException(status_code=409, detail="This file is online-only.")
    if extension not in _data_preview.EXTENSIONS or not path.is_file():
        raise HTTPException(status_code=415, detail="This file format has no table preview.")
    try:
        data = (_data_preview.read_csv(path) if extension == ".csv"
                else _data_preview.read_binary(path, extension, cancelled))
        if hover:
            data["columns"] = data["columns"][:5]
            data["types"] = data["types"][:5]
            data["rows"] = [row[:5] for row in data["rows"][:5]]
        return Response(_data_preview.preview_json(data), media_type="application/json")
    except (_data_preview.PreviewError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except (OSError, subprocess.SubprocessError):
        raise HTTPException(status_code=422, detail="Could not open a preview for this file.") from None


@app.post("/api/data-preview")
async def data_preview(request: Request):
    body = await _same_origin_json(request, _is_trusted_authority)
    path = body.get("path")
    if not isinstance(path, str) or not path:
        raise HTTPException(status_code=400, detail="Expected a file path.")
    state = await resolve_worktree(request)
    resolved = await asyncio.to_thread(_project_path, state, path)
    extension = Path(path).suffix.lower()
    # The JSON body is fully consumed. A disconnect releases the single binary
    # reader slot when a hover ends or an embedded table leaves the reader.
    cancelled = threading.Event()
    async def watch_disconnect():
        while (await request.receive())["type"] != "http.disconnect":
            pass
        cancelled.set()

    watcher = asyncio.create_task(watch_disconnect())
    try:
        return await asyncio.to_thread(_preview_data_file, resolved, extension, cancelled,
                                       hover=body.get("hover") is True)
    finally:
        cancelled.set()
        watcher.cancel()
        await asyncio.gather(watcher, return_exceptions=True)


# --- Route: POST /api/open -------------------------------------------------
#
# Opening a file on the researcher's own machine is something the page cannot do:
# a browser can only fire a `vscode://` URI, which names one editor and cannot say
# "in this workspace".  The dashboard's server is by construction on the
# researcher's machine, so it is the component that can hand a path to the OS.


def _is_loopback_host(host: str) -> bool:
    """True when *host* names the local machine only."""
    h = (host or "").strip().strip("[]")
    if h == "localhost":
        return True
    try:
        return ipaddress.ip_address(h).is_loopback
    except ValueError:
        return False


def _authority_host(authority: str) -> str:
    """The host of a ``Host`` header, without its port or an IPv6 literal's brackets."""
    host = (authority or "").strip()
    if host.startswith("["):
        host = host.partition("]")[0].lstrip("[")
    elif host.count(":") == 1:
        host = host.rpartition(":")[0]
    return host


def _same_origin_headers(request: Request, trusted_authority) -> None:
    """Refuse a request whose headers do not show a same-origin browser.

    *trusted_authority* on the ``Host`` header closes DNS rebinding, which makes
    an attacker page genuinely same-origin; the ``Sec-Fetch-Site`` check refuses
    what a browser marks as coming from another site or an opaque-origin
    (sandboxed) page.  Enough alone for a method a browser preflights
    cross-origin, such as PATCH or DELETE.
    """
    if not request.scope.get("superra.remote") and not trusted_authority(request.headers.get("host", "")):
        raise HTTPException(status_code=403, detail="Untrusted Host header")
    fetch_site = request.headers.get("sec-fetch-site")
    if fetch_site is not None and fetch_site not in ("same-origin", "none"):
        raise HTTPException(status_code=403, detail="Cross-site request refused")


async def _same_origin_json(request: Request, trusted_authority) -> dict:
    """The JSON object body of a same-origin request, or the refusal.

    Requiring ``application/json`` forces a preflight on any cross-origin
    ``fetch``, which fails because no CORS middleware is installed; the header
    checks (``_same_origin_headers``) close the simple-form-POST path that skips
    the preflight and DNS rebinding.
    """
    _same_origin_headers(request, trusted_authority)
    content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if content_type != "application/json":
        raise HTTPException(status_code=415, detail="Expected application/json")
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Malformed JSON body")
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Expected a JSON object")
    return body


def _is_local_viewer(request: Request) -> bool:
    """True when the browser runs on this server's machine, so a file opened here
    lands in front of the person who clicked.

    Decided per request, not by the bind: an off-loopback ``--host`` serves a phone
    and the researcher's own desktop at once.  The peer must be loopback or the
    address the connection arrived on, which a remote peer cannot forge over TCP,
    and ``Host`` must name one of those addresses, which a rebinding page (its own
    domain) and a reverse proxy (the public name) both fail.  Never in doc-mode,
    where the page is a published documentation site.  Also the render-time flag
    the page reads to choose between the open route and its in-page file view.
    """
    if DOC_MODE or request.scope.get("superra.remote") or request.client is None:
        return False
    return (_names_this_machine(request, request.client.host)
            and _names_this_machine(request, _authority_host(request.headers.get("host", ""))))


def _names_this_machine(request: Request, host: str) -> bool:
    """True when *host* is loopback or the address this connection arrived on.
    A dual-stack bind reports an IPv4 peer as ``::ffff:a.b.c.d``; both sides
    compare unmapped."""
    def unmapped(h: str) -> str:
        try:
            ip = ipaddress.ip_address(h)
        except ValueError:
            return h
        return str(getattr(ip, "ipv4_mapped", None) or ip)

    host = unmapped(host)
    return _is_loopback_host(host) or host == unmapped((request.scope.get("server") or ("",))[0])


def _editor_executable() -> str | None:
    """Resolve the editor CLI, or None when none is on PATH."""
    return shutil.which(os.environ.get(EDITOR_ENV_VAR) or DEFAULT_EDITOR)


def _spawn(argv: list[str]) -> None:
    """Launch *argv* detached from this server's stdio.  No shell: the argument
    vector goes straight to ``execvp``, so a path never reaches a command line."""
    subprocess.Popen(  # noqa: S603 - argv form, shell=False
        argv,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _open_native_sync(path: Path) -> None:
    """Hand *path* to the OS default application for its type."""
    if sys.platform.startswith("win"):
        os.startfile(str(path))  # type: ignore[attr-defined]  # noqa: S606 - no shell
        return
    _spawn(["open" if sys.platform == "darwin" else "xdg-open", str(path)])


def _open_editor_sync(exe: str, folder: Path, path: Path) -> None:
    """Open *path* in the editor window already holding *folder*.

    Passing the folder first is what binds the file to that window; ``code <file>``
    alone lands in whichever window was last focused, which with several worktrees
    of one repo open is routinely the wrong one.
    """
    _spawn([exe, str(folder), str(path)])


@app.post("/api/open")
async def open_local_path(request: Request):
    """Open a project-root-relative path on the server's host.

    ``target`` is ``"native"`` (the OS default application for the file type) or
    ``"editor"`` (this worktree's editor window).  With no editor CLI on PATH the
    editor target answers ``{"status": "fallback", "uri": "vscode://file/…"}`` for
    the page to follow, which is the pre-route behavior.

    *path* is a real filesystem path, not a URL component: the caller decodes any
    percent-encoding (a markdown href arrives encoded) before sending it, since a
    JSON body passes through no decoding layer the way a URL path does.

    CSRF: the route starts processes, so it accepts only same-origin JSON
    (``_same_origin_json``) from a browser on this machine (``_is_local_viewer``).
    No check needs a token.  The gate is scoped to this route rather than app-wide
    because a legitimate off-loopback ``--host`` bind must keep serving the read
    and comment routes to other machines.
    """
    if not _is_local_viewer(request):
        raise HTTPException(status_code=403, detail="Opening files here is only for a browser on this machine")

    body = await _same_origin_json(
        request, lambda authority: _names_this_machine(request, _authority_host(authority))
    )

    rel = body.get("path")
    target = body.get("target") or "native"
    if not isinstance(rel, str) or not rel:
        raise HTTPException(status_code=400, detail="Missing or invalid path")
    if target not in ("native", "editor"):
        raise HTTPException(status_code=400, detail=f"Unknown target: {target}")

    state = await resolve_worktree(request)
    project_resolved = Path(state.project_root).resolve()
    resolved = await asyncio.to_thread(_project_path, state, rel)
    # Files only, matching /files/.  A directory is not a surface the page sends,
    # and on macOS an .app bundle is a directory that `open` would execute.
    if not resolved.is_file():
        raise HTTPException(status_code=404, detail="File not found")

    if target == "editor":
        exe = await asyncio.to_thread(_editor_executable)
        if exe is None:
            return {"status": "fallback", "uri": f"vscode://file/{resolved}"}
        await asyncio.to_thread(_open_editor_sync, exe, project_resolved, resolved)
    else:
        await asyncio.to_thread(_open_native_sync, resolved)
    return {"status": "opened", "target": target}


# --- Routes: /api/repro/build and /api/repro/explain -----------------------
#
# The page runs `superra repro build` for one card.  The server spawns the
# runner as its own process group in the page's worktree, so the build outlives
# this server, and records the job beside the runner's state.  The mutation lock
# the runner holds is the truth for "a build is running"; the job file only says
# which build the page started and how it ended.

BUILD_HOSTS_ENV_VAR = "SUPERRA_DASHBOARD_HOSTS"
# The ``--host`` this process binds (``serve``): an explicit name is trusted.
SERVE_HOST = ""


def _repro_actions_enabled() -> bool:
    """True when the page may build: a live server outside doc mode.  Unlike local
    open, an off-loopback ``--host`` bind keeps it: the operator chose that bind."""
    return not DOC_MODE


def _machine_names() -> set[str]:
    """This machine's own names, the ``--host`` it serves on, and any the operator
    lists in ``SUPERRA_DASHBOARD_HOSTS``."""
    names = {socket.gethostname(), socket.getfqdn()}
    names |= {n.split(".")[0] for n in list(names)}
    names |= {n + ".local" for n in list(names) if "." not in n}
    names |= set(os.environ.get(BUILD_HOSTS_ENV_VAR, "").split(","))
    names.add(SERVE_HOST)  # the --host name the startup URL prints
    return {n.strip().lower().rstrip(".") for n in names if n.strip()}


def _is_trusted_authority(authority: str) -> bool:
    """True when a ``Host`` header names this machine: loopback, an IP literal, or
    one of its own names.  A rebinding page sends its own domain, which is none of
    these, and an IP literal involves no DNS to rebind."""
    host = _authority_host(authority).lower().rstrip(".")
    if not host:
        return False
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return host == "localhost" or host in _machine_names()


def _validate_build_target(graph, target) -> str:
    """*target* when it selects steps of the current graph, else a 400."""
    if (not isinstance(target, str) or not target or target != target.strip()
            or target.startswith("-") or any(ord(c) < 32 for c in target)):
        raise HTTPException(status_code=400, detail="Invalid build target")
    try:
        names, unknown = select_steps(graph, [target])
    except ReproStateError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if unknown or not names:
        raise HTTPException(status_code=400, detail=f"No step or task matches {target}")
    return target


@app.get("/api/repro/estimate")
async def repro_estimate(request: Request, target: str):
    """Use the active worktree's last complete snapshot. Never trigger another scan."""
    state = await resolve_worktree(request)
    slot = _repro_status_slots.get(state.wt_id)
    if (not _repro_actions_enabled() or not slot or not slot.graph or not slot.payload
            or slot.payload_generation != slot.generation):
        return {}
    graph, snapshot = slot.graph, slot.payload
    _validate_build_target(graph, target)
    try:
        estimates = await asyncio.to_thread(build_plan.estimates, graph, snapshot["steps"], target)
    except build_plan.CycleError:
        return {}
    if slot.payload is not snapshot or slot.payload_generation != slot.generation:
        return {}
    return estimates


@app.get("/api/repro/build")
async def repro_build_state(request: Request):
    """The worktree's running build, if any, and the page's last build."""
    state = await resolve_worktree(request)
    result = await asyncio.to_thread(dashboard_jobs._build_state_sync, state)
    result["enabled"] = _repro_actions_enabled()
    _note_build_state(state.wt_id, bool(result.get("running")))
    return result


@app.post("/api/repro/build")
async def repro_build(request: Request):
    """Start `superra repro build <target> [--only] [--force]` in the page's worktree.

    The route executes the commands the tree declares, so it takes only a
    same-origin JSON request from a ``Host`` naming this machine, and only a
    target present in the current graph, passed as one argv element after ``--``.
    """
    if not _repro_actions_enabled():
        raise HTTPException(status_code=403, detail="Builds are disabled on this server")
    body = await _same_origin_json(request, _is_trusted_authority)
    state = await resolve_worktree(request)
    if state.root_task is None:
        raise HTTPException(status_code=500, detail="Task tree not initialized")
    graph = await asyncio.to_thread(_repro_graph, state)
    target = _validate_build_target(graph, body.get("target"))
    _invalidate_repro_status(state.wt_id)
    try:
        return await asyncio.to_thread(
            dashboard_jobs._start_build_sync, state, target, body.get("only") is True, body.get("force") is True)
    except ReproStateError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@app.post("/api/repro/build/stop")
async def repro_build_stop(request: Request):
    """Stop the build this page started; the runner records its stopped steps as failed."""
    if not _repro_actions_enabled():
        raise HTTPException(status_code=403, detail="Builds are disabled on this server")
    body = await _same_origin_json(request, _is_trusted_authority)
    state = await resolve_worktree(request)
    _invalidate_repro_status(state.wt_id)
    try:
        return await asyncio.to_thread(dashboard_jobs._stop_build_sync, state, body.get("id"))
    except ReproStateError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


def _repro_explain_sync(state: WorktreeState, target: str, diff: bool = False) -> dict:
    from _repro_provenance import explain, label, resolve_target, target_ref
    from _repro_state import HashCache
    project_root = Path(state.project_root)
    graph = _repro_graph(state)
    paths = runner_paths(project_root, state.plan_root)
    try:
        kind, value = resolve_target(graph, target, project_root)
    except ReproStateError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if kind == "path":
        names = [s.name for s in ([value["producer"]] if value["producer"] else []) + value["consumers"]]
    else:
        names = [value] if kind == "step" else value[1]
    cache = HashCache(paths.cache_file)
    try:
        report = compute_status(graph, paths, targets=[target_ref(graph.step(n)) for n in names],
                                cache=cache, upstream=True, live_build=lock_holder(paths))
        result = explain(report, paths, cache, kind, value, full_diff=diff, plan_name=state.plan_root.name)
    except ReproStateError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    cache.flush()
    if kind == "path":
        result["current_evidence"] = label(result["current_sources"])
    return result


@app.get("/api/repro/explain")
async def repro_explain(request: Request, target: str, diff: bool = False):
    """`superra repro explain <target> --json [--diff]` for a task, step, or declared file: why it is not fresh."""
    state = await resolve_worktree(request)
    if state.root_task is None:
        raise HTTPException(status_code=500, detail="Task tree not initialized")
    return await asyncio.to_thread(_repro_explain_sync, state, target, diff)


# --- Comment routes --------------------------------------------------------
# These use /api/ prefix to avoid ambiguity with the other catch-all
# {path:path} routes (/nav/{path}, /node/{path}), which are greedy and would
# swallow /task/x/comments as path="x/comments".  Templates should call
# /api/task/PATH/comments etc.

def _comments_summary_sync(root_task: Task) -> dict[str, int]:
    """Blocking core of ``/api/comments/summary``: one ``comments.yaml`` read per
    task.  Builds a local dict only, so it is safe to run off-loop."""
    result: dict[str, int] = {}

    def _walk(task: Task) -> None:
        comments = load_comments(task.dir_path)
        unresolved = sum(1 for c in comments if not c.resolved)
        if unresolved > 0:
            result[task.path] = unresolved
        for child in task.children:
            _walk(child)

    _walk(root_task)
    return result


@app.get("/api/comments/summary")
async def comments_summary(request: Request):
    """Return ``{taskPath: unresolvedCount}`` for all tasks with unresolved comments."""
    if not _COMMENTS_AVAILABLE:
        raise HTTPException(status_code=501, detail="Comments module not available")
    state = await resolve_worktree(request)
    if state.root_task is None:
        raise HTTPException(status_code=500, detail="Task tree not initialized")

    return await asyncio.to_thread(_comments_summary_sync, state.root_task)


@app.get("/api/search-index")
async def search_index(request: Request):
    """Return the client search index for the resolved worktree — one record per
    node ({path, slug, title, text}).  The page embeds this index at render time;
    the client re-fetches here on a structural full-reload so live search reflects
    the current tree state."""
    state = await resolve_worktree(request)
    if state.root_task is None:
        raise HTTPException(status_code=500, detail="Task tree not initialized")
    all_tasks = collect_all_tasks(state.root_task)
    return await _json_response(request, _live_search_index(state, all_tasks))


# --- Companion-file routes -------------------------------------------------
# Query parameters keep the owning task and artifact path explicit instead of
# adding another greedy catch-all route beside /nav/{path} and /node/{path}.

def _raise_artifact_http_error(exc: Exception) -> None:
    if isinstance(exc, artifacts.ArtifactSecurityError):
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if isinstance(exc, artifacts.ArtifactPathError):
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if isinstance(exc, FileNotFoundError):
        raise HTTPException(status_code=404, detail="Artifact not found") from exc
    raise exc


@app.get("/api/artifacts")
async def artifact_manifest(request: Request, task: str = ""):
    """Return the bounded companion manifest for one task in the selected worktree."""
    state = await resolve_worktree(request)
    owner = _find_task(state, task)
    if owner is None:
        raise HTTPException(status_code=404, detail=f"Task not found: {task}")
    manifest = await asyncio.to_thread(
        artifacts.build_manifest, state.plan_root, owner
    )
    if manifest.get("unavailable_reason"):
        raise HTTPException(status_code=404, detail="Task has no artifact workspace")
    return manifest


async def _artifact_item(request: Request, task: str, path: str):
    """The worktree, owning task, and description of one requested companion."""
    state = await resolve_worktree(request)
    owner = _find_task(state, task)
    if owner is None:
        raise HTTPException(status_code=404, detail=f"Task not found: {task}")
    try:
        resolved = await asyncio.to_thread(
            artifacts.resolve_artifact, state.plan_root, owner, path
        )
        item = artifacts.describe_resolved(resolved, path)
    except (
        artifacts.ArtifactPathError,
        artifacts.ArtifactSecurityError,
        FileNotFoundError,
    ) as exc:
        _raise_artifact_http_error(exc)
        raise AssertionError("unreachable")
    return state, owner, item


async def _artifact_preview_bytes(state, owner, path: str, item) -> bytes:
    """One companion's bytes under the preview cap, or the 413 that names it."""
    too_large = HTTPException(
        status_code=413,
        detail={
            "reason": "preview-byte-limit",
            "size": item.size,
            "max_bytes": artifacts.DEFAULT_ARTIFACT_LIMITS.max_preview_bytes,
        },
    )
    if not item.previewable:
        raise too_large
    try:
        return await asyncio.to_thread(
            artifacts.read_artifact_bytes,
            state.plan_root,
            owner,
            path,
            max_bytes=artifacts.DEFAULT_ARTIFACT_LIMITS.max_preview_bytes,
        )
    except artifacts.ArtifactTooLargeError as exc:
        raise too_large from exc
    except (
        artifacts.ArtifactSecurityError,
        FileNotFoundError,
    ) as exc:
        _raise_artifact_http_error(exc)
        raise AssertionError("unreachable")


@app.get("/api/artifact")
async def artifact_content(
    request: Request,
    task: str = "",
    path: str = "",
    download: bool = False,
):
    """Preview or download one companion from its owning task and worktree.

    HTML or XML, by media type, always downloads here: an HTML attachment
    renders only through ``/api/artifact-frame``.
    """
    state, owner, item = await _artifact_item(request, task, path)
    as_download = download or item.download_only or artifacts.renders_markup(item.mime)
    headers = {
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "no-store",
    }
    if not as_download:
        raw = await _artifact_preview_bytes(state, owner, path, item)
        headers["Content-Disposition"] = (
            f"inline; filename*=UTF-8''{quote(item.name, safe='')}"
        )
        return Response(content=raw, media_type=item.mime, headers=headers)

    try:
        handle = await asyncio.to_thread(
            artifacts.open_artifact_file,
            state.plan_root,
            owner,
            path,
        )
    except (
        artifacts.ArtifactSecurityError,
        FileNotFoundError,
    ) as exc:
        _raise_artifact_http_error(exc)
        raise AssertionError("unreachable")
    headers["Content-Disposition"] = (
        f"attachment; filename*=UTF-8''{quote(item.name, safe='')}"
    )
    return StreamingResponse(
        artifacts.iter_artifact_file(handle),
        media_type=item.mime,
        headers=headers,
    )


@app.get("/api/artifact-frame")
async def artifact_frame(
    request: Request,
    task: str = "",
    path: str = "",
    theme: str = "",
):
    """Render one HTML companion for the pane's iframe or a new tab.

    The response's own CSP sandboxes it without ``allow-same-origin``, so the
    page runs in an opaque origin whether or not a frame wraps it.
    """
    state, owner, item = await _artifact_item(request, task, path)
    if item.kind != "html":
        raise HTTPException(status_code=404, detail="Not an HTML attachment")
    raw = await _artifact_preview_bytes(state, owner, path, item)
    return Response(
        content=artifacts.inject_theme_script(raw, theme),
        media_type="text/html",
        headers={
            "Content-Security-Policy": f"sandbox {artifacts.HTML_FRAME_SANDBOX}; {artifacts.HTML_FRAME_CSP}",
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
            "Content-Disposition": f"inline; filename*=UTF-8''{quote(item.name, safe='')}",
        },
    )


@app.post("/api/task/{path:path}/comment")
async def create_comment(path: str, request: Request):
    """Create a comment on a task, from a same-origin JSON request only."""
    if not _COMMENTS_AVAILABLE:
        raise HTTPException(status_code=501, detail="Comments module not available")
    body = await _same_origin_json(request, _is_trusted_authority)
    task = _find_task(await resolve_worktree(request), path)
    if task is None:
        raise HTTPException(status_code=404, detail=f"Task not found: {path}")
    comment = add_comment(
        task_dir=task.dir_path,
        section=body.get("section", ""),
        block_index=body.get("block_index", 0),
        text_preview=body.get("text_preview", ""),
        body=body.get("body", ""),
        author=body.get("author"),
    )
    return {"id": comment.id, "status": "created"}


@app.get("/api/task/{path:path}/comments")
async def list_comments(path: str, request: Request):
    """List comments for a task."""
    if not _COMMENTS_AVAILABLE:
        raise HTTPException(status_code=501, detail="Comments module not available")
    task = _find_task(await resolve_worktree(request), path)
    if task is None:
        raise HTTPException(status_code=404, detail=f"Task not found: {path}")
    comments = load_comments(task.dir_path)
    return [
        {
            "id": c.id,
            "author": c.author,
            "timestamp": c.timestamp,
            "resolved": c.resolved,
            "body": c.body,
            "anchor": {
                "section": c.anchor.section,
                "block_index": c.anchor.block_index,
                "text_preview": c.anchor.text_preview,
            },
        }
        for c in comments
    ]


@app.patch("/api/task/{path:path}/comment/{comment_id}")
async def toggle_comment(path: str, comment_id: int, request: Request):
    """Toggle resolved status or edit body of a comment.

    Without a JSON body (or empty body): toggle resolved.
    With JSON ``{"body": "..."}`` : update the comment text.
    """
    if not _COMMENTS_AVAILABLE:
        raise HTTPException(status_code=501, detail="Comments module not available")
    _same_origin_headers(request, _is_trusted_authority)
    task = _find_task(await resolve_worktree(request), path)
    if task is None:
        raise HTTPException(status_code=404, detail=f"Task not found: {path}")

    # Try to read a JSON body; if absent or empty, fall back to resolve toggle
    try:
        data = await request.json()
    except Exception:
        data = {}

    if "body" in data:
        result = edit_comment(task.dir_path, comment_id, data["body"])
        if result is None:
            raise HTTPException(status_code=404, detail=f"Comment not found: {comment_id}")
        return {"id": result.id, "body": result.body}

    result = resolve_comment(task.dir_path, comment_id)
    if result is None:
        raise HTTPException(status_code=404, detail=f"Comment not found: {comment_id}")
    return {"id": result.id, "resolved": result.resolved}


@app.delete("/api/task/{path:path}/comment/{comment_id}")
async def remove_comment(path: str, comment_id: int, request: Request):
    """Delete a comment."""
    if not _COMMENTS_AVAILABLE:
        raise HTTPException(status_code=501, detail="Comments module not available")
    _same_origin_headers(request, _is_trusted_authority)
    task = _find_task(await resolve_worktree(request), path)
    if task is None:
        raise HTTPException(status_code=404, detail=f"Task not found: {path}")
    deleted = delete_comment(task.dir_path, comment_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Comment not found: {comment_id}")
    return {"status": "deleted"}


# --- Worktree routes -------------------------------------------------------

def _list_worktrees_sync() -> dict:
    """Discover selectors and their activity in one off-loop pass."""
    launch_dir = str(PLAN_ROOT.resolve().parent)
    all_wts = discover_worktrees()
    if not all_wts:
        # Not in a git repo — return a single-entry fallback
        plan_title: str | None = None
        task_md = PLAN_ROOT / "task.md"
        if task_md.is_file():
            try:
                plan_title = _parse_plan_title(task_md)
            except Exception:
                pass
        return {
            "launch_wt_id": _launch_wt_id,
            "worktrees": [
                {
                    "path": launch_dir,
                    "wt_id": _launch_wt_id,
                    "branch": None,
                    "plan_title": plan_title,
                    "has_plan": True,
                    "is_agent": False,
                    "last_activity": None,
                }
            ],
        }

    filtered = filter_worktrees(all_wts)
    ordered = sort_worktrees(filtered)

    # Reverse the basename map so each worktree carries its ?wt= selector token.
    wt_id_by_plan_root: dict[str, str] = {
        str(pr.resolve()): wt_id for wt_id, pr in _discovered_worktree_map(all_wts).items()
    }

    entries = []
    for w in ordered:
        wt_id = (
            wt_id_by_plan_root.get(str(Path(w.plan_root).resolve()))
            if w.plan_root is not None
            else None
        )
        entries.append(
            {
                "path": w.path,
                "wt_id": wt_id,
                "branch": w.branch,
                "plan_title": w.plan_title,
                "has_plan": w.plan_root is not None,
                "plan_root": w.plan_root,
                "is_agent": w.is_agent,
                "last_activity": w.last_activity,
            }
        )

    return {
        "launch_wt_id": _launch_wt_id,
        "worktrees": entries,
    }


@app.get("/api/worktrees")
async def list_worktrees(request: Request):
    """Return discovered worktrees with plan info, ordered by last activity.

    Each entry carries the ``wt_id`` selector token (the worktree's ``?wt=`` name,
    matching ``_discovered_worktree_map``'s basename map with longest-unique-suffix
    disambiguation).
    ``launch_wt_id`` names the default worktree (the one the server launched in);
    the client marks the *current* selection from the URL's ``?wt=`` and falls
    back to ``launch_wt_id`` when the URL names none.  There is no server-global
    "current worktree": under per-request resolution it would only drift.
    """
    result = await asyncio.to_thread(_list_worktrees_sync)
    if request.scope.get("superra.remote"):
        def visible(entry):
            root = entry.get("plan_root") or Path(entry["path"]) / TASK_ROOT_DIRNAME
            return _remote.permits(Path(root))
        result["worktrees"] = await asyncio.to_thread(lambda: list(filter(visible, result["worktrees"])))
    return result


# The former ``POST /api/worktree/switch`` is retired.  "Switching" is now a
# client navigation to a different ``?wt=`` URL (per-request resolution, task 03);
# there is no global mutation and no all-clients full-reload broadcast.  The
# selector's onchange pushes a new ``?wt=`` and re-renders that worktree in place.


# --- Route: GET /nav/{path} (nav-only lazy children) -----------------------
# {path:path} is greedy — MUST come after comment routes, or it would swallow
# suffixes like /comments or /comment/123.  Returns body-free children so deep
# sidebar nodes lazy-load without pulling task bodies.

@app.get("/nav/{path:path}", response_class=HTMLResponse)
async def get_nav(path: str, request: Request):
    """Return a navigation-only fragment with the children of the task at *path*."""
    task = _find_task(await resolve_worktree(request), path)
    if task is None:
        raise HTTPException(status_code=404, detail=f"Task not found: {path}")
    html = await asyncio.to_thread(_render_nav_children, task)
    return await _encoded_response(request, html, "text/html")


# --- Route: GET /node/{path} (active-node body-only partial) ----------------
# {path:path} is greedy; keep after the comment routes.  Renders only the body
# half (meta pills + sections) of a single task, byte-for-byte the same section
# markup the index emits, so the client's renderMarkdown/loadComments consume it
# unchanged.

@app.get("/node/{path:path}", response_class=HTMLResponse)
async def get_node(path: str, request: Request):
    """Return the body-only HTML fragment for the task at *path*."""
    state = await resolve_worktree(request)
    task = _find_task(state, path)
    if task is None:
        raise HTTPException(status_code=404, detail=f"Task not found: {path}")
    html = _render_node_body(task, state.project_root)
    return HTMLResponse(content=html)


# --- Route: GET /export (standalone subtree download) ----------------------
# The "Share" button backs onto this: it renders the same standalone single-file
# HTML the CLI `generate --root <path>` produces, scoped to a subtree, and serves
# it with Content-Disposition: attachment so the browser saves a portable file.

@app.get("/export")
async def export_subtree(request: Request, root: str = ""):
    """Return a self-contained standalone HTML dashboard scoped to *root*'s
    subtree as a file download.

    Empty *root* exports the whole tree.  The rendered HTML is identical to
    ``plan_dashboard.py generate [--root <path>]``: server-less, all fragments
    embedded inline, opens via ``file://``.  Resolves the worktree per request
    (defaulting to the launch worktree) and exports exactly that one worktree.
    ``render_standalone_html`` takes its render state as parameters, so this
    render cannot perturb the running server's live state.  It re-walks the
    tree, renders every fragment, and base64-encodes figures/vendor assets, so
    the call runs off-loop — other requests and the SSE heartbeat stay live
    while a large export renders.
    """
    state = await resolve_worktree(request)
    if state.root_task is None:
        raise HTTPException(status_code=500, detail="Task tree not initialized")
    if root and _find_task(state, root) is None:
        raise HTTPException(status_code=404, detail=f"Task not found: {root}")

    html = await asyncio.to_thread(render_standalone_html, state.plan_root, root=root or None)

    slug = root.rsplit("/", 1)[-1] if root else (state.root_task.slug or "plan")
    # Sanitize before interpolating into the quoted Content-Disposition value:
    # keep only filename-safe chars so a stray `"` (or path/control char) in a
    # slug cannot break out of the header. Falls back to "plan" if nothing left.
    safe_slug = re.sub(r"[^A-Za-z0-9._-]", "-", slug or "").strip("-") or "plan"
    filename = f"{safe_slug}-dashboard.html"
    return HTMLResponse(
        content=html,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ---------------------------------------------------------------------------
# Static HTML generation — single-file, server-less export from base.html
# ---------------------------------------------------------------------------
# The `generate` subcommand renders the SAME base.html template the live server
# serves, in standalone mode: every fragment the live client fetches (/nav,
# /nav/<path>, /node/<path>, /api/repro/*) is
# pre-rendered here with the identical Jinja partials/render helpers and
# embedded inline, and base.html's standalone fetch shim resolves the client's
# fetch() calls from that embedded map. There is exactly one dashboard source
# (base.html + its partials); no duplicate template string.


def _build_standalone_fragments(state: WorktreeState) -> dict[str, object]:
    """Pre-render every server fragment the standalone client fetches.

    Mirrors the live routes (/nav, /nav/<path>, /node/<path>, /api/repro/*)
    byte-for-byte (JSON fragments value-for-value) by reusing the same render helpers, keyed by the exact URL
    the client requests so base.html's standaloneFetch resolves them offline.
    Takes the render state explicitly via *state* (its ``root_task`` and
    ``project_root``) instead of module globals.
    """
    root_task = state.root_task
    assert root_task is not None
    fragments: dict[str, object] = {}

    # /nav — the body-free sidebar tree (root-or-children logic, depth<3 inline).
    env = _get_jinja_env()
    fragments["/nav"] = _render_root_or_children(root_task)

    # Per-task fragments: /node/<path>, and /nav/<path> for any non-leaf (the
    # depth>=3 lazy branches the sidebar requests on first open), keyed by the
    # bare path: the client fetches both with raw string concatenation, so their
    # URLs carry the path un-encoded. Include the root itself, not just its
    # descendants: the client fetches the root's /node/ body on initial load.
    # collect_all_tasks
    # excludes the root, so without it the root card shows "Could not load this
    # task" — and a leaf-only subtree export (root with no children) embeds no
    # node body at all. /nav/<path> stays descendants-only (the root is served
    # by the main /nav fragment, never /nav/).
    all_tasks = collect_all_tasks(root_task)
    for task in [root_task, *all_tasks]:
        fragments[f"/node/{task.path}"] = _render_node_body(task, state.project_root)
        if task.children and task.path:
            fragments[f"/nav/{task.path}"] = _render_nav_children(task)

    # Reproduction view — a snapshot of the graph and of the freshness state at
    # export time.
    fragments["/api/repro/graph"] = _repro_graph_payload(state)
    fragments["/api/repro/status"] = _repro_status_payload(state)

    return fragments


def _rebase_subtree(task: Task, root_path: str) -> Task:
    """Return a copy of *task*'s subtree with every path re-based so *root_path*
    becomes the empty-string root.

    The whole standalone + navigation machinery (depth-based inline-vs-lazy nav,
    breadcrumb, the ``''`` JS root, ``TASK_PATHS``, the ``task-root`` nav id)
    keys on ``task.path`` and treats the empty path as the root.  A subtree node
    carries its full tree path (e.g. ``a/b/c``); stripping the ``root_path + '/'``
    prefix from it and every descendant re-roots the subtree so that identical
    machinery renders it as if it were a whole tree.  ``depends_on`` holds sibling
    slugs (last path segment), which are unaffected by re-basing, and ``dir_path``
    is left untouched so figure/file resolution still points at the real dirs.
    """
    prefix = f"{root_path}/" if root_path else ""

    def _rebase(node: Task) -> Task:
        new_path = node.path[len(prefix):] if prefix and node.path.startswith(prefix) else node.path
        if node.path == root_path:
            new_path = ""
        return replace(node, path=new_path, children=[_rebase(c) for c in node.children])

    return _rebase(task)


# ---------------------------------------------------------------------------
# Standalone embedding — figures (base64 data URIs) and vendored render libs
# (_resource_dir / _VENDOR_DIR / _TEMPLATES_DIR are defined above, by the
# GET /static/{name} route, which needs them too)
# ---------------------------------------------------------------------------

# Image extension -> MIME, for the data: URI of an embedded figure.
_IMG_MIME = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".svg": "image/svg+xml",
    ".webp": "image/webp",
}

# Markdown `![alt](src)` and HTML `<img src=...>` (single/double/unquoted) refs.
_MD_IMG_RE = re.compile(r"!\[[^\]]*\]\(\s*([^)\s]+)")
_HTML_IMG_RE = re.compile(r"""<img\b[^>]*?\bsrc\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""", re.IGNORECASE)


def _iter_body_image_srcs(body: str) -> list[str]:
    """Extract every image src referenced in a raw markdown body — both
    ``![alt](src)`` and ``<img src=...>`` forms — preserving first-seen order."""
    srcs: list[str] = []
    seen: set[str] = set()
    for m in _MD_IMG_RE.finditer(body):
        s = m.group(1).strip()
        if s and s not in seen:
            seen.add(s)
            srcs.append(s)
    for m in _HTML_IMG_RE.finditer(body):
        s = (m.group(1) or m.group(2) or m.group(3) or "").strip()
        if s and s not in seen:
            seen.add(s)
            srcs.append(s)
    return srcs


def _is_embeddable_src(src: str) -> bool:
    """A relative figure path we should embed — not absolute, not a URL, not an
    already-inlined data URI."""
    low = src.lower()
    return not (
        src.startswith("/")
        or low.startswith("http://")
        or low.startswith("https://")
        or low.startswith("data:")
    )


def _build_standalone_images(
    scoped_root: Task,
    plan_root: Path | None = None,
) -> dict[str, str]:
    """Build the ``{ client-key: data-URI }`` map the standalone ``img[src]`` loop
    consults before its relative-path fallback.

    For every task in the (re-based) export tree, find the relative image refs in
    its raw markdown ``body``, resolve each against the task's **real on-disk** dir
    (``dir_path``, left un-rebased by ``_rebase_subtree`` precisely so figure bytes
    stay reachable), read the bytes, and base64-encode with the extension's MIME.

    The key is the exact string the client computes in the ``img[src]`` loop:
    ``task.path + '/' + src`` for a task body, and the bare ``src`` for the root
    body (empty path) — using the re-based ``task.path``, not ``dir_path``.
    Unreadable files / unknown extensions are skipped (the client then falls back
    to its relative-path rewrite, unchanged).
    """
    images: dict[str, str] = {}
    for task in [scoped_root, *collect_all_tasks(scoped_root)]:
        if not task.body:
            continue
        for src in _iter_body_image_srcs(task.body):
            if not _is_embeddable_src(src):
                continue
            key = f"{task.path}/{src}" if task.path else src
            if key in images:
                continue
            clean = src.split("?", 1)[0].split("#", 1)[0]
            ext = Path(clean).suffix.lower()
            mime = _IMG_MIME.get(ext)
            if mime is None:
                continue
            parts = Path(clean).parts
            if (
                plan_root is not None
                and parts
                and parts[0] == "attachments"
            ):
                try:
                    artifacts.resolve_artifact(plan_root, task, clean)
                    with artifacts.open_artifact_file(
                        plan_root,
                        task,
                        clean,
                    ) as handle:
                        raw = handle.read()
                except (
                    OSError,
                    artifacts.ArtifactPathError,
                    artifacts.ArtifactSecurityError,
                ):
                    continue
            else:
                raw_path = task.dir_path / clean
                img_path = raw_path.resolve()
                if plan_root is not None:
                    project_root = plan_root.resolve().parent
                    if not img_path.is_relative_to(project_root):
                        continue
                    try:
                        rel_parts = raw_path.absolute().relative_to(project_root.absolute()).parts
                    except ValueError:
                        continue
                    try:
                        with artifacts.open_regular_file_nofollow(
                            project_root, rel_parts
                        ) as handle:
                            raw = handle.read()
                    except (OSError, artifacts.ArtifactSecurityError):
                        continue
                else:
                    try:
                        raw = img_path.read_bytes()
                    except OSError:
                        continue
            b64 = base64.b64encode(raw).decode("ascii")
            images[key] = f"data:{mime};base64,{b64}"
    return images


def _standalone_image_artifact_keys(
    plan_root: Path,
    scoped_root: Task,
    standalone_images: dict[str, str],
) -> dict[tuple[str, str], str]:
    """Map exported companion images to their existing ``STANDALONE_IMAGES`` key.

    Reusing that data URI keeps a task-body figure and its Files-view entry from
    embedding the same bytes twice. Non-companion project figures are left to
    the existing image path unchanged.
    """
    keys: dict[tuple[str, str], str] = {}
    for task in [scoped_root, *collect_all_tasks(scoped_root)]:
        if not task.body:
            continue
        for src in _iter_body_image_srcs(task.body):
            if not _is_embeddable_src(src):
                continue
            clean = src.split("?", 1)[0].split("#", 1)[0]
            try:
                resolved = artifacts.resolve_artifact(plan_root, task, clean)
                relative = resolved.relative_to(task.dir_path.resolve()).as_posix()
            except (
                OSError,
                ValueError,
                artifacts.ArtifactPathError,
                artifacts.ArtifactSecurityError,
            ):
                continue
            client_key = f"{task.path}/{src}" if task.path else src
            if client_key not in standalone_images:
                continue
            keys.setdefault((task.path, relative), client_key)
    return keys


# KaTeX @font-face blocks reference woff2 (and woff/ttf fallbacks) via url(...);
# match a whole @font-face block so we can rewrite just its src to one data URI.
_FONTFACE_RE = re.compile(r"@font-face\s*\{[^}]*\}", re.IGNORECASE)
_FONT_URL_RE = re.compile(r"url\(\s*(?:fonts/)?(KaTeX_[A-Za-z0-9_-]+)\.woff2\s*\)", re.IGNORECASE)


def _inline_katex_css(css: str, fonts_dir: Path) -> str:
    """Rewrite each KaTeX ``@font-face`` so its ``src`` is a single base64 ``data:``
    woff2 URI, dropping the woff/ttf fallback sources (woff2 only).

    KaTeX's CSS references its fonts via ``url(fonts/KaTeX_*.woff2)``; this reads the
    vendored woff2 bytes and replaces the whole ``src:`` declaration with one
    ``url(data:font/woff2;base64,...) format("woff2")`` so the inlined ``<style>``
    needs no external font fetch.
    """

    def _replace_block(block_match: re.Match[str]) -> str:
        block = block_match.group(0)
        font_match = _FONT_URL_RE.search(block)
        if font_match is None:
            return block
        woff2 = fonts_dir / f"{font_match.group(1)}.woff2"
        try:
            raw = woff2.read_bytes()
        except OSError:
            return block
        b64 = base64.b64encode(raw).decode("ascii")
        data_src = f'src:url(data:font/woff2;base64,{b64}) format("woff2")'
        # Replace the original src:...; (which lists woff2/woff/ttf) with our one.
        return re.sub(r"src\s*:[^;}]*", data_src, block, count=1)

    return _FONTFACE_RE.sub(_replace_block, css)


_TABLE_TARGET = r"""(?:<([^>\n]+)>|([^\s]+))\s+(?:"embed"|'embed'|\(embed\))"""
_TABLE_LINK = re.compile(r"(?<!!)\[[^\]\n]*\]\(\s*" + _TABLE_TARGET + r"\s*\)")
_TABLE_DEFINITION = re.compile(r"^ {0,3}\[([^\]]+)\]:\s*" + _TABLE_TARGET + r"\s*$")


def _table_destinations(body: str):
    """Find direct and reference-style embeds outside documented examples."""
    lines = body.splitlines()
    definitions = {}
    labels = set()
    for i in prose_lines(lines):
        line = re.sub(r"(`+).*?\1", "", lines[i])
        definition = _TABLE_DEFINITION.match(line)
        if definition:
            definitions.setdefault(definition[1].casefold(), definition[2] or definition[3])
            continue
        for match in _TABLE_LINK.finditer(line):
            yield match[1] or match[2]
        for match in re.finditer(r"(?<!!)\[([^\]]+)\](?:\[([^\]]*)\]|(?!\())", line):
            labels.add((match[2] or match[1]).casefold())
    for label, target in definitions.items():
        if label in labels:
            yield target


def _add_standalone_tables(root: Task, contents: dict) -> None:
    """Sample only explicitly embedded, already packed attachment bytes.

    A Markdown destination is only a lookup key, never a filesystem path.
    Keep data samples separate from the raw attachment budget.
    """
    remaining = 2 << 20
    attempts = 20
    for task in [root, *collect_all_tasks(root)]:
        files = contents.get(task.path, {})
        if not any(Path(key).suffix.lower() in _data_preview.EXTENSIONS for key in files):
            continue
        sources = {"": task.body or ""}
        for key, payload in files.items():
            if key.lower().endswith((".md", ".markdown")):
                sources[key] = base64.b64decode(payload["data"]).decode("utf-8", errors="replace")
        for source, body in sources.items():
            for target in _table_destinations(body):
                href = unquote(target)
                key = posixpath.normpath(posixpath.join(posixpath.dirname(source), href))
                payload = files.get(key)
                suffix = Path(key).suffix.lower()
                if not payload or suffix not in _data_preview.EXTENSIONS or "table" in payload or "tableError" in payload:
                    continue
                if not attempts or not remaining:
                    payload["tableError"] = "This export reached its table preview limit."
                    continue
                attempts -= 1
                try:
                    sample = _data_preview.packed_preview(base64.b64decode(payload["data"]), suffix)
                    size = len(_data_preview.preview_json(sample))
                    if size > remaining:
                        payload["tableError"] = "This export reached its table preview limit."
                        continue
                    payload["table"] = sample
                    remaining -= size
                except _data_preview.PreviewError as exc:
                    payload["tableError"] = str(exc)
                except (OSError, ValueError, subprocess.SubprocessError):
                    payload["tableError"] = "Table preview unavailable in this export."


def _build_standalone_assets(*, include_tables: bool = False) -> dict[str, str]:
    """Read the vendored render libraries + the dashboard's own CSS/JS and return
    the inlined strings the standalone template emits in place of the live
    ``/static/{name}`` routes (both read the same vendored files; live mode
    serves them, standalone inlines them).

    Returns ``htmx_js`` / ``sse_js`` / ``markdown_it_js`` / ``katex_js`` / ``hatex_js`` /
    ``texmath_js`` / ``hljs_js`` / ``hljs_julia_js`` / ``notebook_js`` /
    ``purify_js`` / ``dashboard_js`` (raw JS, emitted as inline ``<script>`` bodies) and
    ``katex_css`` / ``dashboard_css`` (raw CSS, emitted as inline ``<style>``
    bodies; ``katex_css`` additionally has every ``@font-face`` rewritten to a
    base64 woff2 ``data:`` URI).
    """
    def _read_js(directory: Path, name: str) -> str:
        # Guard against a future re-pin/edit whose body contains a literal
        # </script> that would prematurely close the inline block (none do today).
        text = _asset_bytes(directory, name).decode("utf-8")
        return re.sub(r"</(script)", r"<\\/\1", text, flags=re.IGNORECASE)

    fonts_dir = _VENDOR_DIR / "fonts"
    katex_css = (_VENDOR_DIR / "katex.min.css").read_text(encoding="utf-8")
    katex_css = _inline_katex_css(katex_css, fonts_dir)
    katex_css = re.sub(r"</(style)", r"<\\/\1", katex_css, flags=re.IGNORECASE)
    dashboard_css = (_TEMPLATES_DIR / "dashboard.css").read_text(encoding="utf-8")
    dashboard_css = re.sub(r"</(style)", r"<\\/\1", dashboard_css, flags=re.IGNORECASE)
    return {
        "htmx_js": _read_js(_VENDOR_DIR, "htmx.min.js"),
        "sse_js": _read_js(_VENDOR_DIR, "sse.js"),
        "markdown_it_js": _read_js(_VENDOR_DIR, "markdown-it.min.js"),
        "hatex_js": _read_js(_VENDOR_DIR, "hatex.js") if include_tables else "",
        "katex_js": _read_js(_VENDOR_DIR, "katex.min.js"),
        "texmath_js": _read_js(_VENDOR_DIR, "texmath.min.js"),
        "hljs_js": _read_js(_VENDOR_DIR, "highlight.min.js"),
        "hljs_julia_js": _read_js(_VENDOR_DIR, "languages/julia.min.js"),
        "notebook_js": _read_js(_VENDOR_DIR, "notebook.min.js"),
        "purify_js": _read_js(_VENDOR_DIR, "purify.min.js"),
        "dashboard_js": _read_js(_TEMPLATES_DIR, "dashboard.js"),
        "katex_css": katex_css,
        "dashboard_css": dashboard_css,
    }


# Strip markdown punctuation/fences from a body so the search index matches on
# readable words rather than `#`, backticks, link syntax, etc.  Cheap and lossy
# by design — substring search over titles + body prose is the goal.
_MD_NOISE_RE = re.compile(r"(```.*?```|`[^`]*`)", re.DOTALL)
_MD_PUNCT_RE = re.compile(r"[#>*_\[\]()|`]+")


def _search_text(body: str) -> str:
    """Flatten a raw markdown body to indexable plain text: drop fenced/inline
    code, strip markdown punctuation, and collapse whitespace."""
    if not body:
        return ""
    text = _MD_NOISE_RE.sub(" ", body)
    text = _MD_PUNCT_RE.sub(" ", text)
    return " ".join(text.split())


def _live_search_index(state: WorktreeState, all_tasks: list[Task]) -> list[dict[str, str]]:
    if state.search_index is None:
        state.search_index = _build_search_index(state.root_task, all_tasks)
    return state.search_index


def _build_search_index(root_task: Task, all_tasks: list[Task]) -> list[dict[str, str]]:
    """Build the client search index: one record per node (root included) with
    its tree ``path``, ``slug``, ``title``, and flattened body ``text``.

    Shared by the embedded index (rendered into base.html) and the live
    ``/api/search-index`` endpoint, so server and standalone search the same
    fields.  ``collect_all_tasks`` excludes the root, so it is prepended here.
    """
    index: list[dict[str, str]] = []
    for task in [root_task, *all_tasks]:
        index.append({
            "path": task.path,
            "slug": task.slug,
            "title": task.title or "",
            "status": task.status,
            "text": _search_text(task.body),
        })
    return index


def render_standalone_html(
    plan_root: Path,
    output_path: Path | None = None,
    root: str | None = None,
    repo_file_base: str = "",
    repo_root_prefix: str = "",
    doc_mode: bool = False,
    doc_local_links: list[str] | None = None,
) -> str:
    """Render the self-contained standalone dashboard HTML and return it.

    Builds an explicit, throwaway ``WorktreeState`` for the scoped root and
    project root and threads it through the render helpers — no module-global
    render state is touched, so this cannot perturb a live server.  Renders
    base.html in standalone mode with every server fragment pre-rendered and
    embedded inline, and returns the HTML string (no file write).  When *root*
    names a task path, the export is scoped to that subtree: the node is
    located in the full tree, re-based so it becomes the root, and the
    embedded data / pre-rendered fragments / nav cover exactly that subtree.
    Whole-tree export (``root=None``) is unchanged.  *output_path* (when given)
    only fixes where ``<img>`` sources resolve from a ``file://`` open; the
    HTML itself is not written here.
    *repo_file_base* optionally points file links at a repository browser base
    such as ``https://github.com/owner/repo/blob/sha`` instead of local editor
    links.  *repo_root_prefix* is the resolved root's path relative to the repo
    root (e.g. ``docs/showcase-demo``); repo-file links use it instead of the
    bare root basename so a tree nested below the repo root keeps its leading
    path.  Empty falls back to the basename (a tree at the repo root, e.g.
    ``superRA``).  *doc_mode* (opt-in) renders the tree as documentation: task-workflow
    chrome (status badges, summary stats/progress, layout toggle, children
    dependency view) is suppressed, and a genuine body file link resolves
    repo-root-relative (the doc authoring contract) rather than against the doc
    node's dir.  *doc_local_links* names basenames the build emits beside the
    exported site (e.g. the showcase exports) so a doc-mode link to one stays a
    plain relative href instead of being rebased to *repo_file_base*.
    Default output is unchanged.
    """
    full_root = walk_plan(plan_root)
    project_root = str(plan_root.resolve().parent)

    if root:
        full_index: dict[str, Task] = {}
        _build_index(full_root, full_index)
        located = full_index.get(root)
        if located is None:
            raise KeyError(f"Task not found: {root}")
        # The dir the subtree's figures resolve against (its real on-disk dir).
        subtree_dir = located.dir_path
        scoped_root = _rebase_subtree(located, root)
    else:
        scoped_root = full_root
        subtree_dir = plan_root

    state = WorktreeState(wt_id="", plan_root=plan_root, project_root=project_root, root_task=scoped_root)

    all_tasks = collect_all_tasks(scoped_root)
    fragments = _build_standalone_fragments(state)

    # Where the embedded task tree sits relative to the dashboard file, so
    # standalone <img> sources resolve from a file:// open.  Tasks reference
    # figures relative to their dir, and re-based task paths are relative to the
    # subtree root, so the prefix is the subtree dir relative to the output file.
    standalone_plan_dir = ""
    if output_path is not None:
        output_parent = output_path.resolve().parent
        try:
            plan_rel = subtree_dir.resolve().relative_to(output_parent)
            standalone_plan_dir = f"{plan_rel.as_posix()}/" if plan_rel.as_posix() != "." else ""
        except ValueError:
            standalone_plan_dir = ""
        # The committed default (dashboard.html written INTO the subtree dir)
        # means task dirs sit beside the file, so no prefix is needed.
        if output_parent == subtree_dir.resolve():
            standalone_plan_dir = ""

    # Figures: a { client-key -> data-URI } map the standalone img loop consults
    # before its relative-path fallback, so figures survive a moved/offline file.
    standalone_images = _build_standalone_images(scoped_root, plan_root)
    standalone_artifacts = artifacts.build_standalone_artifacts(
        plan_root,
        scoped_root,
        repo_file_base=repo_file_base,
        repo_root_prefix=repo_root_prefix.strip("/") or plan_root.resolve().name,
        image_artifact_keys=_standalone_image_artifact_keys(
            plan_root,
            scoped_root,
            standalone_images,
        ),
    )
    for task_path, manifest in standalone_artifacts["manifests"].items():
        fragments[f"/api/artifacts?task={task_path}"] = manifest
    _add_standalone_tables(scoped_root, standalone_artifacts["contents"])
    # Only an export with a readable PDF needs the local renderer and worker.
    standalone_pdf = {}
    if any(entry["kind"] == "pdf" and entry["previewable"] and entry["export"]["status"] != "omitted"
           for manifest in standalone_artifacts["manifests"].values() for entry in manifest["files"]):
        for name in ("pdf.min.mjs", "pdf.worker.min.mjs"):
            packed = gzip.compress(_asset_bytes(_VENDOR_DIR, name), mtime=0)
            standalone_pdf[name] = base64.b64encode(packed).decode("ascii")
    # Render libraries: inlined JS/CSS read from the vendored files (font-inlined
    # KaTeX CSS), emitted in standalone mode instead of the CDN tags.
    standalone_assets = _build_standalone_assets(include_tables=any(
        path.lower().endswith(".tex")
        for files in standalone_artifacts["contents"].values() for path in files
    ))

    env = _get_jinja_env()
    template = env.get_template("base.html")
    # XSS-safe: the embedded fragments and data are injected via Jinja's `| tojson`
    # filter, which escapes `<`, `>`, `&`, and line separators (so an embedded
    # `</script>` cannot prematurely close the <script> block).
    # The resolved root every task-path -> file link resolves against is the dir
    # paths are relative to: the subtree dir for a --root export (paths re-based
    # to it), else the plan root.  ``subtree_dir`` is exactly that dir.
    resolved_root = str(subtree_dir.resolve())
    return template.render(
        root_task=scoped_root,
        all_tasks=all_tasks,
        project_root=project_root,
        resolved_root=resolved_root,
        root_prefix=Path(resolved_root).name,
        standalone=True,
        standalone_fragments=fragments,
        standalone_plan_dir=standalone_plan_dir,
        standalone_images=standalone_images,
        standalone_artifacts=standalone_artifacts,
        standalone_pdf=standalone_pdf,
        standalone_assets=standalone_assets,
        repo_file_base=repo_file_base.rstrip("/"),
        repo_root_prefix=repo_root_prefix.strip("/"),
        doc_mode=doc_mode,
        doc_local_links=doc_local_links or [],
        search_index=_build_search_index(scoped_root, all_tasks),
    )


def generate_dashboard(
    plan_root: Path,
    output_path: Path | None = None,
    root: str | None = None,
    repo_file_base: str = "",
    repo_root_prefix: str = "",
    doc_mode: bool = False,
    doc_local_links: list[str] | None = None,
) -> Path:
    """Generate a self-contained static HTML dashboard from base.html.

    Renders base.html in standalone mode with all server fragments pre-rendered
    and embedded inline, so the output opens via ``file://`` with zero network
    calls for task data.  Import-compatible with the previous implementation:
    same name, defaults ``output_path`` to ``plan_root / "dashboard.html"``,
    writes the file, prints the path, and returns it.  *root* scopes the export
    to a subtree (see ``render_standalone_html``).  *doc_mode* renders the tree
    as a documentation site (chrome suppressed); *doc_local_links* names sibling
    artifacts left as relative links — see ``render_standalone_html``.
    """
    if output_path is None:
        output_path = plan_root / "dashboard.html"

    html = render_standalone_html(
        plan_root, output_path, root, repo_file_base=repo_file_base,
        repo_root_prefix=repo_root_prefix,
        doc_mode=doc_mode, doc_local_links=doc_local_links,
    )
    output_path.write_text(html, encoding="utf-8")
    print(f"Dashboard written to {output_path}")
    return output_path


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _default_port(plan_root: Path, git_common_dir: str | None = None) -> int:
    """Derive a deterministic port from the repo or plan root.

    When *git_common_dir* is provided, the port is derived from the common
    dir so all worktrees of the same repo share a single dashboard port.
    Otherwise falls back to plan-root hashing (backward compatible).

    Maps deterministically into range 8100-8999 with no "next free port" walk:
    the port is a pure function of the repo (or plan-root) identity, so every
    launch from every worktree targets the *same* start port and the reuse logic
    in ``serve_background`` can find the one server already there.  Walking off a
    busy port here is what let a repo accumulate one server per worktree on
    adjacent ports; ``serve_background`` now does a repo-aware walk instead —
    reusing a busy port when *our* dashboard serves it, and advancing only for a
    different repo (a hash collision) or a foreign process.
    """
    hash_source = git_common_dir if git_common_dir else str(plan_root.resolve())
    return int(hashlib.sha256(hash_source.encode()).hexdigest(), 16) % 900 + 8100


def _repo_id(git_common_dir: str | None, plan_root: Path) -> str:
    """Stable identity for the repo, matching ``_default_port``'s hash source.

    The git common dir (resolved, shared by all of a repo's worktrees) when
    there is one, else the plan root — hashed to a compact opaque token that
    ``/healthz`` reports so reuse can distinguish our repo's dashboard from a
    different repo colliding on the same port.
    """
    source = git_common_dir if git_common_dir else str(plan_root.resolve())
    return hashlib.sha256(source.encode()).hexdigest()[:16]


def _candidate_ports(base: int, count: int = 50):
    """Yield ``base, base+1, …`` — the ports a launch probes in order.

    A linear walk from the deterministic start port (skipping any that overflow
    the valid range) so a hash collision between two repos resolves them onto
    distinct adjacent ports deterministically: every worktree of a repo derives
    the same *base* and walks the same sequence, so all reach the same server.
    """
    for i in range(count):
        port = base + i
        if port > 65535:
            return
        yield port


def serve(port: int, host: str = "127.0.0.1") -> None:
    """Run the dashboard server on *port*, blocking until it exits.

    Binds *host*, defaulting to loopback (``127.0.0.1``). The separate Serve
    backend authenticates browsers. This local listener is
    unauthenticated and exposes the project's files (``/files/{path}``), the
    full task tree (``/export``), disk-writing comment routes, and the build
    route that runs the tree's declared commands; with
    background-by-default serving this is a long-lived ambient surface, so it
    must not be reachable off-host unless the operator deliberately opts in via
    ``--host`` (e.g. ``--host 0.0.0.0`` for trusted-LAN serving).
    ``/api/open`` stays limited to a browser on this machine (``_is_local_viewer``).

    Uses ``uvicorn.Server`` so the idle monitor can request shutdown via
    ``_server.should_exit = True``.  This is the single in-process serve path:
    both ``serve --foreground`` and the detached background child call it, so
    their lifecycle (idle self-exit included) is identical.  Run through
    ``Server.run()`` so uvicorn installs its configured event-loop factory
    (``auto`` uses uvloop when available) before serving.
    """
    import uvicorn

    global _server, SERVE_HOST
    SERVE_HOST = host
    config = uvicorn.Config(_local_app, host=host, port=port, log_level="info", proxy_headers=False)
    _server = uvicorn.Server(config)
    try:
        _server.run()
    finally:
        _server = None


# ---------------------------------------------------------------------------
# Background supervisor: PID/log files, idempotent launch, stop
# ---------------------------------------------------------------------------
#
# The default ``serve`` is a thin supervisor: it spawns the in-process server
# (``serve()``) as a detached child, waits for the port to bind, writes a PID
# file, prints URL + PID + log path, and returns.  A second launch reuses a
# healthy running server instead of spawning a duplicate; ``stop`` terminates
# it.  PID and log files are keyed to the same repo identity as the port (the
# git common dir), so they are repo-scoped and shared across the repo's
# worktrees — matching one-server-per-repo.


def _runtime_dir(plan_root: Path, git_common_dir: str | None = None) -> Path:
    """Directory holding the PID and log files for this repo's dashboard.

    Keyed to the same repo identity as the port: the git common dir when there
    is one (so all worktrees of a repo share it), else the plan root — mirroring
    ``_default_port``.
    """
    return Path(git_common_dir) if git_common_dir else plan_root.resolve()


def _pid_file(plan_root: Path, git_common_dir: str | None = None) -> Path:
    return _runtime_dir(plan_root, git_common_dir) / "superra-dashboard.pid"


def _log_file(plan_root: Path, git_common_dir: str | None = None) -> Path:
    return _runtime_dir(plan_root, git_common_dir) / "superra-dashboard.log"


def _read_pid_port(pid_path: Path) -> tuple[int | None, int | None, str | None]:
    """Return ``(pid, port, host)`` recorded in *pid_path*.

    The PID file stores ``"<pid> <port> <host>"``: port lets a reuse check
    probe the port the running server actually bound (which can differ from a
    freshly derived port when the deterministic port was occupied at launch),
    and host records the interface it bound so a later reuse probes the right
    address instead of assuming loopback.  A legacy file predating a
    field (pid-only, or pid+port) returns ``None`` for the missing fields.
    Returns ``(None, None, None)`` when absent or unparseable.
    """
    try:
        text = pid_path.read_text(encoding="utf-8").strip()
    except OSError:
        return None, None, None
    parts = text.split()
    try:
        pid = int(parts[0])
    except (IndexError, ValueError):
        return None, None, None
    port: int | None = None
    if len(parts) > 1:
        try:
            port = int(parts[1])
        except ValueError:
            port = None
    host: str | None = parts[2] if len(parts) > 2 else None
    return pid, port, host


def _read_pid(pid_path: Path) -> int | None:
    """Return the PID recorded in *pid_path*, or None if absent/unreadable."""
    return _read_pid_port(pid_path)[0]


def _write_pid_port(pid_path: Path, pid: int, port: int, host: str = "127.0.0.1") -> None:
    """Record ``"<pid> <port> <host>"`` to *pid_path*."""
    pid_path.write_text(f"{pid} {port} {host}", encoding="utf-8")


def _pid_alive(pid: int) -> bool:
    """Return True if a process with *pid* exists and is not a reaped zombie.

    Uses a signal-0 probe.  When *pid* is a child of this process (e.g. a
    background server launched and stopped in the same interpreter, as in
    tests), a terminated child lingers as a zombie that the probe still reports
    as existing; a non-blocking ``waitpid`` reaps it first so the probe is
    accurate.  In normal CLI use launch and stop are separate processes, so the
    background server is never this process's child and ``waitpid`` is a no-op.
    """
    if type(pid) is not int or not 0 < pid <= 2_147_483_647:
        return False
    try:
        reaped, _ = os.waitpid(pid, os.WNOHANG)
        if reaped == pid:
            return False
    except ChildProcessError:
        # Not our child — nothing to reap; fall through to the signal probe.
        pass
    except OSError:
        pass
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        # Exists but owned by another user — still alive for our purposes.
        return True
    return True


def _probe_host(host: str) -> str:
    """Return the address to probe for a server bound to *host*.

    A wildcard bind (``0.0.0.0``/``::``) still accepts loopback connections, so
    probe loopback; any other explicit interface (a LAN or Tailscale IP) is
    not reachable via loopback and must be probed directly.
    """
    return "127.0.0.1" if host in ("0.0.0.0", "::") else host


def _display_host(host: str) -> str:
    """Return the host to show in a printed dashboard URL.

    Loopback and wildcard binds are reachable via ``localhost``; any other
    explicit interface must be shown literally so the printed URL is the one
    that is actually reachable.
    """
    return "localhost" if host in ("127.0.0.1", "::1", "0.0.0.0", "::") else host


def _port_serving(port: int, probe_host: str = "localhost") -> bool:
    """Return True if *probe_host* accepts connections on *port*."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex((probe_host, port)) == 0


def _probe_dashboard(
    port: int, timeout: float = 0.5, probe_host: str = "127.0.0.1"
) -> tuple[int, bool, str | None] | None:
    """Return ``(pid, doc_mode, repo_id)`` of a superRA dashboard on *port*.

    Hits the ``/healthz`` identity endpoint at *probe_host* so reuse does not
    depend on the PID file: a foreground server (no PID file) or one whose
    file was lost is still recognised.  ``repo_id`` is the responder's repo
    identity, or None for a server predating the identity field — callers
    match it against the expected repo so a colliding different repo is not
    adopted.  Returns None when nothing answers, the responder is not a
    superRA dashboard (a foreign process holding the port), or the payload is
    unusable.  ``urllib`` keeps this stdlib-only.
    """
    import urllib.request

    try:
        with urllib.request.urlopen(
            f"http://{probe_host}:{port}/healthz", timeout=timeout
        ) as resp:
            if resp.status != 200:
                return None
            payload = json.loads(resp.read(1000).decode("utf-8", "replace"))
    except Exception:
        return None
    if not isinstance(payload, dict) or payload.get("service") != "superra-dashboard":
        return None
    pid = payload.get("pid")
    if not isinstance(pid, int):
        return None
    repo_id = payload.get("repo_id") or None
    return pid, bool(payload.get("doc_mode", False)), repo_id


def _wait_for_dashboard(
    port: int,
    timeout: float = 10.0,
    poll: float = 0.1,
    probe_host: str = "127.0.0.1",
) -> tuple[int, bool, str | None] | None:
    """Poll ``/healthz`` on *port* at *probe_host* until a dashboard answers.

    Returns its ``(pid, doc_mode, repo_id)`` or None on timeout.  Waiting on the
    identity endpoint (not a bare TCP accept) means the app has finished startup
    before the caller decides whether it launched the winner or lost a race.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        probed = _probe_dashboard(port, probe_host=probe_host)
        if probed is not None:
            return probed
        time.sleep(poll)
    return _probe_dashboard(port, probe_host=probe_host)


def _running_pid(pid_path: Path, port: int) -> tuple[int, int, str] | None:
    """Return ``(pid, port, host)`` of a healthy running dashboard, else None.

    Healthy = the PID file names a live process *and* its recorded port is
    serving at its recorded host.  The port and host a running server bound are
    read from the PID file (they can differ from a freshly derived *port* and
    the caller's requested host when the deterministic port was occupied at
    launch); *port* is the fallback for a legacy file, and loopback is the
    fallback host for a file predating the host field.  A stale PID file
    (process gone, or port not actually serving) is cleaned up and None is
    returned so the caller can spawn a fresh server.
    """
    pid, recorded_port, recorded_host = _read_pid_port(pid_path)
    if pid is None:
        return None
    probe_port = recorded_port if recorded_port is not None else port
    host = recorded_host if recorded_host is not None else "127.0.0.1"
    if _pid_alive(pid) and _port_serving(probe_port, _probe_host(host)):
        return pid, probe_port, host
    # Stale PID file — remove it so a fresh launch is not blocked.
    pid_path.unlink(missing_ok=True)
    return None


def _wait_for_bind(port: int, timeout: float = 10.0, poll: float = 0.1) -> bool:
    """Poll *port* until it accepts connections or *timeout* elapses."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _port_serving(port):
            return True
        time.sleep(poll)
    return _port_serving(port)


def _open_browser_async(url: str) -> None:
    """Open *url* in a browser without blocking the caller."""
    import threading

    def _open():
        time.sleep(1.0)
        webbrowser.open(url)

    threading.Thread(target=_open, daemon=True).start()


def serve_background(
    plan_root: Path,
    port: int,
    git_common_dir: str | None = None,
    *,
    host: str = "127.0.0.1",
    open_browser: bool = True,
    bind_timeout: float = 10.0,
    idle_timeout: float | None = None,
    doc_mode: bool = False,
    local: bool = False,
    route: str = "",
    link: bool = False,
) -> int:
    """Launch (or reuse) a detached background dashboard server for this repo.

    Returns a process exit code: 0 on success (spawned or already running), non-
    zero when a freshly spawned child fails to bind within *bind_timeout*.

    Idempotent one-server-per-repo, collision-safe across repos.  Reuse is
    decided in two layers so a missing/stale PID file cannot cause a duplicate:
    the PID file (fast path), then a repo-aware candidate walk from the
    deterministic port.  At each candidate the ``/healthz`` probe recognises a
    live server whose file was never written (foreground launch) or was lost; if
    it is *our* repo's dashboard (matching repo id and serve mode) it is reused
    and the PID file repaired, if it is a *different* repo (a hash collision) or
    a foreign process the walk advances to the next port, and the first free port
    is spawned on.  A different repo colliding on our start port thus gets its
    own adjacent port instead of silently adopting (and later ``stop``-killing)
    our server.  The bound port is recorded in the repo-keyed PID file so later
    launches reuse via layer 1.  Spawns ``serve()`` in a new session
    (``start_new_session=True``, stdio to the log file) so it survives the
    launching shell, then waits on ``/healthz``.  If a *different* dashboard
    answers (a concurrent launch won the bind race), the redundant child is
    terminated so it does not linger and the winner is reused; a foreign process
    or cross-repo/cross-mode conflict is reported rather than leaving a dead
    child.
    """
    pid_path = _pid_file(plan_root, git_common_dir)
    log_path = _log_file(plan_root, git_common_dir)
    repo_id = _repo_id(git_common_dir, plan_root)
    probe_host = _probe_host(host)

    def _remote_status(pid, url, bound_host, *, new=False):
        if doc_mode or bound_host != "127.0.0.1":
            return 0
        return dashboard_remote.announce(repo_id, pid, url, local=local, keep_alive=idle_timeout == 0,
                                         enabled=dashboard_remote.allowed(plan_root), new=new, link=link)

    def _announce_reuse(reuse_pid: int, reuse_port: int, reuse_host: str) -> int:
        reuse_url = _dashboard_url(reuse_port, plan_root, reuse_host, route)
        if host == "127.0.0.1" and reuse_host != host:
            print("Error: a non-local dashboard is running. Stop it before relaunching.", file=sys.stderr)
            return 1
        if _remote_status(reuse_pid, reuse_url, reuse_host):
            return 1
        print(f"Dashboard already running at {reuse_url} (PID {reuse_pid})")
        if open_browser:
            webbrowser.open(reuse_url)
        return 0

    def _report_mode_conflict(
        conflict_port: int, conflict_host: str, existing_doc_mode: bool
    ) -> int:
        url = f"http://{_display_host(conflict_host)}:{conflict_port}"
        print(
            f"Error: {url} is already serving a "
            f"{'doc-mode' if existing_doc_mode else 'task-mode'} dashboard for "
            f"this repo; stop it or launch with an explicit --port",
            file=sys.stderr,
        )
        return 1

    def _spawn(target_port: int) -> int:
        """Spawn a detached server on *target_port*, wait for it, handle races."""
        url = _dashboard_url(target_port, plan_root, host, route)
        # ``start_new_session`` puts the child in its own session so it outlives
        # the launching shell; stdio is redirected to the log file (no TTY).
        cmd = [
            sys.executable,
            str(Path(__file__).resolve()),
            "serve",
            "--foreground",
            "--root",
            str(plan_root),
            "--port",
            str(target_port),
            "--host",
            host,
            "--repo-id",
            repo_id,
            "--no-open",
        ]
        if local:
            cmd.append("--local")
        if doc_mode:
            cmd.append("--doc-mode")
        if idle_timeout is not None:
            cmd += ["--idle-timeout", str(idle_timeout)]
        pid_path.parent.mkdir(parents=True, exist_ok=True)
        log_fh = open(log_path, "ab")
        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=log_fh,
                stderr=log_fh,
                start_new_session=True,
                cwd=str(Path.cwd()),
            )
        finally:
            log_fh.close()

        served = _wait_for_dashboard(
            target_port, timeout=bind_timeout, probe_host=probe_host
        )
        if served is None:
            # No superRA dashboard came up: our child crashed, or a foreign
            # process grabbed the port between the probe and the bind.  Don't
            # leave a lingering child; surface the log tail.
            if proc.poll() is None:
                _terminate(proc.pid)
            if _port_serving(target_port, probe_host):
                print(
                    f"Error: {url} is held by a non-dashboard process; stop it "
                    f"or launch with an explicit --port",
                    file=sys.stderr,
                )
            else:
                print(
                    f"Error: dashboard failed to bind {url} within {bind_timeout:.0f}s",
                    file=sys.stderr,
                )
            tail = _log_tail(log_path)
            if tail:
                print("--- log tail ---", file=sys.stderr)
                print(tail, file=sys.stderr)
            return 1

        served_pid, served_doc_mode, served_repo = served
        if served_pid == proc.pid:
            # Our child won the port.
            _write_pid_port(pid_path, proc.pid, target_port, host)
            print(f"Dashboard running at {url} (PID {proc.pid})")
            print(f"Logs: {log_path}")
            if _remote_status(proc.pid, url, host, new=True):
                return 1
            if open_browser:
                webbrowser.open(url)
            return 0

        # A different superRA dashboard is serving the port — we lost a
        # concurrent launch race (or one came up between the walk and the bind).
        # Terminate the redundant child so it does not linger, then reuse the
        # winner only when it is our repo and mode; otherwise report the
        # conflict rather than adopting another repo's (or mode's) server.
        if proc.poll() is None:
            _terminate(proc.pid)
        if (served_repo is None or served_repo == repo_id) and served_doc_mode == doc_mode:
            _write_pid_port(pid_path, served_pid, target_port, host)
            return _announce_reuse(served_pid, target_port, host)
        print(
            f"Error: {url} was taken by another server during launch; retry or "
            f"launch with an explicit --port",
            file=sys.stderr,
        )
        return 1

    # Layer 1 — PID file: the repo-keyed record of the exact port (and host) a
    # server bound (which may differ from a fresh derivation after a collision
    # walk).  Reuse unless the probe positively shows a different repo (PID
    # recycled — stale file) or a different serve mode.  A probe that can't
    # answer — e.g. a server predating /healthz — still reuses on the file's
    # healthy verdict.
    existing = _running_pid(pid_path, port)
    if existing is not None:
        existing_pid, existing_port, existing_host = existing
        probed = _probe_dashboard(existing_port, probe_host=_probe_host(existing_host))
        if probed is None:
            return _announce_reuse(existing_pid, existing_port, existing_host)
        _, probed_doc, probed_repo = probed
        if probed_repo is not None and probed_repo != repo_id:
            # Our recorded PID was recycled by a different repo's dashboard: the
            # file is stale.  Drop it and fall through to the collision walk.
            pid_path.unlink(missing_ok=True)
        elif probed_doc == doc_mode:
            return _announce_reuse(existing_pid, existing_port, existing_host)
        else:
            # Report against the recorded interface. Falling through to the
            # invocation host could miss this server and start a second mode.
            return _report_mode_conflict(existing_port, existing_host, probed_doc)

    # Layer 2 — repo-aware candidate walk from the deterministic port.
    for index, candidate in enumerate(_candidate_ports(port)):
        probed = _probe_dashboard(candidate, probe_host=probe_host)
        if probed is not None:
            probed_pid, probed_doc, probed_repo = probed
            # A repo-id-less server (predating /healthz identity) is trusted as
            # ours only on the start port: under the old launcher a colliding
            # different repo would have walked off a busy port, so it never sat
            # on our start port; adjacent ports carry no such guarantee.
            is_our_repo = probed_repo == repo_id or (probed_repo is None and index == 0)
            if is_our_repo:
                if probed_doc == doc_mode:
                    _write_pid_port(pid_path, probed_pid, candidate, host)
                    return _announce_reuse(probed_pid, candidate, host)
                # Our repo already serves this port in the other mode; the PID
                # file is per-repo (not per-mode), so a second server can't
                # coexist.  Report rather than spawn a conflicting duplicate.
                return _report_mode_conflict(candidate, host, probed_doc)
            # A different repo (hash collision) or foreign dashboard — advance.
            continue
        if _port_serving(candidate, probe_host):
            # A foreign, non-dashboard process holds the port — advance.
            continue
        # First free candidate — spawn here.
        return _spawn(candidate)

    print(
        f"Error: no free port found near {port} for the dashboard; launch with "
        f"an explicit --port",
        file=sys.stderr,
    )
    return 1


def _terminate(pid: int, timeout: float = 5.0) -> bool:
    """Terminate *pid* (SIGTERM, then SIGKILL) and wait for it to exit.

    Returns True if the process is gone afterward.
    """
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return True
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _pid_alive(pid):
            return True
        time.sleep(0.1)
    # Escalate.
    try:
        os.kill(pid, signal.SIGKILL)
    except ProcessLookupError:
        return True
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _pid_alive(pid):
            return True
        time.sleep(0.1)
    return not _pid_alive(pid)


def stop_background(plan_root: Path, git_common_dir: str | None = None) -> int:
    """Terminate the background dashboard server for this repo.

    Reads the PID file and terminates the process, then removes the PID file.
    A clean no-op (exit 0) when nothing is running or the PID file is stale.
    """
    pid_path = _pid_file(plan_root, git_common_dir)
    pid = _read_pid(pid_path)
    if pid is None:
        print("No dashboard server is running.")
        return 0
    if not _pid_alive(pid):
        print("No dashboard server is running (stale PID file removed).")
        pid_path.unlink(missing_ok=True)
        return 0
    if _terminate(pid):
        print(f"Stopped dashboard server (PID {pid}).")
        pid_path.unlink(missing_ok=True)
        return 0
    print(f"Error: could not stop dashboard server (PID {pid}).", file=sys.stderr)
    return 1


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Task dashboard: live server or static HTML generation.",
    )
    subparsers = parser.add_subparsers(dest="command")

    # --- serve ---
    serve_p = subparsers.add_parser("serve", help="Start the live dashboard server")
    serve_p.add_argument(
        "--root",
        default=f"{TASK_ROOT_DIRNAME}/",
        help=f"Path to the task root directory (default: {TASK_ROOT_DIRNAME}/ in cwd)",
    )
    serve_p.add_argument(
        "--port",
        type=int,
        default=None,
        help="Server port (default: deterministic port derived from plan root)",
    )
    serve_p.add_argument(
        "--host",
        default="127.0.0.1",
        help=(
            "Interface to bind (default: 127.0.0.1, loopback only). "
            "The server is unauthenticated, serves project files, and runs the "
            "tree's builds; pass "
            "--host 0.0.0.0 only to deliberately expose it on a trusted LAN."
        ),
    )
    serve_p.add_argument(
        "--no-open",
        action="store_true",
        help="Skip auto-opening the browser",
    )
    serve_p.add_argument("--route", type=_dashboard_route, default=None,
                         help="Open a dashboard fragment such as '#/01-sample' after pairing")
    serve_p.add_argument("--link", action="store_true",
                         help="Print the one-use pairing link even when output is not a terminal; "
                              "use only where the output stays private")
    serve_p.add_argument(
        "--foreground",
        action="store_true",
        help="Run blocking in this terminal with logs on stdout (default: background)",
    )
    serve_p.add_argument(
        "--doc-mode",
        action="store_true",
        help="Render as a documentation site (suppress task-workflow chrome)",
    )
    serve_p.add_argument(
        "--idle-timeout",
        type=float,
        default=None,
        # Override the idle self-exit window (seconds).  Internal/testing knob:
        # the supervisor passes a sub-second value to a spawned child so a
        # background self-exit can be observed deterministically.
        help=argparse.SUPPRESS,
    )
    serve_p.add_argument(
        "--repo-id",
        default=None,
        # Repo identity reported by /healthz.  Internal: the background
        # supervisor passes the identity it derived so the child reports the
        # same token the launcher's reuse probe matches against (a child
        # re-deriving from cwd could diverge).  Omitted for a manual foreground
        # launch, which then derives its own.
        help=argparse.SUPPRESS,
    )

    serve_p.add_argument("--local", action="store_true", help="Disable Tailscale Serve for this run")
    serve_p.add_argument("--keep-alive", action="store_true", help="Disable idle shutdown")
    for action in ("pair", "browsers", "revoke"):
        control = subparsers.add_parser(action)
        control.add_argument("--root", default=f"{TASK_ROOT_DIRNAME}/")
        if action == "pair":
            control.add_argument("--port", type=int)
        if action == "revoke":
            control.add_argument("browser_id")
        if action == "browsers":
            control.add_argument("--all", action="store_true")

    # --- stop ---
    stop_p = subparsers.add_parser(
        "stop", help="Stop the background dashboard server for this repo"
    )
    stop_p.add_argument(
        "--root",
        default=f"{TASK_ROOT_DIRNAME}/",
        help=f"Path to the task root directory (default: {TASK_ROOT_DIRNAME}/ in cwd)",
    )

    # --- generate (backward compat) ---
    gen_p = subparsers.add_parser("generate", help="Generate a static HTML dashboard")
    gen_p.add_argument(
        "--plan-root",
        required=True,
        help="Path to the plan root directory",
    )
    gen_p.add_argument(
        "--output",
        default="",
        help="Output HTML path (default: <plan-root>/dashboard.html)",
    )
    gen_p.add_argument(
        "--root",
        dest="subtree_root",
        default="",
        help="Task path to scope the export to (default: whole tree)",
    )
    gen_p.add_argument(
        "--repo-file-base",
        default="",
        help="Repository browser base for file links, e.g. https://github.com/owner/repo/blob/sha",
    )
    gen_p.add_argument(
        "--repo-file-prefix",
        dest="repo_root_prefix",
        default="",
        help="Resolved root's path relative to the repo root for --repo-file-base "
             "links, e.g. docs/showcase-demo. Default: the root basename.",
    )
    gen_p.add_argument(
        "--doc-mode",
        action="store_true",
        help="Render as a documentation site (suppress task-workflow chrome)",
    )
    gen_p.add_argument(
        "--doc-local-link",
        dest="doc_local_links",
        action="append",
        default=[],
        metavar="BASENAME",
        help="Doc-mode only: a sibling artifact (e.g. demo-tree.html) the build "
             "emits beside the site; body links to it stay relative instead of "
             "being rebased to --repo-file-base. Repeatable.",
    )

    args = parser.parse_args(argv)
    if getattr(args, "link", False) and args.foreground:
        # A foreground server shares its output with its logs.
        parser.error("--link is for the default background launch, not --foreground")
    return args


def main(argv: list[str] | None = None) -> None:
    raw = sys.argv[1:] if argv is None else argv
    if raw and raw[0] == "dashboard":
        # The task-tree wrapper routes the user-facing `dashboard …` surface
        # here (so the web stack stays off cli.py's hot path) but the surface
        # translation (export→generate, default→serve, artifact, root
        # auto-detect) is single-sourced in cli.py. Delegate to it; cli's
        # dashboard handler re-enters this module in-process with the
        # serve/stop/generate argv it speaks.
        import cli

        cli.main(raw)
        return

    args = parse_args(argv)

    if args.command == "serve":
        global PLAN_ROOT, DOC_MODE, REPO_ID, _remote
        if args.keep_alive:
            args.idle_timeout = 0
        if args.local and args.host != "127.0.0.1":
            sys.exit("--local requires the default loopback host")
        PLAN_ROOT = Path(args.root).resolve()
        DOC_MODE = args.doc_mode

        if not PLAN_ROOT.exists():
            print(f"Error: plan root not found: {PLAN_ROOT}", file=sys.stderr)
            sys.exit(1)

        git_common_dir = get_git_common_dir()
        # Report the launcher-supplied identity when present so /healthz matches
        # the token the supervisor probes against; else derive it here.
        REPO_ID = args.repo_id or _repo_id(git_common_dir, PLAN_ROOT)
        port = args.port if args.port is not None else _default_port(PLAN_ROOT, git_common_dir)
        url = _dashboard_url(port, PLAN_ROOT, args.host, args.route or "")

        if args.foreground:
            # Blocking console mode: logs on stdout, Ctrl+C or idle self-exit.
            if args.idle_timeout is not None:
                global IDLE_TIMEOUT
                IDLE_TIMEOUT = args.idle_timeout
            if (not DOC_MODE and args.host == "127.0.0.1" and os.name == "posix"
                    and os.environ.get("SUPERRA_DASHBOARD_LOCAL") != "1"):
                try:
                    _remote = dashboard_remote.Remote(app, PLAN_ROOT, REPO_ID, args.local, IDLE_TIMEOUT == 0, url, git_common_dir)
                except (ValueError, OSError, subprocess.SubprocessError):
                    print("Local only: check dashboard state permissions", file=sys.stderr)
            if args.port is None:
                source = git_common_dir if git_common_dir else str(PLAN_ROOT)
                print(f"Starting dashboard at {url} (port derived from {source})")
            else:
                print(f"Starting dashboard at {url}")
            print(f"Watching: {PLAN_ROOT}")
            if not args.no_open:
                _open_browser_async(url)
            serve(port, host=args.host)
        else:
            # Default: detach a background server, wait for bind, return.
            rc = serve_background(
                PLAN_ROOT,
                port,
                git_common_dir,
                host=args.host,
                open_browser=not args.no_open,
                idle_timeout=args.idle_timeout,
                doc_mode=args.doc_mode,
                local=args.local,
                route=args.route or "",
                link=args.link,
            )
            sys.exit(rc)

    elif args.command in ("pair", "browsers", "revoke"):
        root, common = Path(args.root).resolve(), get_git_common_dir()
        repo_id = _repo_id(common, root)
        pid = 0
        if args.command == "pair":
            pid, port, _ = _read_pid_port(_pid_file(root, common))
            if args.port is not None:
                pid, port = None, args.port
            port = port or _default_port(root, common)
            probe = _probe_dashboard(port)
            if not probe or probe[1] or probe[2] != repo_id or (pid and pid != probe[0]):
                sys.exit("No matching local dashboard. Run superra dashboard first.")
            pid = probe[0]
        try:
            dashboard_remote.manage(repo_id, pid, args.command, getattr(args, "browser_id", None),
                                    getattr(args, "all", False))
        except (ValueError, OSError, KeyError) as exc:
            sys.exit("No matching Tailscale dashboard." if isinstance(exc, OSError) else str(exc))

    elif args.command == "stop":
        plan_root = Path(args.root).resolve()
        git_common_dir = get_git_common_dir()
        rc = stop_background(plan_root, git_common_dir)
        sys.exit(rc)

    elif args.command == "generate":
        plan_root = Path(args.plan_root)
        if not plan_root.exists():
            print(f"Error: plan root not found: {plan_root}", file=sys.stderr)
            sys.exit(1)
        output = Path(args.output) if args.output else None
        subtree_root = args.subtree_root or None
        try:
            generate_dashboard(
                plan_root, output, root=subtree_root,
                repo_file_base=args.repo_file_base,
                repo_root_prefix=args.repo_root_prefix,
                doc_mode=args.doc_mode,
                doc_local_links=args.doc_local_links,
            )
        except KeyError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            sys.exit(1)

    else:
        # No subcommand given — print help
        parse_args(["--help"])


if __name__ == "__main__":
    main()
