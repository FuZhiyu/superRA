#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["pyyaml"]
#
# [tool.uv]
# exclude-newer = "2026-10-10T00:00:00Z"
# ///
"""The `superra repro` command surface: build, status, explain, dag.

`cli.py` routes `repro` here. Every subcommand is stdlib-only (with lazy
pyyaml) and runs on Python 3.10, except that reading a legacy ``pytask.lock``
needs ``tomllib``: then ``main`` re-execs this script through
``uv run --script``, whose block above asks for Python 3.11+.

``build`` runs the selected steps itself, in dependency order, one subprocess
per step (threads under ``-j``). It decides run or skip per step with the
``compute_status`` rule ``status`` reports, and writes each successful step's
entry into the lock (``superRA/.repro/lock.json``) as the step completes.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import build_plan  # noqa: E402
from _repro import Graph, Out, Step  # noqa: E402
from _repro_acceptance import (  # noqa: E402
    capture_receipt, check_sources, current_state, mutation_lock, supersede,
)
from _repro_builds import platform_name  # noqa: E402
from _repro_evidence import _changed_nodes, _tree_files, step_nodes  # noqa: E402
from _repro_records import (  # noqa: E402
    ATTEMPT_KEYS, UNWRITTEN_KEYS, keep_receipt, output_digests, outputs_changed_by_run, owed_outs, run_failure, settled_run,
    unwritten_verdict,
)
from _repro_scope import boundary_inputs, record_verified_inputs  # noqa: E402
from _repro_render import DISPLAY_STATES, display_state, unwritten_exits  # noqa: E402
from _repro_normalize import CleanerFailed, Outcome, clean, out_files, step_cleaners, step_env  # noqa: E402
from _repro_store import RunRefused, atomic_json  # noqa: E402
from _repro_state import (  # noqa: E402
    OUTPUT_CAP,
    TOML_AVAILABLE,
    HashCache,
    LockEntry,
    ReproStateError,
    RunnerPaths,
    StatusReport,
    absolute,
    capped,
    capped_join,
    compute_status,
    state_nodes,
    ensure_state_dir,
    adopt_root_state,
    format_status,
    node_sizes,
    prune_lock,
    read_lock,
    read_run_record,
    render_dag,
    repro_command,
    runner_paths,
    select_steps,
    spec_hash,
    spec_node_id,
    stamp_ref,
    unread,
    unread_file_lines,
    unreadable_inputs,
    input_writers,
    write_lock_entry,
    write_run_record,
)
from _task_io import TASK_ROOT_DIRNAME, resolve_task_root_arg  # noqa: E402
from _repro_layout import ROOT_RECORDS  # noqa: E402

REEXEC_ENV = "SUPERRA_REPRO_REEXEC"
NO_TARGET_ERROR = "name at least one task or task#step target; '.' selects every registered step"
STOP_GRACE = 5.0  # seconds a stopped step has to end by itself before it is killed
TIER_RETIRED_ERROR = "reproduction tiers are retired; name task or task#step targets instead ('.' selects every registered step)"


class StepFailed(RuntimeError):
    """A step command exited non-zero."""


class StepStopped(Exception):
    """The build was stopped while this step ran, which says nothing about the step."""


class NotStarted(Exception):
    """The build was stopped before this step's attempt began."""


class Blocked(Exception):
    """A step that must run reads a file not on this machine; the build leaves it as it is."""


# ---------------------------------------------------------------------------
# Execution
# ---------------------------------------------------------------------------

@dataclass
class Build:
    """One `repro build` invocation: its selection, the runs in flight, and outcomes."""

    graph: Graph
    paths: RunnerPaths
    names: list[str]
    cache: HashCache
    forced: set[str]
    requested: set[str] = field(default_factory=set)  # the steps the targets select themselves
    targets: list[str] = field(default_factory=list)  # as typed, for the commands a message names
    only: bool = False
    gated: set[str] = field(default_factory=set)  # steps the download gate found blocked, listed before anything runs
    completed: dict[str, LockEntry] = field(default_factory=dict)
    outcomes: dict[str, tuple[str, str]] = field(default_factory=dict)  # name -> (outcome, detail)
    notes: dict[str, list[str]] = field(default_factory=dict)  # name -> warnings from a successful run
    stopping: threading.Event = field(default_factory=threading.Event)
    running: dict[str, subprocess.Popen] = field(default_factory=dict)
    stopped: set[str] = field(default_factory=set)  # steps whose process was still running when the build was stopped
    unusable: set[str] = field(default_factory=set)  # steps that cannot run here and whose outputs are not to be built on
    running_lock: threading.Lock = field(default_factory=threading.Lock)

    def target(self, step: Step) -> str:
        return f"{step.task_path or '.'}#{step.name}"

    def command(self, verb: str, *flags: str) -> str:
        return repro_command(verb, self.targets, *(["--only"] if self.only else []), *flags)


def _decide(build: Build, step: Step):
    """This step's status under the rule `status` applies, over the whole build selection."""
    return compute_status(
        build.graph, build.paths, targets=[build.target(step)], cache=build.cache,
        completed_locks=build.completed, scope=build.names,
    ).entry(step.name)


def _unreadable_inputs(build: Build, step: Step) -> list[tuple[str, str, int | None]]:
    """(node, why, size) per input the step cannot read here without a download.

    Not on disk, online-only even if cached, or unreadable; an absent file a step produces reads `missing`.
    """
    return unreadable_inputs(build.graph, step, build.paths, build.cache)


def _missing_inputs(build: Build, step: Step) -> str | None:
    """Why the step is blocked: the download gate, rechecked when the step starts."""
    rows = _unreadable_inputs(build, step)
    if not rows:
        return None
    lines = unread_file_lines(rows, build.command("status", "--json"))
    return "\n".join([f"{len(rows)} input(s) not on this machine:", *lines])


