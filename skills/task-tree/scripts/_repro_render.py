"""Bounded status summaries, command hints and DAG rendering."""
from __future__ import annotations

import re
import shlex
import time
from typing import TYPE_CHECKING, Iterable

from _repro_evidence import BLOCKING, select_steps
from _task_validate import OUTPUT_CAP

if TYPE_CHECKING:
    from _repro import Graph
    from _repro_state import StatusReport, StepStatus

DOWNLOAD_NOTES = ("Before downloading, read references/online-only-files.md "
                  "in the superRA:reproducibility skill.")


# The dashboard's words and marks (`reproDisplayState` in dashboard-repro.js): a
# step's mark is round, a check's is a box, and both mean the same inside.
DISPLAY_STATES = ("failed", "stale", "missing", "never run", "affected", "running", "unverified", "unknown", "accepted",
                  "fresh", "passed")
_MARKS = {
    "fresh": "●",
    "stale": "◐",
    "affected": "○",
    "failed": "✗",
    "accepted": "⊖",
    "missing": "⊘",
    "never run": "◌",
    "running": "▷",
    "unverified": "?",
    "unknown": "…",
}
_CHECK_MARKS = {
    "passed": "☑",
    "stale": "◧",
    "affected": "☐",
    "failed": "☒",
    "accepted": "⊟",
}


def display_state(entry: StepStatus) -> str:
    """The word a reader sees for *entry*; `status` in the JSON keeps its own values.

    Its own failure, missing output or change comes first. `affected` is a step
    whose `status` counts a producer's trouble while its `local_status` finds
    nothing changed here. `reproDisplayState` in the dashboard is the same rule.
    """
    if entry.running:
        return "running"
    if entry.unsure:
        return "unknown"
    own = entry.local_status or entry.status
    if own in ("failed", "stale"):
        return own
    if own == "missing":
        return "missing" if entry.changes else "never run"
    if own not in ("fresh", "unverified"):
        return "unknown"
    if entry.status in ("stale", "missing", "failed"):
        return "affected"
    if "unverified" in (own, entry.status):
        return "unverified"
    if entry.status != "fresh":
        return "unknown"
    return "accepted" if entry.acceptance else "passed" if entry.step.kind == "check" else "fresh"


def state_mark(entry: StepStatus) -> str:
    state = display_state(entry)
    return (_CHECK_MARKS.get(state) if entry.step.kind == "check" else None) or _MARKS[state]


def state_counts(entries: Iterable[StepStatus]) -> str:
    """`1 stale, 4 affected`; a failed check is counted as one, since its result may be wrong."""
    counts: dict[str, int] = {}
    for entry in entries:
        state = display_state(entry)
        word = "check failed" if state == "failed" and entry.step.kind == "check" else state
        counts[word] = counts.get(word, 0) + 1
    if counts.get("check failed", 0) > 1:
        counts["checks failed"] = counts.pop("check failed")
    order = ("failed", "check failed", "checks failed", *DISPLAY_STATES[1:])
    return ", ".join(f"{counts[word]} {word}" for word in order if word in counts)


def display_reason(entry: StepStatus) -> str:
    state = display_state(entry)
    if state == "affected":
        by = f"by {entry.origin}"
        return f"{by}; not verified here: {entry.local_reason}" if entry.local_status == "unverified" else by
    if state == "accepted":
        given = " ".join((entry.acceptance.get("reason") or "").split())
        return "not run on the current files" + (f"; reason given: {given[:77] + '…' if len(given) > 78 else given}" if given else "")
    return "" if state == "never run" and not entry.incomplete else entry.reason.replace("reviewed baseline", "accepted")


def format_size(size: int | None) -> str:
    if size is None:
        return "size unknown"
    if size < 1000:
        return f"{size} B"
    value = float(size)
    for unit in ("KB", "MB", "GB", "TB"):
        value /= 1000
        if value < 1000 or unit == "TB":
            break
    return f"{value:.1f} {unit}"


def capped(lines: list[str], what: str, command: str, indent: str = "  ") -> list[str]:
    """At most `OUTPUT_CAP` lines, then one line counting the rest and naming the command that lists them."""
    shown = [indent + line for line in lines[:OUTPUT_CAP]]
    if len(lines) > OUTPUT_CAP:
        shown.append(f"{indent}… and {len(lines) - OUTPUT_CAP} more {what}; `{command}` lists them")
    return shown


