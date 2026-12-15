#!/usr/bin/env python3
"""Discovery helpers for syncing non-git data between git worktrees."""

from __future__ import annotations

import fnmatch
import stat
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "task-tree" / "scripts"))
from _online_only import is_online_only

# Well-known non-data names. A discovered gitignored entry whose basename
# matches one of these (exact name or glob) is excluded from managed
# entries unless it carries an explicit `# data-sync:symlink` annotation.
DEFAULT_DENYLIST: tuple[str, ...] = (
    ".venv",
    "venv",
    ".direnv",
    "node_modules",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".tox",
    ".nox",
    ".cache",
    ".ipynb_checkpoints",
    ".quarto",
    "dist",
    "build",
    "*.egg-info",
    ".DS_Store",
    ".env",
    ".envrc",
    ".worktrees",
    ".claude",
    ".codex",
)


def is_denylisted(basename: str) -> bool:
    """Return True when basename matches a well-known non-data name."""
    return any(fnmatch.fnmatch(basename, pattern) for pattern in DEFAULT_DENYLIST)


def _run_git(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )


def list_worktrees(cwd: Path) -> list[Path]:
    """List worktrees for the git repository containing cwd."""
    result = _run_git(["worktree", "list", "--porcelain"], cwd)
    if result.returncode != 0:
        stderr = (result.stderr or "").strip()
        raise RuntimeError(stderr or "Not inside a git worktree")

    worktrees: list[Path] = []
    for line in result.stdout.splitlines():
        if line.startswith("worktree "):
            worktrees.append(Path(line.split(" ", 1)[1]).resolve())

    if not worktrees:
        raise RuntimeError("Could not discover worktrees for this repository")

    return worktrees


def get_worktree_containing(cwd: Path, known: list[Path]) -> Path:
    """Return the worktree root that contains cwd, deepest match wins."""
    cwd_resolved = cwd.resolve()
    matches = [root for root in known if _contains(root, cwd_resolved)]
    if not matches:
        raise RuntimeError(
            f"Current directory is not inside any worktree of this repository: {cwd_resolved}"
        )
    return max(matches, key=lambda root: len(root.parts))


def resolve_endpoints(cwd: Path, to_path: str, from_path: str | None) -> tuple[Path, Path]:
    """Resolve and validate source/destination worktree endpoints."""
    known = list_worktrees(cwd)
    known_map = {path.resolve(): path.resolve() for path in known}

    resolved_to = Path(to_path).expanduser().resolve()
    if resolved_to not in known_map:
        raise ValueError(f"--to must be an existing git worktree in this repository: {resolved_to}")

    if from_path:
        resolved_from = Path(from_path).expanduser().resolve()
        if resolved_from not in known_map:
            raise ValueError(f"--from must be an existing git worktree in this repository: {resolved_from}")
    else:
        resolved_from = get_worktree_containing(cwd, known)

    if resolved_from == resolved_to:
        raise ValueError("--from and --to must be different worktrees")

    return resolved_from, resolved_to


def normalize_annotation_pattern(pattern: str) -> str:
    """Normalize .gitignore annotation patterns to a concrete repo path."""
    normalized = pattern.strip().rstrip("/")
    if "/**" in normalized:
        normalized = normalized.split("/**")[0]
    elif "/*" in normalized:
        normalized = normalized.split("/*")[0]
    return normalized


def parse_data_sync_annotations(repo_root: Path) -> set[str]:
    """Parse annotation roots from .gitignore.

    Supported tags:
    - # data-sync:symlink (preferred)
    - # worktree:symlink (legacy)
    """
    symlink_paths: set[str] = set()
    gitignore_path = repo_root / ".gitignore"
    if not gitignore_path.exists():
        return symlink_paths

    for line in gitignore_path.read_text().splitlines():
        if "# data-sync:symlink" not in line and "# worktree:symlink" not in line:
            continue

        pattern = line.split("#", 1)[0].strip()
        if not pattern:
            continue

        normalized = normalize_annotation_pattern(pattern)
        if normalized:
            symlink_paths.add(normalized)

    return symlink_paths


def get_gitignored_paths(repo_root: Path) -> list[tuple[Path, bool]]:
    """Get ignored paths from git with directory hints."""
    result = _run_git(
        ["ls-files", "--others", "--ignored", "--exclude-standard", "--directory"],
        repo_root,
    )
    if result.returncode != 0 or not result.stdout.strip():
        return []

    paths: list[tuple[Path, bool]] = []
    for line in result.stdout.strip().splitlines():
        is_dir = line.endswith("/")
        paths.append((Path(line.rstrip("/")), is_dir))
    return paths


def _is_under(base: str, maybe_child: str) -> bool:
    return maybe_child == base or maybe_child.startswith(base + "/")


def _is_symlink_only(path: str, shared_roots: set[str]) -> bool:
    return any(_is_under(root, path) for root in shared_roots)


def _tracked_symlink_paths(repo_root: Path) -> list[str]:
    """Return repo-relative paths that are tracked symlinks."""
    result = _run_git(["ls-files", "-s"], repo_root)
    if result.returncode != 0:
        return []

    paths: list[str] = []
    for line in result.stdout.splitlines():
        if "\t" not in line:
            continue
        meta, rel_path = line.split("\t", 1)
        mode = meta.split(" ", 1)[0]
        if mode == "120000":
            paths.append(rel_path)
    return paths


