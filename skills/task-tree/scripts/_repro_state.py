"""Classify a step once for status, build and acceptance, then propagate upstream blocks.

The runner and dashboard import their shared state API here.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from typing import Iterable

from _online_only import SF_DATALESS, file_flags, is_online_only, path_online_only
from _repro import Graph, Node, Step, glob_filters, glob_split, step_errors
from _repro_evidence import (
    BLOCKING, STATUSES, Change, HashCache, Unread, _changed_nodes, _unavailable, hash_threads,
    input_writers, node_glob, node_sizes, node_state, outcome, path_state, select_steps,
    spec_hash, state_nodes, step_nodes, unread, unread_phrase, unreadable_inputs,
)
from _repro_layout import absolute
from _repro_provenance import check_elsewhere_reason
from _repro_records import (
    apply_acceptance, outputs_changed_by_run, owed_outs, read_ledger, run_failure, settled_run,
)
from _repro_render import (
    DOWNLOAD_NOTES, STALE_RULE, capped, capped_join, format_size, format_status, render_dag,
    repro_command, unread_file_lines, unverified_boundary,
)
from _repro_scope import boundary_inputs, check_boundary_receipt
from _repro_store import (
    LOCK_FILENAME, STATE_DIRNAME, TOML_AVAILABLE, LockEntry, ReproStateError, RunnerPaths,
    _write_lock_document, adopt_root_state, ensure_state_dir, lock_entry, lock_text, prune_lock,
    read_lock, read_lock_document, read_run_record, runner_paths, spec_node_id, stamp_ref,
    write_lock_entry, write_run_record,
)
from _task_dependencies import dependency_order
from _task_validate import OUTPUT_CAP


@dataclass
class StepStatus:
    step: Step
    status: str = "fresh"
    reason: str = "nothing changed"
    changes: list[Change] = field(default_factory=list)
    duration: float | None = None
    last_run: float | None = None
    log: str | None = None
    acceptance: dict | None = None
    local_status: str | None = None
    local_reason: str | None = None
    boundary_inputs: list[dict] = field(default_factory=list)
    external_consumers: list[str] = field(default_factory=list)
    acceptance_invalid: str | None = None
    boundary_verified: list[dict] = field(default_factory=list)  # sidecar saved inputs whose bytes checked out
    running: bool = False  # a live build is executing this step now
    started_at: float | None = None
    files: list[dict] = field(default_factory=list)  # per dep and out: node, role, outcome, online_only, size
    origin: str | None = None  # a lifted step: the furthest-upstream producer whose own state is blocking
    unavailable: list[dict] = field(default_factory=list)  # per input not on this machine: node, why, producers
    last_outcome: str | None = None  # how the last run ended: success, failed or stopped
    failure: dict | None = None  # `run_failure` of a failed step
    unwritten: list[str] = field(default_factory=list)  # the outs the last finished run did not write, which make it stale
    incomplete: bool = False  # a stopped run had started to change the outputs, so nothing may be built on them
    unsure: bool = False  # assessed through `HashCache.known`: a file it did not read could change the state

    def to_dict(self) -> dict:
        return {
            "name": self.step.name,
            "task": self.step.task_path,
            "kind": self.step.kind,
            "cmd": self.step.cmd_logical,
            "status": self.status,
            "reason": self.reason,
            "local_status": self.local_status or self.status,
            "local_reason": self.local_reason or self.reason,
            "origin": self.origin,
            "files": self.files,
            "unavailable": self.unavailable,
            "boundary_inputs": self.boundary_inputs,
            "external_consumers": self.external_consumers,
            "changes": [c.to_dict() for c in self.changes],
            "duration": self.duration,
            "last_run": self.last_run,
            "last_outcome": self.last_outcome,
            "failure": self.failure,
            "unwritten": self.unwritten,
            "incomplete": self.incomplete,
            "running": self.running,
            "started_at": self.started_at,
            "log": self.log,
            "acceptance": (
                {key: self.acceptance[key] for key in
                 ("id", "basis", "reason", "reviews")
                 if key in self.acceptance}
                if self.acceptance else None
            ),
            "deps": [d.to_dict() for d in self.step.deps],
            "outs": [o.to_dict() for o in self.step.outs],
        }


@dataclass
class StatusReport:
    project_root: Path
    graph: Graph
    entries: list[StepStatus] = field(default_factory=list)
    targets: list[str] = field(default_factory=list)
    selected: set[str] | None = None
    upstream: bool = False
    boundary_inputs: list[dict] = field(default_factory=list)

    @cached_property
    def by_name(self) -> dict[str, StepStatus]:
        """First match in report order. Entries are assembled before the report is constructed."""
        index = {}
        for entry in self.entries:
            index.setdefault(entry.step.name, entry)
        return index

    @property
    def reported(self) -> list[StepStatus]:
        if self.selected is not None:
            return [e for e in self.entries if e.step.name in self.selected]
        return self.entries

    @property
    def external_inputs(self) -> list:
        """External inputs the assessed steps read, so the selection scopes both lists."""
        names = self.by_name.keys()
        return [
            e
            for e in self.graph.external_inputs
            if not names.isdisjoint(e.consumers)
        ]

    @property
    def producers(self) -> list[StepStatus]:
        """Assessed steps the targets do not select themselves: their producer chain."""
        if self.selected is None:
            return []
        return [e for e in self.entries if e.step.name not in self.selected]

    def _errors(self) -> bool:
        return bool(step_errors(self.graph, self.by_name)[0])

    @property
    def ok(self) -> bool:
        """Every assessed step is fresh or unverified, and no graph error touches one."""
        return not self._errors() and all(e.status in ("fresh", "unverified") for e in self.entries)

    @property
    def exit_code(self) -> int:
        """1 when a selected step's own state blocks (or a graph error); 3 when only a producer's does."""
        if self._errors() or any((e.local_status or e.status) in BLOCKING for e in self.reported):
            return 1
        return 3 if any(e.status in BLOCKING for e in self.producers) else 0

    def entry(self, name: str) -> StepStatus | None:
        return self.by_name.get(name)

    def to_dict(self) -> dict:
        reported, producers = self.reported, self.producers

        def counts(entries):
            summary = {name: 0 for name in STATUSES}
            for entry in entries:
                summary[entry.status] += 1
            summary["total"] = len(entries)
            return summary

        return {
            "root": str(self.project_root),
            "targets": self.targets,
            "upstream": self.upstream,
            "boundary_inputs": self.boundary_inputs,
            "ok": self.ok,
            "summary": dict(counts(reported), producers=counts(producers)),
            "steps": [e.to_dict() for e in reported],
            "producers": [e.to_dict() for e in producers],
            "external_inputs": [e.to_dict() for e in self.external_inputs],
            "findings": [f.to_dict() for f in self.graph.findings],
        }


def compute_status(
    graph: Graph,
    paths: RunnerPaths,
    *,
    targets: Iterable[str] = (),
    cache: HashCache | None = None,
    completed_locks: dict[str, LockEntry] | None = None,
    upstream: bool = False,
    scope: Iterable[str] | None = None,
    live_build: int | None = None,
) -> StatusReport:
    """Classify a selection against saved inputs, optionally including producers.

    *scope* widens what counts as in scope for saved inputs beyond the selection:
    a build checks one step at a time, but a producer anywhere in its build
    selection is never a saved input.

    *live_build* is the pid holding the mutation lock (`lock_holder`); a step
    whose in-flight run record that process wrote is executing, not interrupted.
    """
    targets = list(targets)
    names, unknown = select_steps(graph, targets, include_ancestors=upstream)
    if unknown:
        raise ReproStateError(f"no step or task matches {', '.join(unknown)}")
    needed = set(names)
    selected = set(select_steps(graph, targets)[0]) if upstream else needed
    paths.settled()  # a status read across a migration would mix two layouts
    cache = HashCache(paths.cache_file) if cache is None else cache
    lock = read_lock(paths.lock_file)
    lock.update(completed_locks or {})
    outputs = graph.outputs.nodes
    # A build rechecks one step at a time. Read its current review again without
    # reopening every other step's record after the initial status pass.
    ledger = read_ledger(paths) if completed_locks is None else read_ledger(paths, only=needed)
    memo: dict = {}
    entries = []

    steps = [graph.by_name[name] for name in names]
    cache.warm_paths(path for step in steps
                     for path in _compared_paths(step, lock.get(step.name), paths, outputs))
    boundary = boundary_inputs(graph, needed | set(scope or ()), paths, cache, lock, consumers=steps)
    by_consumer = {}
    for row in boundary:
        for name in row['consumers']:
            by_consumer.setdefault(name, []).append(row)
    readers = _external_consumers(graph, needed)
    # A build decides one step at a time and makes this check itself as each starts; a status payload
    # carries it for every step, from one peeker so that steps sharing an input share its scan.
    peek = cache.peeker() if completed_locks is None else None
    for step in steps:
        unsure = cache.unsure
        entry = local_status(graph, step, paths, cache, lock.get(step.name), ledger["steps"].get(step.name),
                             by_consumer.get(step.name, []), memo=memo, live_build=live_build)
        # A change or a missing output that was seen stands, whatever the unread files hold.
        entry.unsure = cache.unsure > unsure and (
            entry.local_status not in ("stale", "missing") or bool(entry.acceptance_invalid)
            or entry.last_outcome in ("failed", "stopped"))
        entry.external_consumers = sorted(readers.get(step.name, ()))
        if peek is not None:
            entry.unavailable = _unavailable(graph, step, paths, peek)
        entries.append(entry)
    report = StatusReport(
        project_root=paths.project_root, graph=graph, entries=entries, boundary_inputs=boundary,
        targets=targets, selected=selected, upstream=upstream,
    )
    _cascade(report)
    cache.flush()
    paths.settled()  # again: one may have started while this hashed
    return report


def known_status(graph: Graph, paths: RunnerPaths, live_build: int | None, at: float) -> tuple[StatusReport, dict]:
    """Every step as far as the saved hashes tell, reading no declared file, and when each running step started.

    A step is `unsure` where the hashes do not tell. One that ended after *at* still counts as running, and
    files that a running step may be writing count as they were when it started.
    """
    running = {}
    for name in graph.by_name if live_build else ():
        record = read_run_record(paths, name)
        if record.get("pid") == live_build and (
                record.get("outcome") in ("running", "pending") or record.get("ended_at", 0) > at):
            running[name] = record.get("started_at")
    writing = [absolute(paths.project_root, ref.resolved) for name in running for out in graph.by_name[name].outs
               for ref in (out.path, out.sidecar) if ref is not None]
    cache = HashCache(paths.cache_file).known(writing)
    return compute_status(graph, paths, cache=cache, completed_locks={}, live_build=live_build), running


def _external_consumers(graph: Graph, names: set[str]) -> dict[str, set[str]]:
    """For each selected step, the steps in other tasks that read its outs."""
    readers = {}
    for src, dst, _ in graph.step_edges:
        if src in names:
            consumer = graph.by_name[dst]
            if consumer.task_path != graph.by_name[src].task_path:
                readers.setdefault(src, set()).add(f"{consumer.task_path or '.'}#{dst}")
    return readers


def local_status(graph, step, paths, cache, lock_entry, record, boundary, *,
                 state=None, memo=None, live_build=None) -> StepStatus:
    """One step against its saved inputs and reviewed evidence, before the upstream cascade."""

    entry = _classify(step, lock_entry, paths, cache, graph.outputs.nodes, graph.external_paths,
                      {} if memo is None else memo, live_build)
    check_boundary_receipt(entry, graph, paths, cache, lock_entry, boundary, record)
    entry.boundary_inputs = boundary or entry.boundary_inputs
    if record:
        apply_acceptance(entry, graph, paths, cache, lock_entry, record, state)
    entry.local_status, entry.local_reason = entry.status, entry.reason
    return entry


def _cascade(report: StatusReport) -> None:
    """Propagate the furthest upstream blocking step along each selected path."""
    by_name = report.by_name
    parents = report.graph.parents(by_name)
    origins = {}
    for name in dependency_order(parents):
        entry = by_name[name]
        blocked = next((p for p in parents[name] if by_name[p].status in BLOCKING and not by_name[p].unsure), None)
        if not blocked and entry.status not in BLOCKING and any(by_name[p].unsure for p in parents[name]):
            entry.unsure = True
        if blocked and entry.status in ('fresh', 'unverified'):
            entry.origin = origins.get(blocked, blocked)
            origin = by_name[entry.origin]
            entry.status, entry.reason = 'stale', f'upstream step {entry.origin!r} is {origin.local_status}'
        if entry.status in BLOCKING:
            origins[name] = origins.get(blocked, blocked) if blocked else name


def _classify(
    step: Step,
    entry: LockEntry | None,
    paths: RunnerPaths,
    cache: HashCache,
    outputs: dict[str, Node],
    externals: set[str],
    memo: dict,
    live_build: int | None = None,
) -> StepStatus:
    """The step's own state: failed, missing, stale, unverified, fresh — the first its evidence supports."""
    result = StepStatus(step=step)
    record = read_run_record(paths, step.name)
    live = live_build and record.get("outcome") in ("running", "pending") and record.get("pid") == live_build
    if live:
        result.running = True
        result.started_at = record.get("started_at")
    else:
        record = settled_run(record)
        result.last_outcome = record.get("outcome")
    result.duration = record.get("duration")
    result.last_run = record.get("ended_at")
    if record.get("log"):
        result.log = paths.log_ref(step.name)  # where the log is now; the record may predate a move

    outcomes: dict[str, str] = {}
    elsewhere = False
    if entry is None:
        result.status = "missing"
        result.reason = "never built"
    else:
        elsewhere = _compare(result, step, entry, paths, cache, outputs, externals, memo, outcomes)

    if live:
        result.reason = "building now"
    elif record.get("outcome") == "stopped" or (record.get("outcome") == "failed" and any(o.sidecar for o in step.outs)):
        changed = outputs_changed_by_run(step, paths, cache, record)
        # The comparison above read a sidecar, which still describes the output as it was before the run.
        unseen = [out.path.logical for out in step.outs if out.sidecar and out.path.logical in changed]
        if unseen and result.status in ("fresh", "unverified"):
            result.status = "stale"
            result.reason = _plural(f"output {unseen[0]} changed", len(unseen) - 1)
            result.changes = [Change(name, "output", "changed") for name in unseen]
            outcomes.update(dict.fromkeys(unseen, "changed"))
        if record["outcome"] == "stopped" and changed and result.status not in ("fresh", "unverified"):
            result.incomplete = True
            result.reason += f"; the last run was stopped after it started to change {_plural(changed[0], len(changed) - 1)}"
    if not live and record.get("outcome") != "failed":
        _judge_unwritten(result, step, entry, record, paths)

    # Restoring inputs can clear an ordinary failure. A forced failure must be
    # retried even with unchanged bytes: it invalidates the cached success. A
    # check that failed here outweighs its pass on another machine.
    if record.get("outcome") == "failed" and (
        result.status != "fresh" or record.get("forced", False) or elsewhere
    ):
        if result.status == "fresh":
            result.reason = "forced rerun required" if record.get("forced", False) else "rerun required"
        result.status = "failed"
        # Keep whatever moved since that run — a dep edited after the failure is
        # the trigger a rerun answers to, and the log is where the last one died.
        result.failure = run_failure(record)
        cause = f": {result.failure['text']}" if result.failure else f", see {result.log or paths.log_ref(step.name)}"
        result.reason = f"{result.reason}; last run failed{cause}"
    result.files = _file_rows(step, paths, cache, outputs, externals, outcomes)
    return result


