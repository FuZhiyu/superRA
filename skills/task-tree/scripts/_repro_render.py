"""Bounded status summaries, command hints and DAG rendering."""
from __future__ import annotations

import re
import shlex
import time
from typing import TYPE_CHECKING, Iterable

from _repro_evidence import BLOCKING, STATUSES, select_steps
from _task_validate import OUTPUT_CAP

if TYPE_CHECKING:
    from _repro import Graph
    from _repro_state import StatusReport, StepStatus

DOWNLOAD_NOTES = ("Before downloading, read references/online-only-files.md "
                  "in the superRA:reproducibility skill.")


_MARKS = {
    "fresh": "✓",
    "stale": "~",
    "missing": "?",
    "failed": "✗",
    "unverified": "○",
}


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


def unverified_boundary(report: StatusReport) -> list[str]:
    """The first `unverified` producer on each path back from the selection."""
    by_name = {e.step.name: e for e in report.entries}
    parents: dict[str, list[str]] = {name: [] for name in by_name}
    for src, dst, _ in report.graph.step_edges:
        if src in by_name and dst in parents and src not in parents[dst]:
            parents[dst].append(src)
    selected = report.selected or set()
    seen: set[str] = set()
    found: list[str] = []
    stack = [name for name in by_name if name in selected]
    while stack:
        for parent in parents[stack.pop()]:
            if parent in seen:
                continue
            seen.add(parent)
            if parent not in selected and by_name[parent].status == "unverified":
                found.append(parent)
            else:
                stack.append(parent)
    order = {e.step.name: i for i, e in enumerate(report.entries)}
    return sorted(found, key=order.get)


def _status_line(entry: StepStatus, width: int, readers: bool = True) -> str:
    duration = f"  {entry.duration:.1f}s" if entry.duration else ""
    count = f"outside readers: {len(entry.external_consumers)}"
    middle = f"{count:<19}  " if readers else ""
    return f"{_MARKS[entry.status]} {entry.step.name:<{width}}  {entry.status:<10}  {middle}{entry.reason}{duration}"


def _counts(entries: list[StepStatus]) -> str:
    return ", ".join(
        f"{sum(1 for e in entries if e.status == name)} {name}"
        for name in STATUSES
        if any(e.status == name for e in entries)
    )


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
    lines.append(f"{len(entries)} step(s) {scope}: {_counts(entries)}")

    producers = report.producers
    if producers:
        lines.append(f"{len(producers)} producer(s) behind them: {_counts(producers)}")
        # Where staleness starts first, then the steps it lifts.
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
    stale = {e.step.name for e in entries if e.status != "fresh"}
    pointed = [t for t in (report.targets or ["."]) if stale & set(select_steps(report.graph, [t])[0])]
    if pointed:
        lines.append(f"Not fresh — before building, {STALE_RULE}:")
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
