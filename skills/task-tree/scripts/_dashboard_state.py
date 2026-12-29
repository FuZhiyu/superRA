"""What the server is serving: its settings, the worktrees it has read, and the
pages connected to each.

Other modules read these names through this module, so a value set here is the
one they all see.
"""

from __future__ import annotations

import asyncio
import sys
import threading
from dataclasses import dataclass, field, replace
from pathlib import Path

from fastapi import HTTPException, Request

from _task_io import (
    TASK_ROOT_DIRNAME,
    Task,
    _topological_sort,
    _walk_children,
    has_symlink_task_component,
    is_opaque_task_path,
    iter_child_task_dirs,
    parse_task,
    walk_tree,
)
from _worktree_discovery import (
    _parse_tree_title,
    discover_worktrees,
    filter_worktrees,
    sort_worktrees,
)


# ---------------------------------------------------------------------------
# Module-level state (configured before uvicorn.run)
# ---------------------------------------------------------------------------
TASK_ROOT: Path = Path(TASK_ROOT_DIRNAME)

# Doc-mode: when True, the live page renders as a documentation site (task-workflow
# chrome suppressed).  Strictly opt-in via `serve --doc-mode`; default off so the
# served dashboard is unchanged.  Read by the index route at render time.
DOC_MODE: bool = False

# Repo identity: a stable hash of the repo's git common dir (or task root when
# there is no git), reported by /healthz so the launcher's reuse probe can tell
# *our* repo's dashboard from a different repo whose port happens to collide on
# the same hash.  Set from the launcher-supplied ``--repo-id`` (falling back to a
# fresh derivation) before serving; empty until then.
REPO_ID: str = ""
OPTIONS: dict = {}  # how this server was started, reported by /healthz to a later launch
_remote = None

# The ``--host`` this process binds (``serve``): an explicit name is trusted.
SERVE_HOST = ""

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
# render state (its task tree, flat index, project root, and task root) lives in
# a WorktreeState; a request resolves to one via its ``?wt=<name>`` query param,
# defaulting to the launch worktree.  ``_worktree_cache`` is keyed by worktree id
# (the canonical selector token returned by ``_worktree_id_for_task_root``).


@dataclass
class WorktreeState:
    """Per-worktree render state, replacing the former module singletons."""

    wt_id: str
    task_root: Path
    project_root: str
    root_task: Task | None = None
    task_index: dict[str, Task] = field(default_factory=dict)
    search_index: list[dict[str, str]] | None = None
    graph_lock: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)
    graph_cache: tuple[float, tuple, object] | None = None
    file_stamps: dict | None = None  # the declared files as the last status read found them
    status_seconds: float = 0.0  # how long that read took
    known: dict | None = None  # the last `_dashboard_repro._known_states`
    revision: int = 0

    def invalidate_tree(self) -> None:
        self.revision += 1
        self.search_index = self.graph_cache = None


# worktree id -> WorktreeState, built lazily on first request for a worktree.
_worktree_cache: dict[str, WorktreeState] = {}

# The launch worktree id: the worktree the server started in, used as the
# default when a request carries no ``?wt=``.
_launch_wt_id: str = ""


def _worktree_id_for_task_root(task_root: Path) -> str:
    """The ``?wt=`` token of the worktree holding *task_root*.

    Usually the worktree directory's basename. When two discovered worktrees share
    a basename it is the longer suffix `_discovered_worktree_map` registers.
    """
    resolved = task_root.resolve()
    for wt_id, mapped in _discovered_worktree_map().items():
        if mapped.resolve() == resolved:
            return wt_id
    return resolved.parent.name


def _build_worktree_state(wt_id: str, task_root: Path) -> WorktreeState:
    """Walk *task_root* and return a fully populated WorktreeState."""
    state = WorktreeState(
        wt_id=wt_id,
        task_root=task_root,
        project_root=str(task_root.resolve().parent),
    )
    state.root_task = walk_tree(task_root)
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
    """(Re)seed the launch worktree's state from ``TASK_ROOT``."""
    global _launch_wt_id
    _launch_wt_id = _worktree_id_for_task_root(TASK_ROOT)
    _worktree_cache[_launch_wt_id] = _build_worktree_state(_launch_wt_id, TASK_ROOT)


def rebuild_state_task(state: WorktreeState, task_path: str) -> tuple[Task | None, bool]:
    """Re-parse one task.md within *state* and update its index.

    Returns ``(updated_task, children_changed)``: the task is ``None`` when its file
    is gone, and *children_changed* means child directories came or went, or the
    task moved among its siblings, so the caller must broadcast a full reload
    instead of one task's fragment.
    """
    task_dir = state.task_root / task_path if task_path else state.task_root
    if (
        is_opaque_task_path(task_dir, state.task_root)
        or has_symlink_task_component(task_dir, state.task_root)
    ):
        return None, False
    task_md = task_dir / "task.md"
    if not task_md.exists():
        state.task_index.pop(task_path, None)
        state.invalidate_tree()
        return None, False
    try:
        updated = parse_task(task_md, state.task_root)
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
    current = {p.relative_to(state.task_root).as_posix() for p in iter_child_task_dirs(task_dir)}
    children_changed = previous != current
    if children_changed:
        updated.children = _walk_children(task_dir, state.task_root)
        for gone_path in previous - current:
            _remove_from_index(state.task_index, gone_path)
        for child in updated.children:
            _build_index(child, state.task_index)
    elif existing:
        updated.children = existing.children

    moved = _replace_node_in_tree(state, updated)
    return updated, children_changed or moved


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


