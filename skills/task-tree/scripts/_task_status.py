"""Status rules shared by task I/O, validation and the approval gate."""

import re


VALID_STATUSES = ("not-started", "in-progress", "implemented", "revise", "approved", "archived", "postponed")


def invalid_status_message(status: str) -> str:
    """The single message source for the status-validity rule."""
    return f"invalid status {status!r}; expected one of {list(VALID_STATUSES)}"


def has_blocking_notes(review_notes: str) -> bool:
    return bool(re.search(r"\[BLOCKING\]", review_notes, re.IGNORECASE))


def approval_blocked(status: str, review_notes: str) -> bool:
    return status == "approved" and has_blocking_notes(review_notes)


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