def _run_step(build: Build, step: Step, entry) -> str:
    """Execute one step; returns the outcome (`executed` / `unwritten` / `unchanged` / `unverified`)."""
    graph, paths = build.graph, build.paths
    check_sources(graph)
    forced = step.name in build.forced
    if not forced and entry.status == "fresh":
        if entry.boundary_verified:
            record_verified_inputs(paths, step.name, read_lock(paths.lock_file).get(step.name),
                                   entry.boundary_verified)
        return "unchanged"
    if not forced and entry.status == "unverified":
        return "unverified"  # never run on files this machine cannot check; its outputs are used as they are
    if build.stopping.is_set():  # before supersede and the run record touch anything
        raise NotStarted
    blocked = _missing_inputs(build, step)
    if blocked:
        raise Blocked("" if step.name in build.gated else blocked)  # the gate already listed a gated step's files
    recorded = read_run_record(paths, step.name)
    previous = settled_run(recorded)
    # A rerun an acceptance, an unverified saved input or an output held against the saved build required stays owed
    # if it fails, like a forced one: restored bytes must not read as fresh.
    must_retry = (forced or bool(entry.acceptance_invalid)
                  or bool(owed_outs(step, previous, read_lock(paths.lock_file).get(step.name)))
                  or any(c.kind == "boundary" for c in entry.changes))
    files_before = _file_marks(paths.project_root, step)
    failed_log = paths.log_file(step.name).with_suffix(".log.failed")  # kept until this run has a result of its own
    # An estimate comes from the last run that finished, so a failed or stopped run keeps its duration.
    attempt = {"forced": must_retry, "pid": os.getpid(), "log": paths.log_ref(step.name)}
    if previous.get("duration") is not None:
        attempt["duration"] = previous["duration"]
    attempt.update((key, previous[key]) for key in UNWRITTEN_KEYS if key in previous)  # stands until a run ends normally
    try:
        log_path = paths.log_file(step.name)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        for out in step.outs:
            absolute(paths.project_root, out.path.resolved).parent.mkdir(parents=True, exist_ok=True)
            if out.sidecar is not None:
                absolute(paths.project_root, out.sidecar.resolved).parent.mkdir(parents=True, exist_ok=True)
        sidecar_before = {
            out.path.logical: _mtime(absolute(paths.project_root, out.sidecar.resolved))
            for out in step.outs
            if out.sidecar is not None
        }
        before = current_state(graph, step, paths, build.cache, entry=None)
        before["boundary_inputs"] = boundary_inputs(graph, build.names, paths, build.cache, consumers=[step])
        # What the outputs held before the first run that did not finish: a second one must not take its half-written files for the start.
        unfinished = previous.get("outcome") in ("failed", "stopped")
        attempt["outputs_before"] = (previous.get("outputs_before", {}) if unfinished
                                     else output_digests(step, paths, build.cache))
        if previous.get("outcome") == "failed":
            attempt["previous"] = {key: value for key, value in previous.items() if key != "previous"}
            if log_path.is_file() and not failed_log.exists():
                os.replace(log_path, failed_log)

        attempt["started_at"] = started = time.time()
        build.cache.flush()
        write_run_record(paths, step.name, {**attempt, "outcome": "running"})
        with log_path.open("w", encoding="utf-8") as log:
            log.write(f"$ {step.cmd}\n")
            log.flush()
            with build.running_lock:
                if build.stopping.is_set():
                    raise StepStopped
                process = subprocess.Popen(  # noqa: S602 - a declared shell step
                    step.cmd, shell=True, cwd=str(paths.project_root), env=step_env(),
                    stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
                )
                build.running[step.name] = process
            try:
                returncode = process.wait()
                if step.name in build.stopped:
                    _wait_for_group(process.pid)
            finally:
                with build.running_lock:
                    build.running.pop(step.name, None)
        if step.name in build.stopped:
            raise StepStopped
        files_after = _file_marks(paths.project_root, step)  # before a cleaner or a sidecar writes anything
        attempt.update(exit_code=returncode, ended_at=time.time())
        if returncode == 0:
            attempt["duration"] = attempt["ended_at"] - started
        write_run_record(paths, step.name, {**attempt, "outcome": "pending" if returncode == 0 else "failed"})
        if returncode != 0:
            raise StepFailed(f"step {step.name!r} exited {returncode}; see {paths.log_ref(step.name)}")
        try:
            cleaned = clean(step_out_files(paths.project_root, step), graph.config.normalize, paths.project_root,
                            spawn=_tracked_spawn(build, step))
        except CleanerFailed as exc:
            if step.name in build.stopped:
                raise StepStopped from None
            raise StepFailed(f"step {step.name!r}: {exc}") from None
        if step.name in build.stopped:
            raise StepStopped
        # A directory out that first exists now changes which cleaner rules apply to it.
        step.cleaners = step_cleaners(step.outs, graph.config.normalize, paths.project_root)
        before["deps"][spec_node_id(step.name)] = spec_hash(step)
        build.notes[step.name] = skip_lines(cleaned, repro_command("normalize", [build.target(step)], "--json"))

        for out in step.outs:
            if out.sidecar is None:
                continue
            sidecar = absolute(paths.project_root, out.sidecar.resolved)
            logical = out.path.logical
            if _mtime(sidecar) != sidecar_before[logical] and not any(
                    changed == logical or changed.startswith(f"{logical}/") for changed in cleaned.changed):
                continue  # the step maintains its own sidecar, unless a cleaner rewrote the out after it
            _write_sidecar(paths.project_root, out, sidecar, build.cache)
        if step.kind == "check":
            stamp = absolute(paths.project_root, step.stamp or stamp_ref(step.name))
            stamp.parent.mkdir(parents=True, exist_ok=True)
            stamp.write_text(f"{spec_hash(step)}\n", encoding="utf-8")

        check_sources(graph)
        receipt = capture_receipt(graph, step, paths, before, build.cache)
        unwritten = _unwritten(step, files_before, files_after)
        if not unwritten:
            keep_receipt(paths, step.name, receipt)
    except StepStopped:
        _record_stop(paths, step, recorded, previous, attempt, failed_log,
                     changed=_file_marks(paths.project_root, step) != files_before)
        raise
    except BaseException as exc:
        attempt.pop("previous", None)
        if previous.get("duration") is None:
            attempt.pop("duration", None)
        else:
            attempt["duration"] = previous["duration"]
        write_run_record(paths, step.name, {"ended_at": time.time(), **attempt, "outcome": "failed", "error": str(exc),
                                            **({"error_files": exc.files} if isinstance(exc, RunRefused) else {})})
        supersede(paths, step.name)  # a failed step owes a rerun
        failed_log.unlink(missing_ok=True)
        raise
    attempt = {key: value for key, value in attempt.items() if key not in ATTEMPT_KEYS}
    if unwritten:
        # No success to record: an unwritten file may be the result of other inputs. The saved build stands, with this against it.
        prior = read_lock(paths.lock_file).get(step.name)
        inputs, _ = step_nodes(step, graph.outputs.nodes)
        same_inputs = prior is not None and not _changed_nodes(step, prior, paths, build.cache, inputs, [], graph.external_paths)
        build.cache.flush()
        supersede(paths, step.name)
        write_run_record(paths, step.name, {
            **attempt, "outcome": "success", **unwritten_verdict(step, unwritten, previous, prior, same_inputs)})
        failed_log.unlink(missing_ok=True)
        return "unwritten"
    deps, products = state_nodes(graph, step)
    entry = LockEntry(depends_on=receipt["state"]["deps"], produces=receipt["state"]["products"],
                      built_on={"platform": platform_name()},
                      sizes=node_sizes(build.cache, paths.project_root,
                                       deps + products))
    build.cache.flush()  # before the records, so a page that sees them can state the later steps without reading a file
    supersede(paths, step.name)  # an acceptance stands until a run replaces the result it covers
    write_lock_entry(paths, step.name, entry)
    build.completed[step.name] = entry
    write_run_record(paths, step.name, {**attempt, "outcome": "success"})
    failed_log.unlink(missing_ok=True)
    return "executed"


