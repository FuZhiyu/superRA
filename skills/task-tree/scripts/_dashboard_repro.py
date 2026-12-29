"""The reproduction graph and step status a page shows, and the builds it starts."""

from __future__ import annotations

import asyncio
import os
import time
from dataclasses import dataclass
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request

import _dashboard_access
import _dashboard_render
import _dashboard_state
from _dashboard_state import WorktreeState
import _config
import build_plan
import dashboard_jobs
from dashboard_jobs import REPRO_LOG_TAIL_BYTES, _log_tail
from _repro import build_graph, covers, graph_to_dict
from _repro_layout import root_leftovers, state_dir as _repro_state_dir
from _repro_loads import unlisted_code
from _repro_evidence import STATUSES, declared_paths, select_steps, stamps
from _repro_render import display_state
from _repro_state import compute_status, known_status
from _repro_store import ReproStateError, lock_holder, runner_paths
from _task_io import collect_all_tasks

router = APIRouter()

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
    run's result. A read that never returns holds back every later run of the
    worktree until the server restarts.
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
        str(state.task_root),
        # A check step's stamp path is fixed when the graph is built, so a moved state directory rebuilds it.
        str(_repro_state_dir(Path(state.project_root), state.task_root)),
        # Root-level records beside task-root ones are a graph finding; a merge can bring one in.
        tuple(root_leftovers(Path(state.project_root), state.task_root)),
        *(_mtime(p) for p in _config.config_paths(state.task_root)),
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
            state.task_root,
            project_root=Path(state.project_root),
            root=state.root_task,
        )
        state.graph_cache = (time.monotonic(), signature, graph)
        return graph


def _moved_at(paths) -> float:
    """When a build or an acceptance last wrote a record."""
    times = [0.0]
    for path in (paths.lock_file, paths.last_run_file, paths.acceptance_dir, paths.runs_dir):
        try:
            times.append(path.stat().st_mtime)
            if path == paths.runs_dir:
                times += [entry.stat().st_mtime for entry in os.scandir(path)]
        except OSError:
            continue  # not written yet, or replaced in between
    return max(times)


def _known_states(state: WorktreeState) -> dict | None:
    """Each step's state as far as the saved hashes tell, and the moment (`at`) it holds for; reads no declared file.

    A page shows this instead of a status read that began before a record last `moved`, or while another
    `build` ran. The answer is kept until either changes; the next check replaces one that a record overtook.
    """
    paths = runner_paths(Path(state.project_root), state.task_root)
    at, holder, moved = time.time(), lock_holder(paths), _moved_at(paths)
    if not state.known or state.known["build"] != holder or moved >= state.known["at"]:
        try:
            report, running = known_status(_repro_graph(state), paths, holder, at)
        except ReproStateError:
            return None
        states = {entry.step.name: display_state(entry) for entry in report.entries}
        state.known = {"at": at, "moved": moved, "build": holder, "states": states | dict.fromkeys(running, "running"),
                       "started": running}
    return state.known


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
    unlisted: dict[str, list[dict]] = {}
    for found in unlisted_code(graph, Path(state.project_root)):
        unlisted.setdefault(found.step, []).append({"path": found.path, "loaded_by": found.loaders[0] if found.loaders else ""})
    for record in payload["steps"]:
        if record["name"] in unlisted:
            record["unlisted"] = unlisted[record["name"]]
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
            await _dashboard_state._broadcast("repro-updated", "{}", state.wt_id)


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


def _changed_files(state: WorktreeState) -> tuple[list, float]:
    """The declared files that differ from what the last status read found, and the processor seconds the check took."""
    started, read = time.thread_time(), state.file_stamps or {}
    found = stamps(read, runner_paths(Path(state.project_root), state.task_root))
    return [key for key, stamp in found.items() if stamp != read[key]], time.thread_time() - started


def _repro_status_payload(state: WorktreeState, run: _StatusRun | None = None) -> dict:
    """Runner state for every declared step, each with its log tail.

    Degrades instead of failing when the lock cannot be read (Python < 3.11 has
    no ``tomllib``): the payload keeps its shape with no step entries, names the
    reason in ``unavailable``, and leaves the view to read every step as
    ``unknown`` off the graph.
    """
    started, read_at = time.monotonic(), time.time()
    project_root = Path(state.project_root)
    graph = _repro_graph(state)
    if run is not None:
        # A concurrent graph refresh can replace the cache while status reads.
        run.graph = graph
    paths = runner_paths(project_root, state.task_root)
    build = lock_holder(paths)
    build_id, left = dashboard_jobs.last_build(paths) or (None, {})  # before the states, which then are no older
    state.file_stamps = stamps(declared_paths(graph), paths)  # so a file changed from here on differs from it
    try:
        report = compute_status(graph, paths, upstream=True, live_build=build)
        report.selected = {e.step.name for e in report.entries}
        state.status_seconds = time.monotonic() - started
    except ReproStateError as exc:
        return {**_empty_status_payload(state), "unavailable": str(exc)}
    payload = report.to_dict()
    del payload["findings"]  # the graph payload carries them
    now = {entry.step.name: display_state(entry) for entry in report.reported}
    payload.update(read_at=read_at, build=build)  # a page can then tell whether a run started or ended after this
    payload["known"] = _known_states(state) if _moved_at(paths) >= read_at or lock_holder(paths) != build else None
    payload["outdated_build"] = build_id if any(now.get(name) != state for name, state in left.items()) else None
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