def _judge_unwritten(result: StepStatus, step: Step, entry: LockEntry | None, record: dict, paths: RunnerPaths) -> None:
    """Hold against the step what its last finished run did not write, by the rule at `UNWRITTEN_KEYS`."""
    held = record.get("unwritten", ())
    if held and entry is None:  # `_compare` looks for the outs of a step that has a saved build
        absent = [out.path.logical for out in step.outs if not absolute(paths.project_root, out.path.resolved).exists()]
        if absent:
            result.reason = _plural(f"output {absent[0]} is missing", len(absent) - 1)
            result.changes = [Change(node=name, kind="output", change="missing") for name in absent]
            return
    elif result.status in ("fresh", "unverified"):
        held = owed_outs(step, record, entry)
    unwritten = [out.path.logical for out in step.outs if not out.may_skip and out.path.logical in held]
    if not unwritten or result.status == "missing" and entry is not None:
        return
    result.unwritten = unwritten
    text = (f"the last run {'' if record['outcome'] == 'success' else 'that finished '}did not write "
            + _plural(", ".join(unwritten[:OUTPUT_CAP]), len(unwritten) - OUTPUT_CAP))
    result.reason = f"{result.reason}; {text}" if result.status == "stale" else text
    result.status = "stale"


def _compare(
    result: StepStatus,
    step: Step,
    entry: LockEntry,
    paths: RunnerPaths,
    cache: HashCache,
    outputs: dict[str, Node],
    externals: set[str],
    memo: dict,
    outcomes: dict[str, str],
) -> bool:
    """Set *result* from the lock entry against what is on disk now.

    Returns whether the step is a check that passed at these inputs only elsewhere.
    """
    deps, products = step_nodes(step, outputs)
    absent = [
        node[0]
        for node in products
        if node_state(cache, paths.project_root, node) is None
    ]
    unknown: list[tuple[str, str, str]] = []
    if absent:
        if step.kind == "check" and not _changed_nodes(
                step, entry, paths, cache, deps, [], externals, unknown, outcomes):
            # The stamp is machine-local; the committed lock says it passed at these inputs.
            if unknown:
                _unverified(result, unknown)
            else:
                result.reason = check_elsewhere_reason(paths, memo, step.name, entry)
            return True
        outcomes.update(dict.fromkeys(absent, "absent"))
        result.status = "missing"
        result.reason = _plural(f"output {absent[0]} is missing", len(absent) - 1)
        result.changes = [
            Change(node=p, kind="output", change="missing") for p in absent
        ]
        return False

    changes = _changed_nodes(step, entry, paths, cache, deps, products, externals, unknown, outcomes)
    if not changes:
        if unknown:
            _unverified(result, unknown)
        return False
    result.status = "stale"
    result.changes = changes
    first = changes[0]
    if first.kind == "spec":
        head = {
            "resolved": "the resolved command changed",
            "cleaners": "the output cleaners changed",
        }.get(first.change, "the step definition changed")
    else:
        head = f"{first.kind} {first.node} {first.change}"
    result.reason = _plural(head, len(changes) - 1)
    return False