def _file_marks(project_root: Path, step: Step) -> dict[tuple[str | None, str], object]:
    """When each file of the step's outs was last written, as (out, file), then each out's own path and sidecar.

    Reads no file. `st_ctime` also moves for a copy that keeps the old date, and a link counts with its target.
    """
    marks = {}
    for out in step.outs:
        path = absolute(project_root, out.path.resolved)
        for ref in filter(None, (out.path, out.sidecar)):
            marks[None, ref.logical] = _mtime(absolute(project_root, ref.resolved))
        try:
            for file in [path] if path.is_file() else [found[0] for found in _tree_files(path, []) if not unread(found)]:
                marks[out.path.logical, str(file)] = tuple(
                    (info.st_mtime_ns, info.st_ctime_ns, info.st_size, info.st_ino) for info in (file.lstat(), file.stat()))
        except OSError:
            continue  # it changed while this looked
    return marks


def _unwritten(step: Step, before: dict, after: dict) -> list[str]:
    """The outs that hold files of which the run wrote none, by the marks from before and after it.

    One that may be skipped is none of them, nor is a folder the run left empty: it holds no old result.
    """
    held = {out for out, _ in after if out}
    written = {out for (out, file), mark in after.items() if before.get((out, file)) != mark}
    return [out.path.logical for out in step.outs if not out.may_skip and out.path.logical in held - written]


def _record_stop(paths: RunnerPaths, step: Step, recorded: dict, previous: dict, attempt: dict, failed_log: Path,
                 *, changed: bool) -> None:
    """Leave a stopped step as its files support.

    Outputs untouched, or a failure before this run: the earlier record stands, as if the run had not started.
    Otherwise the step is `stopped`, which `status` reads against the bytes from before the run.
    """
    if changed and previous.get("outcome") != "failed":
        write_run_record(paths, step.name, {"ended_at": time.time(), **attempt, "outcome": "stopped",
                                            **({"duration": previous["duration"]} if "duration" in previous else {})})
        return
    if previous.get("outcome") == "failed" and failed_log.is_file():
        os.replace(failed_log, paths.log_file(step.name))
    if recorded:
        write_run_record(paths, step.name, previous)
    else:
        paths.run_file(step.name).unlink(missing_ok=True)


def _group_alive(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
    except OSError:
        return False
    return True


def _wait_for_group(pgid: int) -> None:
    """After a stop, return once nothing the step started can still write a file."""
    deadline = time.monotonic() + STOP_GRACE + 1
    while _group_alive(pgid) and time.monotonic() < deadline:
        time.sleep(0.02)


def _tracked_spawn(build: Build, step: Step):
    """Start a cleaner process where `_stop` can terminate it, as it does the step's own process."""
    @contextmanager
    def spawn(args, **kwargs):
        with build.running_lock:
            if build.stopping.is_set():
                raise StepStopped
            process = subprocess.Popen(args, start_new_session=True, **kwargs)  # noqa: S603 - a configured cleaner
            build.running[step.name] = process
        try:
            with process:
                yield process
        finally:
            if step.name in build.stopped:
                _wait_for_group(process.pid)
            with build.running_lock:
                build.running.pop(step.name, None)
    return spawn


def step_out_files(project_root: Path, step: Step) -> list[tuple[str, Path]]:
    return [item for out in step.outs
            for item in out_files(out.path.logical, absolute(project_root, out.path.resolved))]


def skip_lines(outcome: Outcome, command: str) -> list[str]:
    """One line per reason a cleaner left files as written."""
    return [f"Warning: {len(names)} output(s) left as written ({reason}): {capped_join(names, command)}"
            for reason, names in outcome.skipped.items()]


def _write_sidecar(project_root: Path, out: Out, sidecar: Path, cache: HashCache) -> None:
    """Record the out's content hash so later runs never read the large file."""
    digest = cache.path_state(absolute(project_root, out.path.resolved), glob=False)
    if digest is None or unread(digest):
        return
    sidecar.write_text(f"{digest}  {out.path.logical}\n", encoding="utf-8")


def _mtime(path: Path) -> int | None:
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return None


def _signal_running(build: Build, sig: int) -> None:
    with build.running_lock:
        for name, process in build.running.items():
            if sig == signal.SIGTERM:
                if process.poll() is not None:
                    continue  # it had ended by itself, so its own outcome stands
                build.stopped.add(name)
            elif name not in build.stopped:
                continue
            try:
                os.killpg(process.pid, sig)
            except OSError:
                pass


def _stop(build: Build) -> None:
    """Start nothing new and stop every running step's process group, by force after `STOP_GRACE`."""
    build.stopping.set()
    _signal_running(build, signal.SIGTERM)
    kill = threading.Timer(STOP_GRACE, _signal_running, (build, signal.SIGKILL))
    kill.daemon = True
    kill.start()


def _schedule(build: Build, n_workers: int) -> None:
    """Run the selection in dependency order; a failure skips its descendants only."""
    parents = build.graph.parents(build.names)
    order = {name: index for index, name in enumerate(build.names)}
    pending = list(build.names)
    futures: dict = {}
    with ThreadPoolExecutor(max_workers=n_workers) as pool:
        try:
            while pending or futures:
                for name in list(pending):
                    states = [build.outcomes.get(parent, ("",))[0] for parent in parents[name]]
                    culprit = next((p for p, state in zip(parents[name], states)
                                    if state in ("failed", "stopped", "skipped", "unwritten") or p in build.unusable), None)
                    if culprit is not None:
                        build.outcomes[name] = ("skipped", f"ancestor {culprit} did not complete")
                        pending.remove(name)
                    elif all(parent in build.outcomes for parent in parents[name]) and not build.stopping.is_set():
                        step = build.graph.step(name)
                        futures[pool.submit(_attempt, build, step)] = name
                        pending.remove(name)
                if build.stopping.is_set():
                    for name in pending:
                        build.outcomes[name] = ("skipped", "build interrupted")
                    pending.clear()
                if not futures:
                    for name in pending:  # only a dependency cycle leaves nothing runnable
                        build.outcomes[name] = ("skipped", "dependency cycle")
                    pending.clear()
                    continue
                done, _ = wait(futures, return_when=FIRST_COMPLETED)
                for future in sorted(done, key=lambda f: order[futures[f]]):
                    name = futures.pop(future)
                    build.outcomes[name] = future.result()
                    _report(build, name)
        except KeyboardInterrupt:
            _stop(build)
            for future in list(futures):
                name = futures.pop(future)
                if future.cancel():  # still queued behind the workers
                    build.outcomes[name] = ("skipped", "build interrupted")
                    continue
                build.outcomes[name] = future.result()
                _report(build, name)
            for name in pending:
                build.outcomes.setdefault(name, ("skipped", "build interrupted"))
            raise


@contextmanager
def _interrupt_on_termination():
    """SIGTERM and SIGHUP stop the build as Ctrl-C does, so no step outlives it.

    A second signal changes nothing: the first already ends every step within `STOP_GRACE`.
    """
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    asked = False

    def interrupt(signum, frame):
        nonlocal asked
        if not asked:
            asked = True
            raise KeyboardInterrupt

    previous = {sig: signal.signal(sig, interrupt) for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)}
    try:
        yield
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def _cannot_start(build: Build, entry, detail: str) -> tuple[str, str]:
    """The outcome of a step that cannot start here: blocked, or failed when its last run failed.

    Outputs a failed or stopped run left behind are never built on, so its descendants are skipped.
    """
    if entry.status != "failed" and not entry.incomplete:
        return "blocked", detail
    build.unusable.add(entry.step.name)
    if entry.incomplete:
        return "blocked", detail
    return "failed", "\n".join(filter(None, [
        "its last run failed and it cannot rerun here, so the steps that read its outputs are skipped", detail]))