def capped_join(items: list[str], command: str) -> str:
    """At most `OUTPUT_CAP` items on one line, then how many more and the command that lists them."""
    extra = len(items) - OUTPUT_CAP
    return ", ".join(items[:OUTPUT_CAP]) + (f" and {extra} more (`{command}` lists them)" if extra > 0 else "")


def unread_file_lines(rows: list[tuple], command: str, then: Iterable[str] = ()) -> list[str]:
    """Files this machine cannot read without a download, as (node, why, size[, readers]).

    Capped, each with its size; then *then*, and the download pointer once when any is online-only.
    """
    width = max((len(row[0]) for row in rows[:OUTPUT_CAP]), default=0)
    lines = []
    for node, why, size, *readers in rows:
        size_text = format_size(size) if size is not None or "online-only" in why else "-"
        lines.append(f"{node:<{width}}  {size_text:>12}  {why}"
                     + (f"  (read by {', '.join(readers[0])})" if readers and readers[0] else ""))
    out = capped(lines, "file(s)", command) + list(then)
    if any("online-only" in row[1] for row in rows):
        out.append(DOWNLOAD_NOTES)
    return out


STALE_RULE = ("decide build, accept, or leave-and-report by the stale rule "
              "(superRA:reproducibility references/rerun-or-accept.md)")


def repro_command(verb: str, targets: Iterable[str], *flags: str) -> str:
    """A `superra repro` command line for *targets*, as a capped list's count line names it."""
    return " ".join(["superra repro", verb, *(shlex.quote(t) for t in (list(targets) or ["."])), *flags])


def unwritten_exits(target: str) -> str:
    """The four ways out for a step whose last run left an output as it was."""
    return ("Correct the script, or take the file off the step's `outs`. If the file is right as it is, accept it: "
            f"`superra repro accept {shlex.quote(target)} --reason '…'`. If the command skips an unchanged file on purpose, "
            "add `may_skip: true` to that output.")


def unverified_boundary(report: StatusReport) -> list[str]:
    """The first `unverified` producer on each path back from the selection."""
    by_name = report.by_name
    parents = report.graph.parents(by_name)
    selected = report.selected or set()
    seen: set[str] = set()
    found: set[str] = set()
    stack = [name for name in by_name if name in selected]
    while stack:
        for parent in parents[stack.pop()]:
            if parent in seen:
                continue
            seen.add(parent)
            if parent not in selected and by_name[parent].status == "unverified":
                found.add(parent)
            else:
                stack.append(parent)
    return [name for name in by_name if name in found]


def _status_line(entry: StepStatus, width: int, readers: bool = True) -> str:
    duration = f"  {entry.duration:.1f}s" if entry.duration else ""
    count = f"outside readers: {len(entry.external_consumers)}"
    middle = f"{count:<19}  " if readers else ""
    return (f"{state_mark(entry)} {entry.step.name:<{width}}  {display_state(entry):<10}  "
            f"{middle}{display_reason(entry)}{duration}").rstrip()