def _replace_node_in_tree(state: WorktreeState, replacement: Task) -> bool:
    """Put *replacement* in the tree; True when its `depends_on` reorders its siblings."""
    moved = False
    state.task_index[replacement.path] = replacement
    if replacement.is_root:
        state.root_task = replacement
    else:
        parent = state.task_index.get(replacement.path.rpartition("/")[0])
        if parent is not None:
            siblings = [replacement if c.path == replacement.path else c for c in parent.children]
            parent.children = _topological_sort(siblings)
            moved = parent.children != siblings
    state.invalidate_tree()
    return moved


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
    """Send one SSE event to every client viewing worktree *wt*.

    A client whose queue is full loses its oldest message to a ``_QUEUE_CLOSE``
    sentinel, which ends its connection through the generator's own teardown.
    Dropping it from ``clients`` here would leave its response open but uncounted.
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


def _worktree_lock(wt: str) -> asyncio.Lock:
    """Return (creating on first use) the spawn/teardown lock for *wt*."""
    lock = _worktree_locks.get(wt)
    if lock is None:
        lock = asyncio.Lock()
        _worktree_locks[wt] = lock
    return lock


# ---------------------------------------------------------------------------
# Per-request worktree resolution
# ---------------------------------------------------------------------------


def _discovered_worktree_map(worktrees: list | None = None) -> dict[str, Path]:
    """Map each discovered worktree with a task tree from its id to its task root.

    The id is the directory's basename, or for a shared basename the longest unique
    suffix. *worktrees* reuses a discovery the caller already ran.
    """
    task_roots: list[Path] = []
    for w in discover_worktrees() if worktrees is None else worktrees:
        if w.task_root is not None:
            task_roots.append(Path(w.task_root))

    by_id: dict[str, list[Path]] = {}
    for pr in task_roots:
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
        if not await asyncio.to_thread(_remote.permits, state.task_root):
            raise HTTPException(status_code=403, detail="Remote dashboard disabled")
    return state


async def _resolve_worktree(request: Request) -> WorktreeState:
    """The state of the worktree a request names with ``?wt=``, or the launch
    worktree without it. Raises 404 for a name no worktree has.

    The first request for a worktree discovers it and walks its tree off the event
    loop; the cache itself is written only on the loop.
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

    task_root = await asyncio.to_thread(lambda: _discovered_worktree_map().get(wt_name))
    if task_root is None:
        raise HTTPException(status_code=404, detail=f"Unknown worktree: {wt_name}")

    # A worktree switch opens several routes at once. The watcher and every
    # response must share the same state, including its graph lock.
    async with _worktree_lock(wt_name):
        if wt_name not in _worktree_cache:
            _worktree_cache[wt_name] = await asyncio.to_thread(_build_worktree_state, wt_name, task_root)
        return _worktree_cache[wt_name]


# --- Worktree routes -------------------------------------------------------


def _list_worktrees_sync() -> dict:
    """Discover selectors and their activity in one off-loop pass."""
    launch_dir = str(TASK_ROOT.resolve().parent)
    all_wts = discover_worktrees()
    if not all_wts:
        # Not in a git repo — return a single-entry fallback
        tree_title: str | None = None
        task_md = TASK_ROOT / "task.md"
        if task_md.is_file():
            try:
                tree_title = _parse_tree_title(task_md)
            except Exception:
                pass
        return {
            "launch_wt_id": _launch_wt_id,
            "worktrees": [
                {
                    "path": launch_dir,
                    "wt_id": _launch_wt_id,
                    "branch": None,
                    "plan_title": tree_title,
                    "has_plan": True,
                    "is_agent": False,
                    "last_activity": None,
                }
            ],
        }

    filtered = filter_worktrees(all_wts)
    ordered = sort_worktrees(filtered)

    # Reverse the basename map so each worktree carries its ?wt= selector token.
    wt_id_by_task_root: dict[str, str] = {
        str(pr.resolve()): wt_id for wt_id, pr in _discovered_worktree_map(all_wts).items()
    }

    entries = []
    for w in ordered:
        wt_id = (
            wt_id_by_task_root.get(str(Path(w.task_root).resolve()))
            if w.task_root is not None
            else None
        )
        entries.append(
            {
                "path": w.path,
                "wt_id": wt_id,
                "branch": w.branch,
                "plan_title": w.tree_title,
                "has_plan": w.task_root is not None,
                "plan_root": w.task_root,
                "is_agent": w.is_agent,
                "last_activity": w.last_activity,
            }
        )

    return {
        "launch_wt_id": _launch_wt_id,
        "worktrees": entries,
    }