def _attempt(build: Build, step: Step) -> tuple[str, str]:
    try:
        entry = _decide(build, step)
        try:
            outcome = _run_step(build, step, entry)
        except Blocked as exc:
            return _cannot_start(build, entry, str(exc))
        notes = build.notes.get(step.name, [])
        return outcome, "\n".join([*(_unwritten_note(build, step) if outcome == "unwritten" else ()), *notes])
    except NotStarted:
        return "skipped", "build interrupted"
    except StepStopped:
        return "stopped", _stop_note(build, step)
    except RunRefused as exc:
        return "failed", str(exc)
    except (StepFailed, ReproStateError, OSError) as exc:
        return "failed", f"{type(exc).__name__}: {exc}"


def _stop_note(build: Build, step: Step) -> str:
    run = settled_run(read_run_record(build.paths, step.name))
    if run.get("outcome") == "stopped" and outputs_changed_by_run(step, build.paths, build.cache, run):
        return "it had started to change its outputs, so they stay out of date until it is built again"
    return "its outputs are as they were before the build"


def _unwritten_note(build: Build, step: Step) -> list[str]:
    files = read_run_record(build.paths, step.name)["unwritten"]
    return [f"The command ended without an error but did not write {capped_join(files, build.command('status', '--json'))}, "
            "so the step reads stale and later steps do not run.", unwritten_exits(build.target(step))]


_MARKS = {"executed": "✓", "unwritten": "◐", "unchanged": "·", "unverified": "?", "blocked": "⊘", "failed": "✗",
          "stopped": "-", "skipped": "-"}


def _report(build: Build, name: str) -> None:
    outcome, detail = build.outcomes[name]
    if outcome in ("unchanged", "unverified") or (outcome == "blocked" and not detail):
        return  # a step that did not run is only counted; the gate already listed a gated step's files
    print(f"{_MARKS[outcome]} {name}  {outcome}"
          + "".join(f"\n  {line}" for line in detail.splitlines()), flush=True)


def _will_run(build: Build) -> tuple[list[str], StatusReport]:
    """Steps their own state or a force sets to run, and the report that decided it.

    One stale only through upstream decides at its start.
    """
    report = compute_status(build.graph, build.paths, targets=[build.target(build.graph.step(n)) for n in build.names],
                            cache=build.cache)
    return build_plan.will_run(build.names, build.forced, lambda n: report.entry(n).local_status), report


def _scope_line(build: Build, report: StatusReport) -> str:
    """The selection counted by status; only steps with work to do are named.

    An interrupted or failed forced run already reads `failed`, so `forced` marks a fresh step `--force` reruns.
    """
    groups: dict[str, list[str]] = {}
    for name in build.names:
        entry = report.entry(name)
        state = "forced" if entry.status == "fresh" and name in build.forced else display_state(entry)
        groups.setdefault(state, []).append(name)
    command = build.command("status", "--json")
    parts = [f"{len(groups[k])} {k}" for k in ("fresh", "passed", "accepted") if k in groups]
    parts += [f"{len(groups[k])} {k}: {capped_join(groups[k], command)}"
              for k in ("forced", *DISPLAY_STATES) if k in groups and k not in ("fresh", "passed", "accepted")]
    return f"Execution scope: {len(build.names)} step(s): " + "; ".join(parts)


def _gate(build: Build, will_run: list[str], report: StatusReport) -> str | None:
    """The steps blocked from the start: each must run and reads a file not on disk that no step in the build writes first.

    Records them in `build.gated`; the build leaves them as they are and runs the rest.
    """
    rows = build_plan.gate_rows(build.graph, will_run,
                                lambda name: _unreadable_inputs(build, build.graph.step(name)))
    if not rows:
        return None
    build.gated = {name for row in rows.values() for name in row[3]}
    stopped = sum(report.entry(name).incomplete for name in build.gated)
    unusable = stopped + sum(report.entry(name).local_status == "failed" for name in build.gated)
    ended = "failed or was stopped partway" if stopped else "failed"
    readers = (f"Their last run {ended}, so the steps that read their outputs are skipped." if unusable == len(build.gated)
               else "Steps that read their outputs use the files already on disk"
               + (f", except below the {unusable} whose last run {ended}." if unusable else "."))
    return "\n".join([f"{_MARKS['blocked']} {len(build.gated)} step(s) cannot run here: {len(rows)} file(s) they read are "
                      f"not on this machine. {readers}",
                      *unread_file_lines(list(rows.values()), build.command("status", "--json"))])


def _outcome_rows(build: Build, report: StatusReport | None) -> dict:
    """The steps a final message names: those that failed, were stopped, left an output unwritten or could not run, each
    with what explains it."""
    rows = {"failed": [], "stopped": [], "unwritten": [], "cannot": []}
    for name, (outcome, message) in build.outcomes.items():
        if outcome in ("blocked", "unverified") or name in build.unusable:
            before = report and report.entry(name)
            files = [row[0] for row in _unreadable_inputs(build, build.graph.step(name))] or [
                row["node"] for row in (before.files if before else ()) if row["outcome"] == "unknown"]
            rows["cannot"].append({"name": name, "files": files[:3], "file_count": len(files)})
        elif outcome == "failed":
            run = read_run_record(build.paths, name)
            rows["failed"].append({"name": name, "error": message, "ran": run.get("exit_code") is not None,
                                   "failure": run_failure(run)})
        elif outcome == "unwritten":
            files = read_run_record(build.paths, name).get("unwritten", [])
            rows["unwritten"].append({"name": name, "files": files[:3], "file_count": len(files)})
        elif outcome == "stopped":
            run = settled_run(read_run_record(build.paths, name))
            changed = run.get("outcome") == "stopped" and bool(
                outputs_changed_by_run(build.graph.step(name), build.paths, build.cache, run))
            rows["stopped"].append({"name": name, "changed": changed})
    return {kind: found[:OUTPUT_CAP] for kind, found in rows.items()}


def _states(build: Build) -> dict[str, str]:
    """The word a reader sees for each step of the build as it ends."""
    report = compute_status(build.graph, build.paths, targets=[build.target(build.graph.step(n)) for n in build.names],
                            upstream=True, cache=build.cache)
    return {name: display_state(report.entry(name)) for name in build.names}


def _behind(build: Build, names: list[str]) -> list[str]:
    """The earlier steps that keep the results of *names* from being current."""
    if not names:
        return []
    report = compute_status(build.graph, build.paths, targets=build.targets, upstream=True, cache=build.cache)
    return build_plan.behind(build.graph, names, {e.step.name: e.to_dict() for e in report.entries})