@router.get("/api/repro/graph")
async def repro_graph(request: Request):
    """The reproduction graph declared by the task tree."""
    state = await _dashboard_state.resolve_worktree(request)
    if state.root_task is None:
        raise HTTPException(status_code=500, detail="Task tree not initialized")
    return await _dashboard_render._json_response(request, await asyncio.to_thread(_repro_graph_payload, state))


@router.get("/api/repro/status")
async def repro_status(request: Request):
    """Per-step freshness of every registered step."""
    state = await _dashboard_state.resolve_worktree(request)
    if state.root_task is None:
        raise HTTPException(status_code=500, detail="Task tree not initialized")
    return await _dashboard_render._json_response(request, await _repro_status_within_budget(state))


# --- Routes: /api/repro/build and /api/repro/explain -----------------------
#
# The page runs `superra repro build` for one card.  The server spawns the
# runner as its own process group in the page's worktree, so the build outlives
# this server, and records the job beside the runner's state.  The mutation lock
# the runner holds is the truth for "a build is running"; the job file only says
# which build the page started and how it ended.


def _repro_actions_enabled() -> bool:
    """True when the page may build: a live server outside doc mode.  Unlike local
    open, an off-loopback ``--host`` bind keeps it: the operator chose that bind."""
    return not _dashboard_state.DOC_MODE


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


def _only_estimate(state: WorktreeState, graph, steps: list[dict], target: str) -> dict:
    paths = runner_paths(Path(state.project_root), state.task_root)
    report = compute_status(graph, paths, targets=[target], live_build=lock_holder(paths))
    return build_plan.only_estimate(graph, report, steps, target)


@router.get("/api/repro/estimate")
async def repro_estimate(request: Request, target: str, only: bool = False):
    """What building *target* would do, from the worktree's last complete status, so opening the Build panel
    reads no file. *only* also compares the target's saved inputs, as `build --only` does.
    """
    state = await _dashboard_state.resolve_worktree(request)
    slot = _repro_status_slots.get(state.wt_id)
    if (not _repro_actions_enabled() or not slot or not slot.graph or not slot.payload
            or slot.payload_generation != slot.generation):
        return {}
    graph, snapshot = slot.graph, slot.payload
    _validate_build_target(graph, target)
    try:
        if only:
            estimates = {"only": await asyncio.to_thread(_only_estimate, state, graph, snapshot["steps"], target)}
        else:
            estimates = await asyncio.to_thread(build_plan.estimates, graph, snapshot["steps"], target)
    except (build_plan.CycleError, ReproStateError):
        return {}
    if slot.payload is not snapshot or slot.payload_generation != slot.generation:
        return {}
    return estimates


@router.get("/api/repro/build")
async def repro_build_state(request: Request):
    """The worktree's running build, if any, and the page's last build."""
    state = await _dashboard_state.resolve_worktree(request)
    result = await asyncio.to_thread(dashboard_jobs._build_state_sync, state)
    known = result["known"] = await asyncio.to_thread(_known_states, state)
    result["running"] = result["running"] or bool(known) and known["build"] is not None  # one that started in between
    result["enabled"] = _repro_actions_enabled()
    _note_build_state(state.wt_id, bool(result.get("running")))
    return result


@router.post("/api/repro/build")
async def repro_build(request: Request):
    """Start `superra repro build <target> [--only] [--force]` in the page's worktree.

    The route executes the commands the tree declares, so it takes only a
    same-origin JSON request from a ``Host`` naming this machine, and only a
    target present in the current graph, passed as one argv element after ``--``.
    """
    if not _repro_actions_enabled():
        raise HTTPException(status_code=403, detail="Builds are disabled on this server")
    body = await _dashboard_access._same_origin_json(request, _dashboard_access._is_trusted_authority)
    state = await _dashboard_state.resolve_worktree(request)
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


@router.post("/api/repro/build/stop")
async def repro_build_stop(request: Request):
    """Stop the build this page started; each stopped step then reads as its files do."""
    if not _repro_actions_enabled():
        raise HTTPException(status_code=403, detail="Builds are disabled on this server")
    body = await _dashboard_access._same_origin_json(request, _dashboard_access._is_trusted_authority)
    state = await _dashboard_state.resolve_worktree(request)
    _invalidate_repro_status(state.wt_id)
    try:
        return await asyncio.to_thread(dashboard_jobs._stop_build_sync, state, body.get("id"))
    except ReproStateError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


