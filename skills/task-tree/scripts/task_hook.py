#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = []
# ///
"""PostToolUse hook: validate task.md and propagate status on edit/write/move.

Fires after Edit/Write/apply_patch and Bash tool calls. The edited files are
the paths the tool call supplies plus those `_edit_detect` finds changed on
disk, so an edit made through a Bash heredoc or `sed -i` is handled like an
Edit (`_process_paths`). A changed task.md gets the best-effort reconcile —
validate the tree and propagate parent status — as does a Bash call that
structurally mutates a task tree (mv, rm, cp, mkdir, ...). It also carries two
advisory reproduction signals, both non-blocking: a reminder, once per file
per session, when a changed file is a registered step's dep/script (or sits in
a declared dependency directory), an unregistered script under a task root, or
a new script of a configured runner's language beside the registered scripts,
naming the steps the edit stales (`_reproduction_reminder`); and, once per
transition, a reminder when a leaf reaches `implemented` with results
files no step produces or reads (`_implemented_coverage_reminder`).
It does not write the dashboard; a static dashboard is produced only on
explicit `superra dashboard export`. Always exits 0 — never blocks the agent.
A call slower than `SLOW_CALL_SECONDS` logs its per-phase timings
(`_log_slow_call`); past `TIME_BUDGET_SECONDS` it skips the advisory phases
and says so in one line (`_over_budget`).
A UserPromptSubmit event seeds the session's edit baseline, so an edit in the
session's first tool call is still seen, and shows the agent the open dashboard
comments and the approvals that the session has not seen (`_hook_notices`); a
PreToolUse Bash event seeds only task trees with no baseline yet. A task.md
edit reports validation warnings for the edited task only, and loses an
`approved_by` line that no longer counts (`_drop_leftover_approvals`), also
when it was edited between two messages. During an unfinished merge,
cherry-pick, revert, or rebase, or when an edited task.md has conflict markers,
it validates without writing. Validation warnings and non-fatal reconcile
failures are injected through PostToolUse JSON on stdout; successful/ignored
paths stay silent except in Codex empty-JSON mode, where no-feedback paths emit
`{}` because Codex requires parseable hook JSON.

PostToolUse stdin format:
  {
    "session_id": "...",
    "tool_name": "Edit" | "Write" | "Bash" | "apply_patch" | ...,
    "tool_input": {"file_path": "/abs/path/to/file", "command": "...", ...},
    "tool_response": {...}
  }
"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
import time
import warnings
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path

from _hook_markers import (
    IMPLEMENTED_MARKER_KEY,
    _clear_repro_markers,
    _mentioned,
    _record_mention,
    _repro_marker_path,
    _repro_session_key,
    _touch_marker,
)


TASK_ROOT_DIRNAME = "superRA"
LEGACY_TASK_ROOT_DIRNAME = ".plan"
TASK_ROOT_DIRNAMES = (TASK_ROOT_DIRNAME, LEGACY_TASK_ROOT_DIRNAME)
CODEX_EMPTY_JSON_ENV = "SUPERRA_TASK_HOOK_EMPTY_JSON"
_CODEX_EMPTY_JSON_MODE = False
# Set once the hook has rewritten a task file in this process.
_WROTE = False

# Paths the detector found newly created in this call (see `_detected_paths`).
_CREATED: set[str] = set()
# The task tree and the graphs built from it in this call, by (task root, kind);
# `main` turns sharing on, and `_hook_wrote` drops what a write outdates.
_SHARED: dict[tuple[Path, str], object] | None = None
# A call slower than this appends one JSON line to SLOW_CALL_LOG in the state
# folder (`superRA/.repro/local/`, or `.superra-repro/` before `migrate`;
# beside `logs/`, never inside it), rotated to `<name>.1` past SLOW_CALL_LOG_BYTES.
SLOW_CALL_SECONDS = 2.0
SLOW_CALL_LOG = "slow-calls.log"
SLOW_CALL_LOG_BYTES = 256 << 10
# Past this wall time the advisory phases are skipped; rollup and the
# post-reconcile detect always run.
TIME_BUDGET_SECONDS = 5.0
# This call, set by `main` and cleared on exit: payload, start, exclusive ms per
# phase, the stack of nested-phase time, changed-path count, and the advisory
# phases skipped over budget.
_CALL: dict | None = None


def _scripts_dir() -> Path:
    return Path(__file__).parent


def _ensure_scripts_on_path() -> None:
    """Add the scripts directory to sys.path so _task_io is importable."""
    scripts = str(_scripts_dir())
    if scripts not in sys.path:
        sys.path.insert(0, scripts)


def _is_markdown_under_task_root(file_path: Path) -> bool:
    """True when file_path is a `.md` file somewhere inside a task root.

    Cheap gate for the hot path: a suffix check plus a path-parts scan, no file
    read. The common non-markdown edit short-circuits here before anything else.
    """
    if file_path.suffix.lower() != ".md":
        return False
    return any(
        p == TASK_ROOT_DIRNAME
        or p == LEGACY_TASK_ROOT_DIRNAME
        or p.startswith(f"{LEGACY_TASK_ROOT_DIRNAME}.")
        for p in file_path.parts
    )


def _markdown_integrity_feedback(
    file_path: Path, task_root: Path | None, session: str, citations: dict[str, tuple[Path, str]]
) -> list[str]:
    """Run the render-integrity checker on a `.md` under a task root.

    The detection logic lives in the sibling communicate skill; this only
    imports and calls it. Resolves the checker relative to this file's own
    location (skills/task-tree/scripts -> skills/communicate/scripts) so
    it works across local checkout, plugin cache, and GitHub-clone installs where
    the whole skills/ tree ships together. Best-effort: any failure (gate miss,
    unreadable file, import or check error) returns no feedback rather than
    breaking the hook.
    """
    if not _is_markdown_under_task_root(file_path):
        return []
    try:
        text = file_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return []
    try:
        md_scripts = _scripts_dir().parent.parent / "communicate" / "scripts"
        if str(md_scripts) not in sys.path:
            sys.path.insert(0, str(md_scripts))
        import md_integrity
        key = f"file-citation:{file_path}"
        suggest = task_root is not None and not _mentioned(task_root.parent, session, key)
        issues = md_integrity.check(text, source=file_path if suggest else None)
    except Exception:
        return []
    feedback = []
    for it in issues:
        message = f"Markdown render-integrity issue in {file_path}:{it.line} [{it.rule}] {it.message}"
        if it.rule == "file-citation" and task_root is not None:
            citations[message] = (task_root.parent, key)
        else:
            feedback.append(message)
    return feedback


def _integrity_feedback(issues: list[str]) -> list[str]:
    """Capped render-integrity issues across every changed file, then the fix pointer."""
    if not issues:
        return []
    checker = _scripts_dir().parent.parent / "communicate" / "scripts" / "check_markdown.py"
    return _capped(
        issues,
        f"{{n}} more render-integrity issue(s); `uv run --script {checker} <file>...` "
        "lists every issue in the named files.",
    ) + [
        "Load the `superRA:communicate` skill and its `references/markdown.md` "
        "for the correct form before fixing these."
    ]


def _communicate_reminder(file_paths: list[Path]) -> list[str]:
    """Remind after Markdown edits under a task root without blocking."""
    paths: list[str] = []
    seen: set[Path] = set()
    for file_path in file_paths:
        if not _is_markdown_under_task_root(file_path) or file_path in seen:
            continue
        seen.add(file_path)
        paths.append(str(file_path))
    if not paths:
        return []
    return [
        f"Markdown edited. If these edits are "
        "meant for a user to read, make sure they follow `superRA:communicate` and its "
        "`references/markdown.md`; otherwise continue."
    ]


def _repro_task_root_for_file(file_path: Path) -> Path | None:
    """Walk up from an edited file to the nearest task tree beside it.

    A producer file (script, helper) usually lives beside the task tree, not
    inside it, so this looks for a `superRA/`/`.plan/` *child* at each
    ancestor level — unlike `_find_task_root`, which expects the task tree
    itself among the file's own ancestors. Never touches process cwd, so a
    file resolves to the same project regardless of where the hook subprocess
    was launched from.
    """
    _ensure_scripts_on_path()
    from _repro_layout import project_task_root
    current = file_path.parent
    while True:
        candidate = project_task_root(current)  # the one the state helpers below resolve
        if candidate.is_dir():
            return candidate
        parent = current.parent
        if parent == current:
            return None
        current = parent


@contextmanager
def _phase(name: str):
    """Add the time inside the block, less nested phases, to *name*."""
    start = time.perf_counter()
    if _CALL is not None:
        _CALL["stack"].append(0.0)
    try:
        yield
    finally:
        try:
            if _CALL is not None:
                elapsed = time.perf_counter() - start
                nested = _CALL["stack"].pop()
                _CALL["ms"][name] = _CALL["ms"].get(name, 0.0) + (elapsed - nested) * 1000
                if _CALL["stack"]:
                    _CALL["stack"][-1] += elapsed
        except Exception:
            pass


def _over_budget(skipped: str) -> bool:
    """True, recording *skipped*, once this call has run past TIME_BUDGET_SECONDS."""
    if _CALL is None or time.perf_counter() - _CALL["start"] <= TIME_BUDGET_SECONDS:
        return False
    _CALL["skipped"].add(skipped)
    return True


# Skipped advisory phase -> the command that runs it.
_SKIPPED_COMMANDS = {
    "validation": "superra task check",
    "implemented-coverage reminders": "superra task check",
    "reproduction reminders": "superra repro status .",
    "unlisted-code warnings": "superra task check --category reproduction",
}


def _budget_note() -> list[str]:
    if _CALL is None or not _CALL["skipped"]:
        return []
    skipped = [name for name in _SKIPPED_COMMANDS if name in _CALL["skipped"]]
    commands = " and ".join(
        f"`{c}`" for c in dict.fromkeys(_SKIPPED_COMMANDS[name] for name in skipped)
    )
    return [
        f"This hook call passed its {TIME_BUDGET_SECONDS:g} s budget and skipped "
        f"{', '.join(skipped)}; run {commands} to see them."
    ]


def _log_slow_call() -> None:
    """Append this call's phase timings when it ran past SLOW_CALL_SECONDS. Fails open."""
    try:
        if _CALL is None:
            return
        data = _CALL["data"]
        total = time.perf_counter() - _CALL["start"]
        if total <= SLOW_CALL_SECONDS:
            return
        _ensure_scripts_on_path()
        import _checkout_scope
        import _edit_detect
        import _repro_layout
        anchor = _checkout_scope.session_anchor(data)
        task_root = _edit_detect._task_root_above(anchor.resolve()) if anchor else None
        state_dir = _repro_layout.state_dir(task_root.parent) if task_root else None
        if state_dir is None or not state_dir.is_dir():
            return
        log = state_dir / SLOW_CALL_LOG
        if log.exists() and log.stat().st_size > SLOW_CALL_LOG_BYTES:
            os.replace(log, log.with_name(SLOW_CALL_LOG + ".1"))
        line = json.dumps({
            "time": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "event": data.get("hook_event_name") or "",
            "tool": data.get("tool_name") or data.get("tool") or "",
            "changed": _CALL["changed"],
            "total_ms": round(total * 1000),
            "ms": {name: round(ms) for name, ms in _CALL["ms"].items()},
            "skipped": sorted(_CALL["skipped"]),
        }, separators=(",", ":"))
        with open(log, "a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    except Exception:
        pass


def _no_shell(command: str, cwd: Path) -> str:
    """Stand-in for a `shell:` resolver: an inert placeholder no real path matches."""
    return "${shell}"


def _shared(task_root: Path, kind: str, build):
    if _SHARED is None:
        return build()
    key = (task_root.resolve(), kind)  # detection and the tool call may spell the root differently
    if key not in _SHARED:
        _SHARED[key] = build()
    return _SHARED[key]


def _tree(task_root: Path):
    """The task tree, read from disk once per call. A rollup keeps its statuses current."""
    import _task_io
    return _shared(task_root, "tree", lambda: _task_io.walk_tree(task_root))


def _hook_graph(task_root: Path):
    """The reproduction graph for matching edits: literal and `env:` variables
    resolve; a `shell:` resolver never runs and its paths match nothing."""
    import _repro
    return _shared(task_root, "hook", lambda: _repro.build_graph(
        task_root, project_root=task_root.parent, root=_tree(task_root), shell_runner=_no_shell
    ))


def _hook_wrote(*, tree_current: bool = False) -> None:
    """The hook rewrote task files: later phases rebuild their graphs, and
    reread the tree unless the write updated it too."""
    global _WROTE
    _WROTE = True
    for key in list(_SHARED or ()):
        if not (tree_current and key[1] == "tree"):
            del _SHARED[key]


class _HookInputs:
    """Group shared deps once for the watch list and changed-file lookup."""

    def __init__(self, graph):
        from _repro import glob_base

        self.by_base: dict[str, dict[tuple[str, bool], set[str]]] = {}
        for step in graph.steps:
            for dep in step.deps:
                path, glob = dep.resolved, dep.glob
                base = glob_base(path) if glob else path
                if "${" in path or (base not in self.by_base and graph.outputs.covering(base)):
                    continue
                group = self.by_base.setdefault(base, {})
                group.setdefault((path, glob), set()).add(step.name)

    def owners(self, rel: str) -> list[str]:
        from _repro import covers

        names = set()
        base = rel
        while True:
            for (path, glob), readers in self.by_base.get(base, {}).items():
                if covers(path, rel, glob=glob):
                    names.update(readers)
            if not base:
                return sorted(names)
            base = base.rpartition("/")[0]


def _hook_inputs(task_root: Path, graph) -> _HookInputs:
    return _shared(task_root, "inputs", lambda: _HookInputs(graph))


# More reminders than this in one call (a checkout, a merge) collapse to one line.
REPRO_REMINDER_CAP = 5
UNLISTED_FILE_CAP = 3


def _repro_message(graph, project_root: Path, rel: str, owners: list[str]) -> str:
    """Only read histories for the steps shown, even for one widely shared input."""
    from _task_validate import OUTPUT_CAP

    owner_text = ", ".join(owners[:OUTPUT_CAP]) or "none"
    targets = "."
    truncated = len(owners) > OUTPUT_CAP
    if truncated:
        owner_text += f" and {len(owners) - OUTPUT_CAP} more"
    elif owners:
        targets = " ".join(sorted(
            f"{shlex.quote(graph.by_name[name].task_path or '.')}#{name}" for name in owners
        ))

    stales = ""
    if owners:
        try:
            import _repro_signals
            names = _repro_signals.downstream_steps(graph, owners)
            shown = names[:OUTPUT_CAP]
            durations = _repro_signals.step_durations(project_root, shown)
            stales = "Not fresh: " + _repro_signals.format_fan_out(shown, durations)
            if len(names) > len(shown):
                stales += f" and {len(names) - len(shown)} more"
                truncated = True
            stales += ". "
        except Exception:
            stales = ""
    if truncated:
        stales += f"Full impact: `superra repro impact --json -- {shlex.quote(rel)}`. "
    return (
        f"Reproduction: {rel} changed (owning step(s): {owner_text}). {stales}Update the "
        f"step's deps/outs or register a new step, then run `superra repro status {targets}`."
    )


def _repro_soft_message(rel: str) -> str:
    return (
        f"Reproduction: new script {rel}. If it produces retained results it may "
        "need a step (`superRA:reproducibility` has the call); many scripts never do."
    )


def _reproduction_reminder(data: dict, file_paths: list[Path]) -> list[str]:
    """Remind once per file per session when an edit touches a producer input.

    Fires when the file is a dep or script of a registered step (including a
    Julia include closure or a file in a declared directory), is a script under
    the task root that no step registers, or is a script newly created beside
    the registered scripts (`.jl` for a `julia` runner). A step's out and a task
    file never trigger. The graph used for matching resolves literal and `env:`
    variables and never runs a `shell:` resolver (`_hook_graph`), so no
    subprocess for *any* edit. Built at most once per distinct task_root, so a
    multi-file apply_patch does not rebuild per file. Fails open: no task tree
    beside the file, no reproduction config anywhere, or any
    graph-construction problem is silence, never a block.
    """
    candidates = [p for p in file_paths if p.name != "task.md"]
    if not candidates:
        return []

    _ensure_scripts_on_path()

    by_task_root: dict[Path, list[Path]] = {}
    for file_path in candidates:
        task_root = _repro_task_root_for_file(file_path)
        if task_root is not None:
            by_task_root.setdefault(task_root, []).append(file_path)

    session_key = _repro_session_key(data)
    pending = []
    count = 0
    for task_root, paths in by_task_root.items():
        project_root = task_root.parent
        try:
            import _edit_detect
            import _repro
            import _repro_signals
            graph = _hook_graph(task_root)
            if not _repro_signals.has_reproduction(graph):
                continue  # no reproduction config anywhere: nothing to match
            script_suffixes = set(_edit_detect.runner_suffixes(graph.config.runners))
            inputs = _hook_inputs(task_root, graph)
            base = project_root.resolve()
        except Exception:
            continue

        for file_path in paths:
            try:
                resolved = file_path.resolve()
                rel = _repro._norm(resolved.relative_to(base).as_posix())
            except (ValueError, OSError):
                continue
            if graph.outputs.covering(rel):
                continue
            owners = inputs.owners(rel)
            companion = rel.startswith(task_root.name + "/") and _edit_detect.is_script(file_path)
            soft = not owners and not companion
            if soft and (file_path.suffix.lower() not in script_suffixes or str(resolved) not in _CREATED):
                continue
            marker = _repro_marker_path(project_root, session_key, rel)
            if marker.exists():
                continue
            count += 1
            if count <= REPRO_REMINDER_CAP:
                pending.append((graph, project_root, rel, owners, soft))
            try:
                _touch_marker(marker)
            except OSError:
                pass

    if count > REPRO_REMINDER_CAP:
        return [
            f"Reproduction: {count} tracked files changed. Run "
            "`superra repro status .` to see the steps that are no longer fresh."
        ]
    return [
        _repro_soft_message(rel) if soft else _repro_message(graph, root, rel, owners)
        for graph, root, rel, owners, soft in pending
    ]


def _unlisted_code_warnings(data: dict, file_paths: list[Path]) -> list[str]:
    """Warn about the project code that a step uses and does not list, once per session while the list is the same.

    Looks at the steps of an edited task and the steps that list an edited code file. A code file that no step
    lists is looked for in what every step loads. Names `UNLISTED_FILE_CAP` files for each of `REPRO_REMINDER_CAP`
    steps, since one edit can touch many. Fails open.
    """
    edited: dict[Path, list[Path]] = {}
    for file_path in file_paths:
        task_root = _repro_task_root_for_file(file_path)
        if task_root is not None:
            edited.setdefault(task_root, []).append(file_path)
    session = _repro_session_key(data)
    lines: list[str] = []
    for task_root, paths in edited.items():
        try:
            from _repro import _norm
            from _repro_loads import is_code, unlisted_code, warn
            base, code, tasks = task_root.parent.resolve(), set(), set()
            for path in paths:
                if path.name != "task.md":
                    if is_code(path.name) and path.resolve().is_relative_to(base):
                        code.add(_norm(path.resolve().relative_to(base).as_posix()))
                elif (match := _task_path_from_file_path(path)) and _declares_steps(*match):
                    tasks.add(match[1])
            if not code and not tasks:
                continue
            graph = _hook_graph(task_root)
            steps, unowned = {step.name for step in graph.steps if step.task_path in tasks}, set()
            for rel in code:
                owners = _hook_inputs(task_root, graph).owners(rel)
                steps.update(owners)
                unowned.update([] if owners else [rel])
            if not graph.steps:
                continue
            found = unlisted_code(graph, base, task_root, None if unowned else steps)
            found = [f for f in found if f.step in steps or f.path in unowned]
            messages = [f.message for f in warn(found, UNLISTED_FILE_CAP, "")]
        except Exception:
            continue
        for message in messages:
            if not _mentioned(task_root.parent, session, message):
                _record_mention(task_root.parent, session, message)
                lines.append(f"Reproduction: {message}.")
    rest = len(lines) - REPRO_REMINDER_CAP
    shown = lines[:REPRO_REMINDER_CAP]
    if rest > 0 or any(line.endswith(" more.") for line in shown):
        shown.append((f"{rest} more step(s) use code that they do not list. " if rest > 0 else "")
                     + "`superra task check --category reproduction --all` shows every step.")
    return shown


def _declares_steps(task_root: Path, task_path: str) -> bool:
    import _repro
    import _task_io
    return bool(_repro.reproduction_sources(_task_io.parse_task(task_root / task_path / "task.md", task_root).body))


def _clear_reproduction_markers_for_task(task_root: Path, task_path: str) -> None:
    """Clear reminder markers for files this task's steps name.

    Runs only when the just-edited task declares steps, so an
    ordinary task.md edit costs nothing extra. It builds the graph the same way
    as `_reproduction_reminder` (`_hook_graph`), so clearing looks up the
    identical resolved path a reminder marked.
    Best-effort: any problem reading the task or building the graph is
    silence, never a block.
    """
    _ensure_scripts_on_path()
    try:
        if not _declares_steps(task_root, task_path):
            return
        graph = _hook_graph(task_root)
    except Exception:
        return

    resolved_paths = {
        dep.resolved for step in graph.steps_for(task_path) for dep in step.deps
    }
    if not resolved_paths:
        return
    _clear_repro_markers(task_root.parent, resolved_paths)


def _implemented_coverage_reminder(task_root: Path, task_path: str) -> list[str]:
    """Remind once per transition when a leaf reaches `implemented` carrying
    results files the reproduction graph does not cover.

    The marker key is the task, not the session, so the reminder follows the
    status transition: it is cleared whenever the task is not `implemented`,
    and set once a reminder is emitted. A task that leaves `implemented` and
    returns reminds again. Cheap gates (status, leaf, a linked results file)
    run before any graph build, so an ordinary task.md edit costs a parse.
    Best-effort: any failure is silence.
    """
    project_root = task_root.parent
    marker = _repro_marker_path(
        project_root, IMPLEMENTED_MARKER_KEY, f"implemented:{task_path}"
    )
    task_md = (task_root if task_path == "" else task_root / task_path) / "task.md"
    _ensure_scripts_on_path()
    try:
        import _task_io as task_io
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")  # parse_task warns on a bad status
            task = task_io.parse_task(task_md, task_root)
        is_leaf = not any(task_io.iter_child_task_dirs(task_md.parent))
        if task.status != "implemented" or not is_leaf:
            if marker.exists():
                marker.unlink()
            return []
        if marker.exists() or "](" not in task.results:
            return []
        import _repro
        import _repro_signals
        graph = _hook_graph(task_root)
        if not _repro_signals.has_reproduction(graph):
            return []
        files = _repro_signals.uncovered_results_files(graph, task, project_root)
    except Exception:
        return []
    if not files:
        return []
    try:
        _touch_marker(marker)
    except OSError:
        pass
    from _task_validate import OUTPUT_CAP as cap
    listed = ", ".join(files[:cap])
    if len(files) > cap:
        listed += f", and {len(files) - cap} more"
    return [
        f"Reproduction: task {task_path or '(root)'} is implemented and its "
        f"## Results links {listed}, which no step produces or reads. "
        "Register the producer step, or leave it if the file has none — "
        "`superRA:reproducibility` has the call."
    ]


def _leftover_notice(data: dict, changed: list[Path]) -> str:
    """Correct the task files that somebody edited since the last tool call, and say so, or "". Fails open."""
    try:
        from _hook_notices import _cut
        edited: dict[Path, list[str]] = {}
        for path in changed:
            if match := _task_path_from_file_path(path):
                edited.setdefault(match[0], []).append(match[1])
        lines = [line for task_root, paths in edited.items() if not _writes_frozen(task_root, paths)
                 for line in _drop_leftover_approvals(task_root, paths)]
        if not lines:
            return ""
        _detected_paths(data, "", [])  # so that the next call does not report the correction as an edit
        return "superRA corrected task files that changed since your last step:\n\n" + "\n".join(
            f"- {_cut(line, 300)}" for line in lines)
    except Exception:
        return ""


def _context_json(event: str, context: str) -> str:
    """A hook payload. Codex rejects a top-level `additionalContext`, so it stays nested."""
    return json.dumps(
        {"hookSpecificOutput": {"hookEventName": event, "additionalContext": context}},
        separators=(",", ":"),
    )


def _feedback_json(feedback: list[str]) -> str:
    """The PostToolUse payload."""
    return _context_json(
        "PostToolUse",
        "<IMPORTANT>Task-tree hook feedback:\n"
        + "\n".join(f"- {line}" for line in feedback)
        + "\n\nThe hook stayed non-blocking; apply any relevant action before proceeding."
        + "</IMPORTANT>",
    )


def _truthy_env(name: str) -> bool:
    value = os.environ.get(name, "")
    return value.lower() not in ("", "0", "false", "no", "off")


def _emit_empty_json_if_needed() -> None:
    if _CODEX_EMPTY_JSON_MODE or _truthy_env(CODEX_EMPTY_JSON_ENV):
        print("{}")


def _exit_success(feedback: list[str] | None = None, notice: str = "") -> None:
    """Print the PostToolUse *feedback*, or the *notice* for a user's message, and end the call."""
    global _CALL
    _log_slow_call()
    _CALL = None
    if notice:
        print(_context_json("UserPromptSubmit", notice))
    elif feedback:
        print(_feedback_json(feedback))
    else:
        _emit_empty_json_if_needed()
    sys.exit(0)


# Present in the git dir while a merge, cherry-pick, revert, or rebase is unfinished.
_GIT_OPERATION_MARKERS = ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply")
_CONFLICT_START_RE = re.compile(r"^<{7}(?: |$)", re.MULTILINE)
_CONFLICT_END_RE = re.compile(r"^>{7}(?: |$)", re.MULTILINE)


@lru_cache(maxsize=16)
def _git_operation_in_progress(task_root: Path) -> bool:
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--absolute-git-dir"],
            cwd=str(task_root),
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    raw = result.stdout.strip()
    if result.returncode != 0 or not raw:
        return False
    git_dir = Path(raw)
    return any((git_dir / marker).exists() for marker in _GIT_OPERATION_MARKERS)


def _has_conflict_markers(task_md: Path) -> bool:
    try:
        text = task_md.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return bool(_CONFLICT_START_RE.search(text) and _CONFLICT_END_RE.search(text))


def _writes_frozen(task_root: Path, task_paths: list[str] | None = None) -> bool:
    """True while the tree's checkout is mid-merge/cherry-pick/revert/rebase, or
    an edited task file carries conflict markers: the hook then validates only."""
    if _git_operation_in_progress(task_root.resolve()):
        return True
    return any(
        _has_conflict_markers((task_root / path if path else task_root) / "task.md")
        for path in task_paths or []
    )


def _frozen_note(task_root: Path) -> str:
    return (
        f"{task_root} is mid-merge, cherry-pick, revert, or rebase, or an edited task "
        "file has conflict markers: validated only, no task file rewritten. Once "
        "resolved, run `superra task status propagate`."
    )


def _capped(lines: list[str], more: str) -> list[str]:
    """At most `OUTPUT_CAP` lines, then *more* with `{n}` set to the elided count."""
    _ensure_scripts_on_path()
    from _task_validate import OUTPUT_CAP
    if len(lines) <= OUTPUT_CAP:
        return lines
    return lines[:OUTPUT_CAP] + [more.replace("{n}", str(len(lines) - OUTPUT_CAP))]


def _reconcile(
    task_root: Path,
    task_path: str | None,
    scope: list[str] | None = None,
    propagate: bool = True,
    session_key: str | None = None,
) -> list[str]:
    """Validate and propagate parent status for a task tree.

    Each step is best-effort in its own try/except so a failure in one never
    aborts the others or the process. When task_path is None (a structural move
    whose precise location is unknown), parent status is recomputed across the
    whole tree rather than along a single ancestor chain. `scope` (the edited
    task paths) limits the validation warnings to those tasks; None reports the
    whole tree. A task-level cycle, filed on its boundary, reaches the scope of a
    task inside it, once per `session_key`. `propagate=False` validates without
    writing any task file.
    The dashboard is not regenerated here; it is produced only on explicit
    `superra dashboard export`.
    """
    _ensure_scripts_on_path()
    import _task_io as task_io
    import _task_validate as task_validate
    feedback: list[str] = []

    # Propagate parent status first so validation below describes the state
    # this run produced, not the pre-rollup tree. Best-effort, never fail.
    if propagate:
        try:
            with _phase("rollup"), warnings.catch_warnings():
                warnings.simplefilter("ignore")
                propagation_warnings: list[str] = []
                finished = False  # a rollup that raises may have written part of the chain
                written = 1
                try:
                    root = _tree(task_root)
                    if task_path is None:
                        written = _propagate_whole_tree(task_io, root, propagation_warnings)
                    else:
                        written = task_io.propagate_parent_status(
                            task_root, task_path, feedback=propagation_warnings, root=root
                        )
                    finished = True
                finally:
                    if written:
                        _hook_wrote(tree_current=finished)
            feedback.extend(_capped(
                [f"Status propagation warning in {task_root}: {w}" for w in propagation_warnings],
                "{n} more status propagation warning(s) in " + str(task_root)
                + "; run `superra task check --category rollup --all` to see them.",
            ))
        except Exception as exc:
            feedback.append(f"Status propagation failed for {task_root} (non-fatal): {exc}")

    # Validate — collect warnings for model-visible JSON feedback.
    if _over_budget("validation"):
        return feedback
    try:
        with _phase("validate"), warnings.catch_warnings():
            warnings.simplefilter("ignore")
            validation_warnings = task_validate.validate_tree(_tree(task_root))
            from _repro import build_graph
            graph = _shared(task_root, "literal", lambda: build_graph(
                task_root, root=_tree(task_root), resolve_vars=False
            ))
            findings = [f for f in graph.findings
                        if f.severity == "error" or f.category == "dependency"]
            if scope is not None:
                # validate_tree prefixes each warning `<task path>:`, `(root):` for the root.
                wanted = {path or "(root)" for path in scope}
                validation_warnings = [w for w in validation_warnings
                                       if w.split(": ", 1)[0] in wanted]
                dependencies = graph.dependencies
                cycles = {c["message"] for loops in dependencies.cycles.values() for c in loops}
                touched = dependencies.cycles_touching(scope)

                def reported(finding) -> bool:
                    if finding.message not in cycles:
                        return finding.task_path in scope
                    return finding.message in touched and (
                        session_key is None
                        or not _mentioned(task_root.parent, session_key, finding.message)
                    )

                findings = [f for f in findings if reported(f)]
            # Errors first, so the cap below never drops one behind a warning.
            ordered = (
                [f.to_text() for f in findings if f.severity == "error"]
                + validation_warnings
                + [f.to_text() for f in findings if f.severity != "error"]
            )
        shown = _capped(
            [f"Validation warning in {task_root}: {w}" for w in ordered],
            "{n} more validation warning(s) in " + str(task_root)
            + "; run `superra task check --all` to see them.",
        )
        feedback.extend(shown)
        if scope is not None and session_key is not None:
            for message in cycles:  # only a cycle warning that survived the cap counts as shown
                if any(line.endswith(f": {message}") for line in shown):
                    _record_mention(task_root.parent, session_key, message)
    except Exception as exc:
        feedback.append(f"Validation failed for {task_root}: {exc}")

    return feedback


def _propagate_whole_tree(task_io, root, feedback: list[str] | None = None) -> int:
    """Recompute parent status across every branch of the walked tree *root*.

    propagate_parent_status only rolls up the ancestors of one task_path, so a
    structural move or several edited task files (which can change several
    branches at once) need every branch recomputed. Branches roll up in the
    order the leaves' ancestor chains reach them, each once; counts are summed
    for the stderr note.
    """
    visited: set[str] = set()
    updated = 0

    def _visit(task, chain: list) -> None:
        nonlocal updated
        if not task.is_leaf:
            for child in task.children:
                _visit(child, chain + [task])
            return
        if not task.path:
            return
        for ancestor in reversed(chain):
            # Ancestor chains overlap across leaves; the rest of this one is done.
            if ancestor.path in visited:
                return
            visited.add(ancestor.path)
            updated += task_io.roll_up_status(ancestor, feedback)

    _visit(root, [])
    return updated


# Filesystem-mutating verbs that can restructure a task tree.
_MUTATING_RE = re.compile(
    r"(?:^|[\s;&|(])(?:git\s+mv|mv|rm|rmdir|cp|mkdir)(?:\s|$)"
)
# Path-like tokens that mention a task-root directory.
_TASK_ROOT_TOKEN_RE = re.compile(
    r"(?:^|[\s'\"=])((?:[^\s'\"=]*/)?(?:superRA(?=$|/|[\s'\";|&])(?:/[^\s'\";|&]*)?|\.plan[^\s'\";|&]*))"
)


def _command_mentions_task_root(command: str) -> bool:
    return _TASK_ROOT_TOKEN_RE.search(command) is not None


# A bare `mv`/`git mv SRC DST` with exactly two task-root path operands — the
# shape of a directory rename. Flags and extra operands fall through to the
# generic reconcile path (no auto-cascade) rather than being mis-parsed.
_MV_RE = re.compile(r"(?:^|[\s;&|(])(?:git\s+mv|mv)(\s+.*)$")


def _detect_same_parent_rename(
    command: str,
    cwd: Path,
    task_io,
) -> tuple[Path, str, str] | None:
    """Return (parent_dir, old_slug, new_slug) for a same-parent task rename.

    Detects the lossless case `mv superRA/a/x superRA/a/y` (or `git mv`): a
    two-operand move whose source and destination share a parent and differ only
    in the final slug, with both inside a task root. Returns None for anything
    else (flags, >2 operands, cross-parent move, non-task-root paths) so those
    fall through to the warn-only reconcile path. Slugs are resolved from the
    command text (the hook fires post-move, so the source no longer exists), but
    the move-into-dir vs. rename disambiguation reads post-move filesystem state:
    after a clean rename `dst/<src basename>` does not exist, whereas after a
    move-into-existing-dir the moved task is sitting at `dst/<src basename>/task.md`.
    """
    match = _MV_RE.search(command)
    if match is None:
        return None
    operands = match.group(1).split()
    # A flag (e.g. -f, --verbose) means we cannot trust the two-operand shape.
    if any(op.startswith("-") for op in operands):
        return None
    if len(operands) != 2:
        return None

    src_raw, dst_raw = (op.strip("'\"") for op in operands)
    src = Path(src_raw)
    dst = Path(dst_raw)
    src_abs = src if src.is_absolute() else (cwd / src)
    dst_abs = dst if dst.is_absolute() else (cwd / dst)

    # `mv x y/` (trailing slash) means "move into the directory y", i.e. a
    # re-parent whose result is y/x — not a rename. This is the explicit
    # move-into-dir spelling; reject it from the command text up front.
    if dst_raw.endswith("/"):
        return None

    if src_abs.parent != dst_abs.parent:
        return None
    if src_abs.name == dst_abs.name:
        return None

    parent = dst_abs.parent
    # Both operands must sit inside a task root for this to be a task rename.
    parts = parent.parts
    if not any(p in TASK_ROOT_DIRNAMES or p.startswith(f"{LEGACY_TASK_ROOT_DIRNAME}.")
               for p in parts):
        return None
    task_root = task_io._find_task_root(parent)
    if (
        task_root is None
        or task_io.is_opaque_task_path(parent, task_root)
        or task_io.has_symlink_task_component(parent, task_root)
    ):
        return None
    # The renamed directory must itself be a task (have a task.md post-move).
    if not (dst_abs / "task.md").exists():
        return None
    # A bare `mv x existing-task` where the destination is a pre-existing task
    # directory is a move-INTO-dir, not a rename: `mv` lands the source at
    # `existing-task/x`, so `dst/<src basename>/task.md` exists post-move. That is
    # a cross-parent re-parent (warn-only), and reading it as a rename would
    # silently re-point dependents to the wrong task. A clean rename never leaves
    # `dst/<src basename>/task.md` behind, so this rejects only the re-parent.
    if (dst_abs / src_abs.name / "task.md").exists():
        return None

    return parent, src_abs.name, dst_abs.name


def _find_task_root_for_token(task_io, token: str, cwd: Path) -> Path | None:
    """Resolve a task-root-containing command token to its task root directory.

    The token may be a source that no longer exists (post-move) or a
    destination that does not exist yet, so this does not rely on the path
    existing. It splits on the first task-root segment and returns the
    directory up to and including it, resolved against cwd when relative.
    """
    raw = Path(token)
    base = raw if raw.is_absolute() else (cwd / raw)
    parts = base.parts
    root_idx = None
    for i, part in enumerate(parts):
        if part == TASK_ROOT_DIRNAME or part == LEGACY_TASK_ROOT_DIRNAME or part.startswith(f"{LEGACY_TASK_ROOT_DIRNAME}."):
            root_idx = i
            break
    if root_idx is None:
        return None
    task_root = Path(*parts[: root_idx + 1])
    if (task_root / "task.md").exists() or task_root.is_dir():
        return task_root
    # The task root itself may have been moved/removed; walk up to an existing one.
    return task_root if task_root.exists() else None


def _bash_structural_feedback(data: dict) -> list[str]:
    """Reconcile any task tree touched by a structural Bash command."""
    tool_input = data.get("tool_input", {}) or {}
    command = tool_input.get("command", "") or ""
    if not command:
        return []

    # Gate: must reference a task root AND contain a mutating verb. A read-only
    # command that merely mentions a task root (task_query.py, grep, serve) is
    # not a structural change and must early-exit.
    if not _command_mentions_task_root(command):
        return []
    if not _MUTATING_RE.search(command):
        return []

    _ensure_scripts_on_path()
    import _task_io as task_io

    cwd = Path.cwd()

    # Lossless same-parent rename: auto-cascade sibling depends_on before
    # reconcile, the same class of YAML-metadata maintenance the hook already
    # does for status rollups. Runs first so validate_tree sees the rewired
    # edges and emits no spurious dangling-dependency warning. Cross-parent
    # moves, deletes, and merges are deliberately left to warn (handled below in
    # the generic reconcile) — those need a human decision, never a silent guess.
    rewire_feedback: list[str] = []
    rename = _detect_same_parent_rename(command, cwd, task_io)
    if rename is not None and _writes_frozen(rename[0]):
        rename = None  # validated below like any other structural change
    if rename is not None:
        parent_dir, old_slug, new_slug = rename
        try:
            updated = task_io.cascade_depends_on_rename(parent_dir, old_slug, new_slug)
            if updated:
                from _task_validate import OUTPUT_CAP
                names = sorted(updated)
                listed = ", ".join(names[:OUTPUT_CAP])
                if len(names) > OUTPUT_CAP:
                    listed += (
                        f", and {len(names) - OUTPUT_CAP} more "
                        f"(`git status --short {parent_dir}` lists them)"
                    )
                rewire_feedback.append(
                    f"Auto-rewired depends_on '{old_slug}' -> '{new_slug}' in "
                    f"sibling task(s): {listed}."
                )
        except Exception as exc:
            rewire_feedback.append(
                f"depends_on rewire failed for rename {old_slug} -> {new_slug} "
                f"(non-fatal): {exc}"
            )
        # Same maintenance class as the depends_on cascade: a rename can break
        # relative Markdown links pointing into or out of the renamed task.
        # Computed post-move (the subtree now lives at parent_dir/new_slug), so
        # moved_root is the destination.
        try:
            link_root = task_io._find_task_root(parent_dir)
            if link_root is not None:
                link_rewrites = task_io.compute_move_link_rewrites(
                    link_root,
                    parent_dir / old_slug,
                    parent_dir / new_slug,
                    moved_root=parent_dir / new_slug,
                )
                task_io.apply_move_link_rewrites(link_root, link_rewrites)
                if link_rewrites:
                    rewire_feedback.append(
                        f"Auto-rewrote relative markdown links in "
                        f"{len(link_rewrites)} file(s) after rename "
                        f"'{old_slug}' -> '{new_slug}'."
                    )
        except Exception as exc:
            rewire_feedback.append(
                f"link rewrite failed for rename {old_slug} -> {new_slug} "
                f"(non-fatal): {exc}"
            )
        _hook_wrote()

    task_roots: list[Path] = []
    seen: set[Path] = set()

    for match in _TASK_ROOT_TOKEN_RE.finditer(command):
        token = match.group(1)
        root = _find_task_root_for_token(task_io, token, cwd)
        if root is None:
            continue
        resolved = root.resolve() if root.exists() else root
        if resolved in seen:
            continue
        seen.add(resolved)
        task_roots.append(root)

    # Fallback: no resolvable token but the command still touched a task root —
    # try the standard roots under the process working directory.
    if not task_roots:
        for dirname in TASK_ROOT_DIRNAMES:
            candidate = cwd / dirname
            if candidate.is_dir():
                task_roots.append(candidate)
                break

    feedback: list[str] = list(rewire_feedback)
    for task_root in task_roots:
        if not (task_root / "task.md").exists() and not task_root.is_dir():
            continue
        frozen = _writes_frozen(task_root)
        if frozen:
            feedback.append(_frozen_note(task_root))
        feedback.extend(_reconcile(task_root, task_path=None, propagate=not frozen))

    return feedback


def _task_path_from_file_path(file_path: Path) -> tuple[Path, str] | None:
    """Return (task_root, task_path) when file_path names a task.md in a task tree."""
    if file_path.name != "task.md":
        return None

    parts = file_path.parts
    if not any(p == TASK_ROOT_DIRNAME or p == LEGACY_TASK_ROOT_DIRNAME or p.startswith(f"{LEGACY_TASK_ROOT_DIRNAME}.") for p in parts):
        return None

    _ensure_scripts_on_path()
    import _task_io as task_io

    task_root = task_io._find_task_root(file_path.parent)
    if (
        task_root is None
        or task_io.is_opaque_task_path(file_path.parent, task_root)
        or task_io.has_symlink_task_component(file_path.parent, task_root)
    ):
        return None

    task_path = str(file_path.parent.relative_to(task_root))
    if task_path == ".":
        task_path = ""
    return task_root, task_path


def _apply_patch_paths(command: str) -> list[str]:
    """Extract file paths from an apply_patch command payload."""
    _ensure_scripts_on_path()
    from _apply_patch import patch_paths

    return patch_paths(command)


def _tool_paths(data: dict, tool_name: str) -> list[Path]:
    """Files the tool call itself names as edited."""
    tool_input = data.get("tool_input", {}) or {}
    if tool_name in ("Edit", "Write"):
        raw_paths = [tool_input.get("file_path", "")]
    elif tool_name == "apply_patch":
        command = tool_input.get("command", "") or ""
        raw_paths = _apply_patch_paths(command) if command else []
    else:
        raw_paths = []
    import _checkout_scope
    cwd = _checkout_scope.payload_cwd(data)
    paths: list[Path] = []
    for raw in raw_paths:
        if not isinstance(raw, str) or not raw:
            continue
        path = Path(raw)
        paths.append(path if path.is_absolute() else cwd / path)
    return paths


def _repro_watch(task_root: Path) -> tuple[list[str], list[list]]:
    """What the baseline watches beyond the task root: (files, dirs).

    `files` are the literal-path deps and scripts of registered steps, minus step
    outs. `dirs` are `[directory, suffixes | None, glob?]` scanned on every
    call: each declared directory dependency (every file), each glob
    dependency (its matches below its base), and each script's directory (new
    scripts of a configured runner's language), skipping the task root.
    """
    import _edit_detect
    from _repro import glob_split
    project_root = task_root.parent
    graph = _hook_graph(task_root)
    suffixes = _edit_detect.runner_suffixes(graph.config.runners)
    files: list[str] = []
    dirs: dict[tuple, list[str] | None] = {}
    for group in _hook_inputs(task_root, graph).by_base.values():
        for resolved, glob in group:
            path = project_root / resolved
            split = glob_split(path) if glob else None
            if split:
                if split[0].is_dir():
                    dirs[(str(split[0]), split[1])] = None
            elif path.is_dir():
                dirs[(str(path),)] = None
            elif path.is_file():
                files.append(str(path))
                parent = path.parent
                if (suffixes and path.suffix.lower() in suffixes
                        and task_root != parent and task_root not in parent.parents):
                    dirs.setdefault((str(parent),), suffixes)
    return files, [[key[0], suffix, *key[1:]] for key, suffix in dirs.items()]


def _detected_paths(
    data: dict, tool_name: str, tool_paths: list[Path], seed_only: bool = False
) -> list[Path]:
    """Watched files changed on disk since this session's baseline. Fails open."""
    try:
        _ensure_scripts_on_path()
        import _checkout_scope
        import _edit_detect
        tool_input = data.get("tool_input", {}) or {}
        command = tool_input.get("command", "") if tool_name == "Bash" else ""
        session_key = _repro_session_key(data)
        # The session anchor, not the payload cwd: a `cd` into another checkout
        # must not make that checkout the session's own.
        anchor = _checkout_scope.session_anchor(data)
        if anchor is None:
            return []
        changed: list[Path] = []
        watch: dict[Path, tuple] = {}

        def watched(root: Path) -> tuple:
            if root not in watch:
                watch[root] = _repro_watch(root)
            return watch[root]

        # The payload cwd also names a root: an agent that `cd`-ed into a sibling
        # worktree edits it by relative path. A foreign one is dropped.
        payload_cwd = data.get("cwd")
        for task_root in _edit_detect.task_roots(
            anchor,
            tool_paths,
            command if isinstance(command, str) else "",
            [Path(payload_cwd)] if isinstance(payload_cwd, str) and payload_cwd else [],
        ):
            try:
                changed.extend(
                    _edit_detect.detect(
                        task_root,
                        session_key,
                        lambda root=task_root: watched(root)[0],
                        lambda root=task_root: watched(root)[1],
                        _CREATED,
                        seed_only=seed_only,
                    )
                )
            except Exception:
                continue
        return changed
    except Exception:
        return []


def _drop_leftover_approvals(task_root: Path, task_paths: list[str]) -> list[str]:
    """Take `approved_by` out of each edited task that is no longer approved, and out of the
    tasks above it, which have a subtask. Fails open."""
    dropped = []
    chain = dict.fromkeys(p for path in task_paths
                          for p in (path, *("/".join(path.split("/")[:n]) for n in range(path.count("/"), -1, -1))))
    for task_path in chain:
        try:
            import _approval
            if _approval.drop_leftover(task_root / task_path / "task.md", task_root):
                dropped.append(f"{task_path or '(root)'}: removed `approved_by`, because it counts only on an "
                               "approved task without subtasks.")
        except Exception:
            continue
    if dropped:
        _hook_wrote()
    return _capped(dropped, "{n} more task(s) had the same line removed.")


def _forget_dashboard_approvals(edited: list[Path]) -> None:
    """After the agent's own edit of a status, the user's earlier change is no longer its cause. Fails open."""
    for path in edited:
        try:
            if match := _task_path_from_file_path(path):
                import _approval
                _approval.forget(*match)
        except Exception:
            continue


def _process_paths(data: dict, file_paths: list[Path]) -> list[str]:
    """Run every edit consumer over the changed files, whichever tool wrote them.

    The task.md-only reconcile (validate + status propagation), the communicate
    reminder and render-integrity check for any .md under a task root, and the
    reproduction reminder — not gated to markdown or the task root, since a
    producer script usually lives beside the task tree, not inside it.
    """
    feedback: list[str] = list(_communicate_reminder(file_paths))
    integrity: list[str] = []
    citations: dict[str, tuple[Path, str]] = {}
    session = _repro_session_key(data)
    implemented: list[str] = []
    task_edits: dict[Path, tuple[Path, list[str]]] = {}

    with _phase("markdown"):
        for file_path in file_paths:
            match = _task_path_from_file_path(file_path)
            integrity.extend(_markdown_integrity_feedback(
                file_path, match[0] if match else None, session, citations
            ))
            if match is None:
                continue
            task_root, task_path = match
            task_edits.setdefault(task_root.resolve(), (task_root, []))[1].append(task_path)

    for task_root, task_paths in task_edits.values():
        frozen = _writes_frozen(task_root, task_paths)
        if frozen:
            feedback.append(_frozen_note(task_root))
        else:
            feedback.extend(_drop_leftover_approvals(task_root, task_paths))
        # One edited task reconciles along its ancestor chain; several recompute
        # the whole tree once.
        feedback.extend(
            _reconcile(
                task_root,
                task_path=task_paths[0] if len(task_paths) == 1 else None,
                scope=task_paths,
                propagate=not frozen,
                session_key=session,
            )
        )
        for task_path in task_paths:
            with _phase("markers"):
                _clear_reproduction_markers_for_task(task_root, task_path)
            if not _over_budget("implemented-coverage reminders"):
                with _phase("coverage"):
                    implemented.extend(_implemented_coverage_reminder(task_root, task_path))

    feedback.extend(_capped(
        implemented,
        "{n} more task(s) reached implemented with uncovered results; run "
        "`superra task check --category reproduction --all` to see them.",
    ))
    shown = _integrity_feedback(integrity + list(citations))
    for project, key in {citations[line] for line in shown if line in citations}:
        _record_mention(project, session, key)
    feedback.extend(shown)
    if not _over_budget("reproduction reminders"):
        with _phase("repro"):
            feedback.extend(_reproduction_reminder(data, file_paths))
    if not _over_budget("unlisted-code warnings"):
        with _phase("unlisted-code"):
            feedback.extend(_unlisted_code_warnings(data, file_paths))
    return feedback


def _unique_paths(paths: list[Path]) -> list[Path]:
    unique: list[Path] = []
    seen: set[Path] = set()
    for path in paths:
        try:
            key = path.resolve()
        except OSError:
            key = path
        if key not in seen:
            seen.add(key)
            unique.append(path)
    return unique


def main() -> None:
    global _CODEX_EMPTY_JSON_MODE, _SHARED, _CALL
    _SHARED = {}
    _CALL = {"start": time.perf_counter(), "ms": {}, "stack": [], "skipped": set(),
             "changed": 0, "data": {}}

    # Read tool call info from stdin (Claude Code PostToolUse protocol)
    try:
        raw = sys.stdin.read()
        data = json.loads(raw) if raw.strip() else {}
    except Exception:
        data = {}
    if isinstance(data, dict):
        _CALL["data"] = data

    tool_name = data.get("tool_name", "") or data.get("tool", "")
    if data.get("hook_event_name") == "PreToolUse":
        # Seed any task tree this command reaches that has no baseline yet — a
        # worktree created mid-session — so its first Bash edit is still seen.
        if tool_name == "Bash":
            with _phase("detect"), warnings.catch_warnings():
                warnings.simplefilter("ignore")
                _detected_paths(data, tool_name, [], seed_only=True)
        _exit_success()
    if data.get("hook_event_name") == "UserPromptSubmit":
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            with _phase("comments"):
                from _hook_notices import NOTICE_CAP, _approval_notice, _comment_notice
                approvals = _approval_notice(data, _writes_frozen)
            # Seed the session's edit baseline so the first tool call is compared
            # against it; an edit is never reported here.
            with _phase("detect"):
                changed = _detected_paths(data, "", [])
            with _phase("comments"):
                notices = [approvals, _leftover_notice(data, changed)]
                used = sum(len(notice) + 2 for notice in notices if notice)
                notices.append(_comment_notice(data, NOTICE_CAP - used))
        _exit_success(notice="\n\n".join(filter(None, notices)))
    _CODEX_EMPTY_JSON_MODE = (
        _truthy_env(CODEX_EMPTY_JSON_ENV)
        or tool_name == "apply_patch"
    )

    if tool_name not in ("Bash", "apply_patch", "Edit", "Write"):
        _exit_success()

    feedback: list[str] = []
    tool_paths = _tool_paths(data, tool_name)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # parse_task warns on a bad status
        # Detect before any reconcile runs, so only the tool call's own writes
        # are reported.
        with _phase("detect"):
            changed = _unique_paths(
                tool_paths + _detected_paths(data, tool_name, tool_paths)
            )
        _forget_dashboard_approvals(changed)
        _CALL["changed"] = len(changed)
        if tool_name == "Bash":
            with _phase("bash"):
                feedback.extend(_bash_structural_feedback(data))
        feedback.extend(_process_paths(data, changed))
        if _WROTE:
            # Absorb the hook's own writes, so the next call does not report
            # them as an edit.
            with _phase("redetect"):
                _detected_paths(data, tool_name, tool_paths)

    _exit_success(list(dict.fromkeys(feedback + _budget_note())))


if __name__ == "__main__":
    main()