def _waits_on(build: Build, behind: list[str]) -> str:
    return (f"The result still reads affected, because an earlier step is not current: "
            f"{capped_join(behind, build.command('status', '--json'))}."
            + (" Build without --only to include it." if build.only else ""))


def _nothing_ran(cannot: list[dict]) -> str:
    first = cannot[0]
    more = first["file_count"] - len(first["files"])
    needs = ", ".join(first["files"]) + (f" and {more} more" if more else "")
    others = len(cannot) - 1
    return (f"Nothing ran. {first['name']} needs {needs}, which is not on this machine."
            + (f" {others} more step(s) also need a file." if others else ""))


def _preview(build: Build, will_run: list[str]) -> None:
    """The producers the targets added that will run, with their last durations."""
    added = [name for name in will_run if name not in build.requested]
    if not added:
        return
    width = max(len(name) for name in added[:OUTPUT_CAP])
    rows = []
    for name in added:
        duration = read_run_record(build.paths, name).get("duration")
        rows.append(f"{name:<{width}}  {f'{duration:.1f}s' if duration is not None else 'no recorded duration'}")
    print(f"Also building {len(added)} producer(s) the targets read:")
    print("\n".join(capped(rows, "producer(s)", build.command("build", "--dry-run"))))


def _print_plan(build: Build, report: StatusReport, gate: str | None) -> int:
    """`build --dry-run`: what cannot run here and why, then what would run and may run. 1 when a step cannot run."""
    entries = {entry.step.name: entry.to_dict() for entry in report.entries}
    try:
        plan = build_plan.plan(build.graph, build.names, build.forced, entries)
    except build_plan.CycleError:
        raise ReproStateError("the selected steps depend on each other in a cycle") from None
    stopped = [name for name in build.names if name in plan.unusable or name in plan.cannot and name not in plan.left]
    for name in stopped:
        if name in plan.cannot:
            rows = [] if name in build.gated else plan.cannot[name]  # the gate lists a gated step's files
            outcome, detail = _cannot_start(build, report.entry(name), "\n".join(
                [f"{len(rows)} input(s) not on this machine:", *unread_file_lines(rows, build.command("status", "--json"))]
                if rows else []))
        else:
            outcome, detail = "skipped", f"ancestor {plan.unusable[name]} did not complete"
        if outcome == "blocked" and not detail:
            continue
        print((f"{_MARKS['blocked']} {name}  blocked" if outcome == "blocked"
               else f"{_MARKS['failed']} {name}  cannot run")
              + "".join(f"\n  {line}" for line in detail.splitlines()))
    behind = _behind(build, build.names if build.only else [])
    run, maybe = ([name for name in build.names if name in group] for group in (plan.run, plan.maybe))
    if run or maybe:
        print(format_cost(run, build.paths, maybe))
    elif not stopped:
        print("Nothing to execute: "
              + (f"{len(plan.left)} step(s) read files this machine cannot check, and the rest are current." if plan.left
                 else "the steps you named have not changed." if behind else "every selected step is fresh."))
    if behind:
        print(_waits_on(build, behind))
    if gate:
        print(gate)
    return 1 if stopped else 0


def run_build(
    graph: Graph,
    paths: RunnerPaths,
    names: list[str],
    *,
    n_workers: int = 1,
    force_names: list[str] | None = None,
    dry_run: bool = False,
    requested: list[str] | None = None,
    targets: list[str] | None = None,
    only: bool = False,
    build_result: dict | None = None,
) -> int:
    """Run every stale selected step; 0 when none failed, was blocked or left an output unwritten, else 1.

    *requested* is the steps the targets select themselves (default: *names*);
    the rest are added producers, run only when their state calls for it.
    """
    from _repro_scope import BuildGuard
    graph._execution_names = frozenset(names)
    if graph.dependencies:
        signature = getattr(graph, '_acceptance_sources', (None, None))[1]
        graph._build_guard = BuildGuard(graph, graph.dependencies.tasks[""].dir_path, names, signature)
    check_sources(graph)
    cache = HashCache(paths.cache_file)
    build = Build(graph=graph, paths=paths, names=list(names), cache=cache, forced=set(force_names or ()),
                  requested=set(names if requested is None else requested),
                  targets=list(targets or ()), only=only)
    boundary = boundary_inputs(graph, names, paths, cache)
    saved = [f"Saved input: {item['logical']} from {item['producer']} ({item['provenance']}; upstream not verified)"
             for item in boundary]
    if saved:
        print("\n".join(capped(saved, "saved input(s)", build.command("status", "--json"), indent="")))
    missing = [(item["logical"], item["producer"]) for item in build_plan.missing_saved_inputs(boundary)]
    refusal = build_plan.saved_input_error(missing, build.command("status", "--json"))
    if refusal:
        raise ReproStateError(refusal)
    build.forced.update(
        name for name in names
        if (record := settled_run(read_run_record(paths, name))).get("outcome") == "failed" and record.get("forced", False)
    )
    interrupted, gate, report, will_run = False, None, None, []
    try:
        with mutation_lock(paths), _interrupt_on_termination():
            will_run, report = _will_run(build)
            print(_scope_line(build, report))
            gate = _gate(build, will_run, report)
            if dry_run:
                return _print_plan(build, report, gate)
            if gate:
                print(gate, flush=True)
            atomic_json(paths.last_run_file, {"pid": os.getpid(), "started_at": time.time()})
            _preview(build, [name for name in will_run if name not in build.gated])
            _schedule(build, n_workers)
            # A step that failed to register is unknown, not gone: keep every entry.
            if not graph.unregistered:
                prune_lock(paths, {s.name for s in graph.steps} | {s.name for s in graph.archived_steps})
    except KeyboardInterrupt:  # whenever it came, each step's record already says what its files support
        interrupted = True
        for name in names:
            build.outcomes.setdefault(name, ("skipped", "build interrupted"))
    finally:
        cache.flush()
    counts = {}
    for outcome, _ in build.outcomes.values():
        counts[outcome] = counts.get(outcome, 0) + 1
    summary = f"{len(names)} step(s): " + ", ".join(
        f"{counts[k]} {k}" for k in ("executed", "unwritten", "unchanged", "unverified", "blocked", "failed", "stopped", "skipped")
        if counts.get(k))
    report_rows = _outcome_rows(build, report)
    checks = build_plan.named_checks(graph, build.targets)
    if build.only and counts.keys() <= {"executed", "unchanged", "unverified"}:
        behind = _behind(build, names)
    else:  # a check that ran although an earlier step could not
        behind = _behind(build, [name for name in checks if counts.get("blocked") and build.outcomes[name][0] == "executed"])
    if interrupted:
        print("Build stopped. Steps that had finished keep their results.", file=sys.stderr)
    elif not counts.get("executed") and not counts.get("unwritten") and not any(row["ran"] for row in report_rows["failed"]):
        print(_nothing_ran(report_rows["cannot"]) if report_rows["cannot"]
              else "Nothing ran: every step is already current." if not behind
              else "Nothing ran: the steps you named have not changed.")
    if behind:
        print(_waits_on(build, behind))
    print(summary)
    if build_result is not None:
        detail = gate.splitlines() if gate else []
        for name, (outcome, message) in build.outcomes.items():
            if outcome in ("failed", "unwritten") or (outcome == "blocked" and message):
                detail.append(f"{name}  {outcome}")
                detail.extend("  " + line for line in message.splitlines())
        states = _states(build)
        for row in report_rows["stopped"]:
            row["state"] = states[row["name"]]
        build_result.update(summary=summary, detail=detail, counts=counts, interrupted=interrupted, behind=behind,
                            checked=all(build.outcomes[name][0] == "executed" for name in checks) if checks else None,
                            states=states, **report_rows)
    legacy = [p.name for p in (paths.legacy_lock_file, paths.legacy_builds_file) if p.is_file()]
    if paths.lock_file.is_file() and legacy:
        print(f"{paths.ref(paths.lock_file)} now holds the build records; {', '.join(legacy)} no longer read. "
              f"Remove with `git rm {' '.join(legacy)}`.")
    return 1 if interrupted or any(counts.get(k) for k in ("unwritten", "blocked", "failed", "skipped")) else 0


