"""Status rules shared by task I/O, validation and the approval gate."""

import re


VALID_STATUSES = ("not-started", "in-progress", "implemented", "revise", "approved", "archived", "postponed")
# Who checked an approved leaf task, from the weakest check to the strongest.
APPROVERS = ("agent", "reviewer", "researcher")
APPROVER_SEPARATOR = ", "  # between the values of several `approved_by` lines, which count as none


def invalid_status_message(status: str) -> str:
    """The single message source for the status-validity rule."""
    return f"invalid status {status!r}; expected one of {list(VALID_STATUSES)}"


def invalid_approver_message(value: str) -> str:
    if APPROVER_SEPARATOR in value:
        return f"more than one approved_by ({value}), so none counts; keep one line, with who checked"
    return f"invalid approved_by {value!r}; expected one of {list(APPROVERS)}"


def has_blocking_notes(review_notes: str) -> bool:
    return bool(re.search(r"\[BLOCKING\]", review_notes, re.IGNORECASE))


def blocking_findings(review_notes: str) -> list[str]:
    """Each line of the notes that holds `[BLOCKING]`, as plain text without the mark."""
    found = []
    for line in review_notes.splitlines():
        if has_blocking_notes(line):
            text = re.sub(r"\[BLOCKING\]", "", line, flags=re.IGNORECASE)
            text = re.sub(r"[*`]", "", text)
            found.append(re.sub(r"^[\s>#+-]*(?:\d+[.)]\s*)?", "", text).strip(" :—-") or "(no text on this line)")
    return found


def approval_blocked(status: str, review_notes: str) -> bool:
    return status == "approved" and has_blocking_notes(review_notes)


def stronger_check(first: str, second: str) -> str:
    """The stronger of two `approved_by` values, either of which may be ""."""
    return max(first, second, key=("", *APPROVERS).index)


def branch_status(children: set[str]) -> str:
    """Parked children count only when the entire branch is parked."""
    active = children - {"archived", "postponed"}
    if not active:
        return "postponed" if "postponed" in children else "archived"
    if active == {"approved"}:
        return "approved"
    if "revise" in active:
        return "revise"
    if active <= {"implemented", "approved"}:
        return "implemented"
    if active & {"in-progress", "implemented", "approved"}:
        return "in-progress"
    return "not-started"