# --- Routes: /api/repro/accept ---------------------------------------------
#
# The page records an acceptance through the function `superra repro accept`
# calls, so both write the same record. The preview names the files it compared
# (`review_token`), and an acceptance that sends that name back is refused once
# any of them changed.


def _repro_accept_sync(state: WorktreeState, target, reason: str, *, dry_run: bool, expect: str | None = None):
    from _repro_acceptance import accept_targets, load_graph
    project_root = Path(state.project_root)
    graph = load_graph(state.task_root, project_root)
    _validate_build_target(graph, target)
    return accept_targets(graph, runner_paths(project_root, state.task_root), [target], reason, {},
                          dry_run=dry_run, expect=expect)[0]


async def _accept_request(request: Request) -> tuple[dict, WorktreeState]:
    if not _repro_actions_enabled():
        raise HTTPException(status_code=403, detail="Accept is disabled on this server")
    body = await _dashboard_access._same_origin_json(request, _dashboard_access._is_trusted_authority)
    state = await _dashboard_state.resolve_worktree(request)
    if state.root_task is None:
        raise HTTPException(status_code=500, detail="Task tree not initialized")
    return body, state


@router.post("/api/repro/accept/preview")
async def repro_accept_preview(request: Request):
    """Everything accepting the step would cover, read from the files as they are now, or why it cannot be accepted.

    `seen` names exactly the state `changes` describes, so an acceptance that sends it back covers nothing else.
    """
    from _repro_acceptance import review_token
    body, state = await _accept_request(request)
    try:
        result = await asyncio.to_thread(_repro_accept_sync, state, body.get("target"), "", dry_run=True)
    except ReproStateError as exc:
        return {"refusal": str(exc)}
    if all(row["record"] is None for row in result["steps"]):
        return {"refusal": "This result is already current, so there is nothing to accept."}
    changes = [dict(change, accepted=bool(row["baseline_details"].get("reviewed") or row["baseline_details"].get("basis")))
               for row in result["steps"] for change in row["changes"]]
    try:
        explained = await asyncio.to_thread(_repro_explain_sync, state, body.get("target"), True)
    except HTTPException:
        explained = {"steps": []}  # the list stands without its line-by-line differences
    return {"seen": review_token(result), "behind": result["behind"], "changes": _with_diffs(changes, explained["steps"]),
            "unwritten": [name for row in result["steps"] for name in row["unwritten"]]}


def _with_diffs(changes: list[dict], explained: list[dict]) -> list[dict]:
    """The preview's changes as status rows, each with its text difference when that compares the same two versions."""
    diffs = {(row["node"], row["recorded"], row["current"]): row["diff"] for step in explained for row in step["rows"]}
    spec = next((c["change"] for step in explained for c in step["changes"] if c["kind"] == "spec"), "changed")
    return [{"node": change["node"].removesuffix("::boundary"), "kind": change["kind"], "accepted": change["accepted"],
             "change": spec if change["kind"] == "spec" else "removed" if change["after"] is None
             else "changed" if change["before"] is not None
             else "unbaselined" if change["kind"] == "boundary" else "added",
             "diff": diffs.get((change["node"], change["before"], change["after"]))} for change in changes]


@router.post("/api/repro/accept")
async def repro_accept(request: Request):
    """Record the target's current result as reviewed, under the protections of a build, and only with a written reason."""
    body, state = await _accept_request(request)
    reason, seen = body.get("reason"), body.get("seen")
    if not isinstance(reason, str) or not reason.strip():
        raise HTTPException(status_code=400, detail="Write why the result still holds before you accept it.")
    if not isinstance(seen, str) or not seen:
        raise HTTPException(status_code=400, detail="Read what changed before you accept it.")
    try:
        result = await asyncio.to_thread(
            _repro_accept_sync, state, body.get("target"), reason, dry_run=False, expect=seen)
    except ReproStateError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    _invalidate_repro_status(state.wt_id)
    return {"accepted": [row["step"] for row in result["steps"] if row["record"] is not None],
            "behind": result["behind"]}


def _repro_explain_sync(state: WorktreeState, target: str, diff: bool = False) -> dict:
    from _repro_provenance import explain, label, resolve_target, target_ref
    from _repro_state import HashCache
    project_root = Path(state.project_root)
    graph = _repro_graph(state)
    paths = runner_paths(project_root, state.task_root)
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
        result = explain(report, paths, cache, kind, value, full_diff=diff, task_root_name=state.task_root.name)
    except ReproStateError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    cache.flush()
    if kind == "path":
        result["current_evidence"] = label(result["current_sources"])
    return result


@router.get("/api/repro/explain")
async def repro_explain(request: Request, target: str, diff: bool = False):
    """`superra repro explain <target> --json [--diff]` for a task, step, or declared file: why it is not fresh."""
    state = await _dashboard_state.resolve_worktree(request)
    if state.root_task is None:
        raise HTTPException(status_code=500, detail="Task tree not initialized")
    return await asyncio.to_thread(_repro_explain_sync, state, target, diff)
