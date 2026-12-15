#!/usr/bin/env python3
"""Sync non-git data between existing git worktrees."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Literal

from worktree_data_discovery import (
    discover_managed_entries, is_online_only, parent_problem, resolve_endpoints,
)

Action = Literal["overwrite", "rename"]
Status = Literal["new", "modified", "unchanged", "blocked"]
SeedSyncMode = Literal["auto", "force-symlink", "force-cow"]


@dataclass
class FileChange:
    """Represents a file delta from source to destination worktree."""

    status: Status
    source_path: str
    destination_path: str
    target_path: str
    relative_path: str
    directory: str
    size_source: int | None
    size_destination: int | None
    mtime_source: float | None
    mtime_destination: float | None
    reason: str | None = None

    def to_dict(self) -> dict:
        row = asdict(self)
        if self.reason is None:
            del row["reason"]
        return row


@dataclass
class SeedSummary:
    copied: int = 0
    symlinked: int = 0
    skipped_existing: int = 0
    errors: int = 0
    failures: list[tuple[str, str]] = field(default_factory=list)

    def record_failure(self, path: str, reason: str) -> None:
        """Record one failed path with its reason and bump the error count."""
        self.failures.append((str(path), reason))
        self.errors += 1


def _metadata(path: Path) -> os.stat_result | None:
    try:
        return path.lstat()
    except FileNotFoundError:
        return None


def _kind(path: Path, info: os.stat_result | None) -> str:
    if info is None:
        return "missing"
    if stat.S_ISLNK(info.st_mode):
        return "symlink"
    if is_online_only(path, info):
        return "online"
    if stat.S_ISDIR(info.st_mode):
        return "directory"
    return "file" if stat.S_ISREG(info.st_mode) else "other"


def file_hash(path: Path, chunk_size: int = 65536) -> str:
    """Compute MD5 hash for content comparison."""
    hasher = hashlib.md5()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(chunk_size), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def compare_files(source_file: Path, destination_file: Path, use_hash: bool = False) -> bool:
    """Only two local files can be verified as equivalent."""
    row = diff_file(source_file, destination_file, "", "", include_unmodified=True, use_hash=use_hash)
    return bool(row and row.status == "unchanged")


def cow_copy_file(source_file: Path, destination_file: Path, dry_run: bool = False) -> bool:
    """Publish only a complete copy, keeping any existing destination intact on failure."""
    if dry_run:
        return True
    try:
        destination_file.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=destination_file.parent) as staging:
            copy = Path(staging) / destination_file.name
            try:
                subprocess.run(["cp", "-c", str(source_file), str(copy)], check=True, capture_output=True)
            except (subprocess.CalledProcessError, FileNotFoundError):
                shutil.copy2(source_file, copy)
            os.replace(copy, destination_file)
        return True
    except OSError:
        return False


def _progress(message: str) -> None:
    """Write a progress message to stderr."""
    print(message, file=sys.stderr, flush=True)


@dataclass
class RootPreflight:
    """Keep the metadata decisions so mixed roots need no second scan."""

    file_count: int = 0
    total_size: int = 0
    online_files: int = 0
    children: dict[Path, dict[str, str]] = field(default_factory=dict)
    contaminated_dirs: set[Path] = field(default_factory=set)
    subtree_file_count: dict[Path, int] = field(default_factory=dict)
    subtree_symlink_count: dict[Path, int] = field(default_factory=dict)


def preflight_root(source_dir: Path) -> RootPreflight:
    """Inspect local directories once, then roll counts and clone exclusions up the tree."""
    plan = RootPreflight()
    pending = [source_dir]
    while pending:
        folder = pending.pop()
        children = plan.children[folder] = {}
        plan.subtree_file_count[folder] = plan.subtree_symlink_count[folder] = 0
        with os.scandir(folder) as entries:
            for entry in entries:
                if entry.name == ".git":
                    plan.contaminated_dirs.add(folder)
                    continue
                path = folder / entry.name
                info = entry.stat(follow_symlinks=False)
                kind = children[entry.name] = _kind(path, info)
                if kind == "directory":
                    pending.append(path)
                elif kind == "symlink":
                    plan.subtree_symlink_count[folder] += 1
                elif kind in ("online", "other"):
                    plan.contaminated_dirs.add(folder)
                if stat.S_ISREG(info.st_mode):
                    plan.subtree_file_count[folder] += 1
                    plan.total_size += info.st_size
                    plan.online_files += kind == "online"

    for folder in reversed(plan.children):
        if folder != source_dir:
            plan.subtree_file_count[folder.parent] += plan.subtree_file_count[folder]
            plan.subtree_symlink_count[folder.parent] += plan.subtree_symlink_count[folder]
            if folder in plan.contaminated_dirs:
                plan.contaminated_dirs.add(folder.parent)
    plan.file_count = plan.subtree_file_count[source_dir]
    return plan


def _link(source: Path, destination: Path, summary: SeedSummary, dry_run: bool, *, verbatim=False):
    """Preserve an existing link verbatim or link to a resolved managed source."""
    if not dry_run:
        try:
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.symlink_to(os.readlink(source) if verbatim else source.resolve())
        except OSError as error:
            summary.record_failure(source, f"symlink failed: {error}")
            return
    summary.symlinked += 1


def _batch_copy(
    files: list[Path],
    destination_dir: Path,
    summary: SeedSummary,
    dry_run: bool = False,
    chunk_size: int = 200,
) -> None:
    """Copy many loose files with few `cp -c` invocations, falling back per-file on failure."""
    if not files:
        return
    if dry_run:
        summary.copied += len(files)
        return

    destination_dir.mkdir(parents=True, exist_ok=True)
    for start in range(0, len(files), chunk_size):
        chunk = files[start : start + chunk_size]
        try:
            subprocess.run(
                ["cp", "-c", *[str(f) for f in chunk], str(destination_dir)],
                check=True,
                capture_output=True,
            )
            summary.copied += len(chunk)
        except (subprocess.CalledProcessError, FileNotFoundError):
            for source_file in chunk:
                if cow_copy_file(source_file, destination_dir / source_file.name):
                    summary.copied += 1
                else:
                    summary.record_failure(source_file, "copy failed")


def _clone_tree(
    source_dir: Path,
    destination_dir: Path,
    preflight: RootPreflight,
    summary: SeedSummary,
    dry_run: bool = False,
) -> None:
    """Clone a whole clean subtree with one `cp -c -R -p`, falling back to shutil.copytree."""
    copied = preflight.subtree_file_count.get(source_dir, 0)
    symlinked = preflight.subtree_symlink_count.get(source_dir, 0)

    if dry_run:
        summary.copied += copied
        summary.symlinked += symlinked
        return

    destination_dir.parent.mkdir(parents=True, exist_ok=True)
    try:
        subprocess.run(
            ["cp", "-c", "-R", "-p", str(source_dir), str(destination_dir)],
            check=True,
            capture_output=True,
        )
    except (subprocess.CalledProcessError, FileNotFoundError):
        try:
            shutil.copytree(source_dir, destination_dir, symlinks=True)
        except (OSError, shutil.Error) as error:
            summary.record_failure(source_dir, f"clone failed: {error}")
            return
    summary.copied += copied
    summary.symlinked += symlinked


def seed_copy_root(
    source_dir: Path, destination_dir: Path, label: str, summary: SeedSummary,
    dry_run: bool, verbose: bool, exists: bool,
) -> None:
    """Clone clean subtrees and merge other directories without replacing existing entries."""
    plan = preflight_root(source_dir)
    mostly_online = 2 * plan.online_files > plan.file_count
    if verbose:
        _progress(f"    ({plan.file_count} files, {format_size(plan.total_size)})")
        if mostly_online:
            _progress(
                f"    Note: '{label}' is mostly cloud-only "
                f"({plan.online_files}/{plan.file_count} files); consider annotating "
                f"'{label}/  # data-sync:symlink' in .gitignore"
            )

    folders = [(source_dir, destination_dir, exists)]
    while folders:
        folder, dest, exists = folders.pop()
        if not exists and not mostly_online and folder not in plan.contaminated_dirs:
            _clone_tree(folder, dest, plan, summary, dry_run=dry_run)
            continue
        if not dry_run:
            dest.mkdir(parents=True, exist_ok=True)
        pending = []
        for name, kind in plan.children[folder].items():
            source, target = folder / name, dest / name
            existing = _metadata(target) if exists else None
            if kind == "directory" and _kind(target, existing) in ("missing", "directory"):
                folders.append((source, target, existing is not None))
            elif existing is not None:
                summary.skipped_existing += 1
            elif kind in ("symlink", "online"):
                _link(source, target, summary, dry_run, verbatim=kind == "symlink")
            elif kind == "file":
                pending.append(source)
        _batch_copy(pending, dest, summary, dry_run=dry_run)


def run_seed(
    entries: list[dict],
    destination_root: Path,
    dry_run: bool = False,
    seed_sync_mode: SeedSyncMode = "auto",
    verbose: bool = True,
) -> SeedSummary:
    """Materialize missing managed files into destination worktree."""
    summary = SeedSummary()
    total = len(entries)
    checked = set()

    for idx, entry in enumerate(entries, 1):
        source_path = Path(entry["source"])
        destination_path = destination_root / entry["path"]
        if verbose:
            _progress(f"  Seeding [{idx}/{total}] {entry['path']} ...")

        link = seed_sync_mode == "force-symlink" or (
            seed_sync_mode == "auto" and entry.get("symlink_only", False))
        try:
            problem = (entry.get("blocked_reason") or parent_problem(source_path, checked)
                       or parent_problem(destination_path, checked))
            if problem:
                summary.record_failure(source_path, problem)
                continue
            source_kind = _kind(source_path, _metadata(source_path))
            destination_kind = _kind(destination_path, _metadata(destination_path))
            if destination_kind != "missing" and (link or source_kind != "directory" or destination_kind != "directory"):
                summary.skipped_existing += 1
            elif source_kind == "missing":
                summary.record_failure(source_path, "source missing")
            elif link or source_kind in ("online", "symlink"):
                _link(source_path, destination_path, summary, dry_run)
            elif source_kind == "directory":
                seed_copy_root(source_path, destination_path, entry["path"], summary, dry_run, verbose,
                               exists=destination_kind == "directory")
            elif source_kind == "file" and cow_copy_file(source_path, destination_path, dry_run=dry_run):
                summary.copied += 1
            else:
                summary.record_failure(source_path, "copy failed")
        except OSError as error:
            summary.record_failure(error.filename or source_path, str(error))

    return summary


def _pairs(source: Path, destination: Path, *, recurse: bool, checked: set[Path], explicit=False):
    """Stop at the first unavailable folder on either side, before inspecting its children."""
    problem = parent_problem(source, checked) or parent_problem(destination, checked)
    if problem:
        yield source, destination, None, None, problem
        return
    pending = [(source, destination)]
    while pending:
        src, dst = pending.pop()
        try:
            left, right = _metadata(src), _metadata(dst)
            source_kind, target_kind = _kind(src, left), _kind(dst, right)
            if source_kind == "symlink" and src != source:
                continue
            if target_kind == "symlink" and not explicit:
                continue
            if source_kind == "online" or target_kind == "online":
                reason = "online-only source" if source_kind == "online" else "online-only destination"
            elif source_kind == "directory" and recurse and target_kind in ("directory", "missing"):
                pending.extend((child, dst / child.name) for child in src.iterdir() if child.name != ".git")
                continue
            elif source_kind not in ("file", "directory"):
                reason = "missing or unsupported source"
            elif source_kind == "directory" or target_kind not in ("file", "missing", "symlink"):
                reason = "file and directory conflict"
            else:
                reason = None
            yield src, dst, left, right, reason
        except OSError as error:
            yield src, dst, None, None, str(error)


def _diff(source, destination, directory, include_unmodified, use_hash, *, recurse, checked=None):
    checked = set() if checked is None else checked
    for src, dst, left, right, reason in _pairs(source, destination, recurse=recurse, checked=checked):
        if reason:
            status = "blocked"
        elif right is None:
            status = "new"
        elif left.st_size != right.st_size:
            status = "modified"
        else:
            same = (file_hash(src) == file_hash(dst) if use_hash
                    else abs(left.st_mtime - right.st_mtime) <= 1)
            if same and not include_unmodified:
                continue
            status = "unchanged" if same else "modified"
        yield FileChange(
            status=status, source_path=str(src), destination_path=str(dst), target_path=str(dst),
            relative_path=str(src.relative_to(source)) if src != source else "", directory=directory,
            size_source=left.st_size if left else None, size_destination=right.st_size if right else None,
            mtime_source=left.st_mtime if left else None, mtime_destination=right.st_mtime if right else None,
            reason=reason,
        )


def diff_file(
    source_file: Path, destination_file: Path, rel_path: str, dir_name: str,
    include_unmodified: bool = False, use_hash: bool = False,
) -> FileChange | None:
    row = next(_diff(source_file, destination_file, dir_name, include_unmodified, use_hash, recurse=False), None)
    if row:
        row.relative_path = rel_path
    return row


def diff_directory(
    source_dir: Path, destination_dir: Path, dir_name: str,
    include_unmodified: bool = False, use_hash: bool = False,
) -> list[FileChange]:
    return list(_diff(source_dir, destination_dir, dir_name, include_unmodified, use_hash, recurse=True))


def collect_changes(
    entries: list[dict],
    destination_root: Path,
    include_unmodified: bool = False,
    use_hash: bool = False,
    verbose: bool = True,
) -> list[FileChange]:
    """Collect source->destination change records for managed entries."""
    all_changes: list[FileChange] = []
    diffable = [e for e in entries if not e.get("symlink_only", False)]
    checked = set()
    total = len(diffable)

    for idx, entry in enumerate(diffable, 1):
        entry_path = entry["path"]

        if verbose:
            _progress(f"  Scanning [{idx}/{total}] {entry_path} ...")
        source_path = Path(entry["source"])
        destination_item = destination_root / entry_path
        if entry.get("blocked_reason"):
            all_changes.append(FileChange("blocked", str(source_path), str(destination_item),
                                          str(destination_item), "", entry_path, None, None, None, None,
                                          entry["blocked_reason"]))
            continue
        all_changes.extend(_diff(source_path, destination_item, entry_path, include_unmodified, use_hash,
                                 recurse=entry.get("entry_kind", "directory") == "directory", checked=checked))

    return sorted(all_changes, key=lambda c: (c.directory, c.relative_path, c.source_path))


def summarize_changes(changes: list[FileChange]) -> dict[str, int]:
    """Return summary counts by status."""
    counts = {"new": 0, "modified": 0, "unchanged": 0}
    for row in changes:
        counts[row.status] = counts.get(row.status, 0) + 1
    return counts


def format_size(size: int | None) -> str:
    """Format bytes for display."""
    if size is None:
        return "n/a"

    value = float(size)
    for unit in ["B", "KB", "MB", "GB"]:
        if value < 1024:
            return f"{value:.1f}{unit}"
        value /= 1024
    return f"{value:.1f}TB"


def _is_within(base: Path, candidate: Path) -> bool:
    try:
        candidate.relative_to(base)
        return True
    except ValueError:
        return False


def _normalize_user_relative_path(path_text: str) -> Path:
    candidate = Path(path_text)
    if candidate.is_absolute():
        raise ValueError(f"Path must be relative: {path_text}")
    if any(part == ".." for part in candidate.parts):
        raise ValueError(f"Parent directory traversal is not allowed: {path_text}")

    normalized = Path(os.path.normpath(str(candidate)))
    if normalized == Path(".") or str(normalized) == "":
        raise ValueError("Path must not be empty")
    if normalized.is_absolute() or any(part == ".." for part in normalized.parts):
        raise ValueError(f"Path must stay within worktree roots: {path_text}")
    return normalized


def _safe_join_under(base: Path, relative: Path) -> Path:
    base_abs = Path(os.path.abspath(base))
    joined = Path(os.path.abspath(base_abs / relative))
    if not _is_within(base_abs, joined):
        raise ValueError(f"Resolved path escapes base root: {joined}")
    return joined


def _allowed_source_roots(entries: list[dict]) -> list[Path]:
    roots: list[Path] = []
    for entry in entries:
        if entry.get("symlink_only", False) or entry.get("blocked_reason"):
            continue
        roots.append(Path(entry["source"]))  # already resolved by discovery
    return roots


def _validate_source_path(source_path: Path, allowed_roots: list[Path] | None) -> None:
    if allowed_roots is None:
        return

    resolved_source = Path(os.path.abspath(source_path))  # linked parents are refused before this check
    if not any(_is_within(root, resolved_source) for root in allowed_roots):
        raise ValueError(f"Source path is outside managed roots: {resolved_source}")


def _build_target_path_from_change(change: dict, destination_root: Path | None) -> Path:
    if destination_root is None:
        target_path = change.get("target_path") or change.get("destination_path")
        if not target_path:
            raise ValueError("Each change record must include target_path or destination_path")
        return Path(target_path)

    directory = change.get("directory")
    if not directory:
        raise ValueError("Each change record must include directory when --to is provided")

    rel_target = _normalize_user_relative_path(str(directory))
    relative_path = change.get("relative_path")
    if relative_path:
        rel_target = rel_target / _normalize_user_relative_path(str(relative_path))

    return _safe_join_under(destination_root, rel_target)


def rename_path(path: Path, suffix: str) -> Path:
    """Add suffix before extension."""
    return path.with_name(f"{path.stem}{suffix}{path.suffix}")


def _apply(source, target, action, suffix, dry_run, verbose, checked, *, recurse=False):
    """Check both paths again when applying saved selections, including a rename destination."""
    for src, dst, left, right, reason in _pairs(source, target, recurse=recurse, checked=checked, explicit=True):
        if not reason and action == "rename":
            dst = rename_path(dst, suffix)
            right = _metadata(dst)
            if _kind(dst, right) not in ("missing", "file"):
                reason = "unavailable rename destination"
        if not reason and right is not None:
            if stat.S_ISLNK(right.st_mode):
                reason = "linked destination"
            elif os.path.samestat(left, right):
                reason = "source and destination are the same file"
        if reason:
            yield f"{src}: {reason}"
            continue
        if verbose:
            print(f"  {action.upper()}: {src} -> {dst}")
        try:
            yield None if cow_copy_file(src, dst, dry_run=dry_run) else f"{src}: copy failed"
        except OSError as error:
            yield f"{src}: {error}"


def process_file(
    source_file: Path, target_file: Path, action: Action, suffix: str,
    dry_run: bool = False, verbose: bool = True,
) -> bool:
    failures = [err for err in _apply(source_file, target_file, action, suffix, dry_run, verbose, set()) if err]
    _report_blocked(failures)
    return not failures


def _report_blocked(paths: list[str]) -> None:
    if not paths:
        return
    print(f"Blocked {len(paths)} path(s). Resolve these before syncing.", file=sys.stderr)
    for path in paths[:10]:
        print(f"  {path}", file=sys.stderr)
    if len(paths) > 10:
        print(f"  ... and {len(paths) - 10} more. Use --mode diff --json for the list.", file=sys.stderr)


def process_changes(
    changes: list[dict],
    action: Action,
    suffix: str,
    destination_root: Path | None = None,
    allowed_source_roots: list[Path] | None = None,
    status_filter: set[str] | None = None,
    dry_run: bool = False,
    verbose: bool = True,
) -> tuple[int, int]:
    """Apply overwrite/rename actions from JSON-like change records."""
    success = 0
    failure = 0

    checked = set()
    blocked = []
    filtered = changes
    if status_filter:
        filtered = [change for change in filtered if change.get("status") in status_filter]

    total = len(filtered)
    for idx, change in enumerate(filtered, 1):
        source_path_value = change.get("source_path")
        if not source_path_value:
            raise ValueError("Each change record must include source_path")

        if change.get("status") == "blocked":
            blocked.append(f"{source_path_value}: {change.get('reason', 'blocked by diff')}")
            failure += 1
            continue

        if verbose and total > 1:
            display = change.get("directory", "")
            rel = change.get("relative_path")
            if rel:
                display = f"{display}/{rel}"
            _progress(f"  Applying [{idx}/{total}] {display} ...")

        source_path = Path(source_path_value)
        problem = parent_problem(source_path, checked)
        if problem:
            blocked.append(f"{source_path}: {problem}")
            failure += 1
            continue
        _validate_source_path(source_path, allowed_source_roots)
        target_path = _build_target_path_from_change(change, destination_root)
        for error in _apply(source_path, target_path, action, suffix, dry_run, verbose, checked):
            if error:
                blocked.append(error)
                failure += 1
            else:
                success += 1

    _report_blocked(blocked)
    return success, failure


def process_from_json(
    json_path: Path,
    action: Action,
    suffix: str,
    source_root: Path | None = None,
    destination_root: Path | None = None,
    entries: list[dict] | None = None,
    status_filter: set[str] | None = None,
    dry_run: bool = False,
    verbose: bool = True,
) -> tuple[int, int]:
    """Process actions from diff JSON output."""
    with open(json_path, encoding="utf-8") as handle:
        data = json.load(handle)

    if source_root is not None and data.get("from_worktree"):
        json_source = Path(data["from_worktree"]).resolve(strict=False)
        if json_source != source_root.resolve(strict=False):
            raise ValueError(
                f"JSON from_worktree does not match --from endpoint: {json_source} != {source_root}"
            )

    if destination_root is not None and data.get("to_worktree"):
        json_destination = Path(data["to_worktree"]).resolve(strict=False)
        if json_destination != destination_root.resolve(strict=False):
            raise ValueError(
                f"JSON to_worktree does not match --to endpoint: {json_destination} != {destination_root}"
            )

    changes = data.get("changes", [])
    allowed_roots = _allowed_source_roots(entries) if entries else None
    return process_changes(
        changes,
        action,
        suffix,
        destination_root=destination_root,
        allowed_source_roots=allowed_roots,
        status_filter=status_filter,
        dry_run=dry_run,
        verbose=verbose,
    )


def _find_entry_for_relative_path(entries: list[dict], rel_path: Path) -> dict | None:
    candidates = sorted(
        [entry for entry in entries if not entry.get("symlink_only", False)],
        key=lambda entry: len(Path(entry["path"]).parts),
        reverse=True,
    )
    for entry in candidates:
        base = Path(entry["path"])
        if rel_path == base or base in rel_path.parents:
            return entry
    return None


def process_files(
    entries: list[dict],
    destination_root: Path,
    files: list[str],
    action: Action,
    suffix: str,
    dry_run: bool = False,
    verbose: bool = True,
) -> tuple[int, int]:
    """Apply actions for explicit relative paths from source worktree."""
    success = 0
    failure = 0

    checked = set()
    blocked = []
    for file_arg in files:
        try:
            rel_path = _normalize_user_relative_path(file_arg)
        except ValueError as error:
            if verbose:
                print(f"  SKIP: {error}", file=sys.stderr)
            failure += 1
            continue

        entry = _find_entry_for_relative_path(entries, rel_path)
        if not entry:
            if verbose:
                print(f"  SKIP: not in managed entries: {file_arg}", file=sys.stderr)
            failure += 1
            continue

        if entry.get("blocked_reason"):
            blocked.append(f"{file_arg}: {entry['blocked_reason']}")
            failure += 1
            continue
        entry_rel = Path(entry["path"])
        source_base = Path(entry["source"])
        try:
            rel_inside_entry = rel_path.relative_to(entry_rel) if rel_path != entry_rel else Path(".")
        except ValueError:
            if verbose:
                print(f"  SKIP: file is outside managed entry: {file_arg}", file=sys.stderr)
            failure += 1
            continue

        try:
            source_target = source_base if rel_inside_entry == Path(".") else _safe_join_under(source_base, rel_inside_entry)
            target_file = _safe_join_under(destination_root, rel_path)
        except ValueError as error:
            if verbose:
                print(f"  SKIP: {error}", file=sys.stderr)
            failure += 1
            continue

        for error in _apply(source_target, target_file, action, suffix, dry_run, verbose, checked, recurse=True):
            if error:
                blocked.append(error)
                failure += 1
            else:
                success += 1

    _report_blocked(blocked)
    return success, failure


def interactive_mode(
    json_path: Path,
    suffix: str,
    source_root: Path | None = None,
    destination_root: Path | None = None,
    entries: list[dict] | None = None,
    dry_run: bool = False,
) -> None:
    """Interactive apply mode from diff JSON output."""
    with open(json_path, encoding="utf-8") as handle:
        data = json.load(handle)

    if source_root is not None and data.get("from_worktree"):
        json_source = Path(data["from_worktree"]).resolve(strict=False)
        if json_source != source_root.resolve(strict=False):
            raise ValueError(
                f"JSON from_worktree does not match --from endpoint: {json_source} != {source_root}"
            )

    if destination_root is not None and data.get("to_worktree"):
        json_destination = Path(data["to_worktree"]).resolve(strict=False)
        if json_destination != destination_root.resolve(strict=False):
            raise ValueError(
                f"JSON to_worktree does not match --to endpoint: {json_destination} != {destination_root}"
            )

    _report_blocked([f"{row['source_path']}: {row['reason']}" for row in data.get("changes", [])
                     if row.get("status") == "blocked"])
    changes = [change for change in data.get("changes", []) if change.get("status") in ("new", "modified")]
    if not changes:
        print("No new or modified files to process.")
        return

    print(f"Found {len(changes)} changed files.\n")
    print("Actions: [o]verwrite, [r]ename, [s]kip, [q]uit")
    print("         [O]verwrite all, [R]ename all, [S]kip all\n")

    batch_action: str | None = None

    for index, change in enumerate(changes, start=1):
        display_path = change.get("directory", "")
        if change.get("relative_path"):
            display_path = f"{display_path}/{change['relative_path']}"

        print(f"[{index}/{len(changes)}] {change.get('status', '').upper()}: {display_path}")

        if batch_action:
            action = batch_action
            print(f"  -> {action} (batch)")
        else:
            while True:
                choice = input("  Action [o/r/s/q/O/R/S]: ").strip()
                if choice == "O":
                    action = "overwrite"
                    batch_action = "overwrite"
                    break
                if choice == "R":
                    action = "rename"
                    batch_action = "rename"
                    break
                if choice == "S":
                    action = "skip"
                    batch_action = "skip"
                    break

                lowered = choice.lower()
                if lowered in ("o", "overwrite"):
                    action = "overwrite"
                    break
                if lowered in ("r", "rename"):
                    action = "rename"
                    break
                if lowered in ("s", "skip", ""):
                    action = "skip"
                    break
                if lowered == "q":
                    print("Quit.")
                    return
                print("  Invalid choice. Try again.")

        if action == "skip":
            continue

        process_changes([change], action, suffix, destination_root=destination_root,
                        allowed_source_roots=_allowed_source_roots(entries) if entries else None,
                        dry_run=dry_run, verbose=True)

    print("\nDone.")


def print_diff_report(source_root: Path, destination_root: Path, changes: list[FileChange]) -> None:
    """Print human-readable diff report."""
    summary = summarize_changes(changes)
    print(f"From: {source_root}")
    print(f"To:   {destination_root}\n")

    new_files = [change for change in changes if change.status == "new"]
    modified_files = [change for change in changes if change.status == "modified"]

    if new_files:
        print(f"NEW FILES ({len(new_files)}):")
        for change in new_files:
            display = change.directory if not change.relative_path else f"{change.directory}/{change.relative_path}"
            print(f"  + {display} ({format_size(change.size_source)})")
        print()

    if modified_files:
        print(f"MODIFIED FILES ({len(modified_files)}):")
        for change in modified_files:
            display = change.directory if not change.relative_path else f"{change.directory}/{change.relative_path}"
            size_info = f"{format_size(change.size_destination)} -> {format_size(change.size_source)}"
            print(f"  M {display} ({size_info})")
        print()

    _report_blocked([f"{row.source_path}: {row.reason}" for row in changes if row.status == "blocked"])
    if not new_files and not modified_files and "blocked" not in summary:
        print("No new or modified files found.")

    print(
        "Summary: "
        f"{summary['new']} new, {summary['modified']} modified, {summary['unchanged']} unchanged"
    )


def emit_seed_failures(summary: SeedSummary, limit: int = 20) -> None:
    """Print recorded seed failures to stderr, capped to the first `limit` entries."""
    if not summary.failures:
        return
    print(f"Seed encountered {len(summary.failures)} error(s):", file=sys.stderr)
    for path, reason in summary.failures[:limit]:
        print(f"  ERROR: {path}: {reason}", file=sys.stderr)
    if len(summary.failures) > limit:
        print(f"  ... and {len(summary.failures) - limit} more", file=sys.stderr)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Sync non-git data between existing git worktrees",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Seed missing managed files from main worktree into a target worktree
  python sync_worktree_data.py --to ../MyRepo-feature --mode seed

  # Diff from worktree A to worktree B
  python sync_worktree_data.py --from ../MyRepo-a --to ../MyRepo-b --mode diff --json

  # Apply overwrite actions from diff JSON
  python sync_worktree_data.py --to ../MyRepo-feature --mode apply --from-json changes.json --action overwrite
        """,
    )

    parser.add_argument("--from", dest="from_path", help="Source worktree path (default: worktree containing cwd)")
    parser.add_argument("--to", dest="to_path", required=True, help="Destination worktree path")
    parser.add_argument("--mode", choices=["seed", "diff", "apply"], required=True)
    parser.add_argument(
        "--seed-sync-mode",
        choices=["auto", "force-symlink", "force-cow"],
        default="auto",
        help="Seed-only materialization mode override (default: auto)",
    )

    parser.add_argument("--action", choices=["overwrite", "rename"], help="Action for apply mode")
    parser.add_argument("--from-json", type=Path, help="Path to diff JSON output")
    parser.add_argument("--files", nargs="+", help="Relative source paths to process (apply mode)")
    parser.add_argument("--status", nargs="+", choices=["new", "modified", "unchanged"], help="Filter statuses")
    parser.add_argument("--interactive", "-i", action="store_true", help="Interactive apply mode (requires --from-json)")

    parser.add_argument("--json", action="store_true", help="Output JSON (diff mode only)")
    parser.add_argument("--include-unmodified", action="store_true", help="Include unchanged files in diff output")
    parser.add_argument("--use-hash", action="store_true", help="Use content hash in diff (slower, more accurate)")

    parser.add_argument("--suffix", default="_synced", help="Suffix for rename action")
    parser.add_argument("--timestamp-suffix", action="store_true", help="Use timestamp suffix for rename action")
    parser.add_argument("--dry-run", "-n", action="store_true", help="Show actions without writing files")
    parser.add_argument("--quiet", "-q", action="store_true", help="Suppress verbose output")

    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()

    if args.mode != "diff" and args.json:
        parser.error("--json is only valid with --mode diff")

    if args.mode != "seed" and args.seed_sync_mode != "auto":
        parser.error("--seed-sync-mode is only valid with --mode seed")

    if args.mode == "seed" and (args.action or args.from_json or args.files or args.interactive):
        parser.error("--mode seed does not support apply options")

    if args.mode == "diff" and (args.action or args.from_json or args.files or args.interactive):
        parser.error("--mode diff does not support apply options")

    if args.mode == "apply":
        if args.interactive and not args.from_json:
            parser.error("--interactive requires --from-json")
        if args.interactive and args.action:
            parser.error("--interactive cannot be combined with --action")
        if not args.interactive and not args.action:
            parser.error("--mode apply requires --action unless --interactive is used")

    suffix = args.suffix
    if args.timestamp_suffix:
        suffix = f"_{datetime.now().strftime('%Y%m%d_%H%M%S')}"

    try:
        source_root, destination_root = resolve_endpoints(Path.cwd(), args.to_path, args.from_path)
    except (RuntimeError, ValueError) as error:
        print(f"Error: {error}", file=sys.stderr)
        sys.exit(1)

    entries = discover_managed_entries(source_root, dest_worktree=destination_root)

    verbose = not args.quiet

    if args.mode == "seed":
        summary = run_seed(
            entries,
            destination_root,
            dry_run=args.dry_run,
            seed_sync_mode=args.seed_sync_mode,
            verbose=verbose,
        )
        print(f"From: {source_root}")
        print(f"To:   {destination_root}")
        print(f"Seed mode: {args.seed_sync_mode}")
        print(
            "Seed summary: "
            f"copied={summary.copied}, symlinked={summary.symlinked}, "
            f"skipped_existing={summary.skipped_existing}, errors={summary.errors}"
        )
        if summary.failures:
            emit_seed_failures(summary)
            sys.exit(1)
        return

    if args.mode == "diff":
        changes = collect_changes(
            entries,
            destination_root,
            include_unmodified=args.include_unmodified,
            use_hash=args.use_hash,
            verbose=verbose,
        )
        if args.json:
            print(
                json.dumps(
                    {
                        "from_worktree": str(source_root),
                        "to_worktree": str(destination_root),
                        "discovered_entries": entries,
                        "changes": [change.to_dict() for change in changes],
                        "summary": summarize_changes(changes),
                    },
                    indent=2,
                )
            )
        else:
            print_diff_report(source_root, destination_root, changes)
        return

    if args.dry_run:
        print("DRY RUN - no changes will be written\n")

    status_filter = set(args.status) if args.status else None
    allowed_roots = _allowed_source_roots(entries)

    if args.interactive:
        interactive_mode(
            args.from_json,
            suffix,
            source_root=source_root,
            destination_root=destination_root,
            entries=entries,
            dry_run=args.dry_run,
        )
        return

    if args.from_json:
        success, failure = process_from_json(
            args.from_json,
            args.action,
            suffix,
            source_root=source_root,
            destination_root=destination_root,
            entries=entries,
            status_filter=status_filter,
            dry_run=args.dry_run,
            verbose=verbose,
        )
    elif args.files:
        success, failure = process_files(
            entries,
            destination_root,
            args.files,
            args.action,
            suffix,
            dry_run=args.dry_run,
            verbose=verbose,
        )
    else:
        changes = [
            change.to_dict()
            for change in collect_changes(
                entries,
                destination_root,
                include_unmodified=args.include_unmodified,
                use_hash=args.use_hash,
                verbose=verbose,
            )
        ]
        success, failure = process_changes(
            changes,
            args.action,
            suffix,
            destination_root=destination_root,
            allowed_source_roots=allowed_roots,
            status_filter=status_filter or {"new", "modified", "blocked"},
            dry_run=args.dry_run,
            verbose=verbose,
        )

    print(f"\nProcessed: {success} success, {failure} failed")
    if failure:
        sys.exit(1)


if __name__ == "__main__":
    main()
