"""What the task hook has already said: one empty file per message, in a folder per session.

The folders lie in this machine's reproduction state. A dashboard comment is also marked in the
git folder, which all worktrees of a repository share.
"""

from __future__ import annotations

import hashlib
import shutil
import time
from pathlib import Path

from _repro_layout import self_ignore, state_dir

REPRO_MARKER_SUBDIR = "hook-markers"
# The `implemented` reminder tracks a status transition rather than a session,
# so its markers live under one fixed key instead of a per-session one. So do
# those of approvals that any session has been told of.
IMPLEMENTED_MARKER_KEY = "transitions"
# A session's markers are removed once they are this old.
MARKER_MAX_AGE_SECONDS = 30 * 86400


def _repro_session_key(data: dict) -> str:
    """One key per session; a payload with no session id dedupes hourly instead.

    Both Claude Code's and Codex's PostToolUse payloads carry `session_id`
    (verified against Codex CLI 0.152.1's hook wire schema), so this is the
    common case; the hourly fallback exists for a harness whose payload omits
    it, so a marker still expires rather than suppressing forever.
    """
    session_id = data.get("session_id")
    if session_id:
        digest = hashlib.sha256(str(session_id).encode("utf-8")).hexdigest()[:16]
        return f"session-{digest}"
    return f"hour-{int(time.time() // 3600)}"


def _add_marker(marker: Path) -> None:
    """Write a marker. The first of a session removes the folders of sessions long over."""
    folder = marker.parent
    first = not folder.exists()
    folder.mkdir(parents=True, exist_ok=True)
    marker.touch()
    if first:
        for old in folder.parent.iterdir():
            if (old.name != IMPLEMENTED_MARKER_KEY
                    and old.stat().st_mtime < time.time() - MARKER_MAX_AGE_SECONDS):
                shutil.rmtree(old, ignore_errors=True)


def _touch_marker(marker: Path) -> None:
    """Write a reminder marker; the state directory it may create ignores itself in git."""
    self_ignore(marker.parents[2])  # <state>/hook-markers/<session>/<digest>
    _add_marker(marker)


def _marker_name(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()[:32]


def _repro_marker_path(project_root: Path, session_key: str, resolved_path: str) -> Path:
    return state_dir(project_root) / REPRO_MARKER_SUBDIR / session_key / _marker_name(resolved_path)


def _mentioned(project_root: Path, session_key: str, text: str) -> bool:
    """Whether *text* has already been shown in this session."""
    return _repro_marker_path(project_root, session_key, text).exists()


def _record_mention(project_root: Path, session_key: str, text: str) -> None:
    marker = _repro_marker_path(project_root, session_key, text)
    try:
        _touch_marker(marker)
    except OSError:
        pass


def _repository_markers(project_root: Path, session_key: str) -> Path | None:
    """The session's markers in the git folder, which all worktrees of a repository share."""
    from _checkout_scope import git_common_dir
    common = git_common_dir(project_root)
    return common / "superra-hook-markers" / session_key if common else None


def _record_in_repository(project_root: Path, session_key: str, text: str) -> None:
    folder = _repository_markers(project_root, session_key)
    if folder is None:
        return
    try:
        _add_marker(folder / _marker_name(text))
    except OSError:
        pass  # the marker of this checkout still holds


def _clear_repro_markers(project_root: Path, resolved_paths: set[str]) -> None:
    """Remove reminder markers for resolved_paths, across every session key."""
    base = state_dir(project_root) / REPRO_MARKER_SUBDIR
    if not base.is_dir():
        return
    names = {_marker_name(path) for path in resolved_paths}
    try:
        session_dirs = [d for d in base.iterdir() if d.is_dir()]
    except OSError:
        return
    for session_dir in session_dirs:
        for name in names:
            marker = session_dir / name
            if marker.exists():
                try:
                    marker.unlink()
                except OSError:
                    pass