# ---------------------------------------------------------------------------
# Decision support
# ---------------------------------------------------------------------------

def format_cost(names: list[str], paths: RunnerPaths, maybe: list[str] = ()) -> str:
    """What a `build --dry-run` would run or may run, and the most it should take going by each step's last run."""
    width = max(len(name) for name in [*names, *maybe])
    durations = {name: read_run_record(paths, name).get("duration") for name in [*names, *maybe]}
    lines = []
    for heading, group in ((f"Would execute {len(names)} step(s):", names),
                           (f"May execute {len(maybe)} more, if the files they read change:", maybe)):
        if group:
            lines.append(heading)
            lines += [f"  {name:<{width}}  " + ("unknown" if durations[name] is None else f"{durations[name]:.1f}s")
                      for name in group]
    known = [value for value in durations.values() if value is not None]
    unknown = len(durations) - len(known)
    tail = f", plus {unknown} step(s) with no recorded duration" if unknown else ""
    lines.append(
        f"At most about {sum(known):.1f}s, going by the last runs{tail}." if known
        else f"No recorded duration for {unknown} step(s)."
    )
    lines.append(
        "Alternatives: `superra repro explain <task>#<step>` for why a step is out of date; "
        "`superra repro accept <target> --reason ...` to record the current results "
        "as reviewed instead of rerunning."
    )
    return "\n".join(lines)


def format_accept(result: dict, behind: list = ()) -> str:
    """Exactly which steps the acceptance covered, what changed under each, and the producers *behind* them."""
    rows = result["steps"]
    written = sum(row["record"] is not None for row in rows)
    lines = [
        f"Accepted {written} step(s) without running them."
        if result.get("applied") else
        f"Would accept {written} step(s); no record was written."
    ]
    if result["reason"]:
        lines.append(f"  reason: {result['reason']}")
    width = max((len(row["step"]) for row in rows), default=0)
    for row in rows:
        changes = ", ".join([f"{c['kind']} {c['node']}" for c in row["changes"]]
                            + [f"output {name} not written by the last run" for name in row["unwritten"]])
        if row["record"] is None:
            changes = "already fresh; its evidence stays as it is"
        lines.append(f"  {row['step']:<{width}}  {changes or 'unchanged since the recorded baseline'}")
    if behind:
        reads = "read" if result.get("applied") else "would read"
        lines.append(f"{len(behind)} producer(s) behind the accepted step(s) are not fresh; the accepted "
                     f"step(s) {reads} affected until they are built or accepted:")
        lines.extend(capped([f"{e.step.name} ({display_state(e)})" for e in behind], "producer(s)",
                            repro_command("status", result.get("targets", []), "--json")))
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

MODEL = """\
Register steps in `## Details` repro fences or a `## Reproduction` section.
`build` runs them in dependency order, one subprocess per step.
A step is fresh when the content hashes of its deps, definition, and outs match
its last successful build or its reviewed acceptance. A step whose files this
machine cannot check without a download is unverified; `build` never runs it.
A step that must run but reads a file not on this machine is blocked: `build`
leaves it as it is, runs the rest on its existing outputs, and exits 1.
Targets scope every command: a task path selects its own and descendant steps,
`task#step` or a unique step name selects one step, `.` selects the whole active tree.
`build` and `status` also take in the targets' producer chain, and `build` runs
only the steps whose state calls for it. With `--only`, files read from producers
outside the targets are saved inputs, used as they sit on disk.
A stale step is resolved two ways: execute it with `build`, or record the
current results as reviewed with `accept --reason ...`. `accept` and `revoke`
act on the named steps only.
"""


def _sub(sub, name: str, purpose: str, examples: list[str]):
    return sub.add_parser(
        name,
        help=purpose,
        description=purpose + ".",
        epilog="Examples:\n" + "".join(f"  {line}\n" for line in examples),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )


