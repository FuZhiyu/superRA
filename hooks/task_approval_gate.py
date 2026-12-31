#!/usr/bin/env python3
"""PreToolUse gate for approvals with blocking review findings, or with the record of an earlier check."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from gate_common import (
    deny, disk_text, empty, ensure_scripts_on_path, is_task_md, proposed_write, resolve, task_patches, tool_call,
)


_STATUS_APPROVED_RE = re.compile(r"^\s*status:\s*approved\s*$", re.MULTILINE)


def _deny_violation(path: Path) -> None:
    deny(
        f"Cannot approve {path}: `## Review Notes` still contains `[BLOCKING]`. "
        "Run narrow re-review and remove confirmed findings, or keep the task in revision. "
        "The gate cannot tell a quoted marker from a live finding: prose in Review Notes "
        "that merely mentions the marker must spell it out of band."
    )


def _deny_unverifiable(path: Path) -> None:
    deny(
        f"Cannot verify this mutation of {path}: it sets `status: approved` while "
        "`## Review Notes` still carries `[BLOCKING]`. Clear the blocking findings "
        "first, or split the status flip from the notes edit so the result is checkable."
    )


def _approver_problem(before: str, after: str) -> str:
    try:
        ensure_scripts_on_path()
        from _task_validate import approver_problem

        return approver_problem(before, after)
    except Exception:
        return ""


def _checked(path: Path, before: str, after: str) -> bool:
    """Deny the edit of *path* from *before* to *after* if its approval cannot stand; True when denied."""
    if _approved_with_blocking_review_notes(after):
        _deny_violation(path)
        return True
    if problem := _approver_problem(before, after):
        deny(f"Cannot approve {path}: {problem}")
        return True
    return False


def _approved_with_blocking_review_notes(text: str) -> bool:
    try:
        ensure_scripts_on_path()
        from _task_validate import approved_with_blocking_review_notes

        return approved_with_blocking_review_notes(text)
    except Exception:
        return False


def _review_notes_have_blocking(path: Path) -> bool:
    """Whether the file on disk carries `[BLOCKING]` in `## Review Notes`."""
    try:
        text = path.read_text(encoding="utf-8")
        ensure_scripts_on_path()
        from _task_io import parse_body_sections, parse_frontmatter
        from _task_status import has_blocking_notes

        _fm, body = parse_frontmatter(text)
        review_notes = parse_body_sections(body).get("Review Notes", "")
        return has_blocking_notes(review_notes)
    except Exception:
        return False


def _handle_apply_patch(command: str, cwd: Path) -> None:
    for patch, source, target, result in task_patches(command, cwd, include_moves=True):
        if result is not None:
            if _checked(target, disk_text(source), result):
                return
            continue
        # Fail closed: the result cannot be reconstructed, so deny when the
        # patch's added lines set `status: approved` onto blocking review notes.
        added = "\n".join(patch.added_lines())
        if _STATUS_APPROVED_RE.search(added) and _review_notes_have_blocking(source):
            _deny_unverifiable(target)
            return
    empty()


def _handle_bash(command: str, cwd: Path) -> None:
    """Conservative deny for in-place mutations whose results are unreconstructable."""
    ensure_scripts_on_path()
    from _apply_patch import bash_markdown_mutation_targets

    if not re.search(r"status:\s*approved", command):
        empty()
        return
    for raw in bash_markdown_mutation_targets(command):
        path = resolve(raw, cwd)
        if is_task_md(path) and _review_notes_have_blocking(path):
            _deny_unverifiable(path)
            return
        if is_task_md(path) and "approved_by" not in command:
            # As if the command changed the status alone, which would revive an old record.
            text = disk_text(path)
            if _checked(path, text, re.sub(r"(?m)^([ \t]*status[ \t]*:).*$", r"\1 approved", text, count=1)):
                return
    empty()


def main() -> None:
    try:
        tool_name, tool_input, cwd = tool_call(json.load(sys.stdin))
        if tool_name in ("Edit", "Write"):
            edit = proposed_write(tool_name, tool_input, cwd)
            if edit and _checked(edit[0], disk_text(edit[0]), edit[1]):
                return
        command = tool_input.get("command")
        if isinstance(command, str) and command:
            if tool_name == "apply_patch":
                return _handle_apply_patch(command, cwd)
            if tool_name == "Bash":
                return _handle_bash(command, cwd)
    except (ImportError, ValueError, TypeError, AttributeError, OSError):
        pass
    empty()


if __name__ == "__main__":
    main()