def format_status(report: StatusReport) -> str:
    entries = report.reported
    if not entries:
        return "No steps registered; no result verified."
    command = repro_command("status", report.targets, *([] if report.upstream else ["--only"]), "--json")
    width = max(len(e.step.name) for e in entries)
    lines = [_status_line(entry, width) for entry in sorted(entries, key=lambda e: e.step.name)]
    lines.append("")
    if {s.name for s in report.graph.steps} <= {e.step.name for e in entries}:
        scope = "for every registered step"
    else:
        scope = f"for {', '.join(report.targets)}" + ("" if report.upstream else " (--only)")
    lines.append(f"{len(entries)} step(s) {scope}: {state_counts(entries)}")

    producers = report.producers
    if producers:
        lines.append(f"{len(producers)} producer(s) behind them: {state_counts(producers)}")
        # The steps that changed first, then the ones they affect.
        blocking = sorted((e for e in producers if e.status in BLOCKING),
                          key=lambda e: (e.local_status or e.status) not in BLOCKING)
        if blocking:
            pwidth = max(len(e.step.name) for e in blocking[:OUTPUT_CAP])
            lines.extend(capped([_status_line(e, pwidth, readers=False) for e in blocking],
                                "producer(s) not fresh", command))
        unverified = [e for e in producers if e.status == "unverified"]
        if unverified:
            sizes = {row["node"]: row["size"] for e in unverified for row in e.files if row["online_only"]}
            known = [size for size in sizes.values() if size is not None]
            unsized = len(sizes) - len(known)
            if not known:
                size = f"{unsized} online-only file(s) of unknown size here"
            else:
                size = f"{format_size(sum(known))} online-only here" + (
                    f" plus {unsized} file(s) of unknown size" if unsized else "")
            lines.append(f"{_MARKS['unverified']} {len(unverified)} producer(s) unverified, {size}; "
                         f"tracing stops at {capped_join(unverified_boundary(report), command)}")

    files: dict[str, tuple] = {}
    for entry in report.entries:
        if entry.status != "unverified":
            continue
        for row in entry.files:
            if row["outcome"] == "unknown" and (row["online_only"] or row["size"] is not None):
                files.setdefault(row["node"], (row["node"], "online-only here" if row["online_only"]
                                               else "unreadable here", row["size"]))
    if files:
        lines.append(f"Files this machine cannot check ({len(files)}):")
        lines.extend(unread_file_lines(list(files.values()), command))
    if report.boundary_inputs:
        lines.append(f"Saved inputs from outside the selection ({len(report.boundary_inputs)}), "
                     "used as they sit on disk:")
        lines.extend(capped([f"{item['logical']} — {item['producer']}: {item['provenance']}"
                             for item in report.boundary_inputs], "saved input(s)", command))
    missing = [e for e in report.external_inputs if not e.exists]
    if missing:
        lines.append("")
        lines.append("Missing external inputs:")
        lines.extend(capped([e.path.logical for e in missing], "missing input(s)", command))
    errors = [f for f in report.graph.findings if f.severity == "error"]
    if errors:
        lines.append("")
        lines.append(f"{len(errors)} graph error(s); run `superra task check`.")
    unwritten = [f"{e.step.task_path or '.'}#{e.step.name}" for e in report.entries if e.unwritten]
    if unwritten:
        lines.append("A run that does not write every output leaves its step stale. "
                     + unwritten_exits(unwritten[0] if len(unwritten) == 1 else "<step>"))
    stale = {e.step.name for e in entries if e.status != "fresh"}
    pointed = [t for t in (report.targets or ["."]) if stale & set(select_steps(report.graph, [t])[0])]
    if pointed:
        lines.append(f"Out of date — before building, {STALE_RULE}:")
        lines.append(f"  cost `{repro_command('build', pointed[:OUTPUT_CAP], '--dry-run')}`; cause "
                     + capped_join([f"`superra repro explain {shlex.quote(t)}`" for t in pointed], command))
    return "\n".join(lines)


def _stamp(value: float | None) -> str:
    if not value:
        return "unknown time"
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(value))


_MERMAID_ID_RE = re.compile(r"[^a-zA-Z0-9_-]")


def render_dag(graph: Graph, *, mermaid: bool = False) -> str:
    steps = graph.steps
    edges = graph.step_edges
    if not mermaid:
        if not steps:
            return "No steps registered."
        lines = [
            f"{s.name}  ({s.task_path or '(root)'})"
            for s in sorted(steps, key=lambda s: s.name)
        ]
        lines.append("")
        if edges:
            lines.extend(f"{src} --> {dst}   [{via}]" for src, dst, via in edges)
        else:
            lines.append("(no step edges)")
        return "\n".join(lines)

    if not steps:
        return "graph LR\n    %% no steps"
    lines = ["graph LR"]
    for step in steps:
        node = _MERMAID_ID_RE.sub("_", step.name)
        style = ":::check" if step.kind == "check" else ""
        lines.append(f'    {node}["{step.name}"]{style}')
    for src, dst, via in edges:
        label = via.rsplit("/", 1)[-1]
        lines.append(f"    {_MERMAID_ID_RE.sub('_', src)} -->|{label}| {_MERMAID_ID_RE.sub('_', dst)}")
    lines.append("")
    lines.append("    classDef check fill:#bbdefb,stroke:#1976d2,color:#0d47a1")
    return "\n".join(lines)