def _scope_flags(parser) -> None:
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument("--only", action="store_true",
                       help="Restrict to the targets; files from producers outside them are used as they sit on disk")
    scope.add_argument("--upstream", action="store_true", help=argparse.SUPPRESS)  # the default; kept as an alias


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="superra repro",
        description="Build and inspect the reproduction graph.\n\n" + MODEL,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--root",
        "--task-root",
        "--plan-root",
        dest="task_root",
        metavar="ROOT",
        default=None,
        help=f"Path to the task root directory (default: auto-detect, preferring {TASK_ROOT_DIRNAME})",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    build = _sub(sub, "build", "Execute every stale step in the targets and their producer chain", [
        "superra repro build 02-merge -j 4",
        "superra repro build 02-merge --only        # its own steps; producers' files as they sit on disk",
        "superra repro build 02-merge --dry-run     # what would run, and what it last cost",
        "superra repro build '02-merge#check-panel' --force",
    ])
    build.add_argument("targets", nargs="*", help="Task paths (including descendants), task#step selectors, or unique step names")
    _scope_flags(build)
    build.add_argument("-j", "--jobs", type=int, default=1, dest="jobs")
    build.add_argument("--force", action="store_true", help="Rerun the targets' own steps; producers run only when their state calls for it")
    build.add_argument("--dry-run", action="store_true", help="Report what would run and its last recorded cost")

    status = _sub(sub, "status", "Report each selected step's freshness, its producers', and outside readers", [
        "superra repro status .",
        "superra repro status 02-merge '02-merge#check-panel'",
        "superra repro status 02-merge --only --json",
    ])
    status.add_argument("targets", nargs="*", help="Task paths, task#step selectors, or unique step names")
    _scope_flags(status)
    status.add_argument("--json", action="store_true", dest="as_json")

    explain = _sub(sub, "explain", "Explain where each changed hash came from, with a next command per cause", [
        "superra repro explain 02-merge                 # causes grouped across the task's steps",
        "superra repro explain '02-merge#build-panel'   # one row per changed node",
        "superra repro explain build-panel              # a unique bare step name",
        "superra repro explain Output/panel.parquet     # a file's provenance, producer, and readers",
        "superra repro explain 02-merge --json --diff",
    ])
    explain.add_argument("target", help="A task path, task#step, unique step name, or declared file path")
    explain.add_argument("--diff", action="store_true", help="Show dependency diffs: in full for a step or file, and at all for a task (task views omit them by default)")
    explain.add_argument("--json", action="store_true", dest="as_json")

    impact = _sub(sub, "impact", "Predict which steps a change to a file would make stale or affected, with recorded durations", [
        "superra repro impact Code/helpers.jl",
        "superra repro impact superRA/config.yaml       # steps using a runner, a variable, or env_deps",
        "superra repro impact Code/helpers.jl --scope 02-merge --json",
    ])
    impact.add_argument("paths", nargs="+")
    impact.add_argument("--scope", action="append", default=[], help="Repeatable task or task#step selection")
    impact.add_argument("--json", action="store_true", dest="as_json")

    accept = _sub(sub, "accept", "Accept the current results, with a reason, without running them", [
        "superra repro accept 02-merge --reason 'Ran interactively and reviewed the panel'",
        "superra repro accept 02-merge --dry-run    # preview; writes nothing",
    ])
    accept.add_argument("targets", nargs="+", help="Task paths, task#step selectors, or unique step names")
    accept.add_argument("--reason", default="", help="Why the current results are valid (required to accept)")
    accept.add_argument("--review", action="append", default=[], metavar="NODE=RATIONALE", help="Optional per-node review note")
    accept.add_argument("--dry-run", action="store_true", help="Preview; write nothing")
    accept.add_argument("--json", action="store_true", dest="as_json")

    revoke = _sub(sub, "revoke", "Revoke selected step acceptances", [
        "superra repro revoke 02-merge",
    ])
    revoke.add_argument("targets", nargs="+", help="Task paths, task#step selectors, or unique step names")
    revoke.add_argument("--json", action="store_true", dest="as_json")

    normalize = _sub(sub, "normalize", "Clean outputs in place with the configured cleaners (PDF metadata by default)", [
        "superra repro normalize 02-merge             # the declared outputs of its steps",
        "superra repro normalize Figures/plot.pdf     # named files, e.g. after running a script directly",
        "superra repro normalize . --json",
    ])
    normalize.add_argument("items", nargs="+", help="Task paths, task#step selectors, step names, or file and directory paths")
    normalize.add_argument("--json", action="store_true", dest="as_json")

    dag = _sub(sub, "dag", "Render the step graph", [
        "superra repro dag",
        "superra repro dag --mermaid",
    ])
    dag.add_argument("--mermaid", action="store_true")

    migrate = _sub(sub, "migrate", "Move root-level records and state (repro-lock.json, repro-acceptance/, "
                   ".superra-repro/) into the task root", [
        "superra repro migrate --dry-run",
        "superra repro migrate",
    ])
    migrate.add_argument("--dry-run", action="store_true", help="list the moves without making them")
    return parser


LOCK_READERS = ("build", "status", "explain", "accept", "revoke", "impact", "migrate")


def _warn_root_leftovers(paths: RunnerPaths) -> None:
    """Root-level records a project whose records live in the task root still carries are never read."""
    if paths.records_dir is None:
        return
    left = [name for name in ROOT_RECORDS if os.path.lexists(paths.project_root / name)]
    if left:
        print(f"Warning: {', '.join(left)} at the project root: not read, since the records live in "
              f"{paths.ref(paths.records_dir)}/. Merge by hand anything not yet there, then remove.", file=sys.stderr)


def _reexec(argv: list[str], command: str) -> int:
    """Re-run this script under uv, whose PEP 723 block asks for Python 3.11+ (tomllib)."""
    missing = "Python 3.11+ (tomllib) to read the legacy pytask.lock"
    if os.environ.get(REEXEC_ENV):
        print(
            f"Error: {missing} is still unavailable after the runner re-execed; "
            f"make `uv` available on PATH.",
            file=sys.stderr,
        )
        return 1
    uv = shutil.which("uv")
    if uv is None:
        print(
            f"Error: `superra repro {command}` needs {missing}. Install `uv`, which "
            f"lets the runner provision it, or run superRA on Python 3.11 or newer.",
            file=sys.stderr,
        )
        return 1
    env = dict(os.environ, **{REEXEC_ENV: "1"})
    completed = subprocess.run(  # noqa: S603
        [uv, "run", "--script", str(Path(__file__).resolve()), *argv], env=env, check=False
    )
    return completed.returncode


def _explain(args, graph, paths: RunnerPaths, task_root_name: str) -> None:
    from _repro_provenance import explain, format_explain, resolve_target, target_ref
    kind, value = resolve_target(graph, args.target, paths.project_root)
    if kind == "step":
        targets = [target_ref(graph.step(value))]
    elif kind == "task":
        targets = [target_ref(graph.step(name)) for name in value[1]]
    else:
        targets = [target_ref(s) for s in ([value["producer"]] if value["producer"] else []) + value["consumers"]]
    from _repro_acceptance import lock_holder
    cache = HashCache(paths.cache_file)
    report = compute_status(graph, paths, targets=targets, cache=cache, upstream=True,
                            live_build=lock_holder(paths))
    result = explain(report, paths, cache, kind, value, full_diff=args.diff, task_root_name=task_root_name)
    cache.flush()
    if args.as_json:
        if kind == "step":
            step = result.pop("steps")[0]
            result = dict(step, **result)
        print(json.dumps(result, indent=2))
    else:
        print(format_explain(result, report, full_diff=args.diff))
    if result["errors"]:
        sys.exit(1)


