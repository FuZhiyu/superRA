"""The researcher's approval of a task on the dashboard, and what the agent is told of it.

An approval changes the `status` and `approved_by` lines of a task file and leaves every
other byte alone. Each one is logged in this machine's state folder. The hook reads that
log, so a change that an agent made itself is never announced.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import warnings
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from _repro_layout import self_ignore, state_dir
from _task_io import BOM, iter_child_task_dirs, parse_task, propagate_parent_status, resolve_path
from _task_status import blocking_findings


LOG_NAME = "approvals.json"
LOG_TASKS = 100  # the tasks changed last
LOG_CHANGES = 10  # per task
AFTER = {"approve": ("approved", "researcher"), "undo": ("implemented", "")}

_FRONTMATTER_RE = re.compile(rf"\A{BOM}?---\r?\n(.*?\r?\n)---\r?\n", re.DOTALL)
_STATUS_RE = re.compile(r"^[ \t]*status[ \t]*:[^\r\n]*", re.MULTILINE)
_APPROVED_BY_RE = re.compile(r"^[ \t]*approved_by[ \t]*:.*\n(?:[ \t]*- .*\n)*", re.MULTILINE)
_LOCK = threading.Lock()


class Refused(ValueError):
    """The change was not made; the text says why."""


# --- The two lines ---------------------------------------------------------


def with_status(text: str, status: str, approved_by: str) -> str:
    """The task file *text* with these two values and nothing else changed."""
    front = _FRONTMATTER_RE.match(text)
    fields = _APPROVED_BY_RE.sub("", front[1]) if front else ""
    if len(_STATUS_RE.findall(fields)) != 1:
        raise Refused("The status in this task file cannot be read. Ask the agent to correct the file.")
    newline = "\r\n" if fields.endswith("\r\n") else "\n"
    lines = f"status: {status}" + (f"{newline}approved_by: {approved_by}" if approved_by else "")
    return text[:front.start(1)] + _STATUS_RE.sub(lines, fields) + text[front.end(1):]


def drop_leftover(task_md: Path, task_root: Path) -> bool:
    """Remove `approved_by` from a task that is not approved or has subtasks. True when the file changed.

    Left in place, an old record would count again with the next approval.
    """
    before = task_md.read_bytes()
    text = before.decode("utf-8")
    front = _FRONTMATTER_RE.match(text)
    if not front or not _APPROVED_BY_RE.search(front[1]):
        return False
    task = parse_task(task_md, task_root, text=text)
    if task.status == "approved" and not iter_child_task_dirs(task_md.parent):
        return False
    _replace(task_md, before, text[:front.start(1)] + _APPROVED_BY_RE.sub("", front[1]) + text[front.end(1):])
    return True


def _replace(task_md: Path, before: bytes, text: str) -> None:
    """Replace the file in one step, unless somebody else has written it since *before* was read."""
    tmp = task_md.with_name(f".{task_md.name}.{os.getpid()}.tmp")
    try:
        tmp.write_bytes(text.encode("utf-8"))
        shutil.copymode(task_md, tmp)
        if task_md.read_bytes() != before:
            raise Refused("The task changed at this very moment, so nothing was saved. Read it again, then decide.")
        os.replace(tmp, task_md)
    finally:
        tmp.unlink(missing_ok=True)


# --- Approve and Undo ------------------------------------------------------


def read_state(task_root: Path, path: str) -> dict:
    """What the page needs to offer an approval, read from the file as it is now.

    `seen` names exactly this version of the file. `refusal` says why the task cannot
    be approved, and `findings` lists the open blocking findings when those are why.
    """
    return _state(task_root, path)[0]


def _state(task_root: Path, path: str) -> tuple[dict, Path, bytes, bool]:
    task_md = resolve_path(task_root, path) / "task.md"
    raw = task_md.read_bytes()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        task = parse_task(task_md, task_root, text=raw.decode("utf-8"))
    leaf = not iter_child_task_dirs(task_md.parent)
    findings: list[str] = []
    refusal = ""
    if not leaf:
        refusal = "The status of this task follows from its subtasks. Approve those."
    elif task.status not in ("implemented", "approved"):
        refusal = f"Only a task that is implemented can be approved. This one is now {task.status}."
    elif task.checked_by == "researcher":
        refusal = "The researcher has already approved this task."
    elif findings := blocking_findings(task.review_notes):
        which = "a blocking review finding is" if len(findings) == 1 else f"{len(findings)} blocking review findings are"
        refusal = f"This task cannot be approved yet, because {which} open."
    state = {"seen": hashlib.sha256(raw).hexdigest(), "status": task.status,
             "approved_by": task.checked_by if leaf else "", "findings": findings, "refusal": refusal}
    return state, task_md, raw, leaf


def change(task_root: Path, path: str, action: str, seen: str = "") -> dict:
    """Approve the task as the researcher, or undo an approval, and log it for the agent.

    An approval holds only for the version of the file that the page showed (*seen*).
    """
    with _LOCK:
        state, task_md, raw, leaf = _state(task_root, path)
        if action == "approve":
            if seen != state["seen"]:
                raise Refused("The task has changed since you opened this. Read it again, then decide.")
            if state["refusal"]:
                raise Refused(state["refusal"])
        elif state["status"] != "approved" or not leaf:
            raise Refused(f"There is no approval to undo. This task is now {state['status']}.")
        status, approved_by = AFTER[action]
        _replace(task_md, raw, with_status(raw.decode("utf-8"), status, approved_by))
        parents = _roll_up(task_root, path)
        _log(task_root, path, {"time": datetime.now().isoformat(), "action": action,
                               "before": [state["status"], state["approved_by"]], "parents": parents})
    return {"status": status, "approved_by": approved_by}


def _roll_up(task_root: Path, path: str) -> list[str]:
    """Let the statuses of the parents follow, and return the parents whose file changed."""
    parts = path.split("/")[:-1]
    chain = ["/".join(parts[:n]) for n in range(len(parts), -1, -1)] if path else []

    def contents() -> list[bytes | None]:
        files = [task_root / parent / "task.md" for parent in chain]
        return [file.read_bytes() if file.is_file() else None for file in files]

    before = contents()
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            propagate_parent_status(task_root, path)
    except (OSError, ValueError):
        pass  # a sibling cannot be read; the agent's next edit rolls up again
    return [parent for parent, old, new in zip(chain, before, contents()) if old != new]


# --- The log, and what of it a session has not heard -----------------------


def _read_log(task_root: Path) -> dict[str, list[dict]]:
    try:
        log = json.loads((state_dir(task_root.parent, task_root) / LOG_NAME).read_text(encoding="utf-8"))
        return log if isinstance(log, dict) else {}
    except (OSError, ValueError):
        return {}


def _log(task_root: Path, path: str, entry: dict) -> None:
    log = _read_log(task_root)
    changes = [*log.pop(path, []), entry][-LOG_CHANGES:]
    log[path] = changes  # at the end, so the task changed longest ago is dropped first
    folder = state_dir(task_root.parent, task_root)
    try:
        self_ignore(folder)
        tmp = folder / f"{LOG_NAME}.{os.getpid()}.tmp"
        tmp.write_text(json.dumps(dict(list(log.items())[-LOG_TASKS:]), indent=1) + "\n", encoding="utf-8")
        os.replace(tmp, folder / LOG_NAME)
    except OSError:  # a read-only checkout: the approval stands, only the notice is lost
        pass


def news(task_root: Path, told: Callable[[str], bool], told_anywhere: Callable[[str], bool],
         session_is_new: bool) -> tuple[list[dict], list[str]]:
    """The changes that a session has yet to hear of, and the keys to mark as told.

    Only the state that a task has now is news: a change that was undone again, or that
    somebody has overwritten since, is not. A new session hears only of what is still
    uncommitted, or, where git does not keep the files, of what no session has heard.
    Each item has the task's `path`, the `action` and the files to `commit`.
    """
    items: list[dict] = []
    keys: list[str] = []
    for path, changes in _read_log(task_root).items():
        ids = [f"approval:{path}:{entry['time']}" for entry in changes]
        if told(ids[-1]):
            continue
        keys.append(ids[-1])
        first = next((n for n in range(len(ids), 0, -1) if told(ids[n - 1])), 0)
        unheard, action = changes[first:], changes[-1]["action"]
        try:
            state = read_state(task_root, path)
        except (OSError, ValueError):
            continue  # moved, deleted or damaged
        now = (state["status"], state["approved_by"])
        if now != AFTER[action] or not session_is_new and list(now) == unheard[0]["before"]:
            continue
        parents = dict.fromkeys(parent for entry in unheard for parent in entry["parents"])
        items.append({"path": path, "action": action, "key": ids[-1],
                      "files": ["/".join(filter(None, (task_root.name, p, "task.md"))) for p in (path, *parents)]})
    states = _git_states(task_root.parent, [file for item in items for file in item["files"]]) if items else {}
    heard = []
    for item in items:
        own = states[item["files"][0]]
        if session_is_new and (own == "committed" or own == "not kept" and told_anywhere(item["key"])):
            continue
        item["commit"] = [file for file in item["files"] if states[file] == "changed"]
        heard.append(item)
    return heard, keys


def _git_states(project_root: Path, files: list[str]) -> dict[str, str]:
    """For each file, whether git shows it as `committed` or `changed`, or it is `not kept` in git."""
    try:
        run = subprocess.run(
            ["git", "--no-optional-locks", "--literal-pathspecs", "status", "--porcelain", "-z",
             "--untracked-files=all", "--ignored", "--no-renames", "--", *files],
            cwd=project_root, capture_output=True, timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        run = None
    if run is None or run.returncode:
        return dict.fromkeys(files, "not kept")
    shown = {}  # git gives each path from the top of the repository
    for row in run.stdout.decode("utf-8", "surrogateescape").split("\0"):
        shown["/" + row[3:]] = "not kept" if row.startswith("!!") else "changed"
    return {file: next((state for path, state in shown.items() if path.endswith("/" + file)), "committed")
            for file in files}