def _compared_paths(step: Step, entry: LockEntry | None, paths: RunnerPaths, outputs: dict[str, Node]) -> list[Path]:
    """The files `_compare` hashes: none for a step never built, the outs alone when one is missing."""
    if entry is None:
        return []
    deps, products = step_nodes(step, outputs)
    nodes = list(products)
    if step.kind == "check" or all(
            absolute(paths.project_root, path).exists() for node in products for path in node[1:] if path):
        nodes += [node for node in deps if node[0] in entry.depends_on]
    return [absolute(paths.project_root, node[1]) for node in nodes]


def _unverified(result: StepStatus, unknown: list[tuple[str, str, str]]) -> None:
    kind, node, why = unknown[0]
    result.status = "unverified"
    result.reason = _plural(f"{kind} {node} is {why}", len(unknown) - 1)


def _file_rows(
    step: Step,
    paths: RunnerPaths,
    cache: HashCache,
    outputs: dict[str, Node],
    externals: set[str],
    outcomes: dict[str, str],
) -> list[dict]:
    """Per dep and out: its outcome, whether it is online-only here, and its size.

    A file the classification did not compare (a never-built step's) gets its
    outcome from metadata alone: absent, unknown, or null when it is on disk.
    """
    deps, products = step_nodes(step, outputs)
    rows = []
    for role, nodes in (("dependency", deps), ("output", products)):
        for node in nodes:
            path = absolute(paths.project_root, node[2] or node[1])
            online, size = cache.probe(path, glob=node_glob(node))
            if node[2] is not None:  # a sidecar-tracked out: never walk the out itself
                online = online or cache.probe(absolute(paths.project_root, node[1]), glob=False)[0]
            result = outcomes.get(node[0])
            if result is None:
                if online:
                    result = "unknown"
                elif not os.path.lexists(path):
                    result = "unknown" if node[0] in externals else "absent"
            rows.append({"node": node[0], "role": role, "outcome": result,
                         "online_only": online, "size": size})
    return rows


def _plural(head: str, extra: int) -> str:
    if extra <= 0:
        return head
    return f"{head} (and {extra} more)"


__all__ = [
    "BLOCKING",
    "Change",
    "HashCache",
    "LOCK_FILENAME",
    "LockEntry",
    "ReproStateError",
    "RunnerPaths",
    "STATE_DIRNAME",
    "STATUSES",
    "absolute",
    "adopt_root_state",
    "StatusReport",
    "StepStatus",
    "TOML_AVAILABLE",
    "Unread",
    "compute_status",
    "state_nodes",
    "ensure_state_dir",
    "local_status",
    "capped",
    "capped_join",
    "format_size",
    "format_status",
    "is_online_only",
    "path_online_only",
    "node_sizes",
    "node_state",
    "outcome",
    "glob_filters",
    "glob_split",
    "node_glob",
    "path_state",
    "lock_entry",
    "prune_lock",
    "read_lock",
    "read_lock_document",
    "write_lock_entry",
    "read_run_record",
    "render_dag",
    "runner_paths",
    "select_steps",
    "spec_hash",
    "spec_node_id",
    "step_nodes",
    "stamp_ref",
    "unread",
    "unreadable_inputs",
    "input_writers",
    "unread_phrase",
    "write_run_record",
]
