"""Tool-agnostic edit detection for the PostToolUse hook.

A per-session rolling baseline of `(size, mtime_ns, sha256)` over the watched
files of one task tree. `detect()` returns the files whose content differs from
the baseline and refreshes it, so the hook's consumers fire for an edit made
through any tool — a Bash heredoc, `sed -i`, or a `git checkout` included —
without parsing the command.

Stdlib only. State lives beside the reminder markers in the project's
reproduction state folder (`_repro_layout.state_dir`).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import time
from pathlib import Path
from typing import Callable, Iterable

from _checkout_scope import is_foreign
from _config import config_paths, user_config_path
from _online_only import is_online_only, path_online_only
from _repro_layout import self_ignore as _self_ignore, state_dir as _state_dir
from _task_io import SKIP_DIRS

TASK_ROOT_DIRNAME = "superRA"
STATE_DIRNAME = ".superra-repro"
BASELINE_SUBDIR = "hook-baseline"
BASELINE_VERSION = 2

# Script files watched under a task root: a retained task companion is code.
SCRIPT_SUFFIXES = frozenset({".jl", ".py", ".r", ".do", ".sh", ".ipynb", ".sql", ".m"})
_TREE_SUFFIXES = SCRIPT_SUFFIXES | {".md"}
_STRUCTURE_NAMES = frozenset({"task.md", "config.yaml"})
# Scratch and temporary folders: a script written there is not a candidate producer.
_SCRATCH_DIRS = frozenset({"scratch", "tmp", "temp", "trash", "old", "archive"})
# A directory holding more files than this is not a code directory; stay silent.
MAX_DIR_FILES = 2000

# Interpreter names a runner template can lead with, mapped to script suffixes.
_RUNNER_SUFFIXES = {
    "julia": (".jl",),
    "python": (".py",), "python3": (".py",),
    "rscript": (".r",), "r": (".r",),
    "stata": (".do",), "stata-mp": (".do",), "stata-se": (".do",),
    "bash": (".sh",), "sh": (".sh",), "zsh": (".sh",),
    "matlab": (".m",),
}

# Above this size a file is compared by stat alone: a large data dep is not
# read on every seed.
HASH_MAX_BYTES = 4 << 20
# Bytes hashed in one call; past it, files are compared by stat alone, so a
# tree registering many mid-sized data deps does not stall a session's first call.
HASH_BUDGET_BYTES = 64 << 20
# A tree this large is not a task tree (a mis-resolved root); stay silent.
MAX_TREE_FILES = 5000
BASELINE_MAX_AGE_SECONDS = 7 * 86400

_ABS_PATH_RE = re.compile(r"(?<![\w.~$])(/[^\s'\"`;|&<>()$*?\\]+)")
_MAX_PATH_HINTS = 16


def is_script(path: Path) -> bool:
    return path.suffix.lower() in SCRIPT_SUFFIXES


def runner_suffixes(runners: dict[str, str]) -> list[str]:
    """Script suffixes of the configured runners (`julia` -> `.jl`), sorted.

    Each runner's name and the tokens of its template before `{script}` are
    looked up, so `uv run python {script}` and a runner named `julia` both count.
    """
    found: set[str] = set()
    for name, template in runners.items():
        tokens = [name, *re.split(r"[\s=]+", template.split("{script}")[0])]
        for token in tokens:
            found.update(_RUNNER_SUFFIXES.get(os.path.basename(token).lower(), ()))
    return sorted(found)


# ---------------------------------------------------------------------------
# Locating the task trees a tool call may have touched
# ---------------------------------------------------------------------------

def _task_root_above(start: Path) -> Path | None:
    """The `superRA/` beside or above `start`, never crossing a repository top."""
    home = Path.home()
    current = start
    while True:
        try:
            names = set(os.listdir(current))
        except OSError:
            names = set()
        if TASK_ROOT_DIRNAME in names and (current / TASK_ROOT_DIRNAME).is_dir():
            return current / TASK_ROOT_DIRNAME
        if ".git" in names or current == home or current.parent == current:
            return None
        current = current.parent


def task_roots(
    cwd: Path, tool_paths: Iterable[Path], command: str, dirs: Iterable[Path] = ()
) -> list[Path]:
    """Task roots to check: the session cwd's, the tool-supplied paths', those
    of `dirs`, and those of absolute paths the command names (an agent working
    in a sibling worktree addresses it by absolute path). The command is read
    only to learn where to look, never what changed.

    A root in a foreign checkout is dropped: detection leads to a reconcile, and
    a session must not rewrite task files in a checkout it was not pointed at.
    Membership is `_checkout_scope.is_foreign`, so every worktree of the
    session's own repository stays in reach.
    """
    starts: list[Path] = [cwd]
    starts.extend(p.parent for p in tool_paths)
    starts.extend(dirs)
    for match in list(_ABS_PATH_RE.finditer(command))[:_MAX_PATH_HINTS]:
        hinted = Path(match.group(1))
        while not hinted.exists() and hinted.parent != hinted:
            hinted = hinted.parent
        starts.append(hinted if hinted.is_dir() else hinted.parent)

    roots: list[Path] = []
    seen: set[Path] = set()
    for start in starts:
        try:
            root = _task_root_above(start.resolve())
        except OSError:
            continue
        if root is None or root in seen:
            continue
        seen.add(root)
        if not is_foreign(root, cwd):
            roots.append(root)
    return roots


# ---------------------------------------------------------------------------
# Baseline
# ---------------------------------------------------------------------------

def _tree_files(task_root: Path) -> list[str] | None:
    """Markdown, scripts, and `config.yaml` under the task root; None when the
    directory is too large to be a task tree."""
    found = [str(path) for path in config_paths(task_root) if path.is_file()]
    for parent, dirnames, filenames in os.walk(task_root):
        dirnames[:] = [d for d in dirnames if not d.startswith(".") and d not in SKIP_DIRS]
        for name in filenames:
            if os.path.splitext(name)[1].lower() in _TREE_SUFFIXES:
                found.append(os.path.join(parent, name))
        if len(found) > MAX_TREE_FILES:
            return None
    return found


def _scan_dir(root: str, suffixes: list[str] | None, recursive: bool = True,
              glob: str | None = None) -> list[str]:
    """Files under `root` (those with `suffixes`, or all), skipping hidden and
    scratch folders and never listing an online-only directory; empty when the
    directory holds more than MAX_DIR_FILES. `glob`, relative to `root`, keeps
    only its matches."""
    from _repro import glob_filters
    enter, keep = glob_filters(root, glob) if glob else (None, None)
    found: list[str] = []
    if path_online_only(root):
        return found
    for parent, dirnames, filenames in os.walk(root):
        dirnames[:] = (
            [d for d in dirnames
             if not d.startswith(".") and d not in SKIP_DIRS and d.lower() not in _SCRATCH_DIRS
             and (glob is None or enter(parent, d))
             and not path_online_only(os.path.join(parent, d))]
            if recursive else []
        )
        for name in filenames:
            if glob is not None and not keep(parent, name):
                continue
            if suffixes is None or os.path.splitext(name)[1].lower() in suffixes:
                found.append(os.path.join(parent, name))
        if len(found) > MAX_DIR_FILES:
            return []
    return found


def _content_hash(path: str, size: int) -> str | None:
    if size > HASH_MAX_BYTES:
        return None
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _load(state_path: Path) -> dict | None:
    try:
        loaded = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if (
        not isinstance(loaded, dict)
        or loaded.get("version") != BASELINE_VERSION
        or not isinstance(loaded.get("files"), dict)
        or not isinstance(loaded.get("extra"), list)
        or not isinstance(loaded.get("dirs"), list)
    ):
        return None
    return loaded


def _save(state_path: Path, payload: dict) -> None:
    """Atomic replace: a concurrent hook reads the old or the new baseline whole."""
    _self_ignore(state_path.parent.parent)
    state_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = state_path.with_name(f"{state_path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, state_path)


def _prune(baseline_dir: Path) -> None:
    cutoff = time.time() - BASELINE_MAX_AGE_SECONDS
    try:
        for entry in baseline_dir.iterdir():
            if entry.is_file() and entry.stat().st_mtime < cutoff:
                entry.unlink()
    except OSError:
        pass


def _baseline_path(task_root: Path, session_key: str) -> Path:
    return _state_dir(task_root.parent, task_root) / BASELINE_SUBDIR / f"{session_key}.json"


def session_was_here(task_root: Path, session_key: str) -> bool:
    """Whether an earlier hook call of this session left a baseline for this tree."""
    return _baseline_path(task_root.resolve(), session_key).exists()


def detect(
    task_root: Path,
    session_key: str,
    extra_files: Callable[[], list[str]],
    watch_dirs: Callable[[], list[list]] | None = None,
    created: set[str] | None = None,
    seed_only: bool = False,
) -> list[Path]:
    """Files under watch whose content changed since this session's baseline.

    The first call of a session seeds the baseline and reports nothing;
    `seed_only` leaves an existing baseline untouched.
    `extra_files` supplies the watched files outside the task root (reproduction
    deps); it is called only when no cached list exists or a `task.md` or
    `config.yaml` changed, since only those can alter the list. A file newly
    added to that list is seeded, not reported; a new file under the task root
    is reported.

    `watch_dirs` supplies `[directory, suffixes | None, glob?]` entries scanned
    on every call: a directory or glob dependency (`None`: every file, or every
    match of the glob relative to the directory; a new one counts as a change)
    or a code directory (script `suffixes`: only a *new* script counts).
    Entries are cached with `extra_files`. `created` collects the reported paths
    that did not exist in the previous baseline.
    """
    task_root = task_root.resolve()
    state_path = _baseline_path(task_root, session_key)
    baseline_dir = state_path.parent
    if seed_only and state_path.exists():
        return []
    tree = _tree_files(task_root)
    if tree is None:
        return []
    old = _load(state_path)
    seeding = old is None
    old_files: dict = {} if seeding else old["files"]

    files: dict[str, list] = {}
    changed: list[str] = []
    hashed_bytes = 0

    def visit(path: str, *, new_counts: bool, new_only: bool = False) -> None:
        try:
            info = os.stat(path)
        except OSError:
            return
        if not stat.S_ISREG(info.st_mode):
            return
        previous = old_files.get(path)
        if previous and previous[0] == info.st_size and previous[1] == info.st_mtime_ns:
            files[path] = previous
            return
        nonlocal hashed_bytes
        try:
            if hashed_bytes + info.st_size > HASH_BUDGET_BYTES or is_online_only(Path(path), info):
                digest = None  # compared by stat alone; an online-only file is never opened
            else:
                digest = _content_hash(path, info.st_size)
                hashed_bytes += info.st_size
        except OSError:
            return
        files[path] = [info.st_size, info.st_mtime_ns, digest]
        if seeding or (previous is None and not new_counts):
            return
        if new_only and previous is not None:
            return
        if previous is None or digest is None or previous[2] != digest:
            changed.append(path)
            if previous is None and created is not None:
                created.add(path)

    for path in tree:
        visit(path, new_counts=True)

    tree_set = set(tree)
    tree_prefix = str(task_root) + os.sep
    user_config = str(user_config_path())
    removed = [p for p in old_files if (p.startswith(tree_prefix) or p == user_config) and p not in tree_set]
    structure_moved = seeding or any(
        os.path.basename(path) in _STRUCTURE_NAMES for path in changed + removed
    )
    extra = sorted(set(extra_files())) if structure_moved else list(old["extra"])
    for path in extra:
        if path not in files:
            visit(path, new_counts=False)

    project_root = str(task_root.parent)
    old_dirs = {tuple(entry[:1] + entry[2:]) for entry in old["dirs"]} if not seeding else set()
    dirs = (
        sorted(watch_dirs() if watch_dirs else [], key=lambda entry: (entry[1] is not None, entry[0]))
        if structure_moved
        else list(old["dirs"])
    )
    for root, suffixes, *glob in dirs:  # declared directories first: they report edits, code dirs only new scripts
        # A directory newly declared this call is seeded, not reported.
        counts = (root, *glob) in old_dirs
        for path in _scan_dir(root, suffixes, recursive=suffixes is None or root != project_root,
                              glob=glob[0] if glob else None):
            if path not in files:
                visit(path, new_counts=counts, new_only=suffixes is not None)

    if seeding:
        _prune(baseline_dir)
    if seeding or files != old_files or extra != old["extra"] or dirs != old["dirs"]:
        _save(
            state_path,
            {"version": BASELINE_VERSION, "files": files, "extra": extra, "dirs": dirs},
        )
    return [Path(path) for path in changed]
