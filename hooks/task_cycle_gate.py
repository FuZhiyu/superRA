#!/usr/bin/env python3
"""PreToolUse gate: a `task.md` edit cannot add a task-level cycle.

`## Reproduction` has no CLI, so direct edits are the main way a cycle is
created. An edit that leaves the graph's inputs alone costs no graph build.
Anything the gate cannot reconstruct or parse passes; what lands that way
surfaces as the `task check` warning.
"""

from __future__ import annotations

import json
import sys
import warnings
from pathlib import Path

from gate_common import (
    deny, disk_text, empty, ensure_scripts_on_path, proposed_write, task_patches, tool_call,
)


def _proposed(tool_name: str, tool_input: dict, cwd: Path) -> dict[Path, str]:
    """Each task.md the call writes in place, with its reconstructed text."""
    if tool_name in ("Edit", "Write"):
        edit = proposed_write(tool_name, tool_input, cwd)
        return {edit[0]: edit[1]} if edit else {}
    command = tool_input.get("command")
    if tool_name != "apply_patch" or not isinstance(command, str) or not command:
        return {}
    return {
        target: result
        for _, _, target, result in task_patches(command, cwd, include_moves=False)
        if result is not None
    }


def _graph_inputs(text: str) -> tuple:
    """What a task contributes to the graph: archival, `depends_on`, its steps."""
    ensure_scripts_on_path()
    from _task_io import parse_body_sections, parse_frontmatter

    fm, body = parse_frontmatter(text)
    return (
        fm.get("status") == "archived",
        fm.get("depends_on") or None,
        parse_body_sections(body).get("Reproduction"),
    )


def _refusal(edits: dict[Path, str]) -> str | None:
    changed = {p: t for p, t in edits.items() if _graph_inputs(t) != _graph_inputs(disk_text(p))}
    if not changed:
        return None
    from _task_io import _find_plan_root, is_opaque_task_path
    from _task_snapshot import edit_adds_cycles
    from task_hook import _writes_frozen

    by_root: dict[Path, dict[Path, str]] = {}
    for path, text in changed.items():
        root = _find_plan_root(path.parent)
        if root is not None and root.is_dir() and not is_opaque_task_path(path, root):
            by_root.setdefault(root.resolve(), {})[path] = text
    for root, overlays in by_root.items():
        if _writes_frozen(root):
            continue
        added = edit_adds_cycles(root, overlays)
        if added:
            return (
                "This edit would add a task-level cycle, which makes the graph very hard to "
                "trace. Restructure it; there is no override.\n" + "\n".join(added)
            )
    return None


def main() -> None:
    try:
        tool_name, tool_input, cwd = tool_call(json.load(sys.stdin))
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            reason = _refusal(_proposed(tool_name, tool_input, cwd))
    except Exception:
        empty()
        return
    if reason:
        deny(reason)
    else:
        empty()


if __name__ == "__main__":
    main()
