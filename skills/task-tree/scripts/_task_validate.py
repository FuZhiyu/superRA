#!/usr/bin/env python3
"""Task-tree validators and diagnostics."""

from __future__ import annotations

import re
from dataclasses import dataclass

from _task_io import (
    Task,
    _has_nonempty_section,
    parse_body_sections,
    parse_frontmatter,
)
from _task_status import (
    APPROVER_SEPARATOR,
    APPROVERS,
    VALID_STATUSES,
    approval_blocked,
    invalid_approver_message,
    invalid_status_message,
)


# Default agent-facing output lists at most this many findings per group; the
# rest collapse to a count and the command that lists them, so output size
# stays fixed however messy the tree.
OUTPUT_CAP = 10


@dataclass
class Finding:
    """A single diagnostic finding.

    Lives here rather than in ``task_check`` so every validator that reports
    severities — ``task_check``'s own checks and ``_repro``'s reproduction
    checks — emits one shape without importing the CLI module.
    """

    task_path: str
    category: str  # "status" | "dependency" | "rollup" | "sync-impact" | "reproduction"
    severity: str  # "error" | "warning"
    message: str

    def to_text(self) -> str:
        prefix = self.task_path or "(root)"
        return f"[{self.severity.upper()}] [{self.category}] {prefix}: {self.message}"

    def to_dict(self) -> dict:
        return {
            "task_path": self.task_path,
            "category": self.category,
            "severity": self.severity,
            "message": self.message,
        }


def validate_frontmatter(task: Task) -> list[str]:
    """Validate frontmatter fields of a Task.

    Returns a list of warning strings for any violations.
    """
    warnings_out: list[str] = []

    if task.status not in VALID_STATUSES:
        warnings_out.append(invalid_status_message(task.status))
    if not isinstance(task.depends_on, list) or not all(
        isinstance(v, str) for v in task.depends_on
    ):
        warnings_out.append("depends_on must be a list of strings")
    if not task.title or not task.title.strip():
        warnings_out.append("title must be a non-empty string")

    return warnings_out


def validate_revision_notes(task: Task) -> list[str]:
    """Warn when a task past ``implemented`` still carries a ``## Revision Notes`` section.

    The implementer consumes and removes the note in the same commit that sets
    ``status: implemented`` (see ``implement-task`` SKILL.md Execution), whether
    or not review follows. A note is legitimate before that point —
    ``not-started``, ``in-progress``, or ``revise``, where a fresh note is the
    prescribed planner-to-implementer handoff. Detection is fence-aware so a
    header quoted inside a code block does not trigger it.
    """
    if task.status in ("not-started", "in-progress", "revise"):
        return []
    if not _has_nonempty_section(task.body, "Revision Notes"):
        return []
    return [
        f"{task.status} task still carries a ## Revision Notes section; "
        "the implementer should have removed it once implemented"
    ]


def approved_with_blocking_review_notes(text: str) -> bool:
    """Return whether task Markdown violates the approval-review invariant."""
    fm, body = parse_frontmatter(text)
    review_notes = parse_body_sections(body).get("Review Notes", "")
    return approval_blocked(
        str(fm.get("status", "not-started")), review_notes
    )


def leftover_approver(text: str) -> str:
    """The `approved_by` that a task file kept after its status had changed, or ""."""
    fm = parse_frontmatter(text)[0]
    return "" if str(fm.get("status", "")) == "approved" else str(fm.get("approved_by", ""))


def approver_problem(before: str, after: str) -> str:
    """Why the edit from *before* to *after* would not say who checked the task now, or ""."""
    fm = parse_frontmatter(after)[0]
    status, value = str(fm.get("status", "")), str(fm.get("approved_by", ""))
    if status != "approved" or not value or value == str(parse_frontmatter(before)[0].get("approved_by", "")) and (
            not leftover_approver(before) or re.search(r"^<{7} ", before, re.MULTILINE)):
        return ""
    if APPROVER_SEPARATOR in value:
        return f"it would hold more than one `approved_by` ({value}). Set the existing line instead of adding one."
    if value != leftover_approver(before):
        return ""
    return (f"`approved_by: {value}` is left over from an earlier approval. Remove that line in an edit of its own, "
            "then set `status: approved` and who checked the task this time.")


def validate_review_notes(task: Task) -> list[str]:
    """Warn when an approved task retains blocking review findings."""
    if not approval_blocked(task.status, task.review_notes):
        return []
    return [
        "approved task still carries a [BLOCKING] item in ## Review Notes; "
        "run narrow re-review or keep the task in revision"
    ]


def validate_approved_by(task: Task) -> list[str]:
    """Warn when the record of who checked an approved task cannot count."""
    if not task.approved_by:
        return []
    if not task.is_leaf:
        return ["approved_by does not count on a task with subtasks; remove the line"]
    return [] if task.approved_by in APPROVERS else [invalid_approver_message(task.approved_by)]


def validate_tree(root: Task) -> list[str]:
    """Run every validation over the walked tree *root*.

    Returns the warnings, each prefixed with its task path: a task's children
    by name, then each child's own children.
    """
    warnings_out: list[str] = []

    def _validate(task: Task, prefix: str) -> None:
        for check in (validate_frontmatter, validate_revision_notes, validate_review_notes, validate_approved_by):
            warnings_out.extend(f"{prefix}: {w}" for w in check(task))

    def _validate_children(parent: Task) -> None:
        children = sorted(parent.children, key=lambda t: t.dir_path.name)
        for child in children:
            if child.parse_error:
                warnings_out.append(f"{child.dir_path.name}: parse error: {child.parse_error}")
        for child in children:
            if not child.parse_error:
                _validate(child, child.path or child.slug)
        for child in children:
            _validate_children(child)

    if root.parse_error:
        warnings_out.append(f"(root): parse error: {root.parse_error}")
    elif (root.dir_path / "task.md").exists():
        _validate(root, "(root)")
    _validate_children(root)
    return warnings_out
