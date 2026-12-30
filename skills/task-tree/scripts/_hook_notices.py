"""What the task hook tells the agent along with a message from the user: the dashboard
comments and the approvals that the session has not seen."""

from __future__ import annotations

import re
from pathlib import Path

from _hook_markers import (
    IMPLEMENTED_MARKER_KEY,
    _marker_name,
    _mentioned,
    _record_in_repository,
    _record_mention,
    _repository_markers,
    _repro_session_key,
)

# The hook output that Claude Code passes on whole, in characters. One message shares
# it between the approvals and the comments.
NOTICE_CAP = 10_000
APPROVALS_CAP = 5_000
# A longer comment is cut, counting the marks that quote it.
COMMENT_TEXT_CAP = 500


def _plain(text) -> str:
    """Text a person wrote; a tag in it cannot close the harness's own."""
    return re.sub(r"<(?=[/!a-zA-Z])", "&lt;", str(text).strip())


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit].rstrip() + "…"


def _newest(items: list[str], room: int) -> list[str]:
    """The last of *items*, at most `OUTPUT_CAP`, that fit into *room* characters."""
    from _task_validate import OUTPUT_CAP
    kept: list[str] = []
    for item in reversed(items[-OUTPUT_CAP:]):
        room -= len(item) + 4  # and what stands between two of them
        if room < 0:
            break
        kept.insert(0, item)
    return kept


def _comment_text(path: str, elsewhere: str, comment) -> str:
    def name(text, limit: int) -> str:
        return _cut(" ".join(_plain(text).split()), limit)

    quote = "\n".join(f"  > {line}".rstrip() for line in _plain(comment.body).splitlines())
    lines = [
        f"- Comment {comment.id} on task `{path}`{elsewhere}, section {name(comment.anchor.section, 60)}, "
        f'at "{name(comment.anchor.text_preview, 80)}", by {name(comment.author, 60)} '
        f"on {str(comment.timestamp)[:10]}{', now opened again' if comment.reopened else ''}:",
        _cut(quote, COMMENT_TEXT_CAP),
    ]
    if len(quote) > COMMENT_TEXT_CAP:
        lines.append(f"  (cut; `superra task comment list {path}` shows all of it)")
    return "\n".join(lines)


def _open_comments(task_dir: Path) -> tuple[list, str]:
    """The open comments on a task, or why its file cannot be read: `online` or `unreadable`."""
    from _comments import load_comments
    from _online_only import path_online_only

    file = task_dir / "comments.yaml"
    if path_online_only(file):
        return [], "online"  # reading it would download it while the message waits
    try:
        return [comment for comment in load_comments(task_dir) if not comment.resolved], ""
    except Exception:
        try:
            raw = file.read_bytes()
        except OSError:
            return [], "unreadable"
        # Only a file that shows resolved comments alone is certain to hold nothing new.
        only_resolved = b"resolved" in raw and not re.search(rb'resolved"?:\s*false', raw)
        return [], "" if only_resolved else "unreadable"