def _normalize(args, graph, paths: RunnerPaths) -> int:
    """`repro normalize`: an item selecting steps cleans their outs; any other existing path is cleaned itself."""
    project_root = paths.project_root
    files, targets, unknown = [], [], []
    for item in args.items:
        try:
            selects = bool(select_steps(graph, [item])[0])
        except ReproStateError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
        if selects:
            targets.append(item)
            continue
        path = Path(item).resolve()
        if not path.exists():
            unknown.append(item)
            continue
        files += [(_declared_logical(graph, project_root, f.resolve()), f) for _, f in out_files(str(path), path)]
    if unknown:
        print(f"Error: no step, task, or file matches {', '.join(unknown)}", file=sys.stderr)
        return 1
    config_errors = [f for f in graph.findings if not f.task_path and f.severity == "error"]
    if config_errors:
        _refuse(config_errors)
    steps = {s.name: s for s in graph.steps}
    for name in select_steps(graph, targets)[0] if targets else []:
        files += step_out_files(project_root, steps[name])
    outcome = Outcome()
    try:
        with mutation_lock(paths):
            try:
                clean(list(dict.fromkeys(files)), graph.config.normalize, project_root, outcome=outcome)
            finally:  # a failing cleaner may already have rewritten files
                _refresh_sidecars(graph, paths, outcome.changed)
    except (CleanerFailed, ReproStateError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    if args.as_json:
        print(json.dumps({"changed": outcome.changed, "unchanged": outcome.unchanged, "skipped": outcome.skipped}, indent=2))
        return 0
    command = repro_command("normalize", args.items, "--json")
    print(f"{len(outcome.changed)} file(s) cleaned, {len(outcome.unchanged)} already clean"
          + (f": {capped_join(outcome.changed, command)}" if outcome.changed else "."))
    for line in skip_lines(outcome, command):
        print(line, file=sys.stderr)
    return 0


def _refresh_sidecars(graph, paths: RunnerPaths, changed: list[str]) -> None:
    """Rewrite the sidecar of every declared out a cleaner changed, so status hashes the cleaned bytes."""
    cache = HashCache(paths.cache_file)
    for step in graph.steps:
        for out in step.outs:
            logical = out.path.logical
            if out.sidecar is not None and any(c == logical or c.startswith(f"{logical}/") for c in changed):
                _write_sidecar(paths.project_root, out, absolute(paths.project_root, out.sidecar.resolved), cache)
    cache.flush()


def _declared_logical(graph, project_root: Path, path: Path) -> str:
    """The declared logical path of a file or directory, via the out that is or contains it; else project-relative."""
    for step in graph.steps:
        for out in step.outs:
            declared = absolute(project_root, out.path.resolved).resolve()
            if path == declared:
                return out.path.logical
            if path.is_relative_to(declared):
                return f"{out.path.logical}/{path.relative_to(declared).as_posix()}"
    root = project_root.resolve()
    return path.relative_to(root).as_posix() if path.is_relative_to(root) else str(path)


def _build_error(message, result, detail=()):
    summary = f"Error: {message}"
    print(summary, file=sys.stderr)
    for line in detail:
        print(line, file=sys.stderr)
    if result is not None:
        result.update(summary=summary, detail=list(detail))
    sys.exit(1)


def _refuse(errors, result=None) -> None:
    """Exit on reproduction errors that touch the build selection."""
    if errors:
        _build_error(f"{len(errors)} reproduction error(s) touch the selected steps; "
                     "run `superra task check`.", result, [f"  {finding.to_text()}" for finding in errors])


def _command_word(argv: list[str]) -> str | None:
    args = iter(argv)
    for arg in args:
        if arg in ("--task-root", "--plan-root", "--root"):
            next(args, None)
        elif not arg.startswith("-"):
            return arg
    return None


def main(argv: list[str] | None = None, *, build_result: dict | None = None) -> None:
    argv = list(sys.argv[1:] if argv is None else argv)
    if _command_word(argv) == "tier" or any(a == "--tier" or a.startswith("--tier=") for a in argv):
        build_parser().error(TIER_RETIRED_ERROR)
    args = build_parser().parse_args(argv)
    if args.command in ('build', 'status') and not args.targets:
        build_parser().error(NO_TARGET_ERROR)

    task_root = resolve_task_root_arg(args.task_root)
    if task_root is None:
        print("Error: could not auto-detect task root. Use --root.", file=sys.stderr)
        sys.exit(1)
    if not task_root.is_dir():
        print(f"Error: task root not found: {task_root}", file=sys.stderr)
        sys.exit(1)
    project_root = task_root.resolve().parent
    if args.command != "migrate":
        adopt_root_state(project_root, task_root)
    paths = runner_paths(project_root, task_root)
    if args.command in LOCK_READERS and not TOML_AVAILABLE and paths.reads_legacy_lock:
        sys.exit(_reexec(argv, args.command))
    if args.command == "migrate":
        from _repro_migrate import migrate
        try:
            lines, code = migrate(project_root, task_root, dry_run=args.dry_run)
        except (ReproStateError, OSError) as exc:
            print(f"Error: {exc}", file=sys.stderr)
            sys.exit(1)
        print("\n".join(lines), file=sys.stderr if code else sys.stdout)
        sys.exit(code)
    _warn_root_leftovers(paths)

    from _repro_acceptance import load_graph
    graph = load_graph(task_root, project_root, bound=args.command in ("build", "accept"))

    if args.command == "dag":
        print(render_dag(graph, mermaid=args.mermaid))
        return

    if args.command == "normalize":
        ensure_state_dir(paths)
        sys.exit(_normalize(args, graph, paths))

    if graph.steps:
        ensure_state_dir(paths)

    if args.command in ("impact", "accept", "revoke"):
        from _repro_acceptance import accept_targets, format_impact, impact, revoke
        try:
            if args.command == "impact":
                result = impact(graph, paths, args.paths, args.scope, config_file=task_root / "config.yaml")
            elif args.command == "revoke":
                result = revoke(graph, paths, args.targets)
            else:
                reviews = {}
                for item in args.review:
                    node, sep, rationale = item.partition("=")
                    if not sep or not rationale.strip():
                        raise ReproStateError("--review expects NODE=RATIONALE")
                    reviews[node] = rationale
                result, behind = accept_targets(graph, paths, args.targets, args.reason, reviews, dry_run=args.dry_run)
            if args.command == "accept" and not args.as_json:
                print(format_accept(result, behind))
            elif args.command == "impact" and not args.as_json:
                print(format_impact(result))
            else:
                print(json.dumps(result, indent=2))
            return
        except ReproStateError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            sys.exit(1)

    if args.command == "build":
        errors, notes = build_plan.refusals(graph, args.targets, args.only)
        _refuse(errors, build_result)
        try:
            names, requested, unknown = build_plan.selection(graph, args.targets, args.only)
        except ReproStateError as exc:
            _build_error(exc, build_result)
        for note in notes:
            print(f"Warning: {note}", file=sys.stderr)
        if unknown:
            _build_error(f"no step or task matches {', '.join(unknown)}", build_result)
        if not names:
            print("No steps registered.")
            if build_result is not None:
                build_result.update(summary="No steps registered.", detail=[])
            return
        try:
            result = run_build(
                graph,
                paths,
                names,
                n_workers=max(1, args.jobs),
                force_names=requested if args.force else build_plan.named_checks(graph, args.targets),
                dry_run=args.dry_run,
                requested=requested,
                targets=args.targets,
                only=args.only,
                build_result=build_result,
            )
        except ReproStateError as exc:
            _build_error(exc, build_result)
        sys.exit(result)

    try:
        if args.command == "explain":
            _explain(args, graph, paths, task_root.name)
            return
        from _repro_acceptance import behind_selection, lock_holder
        report = compute_status(graph, paths, targets=args.targets, upstream=not args.only,
                                live_build=lock_holder(paths))
        behind = behind_selection(graph, paths, args.targets) if args.only and report.exit_code == 0 else []
    except ReproStateError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)

    if args.as_json:
        result = report.to_dict()
        if args.only:
            result["behind"] = [{"name": e.step.name, "task": e.step.task_path, "status": e.status} for e in behind]
        print(json.dumps(result, indent=2))
    else:
        print(format_status(report))
        if behind:
            print(f"{len(behind)} producer(s) behind the selection not fresh; drop --only to assess them: "
                  + capped_join([f"{e.step.name} ({display_state(e)})" for e in behind],
                                repro_command("status", args.targets, "--json")))
    sys.exit(report.exit_code or (3 if behind else 0))


if __name__ == "__main__":
    main()