def _contains(ancestor: Path, target: Path) -> bool:
    try:
        target.relative_to(ancestor)
        return True
    except ValueError:
        return False


def _parent_obstacle(path: Path, checked: set[Path]):
    """Inspect ancestors outside-in, never stat through an unchecked link."""
    pending = []
    for parent in path.parents:
        if parent in checked:
            break
        pending.append(parent)
    for parent in reversed(pending):
        try:
            info = parent.lstat()
        except FileNotFoundError:
            break
        if stat.S_ISLNK(info.st_mode):
            return parent, "linked"
        if is_online_only(parent, info):
            return parent, "online-only"
        checked.add(parent)
    return None


def parent_problem(path: Path, checked: set[Path]) -> str | None:
    """A managed root may be a link, but writes must never cross one."""
    try:
        obstacle = _parent_obstacle(path, checked)
    except OSError as error:
        return str(error)
    if obstacle:
        parent, kind = obstacle
        return f"{kind} parent folder {parent}"
    return None


def _managed_source(path: Path, checked: set[Path], *, promote=False):
    """Expand links one hop at a time, checking the entire target prefix before each lookup."""
    root = path
    seen = set()
    while path not in seen and len(seen) < 40:
        seen.add(path)
        obstacle = _parent_obstacle(path, checked)
        if obstacle:
            link, kind = obstacle
            if kind != "linked":
                return root, path, "blocked", f"{kind} parent folder {link}"
            if promote and link in root.parents:
                root = path = link  # An ignored child of a linked folder manages the whole folder.
        else:
            info = path.lstat()
            if not stat.S_ISLNK(info.st_mode):
                if stat.S_ISDIR(info.st_mode):
                    kind = "directory"
                elif stat.S_ISREG(info.st_mode):
                    kind = "file"
                else:
                    return None
                return root, path.resolve(), kind, None
            link = path
        path = link.parent / link.readlink() / path.relative_to(link)
    return root, path, "blocked", f"link cycle or too many links at {root}"


def discover_managed_entries(source_worktree: Path, dest_worktree: Path | None = None) -> list[dict]:
    """Discover managed non-git entries from source worktree state.

    When `dest_worktree` is provided, entries whose resolved source path
    contains it are skipped to avoid creating a self-referential link or
    recursive copy when the destination worktree is nested inside a
    gitignored directory of the source (e.g., `/repo/.worktrees/foo`
    seeded from `/repo` where `.worktrees/` is gitignored).
    """
    source_worktree = source_worktree.resolve()
    shared_roots = parse_data_sync_annotations(source_worktree)
    by_path: dict[str, dict] = {}
    priority: dict[str, int] = {}
    dest_resolved = dest_worktree.resolve() if dest_worktree is not None else None

    checked = set()

    def add_entry(rel_path: str, origin_priority: int, *, promote=False):
        if not rel_path or Path(rel_path).is_absolute() or ".." in Path(rel_path).parts:
            return
        try:
            result = _managed_source(source_worktree / rel_path, checked, promote=promote)
        except (FileNotFoundError, NotADirectoryError):
            return
        except OSError as error:
            result = source_worktree / rel_path, source_worktree / rel_path, "blocked", str(error)
        if result is None:
            return
        root, source, kind, reason = result
        path = str(root.relative_to(source_worktree))
        if origin_priority == 20 and not reason and (_contains(source_worktree, source) or not root.is_symlink()):
            return  # Git checks out tracked internal links itself.
        if dest_resolved is not None and _contains(source, dest_resolved):
            return
        if priority.get(path, 0) > origin_priority:
            return
        by_path[path] = {
            "path": path,
            "source": str(source),
            "entry_kind": kind,
            "symlink_only": _is_symlink_only(path, shared_roots),
            **({"blocked_reason": reason} if reason else {}),
        }
        priority[path] = origin_priority
        return path if kind == "directory" else None

    ignored_candidates = sorted(
        get_gitignored_paths(source_worktree),
        key=lambda x: (len(x[0].parts), 0 if x[1] else 1, str(x[0])),
    )
    ignored_dir_roots: list[str] = []
    tracked_symlinks = set(_tracked_symlink_paths(source_worktree))

    for rel_path, is_dir_hint in ignored_candidates:
        rel_str = str(rel_path)
        if any(_is_under(root, rel_str) for root in ignored_dir_roots):
            continue
        if rel_str not in shared_roots and is_denylisted(rel_path.name):
            if is_dir_hint:
                ignored_dir_roots.append(rel_str)
            continue
        folder = add_entry(rel_str, 30, promote=True)
        if folder:
            ignored_dir_roots.append(folder)

    for rel_path in tracked_symlinks:
        add_entry(rel_path, 20)

    for item in source_worktree.iterdir():
        if item.name != ".git" and item.is_symlink() and item.name not in tracked_symlinks:
            add_entry(item.name, 10)

    for root in sorted(shared_roots):
        add_entry(root, 40)

    return [by_path[path] for path in sorted(by_path)]