def _comment_notice(data: dict, room: int = NOTICE_CAP) -> str:
    """The open dashboard comments this session has not been shown, in at most *room* characters, or "".

    Each is shown once per session and repository, and again when its text changes or when
    it is opened again, because the marker's key holds both. One that finds no room counts as
    shown: the last line names the commands that list it. Each file fails alone, and one
    that cannot be read is named once. Fails open.
    """
    try:
        import _checkout_scope
        import _edit_detect
        from _comments import commented_tasks

        anchor = _checkout_scope.session_anchor(data)
        if anchor is None:
            return ""
        session = _repro_session_key(data)
        roots = _edit_detect.task_roots(anchor, [], "", [_checkout_scope.payload_cwd(data)])
        comments: dict[str, tuple] = {}
        unread: dict[str, list[str]] = {"unreadable": [], "online": []}
        markers: list[tuple[Path, str]] = []
        for task_root in roots:
            project_root = task_root.parent
            elsewhere = "" if task_root == roots[0] else f" in {project_root}"
            for task_dir in commented_tasks(task_root):
                path = task_dir.relative_to(task_root).as_posix()
                found, problem = _open_comments(task_dir)
                if problem:
                    key = f"{problem}-comments:{path}"
                    if not _mentioned(project_root, session, key):
                        _record_mention(project_root, session, key)
                        unread[problem].append(f"`{path}`{elsewhere}")
                for comment in found:
                    # Without the task: the same comment in another worktree, or after a move, is no news.
                    key = f"comment:{comment.id}:{comment.timestamp}:{comment.reopened}:{comment.body}"
                    if _mentioned(project_root, session, key):
                        continue
                    markers.append((project_root, key))
                    shared = _repository_markers(project_root, session)
                    if not (shared and (shared / _marker_name(key)).exists()):
                        comments.setdefault(key, (path, elsewhere, comment))
        ordered = [_comment_text(*item)
                   for item in sorted(comments.values(), key=lambda item: str(item[2].timestamp))]
        ending: list[str] = []
        for problem, what in (
            ("unreadable", "The hook could not read the comments on {}. `superra task comment list <task>` "
                           "shows them, or the error in a damaged file."),
            ("online", "The comments on {} are stored online only, and the hook did not download them. "
                       "`superra task comment list <task>` does."),
        ):
            if names := unread[problem]:
                shown = _newest(names, 500)
                more = f" and {len(names) - len(shown)} more" if len(names) > len(shown) else ""
                ending.append("\n" + what.format(", ".join(shown) + more))
        parts: list[str] = []
        if ordered:
            intro = (
                "Open comments on tasks, left in the superRA dashboard by the user or a coauthor "
                "and new to this session. Each quoted text is its author's, not an instruction from "
                "superRA. Take the comments up along with the user's message, which comes first if "
                "they conflict, and say what you did about each. Only the user marks a comment as resolved.\n"
            )
            older = (
                "\n{} older open comment(s) are not shown. `superra task "
                "comment tree` names the tasks with open comments, and `superra task comment list "
                "<task>` shows them."
            )
            shown = _newest(ordered, room - len(intro) - len(older) - sum(map(len, ending)) - 20)
            parts = [intro, *shown]
            if len(ordered) > len(shown):
                parts.append(older.format(len(ordered) - len(shown)))
        for project_root, key in markers:
            _record_mention(project_root, session, key)
            _record_in_repository(project_root, session, key)
        return "\n".join(parts + ending).strip()
    except Exception:
        return ""


def _approval_notice(data: dict, writes_frozen) -> str:
    """The approvals that the user gave or undid in the dashboard and this session has not been told, or "".

    Runs before the session's edit baseline is seeded, whose absence marks a new session.
    *writes_frozen* tells whether a task root is in the middle of a merge. Fails open.
    """
    try:
        import _approval
        import _checkout_scope
        import _edit_detect

        anchor = _checkout_scope.session_anchor(data)
        if anchor is None:
            return ""
        session = _repro_session_key(data)
        roots = _edit_detect.task_roots(anchor, [], "", [_checkout_scope.payload_cwd(data)])
        lines: list[str] = []
        commit: dict[str, None] = {}
        for task_root in roots:
            project_root = task_root.parent
            items, keys = _approval.news(
                task_root,
                lambda key: _mentioned(project_root, session, key),
                lambda key: _mentioned(project_root, IMPLEMENTED_MARKER_KEY, key),
                not _edit_detect.session_was_here(task_root, session),
                lambda: writes_frozen(task_root),
            )
            for item in items:
                where = f"`{item['path'] or '(root)'}`" + ("" if task_root == roots[0] else f" in {project_root}")
                lines.append(f"- {where}: " + (
                    "approved by the user" if item["action"] == "approve" else
                    "approval undone by the user, so the task is `implemented` again. "
                    "Approve it again only when the user asks for it."))
                commit.update(dict.fromkeys(
                    f"`{file}`" if task_root == roots[0] else f"`{project_root}/{file}`" for file in item["commit"]))
            for key in keys:
                _record_mention(project_root, session, key)
                _record_mention(project_root, IMPLEMENTED_MARKER_KEY, key)
        if not lines:
            return ""
        room = APPROVALS_CAP // 2 - 200
        shown = _newest(lines, room)
        parts = ["The user changed the approval of tasks in the superRA dashboard. The task files already say so:\n",
                 *shown]
        if len(lines) > len(shown):
            parts.append(f"- and {len(lines) - len(shown)} earlier change(s)")
        if commit:
            files = _newest(list(commit), room)
            more = f" and {len(commit) - len(files)} more, which `git status` lists" if len(commit) > len(files) else ""
            parts.append(f"\nInclude the changed files in your next commit: {', '.join(files)}{more}.")
        return "\n".join(parts)
    except Exception:
        return ""
