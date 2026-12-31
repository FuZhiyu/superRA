"""Update frontmatter fields of an existing task."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from _approval import drop_leftover, forget
from _task_snapshot import preflight, print_edit_notes
from _task_dependencies import within
from _task_io import (
    collect_all_tasks,
    compute_status,
    iter_child_task_dirs,
    iter_task_markdown_files,
    parse_task,
    propagate_parent_status,
    resolve_path,
    strip_root_prefix,
    walk_tree,
    write_task,
)
from _task_status import APPROVERS, approval_blocked, blocking_findings, stronger_check
from _task_validate import OUTPUT_CAP

# Statuses with clear recursive semantics, allowed with --cascade.
_CASCADE_ALLOWED = ("approved", "not-started", "archived", "postponed")


_UNNAMED_NOTE = f"Who checked is not recorded. Add `--approved-by {'|'.join(reversed(APPROVERS))}`."


def _collect_descendant_leaves(task_dir: Path, task_root: Path) -> list[Path]:
    """Walk subdirectories of *task_dir* and return task.md paths for all descendant leaves."""
    root = walk_tree(task_dir)
    leaves: list[Path] = []

    def _walk(t) -> None:
        if t.is_leaf:
            task_md = t.dir_path / "task.md"
            # Skip the root node if it is the task_dir itself (handled separately)
            if task_md.exists():
                leaves.append(task_md)
        else:
            for child in t.children:
                _walk(child)

    # The root returned by walk_tree is task_dir itself.  We want its
    # descendant leaves, not the branch task itself.
    for child in root.children:
        _walk(child)
    return leaves


def _adds_check(task, approved_by: str | None) -> bool:
    """Whether *approved_by* is a stronger check than the task has. A weaker one never replaces it."""
    return stronger_check(task.checked_by, approved_by or "") != task.checked_by


def _refuse_blocked(tasks: list) -> None:
    """Exit when one of the *tasks* about to be approved has an open blocking finding."""
    blocked = [task for task in tasks if approval_blocked("approved", task.review_notes)]
    if not blocked:
        return
    print("Error: not approved, because a blocking review finding is open:", file=sys.stderr)
    for task in blocked[:OUTPUT_CAP]:
        print(f"  {task.path or '(root)'}: {blocking_findings(task.review_notes)[0][:200]}", file=sys.stderr)
    if len(blocked) > OUTPUT_CAP:
        print(f"  and {len(blocked) - OUTPUT_CAP} more task(s)", file=sys.stderr)
    sys.exit(1)


def update_task(
    task_root: Path,
    task_path: str,
    status: str | None = None,
    cascade: bool = False,
    title: str | None = None,
    approved_by: str | None = None,
) -> None:
    # Single containment + prefix-tolerance enforcement point for this mutator,
    # regardless of entry surface (packaged CLI or direct script). resolve_path
    # rejects ``../`` escapes and strips a redundant leading task-root segment;
    # canonicalize task_path so downstream joins (propagate_parent_status) agree.
    try:
        task_dir = resolve_path(task_root, task_path)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)
    task_path = strip_root_prefix(task_root, task_path)
    task_md = task_dir / "task.md"
    if not task_md.exists():
        print(f"Error: task not found: {task_md}", file=sys.stderr)
        sys.exit(1)

    task = parse_task(task_md)

    # --- Cascade validation --------------------------------------------------
    is_branch = bool(iter_child_task_dirs(task_dir))

    if cascade and status is None:
        print("Error: --cascade requires --status.", file=sys.stderr)
        sys.exit(1)

    if cascade and not is_branch:
        print("Warning: --cascade ignored; this is a leaf task.", file=sys.stderr)
        cascade = False

    if cascade and status not in _CASCADE_ALLOWED:
        print(
            f"Error: --cascade is only valid for {', '.join(_CASCADE_ALLOWED)}; "
            f"got {status!r}.",
            file=sys.stderr,
        )
        sys.exit(1)

    if approved_by and (status or task.status) != "approved":
        print("Error: --approved-by needs --status approved.", file=sys.stderr)
        sys.exit(1)
    if approved_by and is_branch and not cascade:
        print(
            "Error: --approved-by names who checked a task without subtasks. For all tasks "
            "below this one, use `superra task status cascade`.",
            file=sys.stderr,
        )
        sys.exit(1)

    if status is not None and is_branch and not cascade:
        print(
            "Warning: This task has children; stored status is overridden by "
            "computed rollup.",
            file=sys.stderr,
        )

    edit = None
    if status is not None and status != task.status and "archived" in {status, task.status}:
        def proposed(root, tasks):
            target = tasks[task_path]
            if cascade:
                for path, descendant in tasks.items():
                    if within(path, task_path) and descendant.is_leaf:
                        if descendant.status != "archived" or status == "archived":
                            descendant.status = status
                for path, node in reversed(list(tasks.items())):
                    if node.children and within(path, task_path):
                        node.status = compute_status(node)
            else:
                target.status = status
        try:
            edit = preflight(task_root, proposed, written=[task_path])
        except ValueError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            sys.exit(1)

    # --- Cascade application -------------------------------------------------
    if cascade and status is not None:
        leaves = [parse_task(leaf_md) for leaf_md in _collect_descendant_leaves(task_dir, task_root)]
        # Skip archived descendants unless cascading 'archived' itself.
        leaves = [leaf for leaf in leaves if leaf.status != "archived" or status == "archived"]
        if status == "approved":
            _refuse_blocked([leaf for leaf in leaves
                             if leaf.status != status or _adds_check(leaf, approved_by)])
        n_updated = n_unnamed = 0
        for leaf in leaves:
            before = (leaf.status, leaf.checked_by)
            leaf.approved_by = stronger_check(leaf.checked_by, approved_by or "")
            leaf.status = status
            if (leaf.status, leaf.checked_by) != before:
                write_task(leaf)
                forget(task_root, leaf.dir_path.resolve().relative_to(task_root.resolve()).as_posix())
                n_updated += 1
                n_unnamed += status == "approved" and not leaf.checked_by
        print(f"Cascaded status={status!r} to {n_updated} descendant leaf(s).")
        if n_unnamed:
            print(_UNNAMED_NOTE)
        if edit:
            print_edit_notes(edit)
        return

    # --- Normal (non-cascade) update -----------------------------------------
    changed = False

    if status == "approved" != task.status or _adds_check(task, approved_by):
        _refuse_blocked([task])
    if status is not None and status != task.status:
        task.status = status
        changed = True
    if _adds_check(task, approved_by):
        task.approved_by = approved_by
        changed = True
    elif approved_by and approved_by != task.checked_by:
        print(f"Kept `approved_by: {task.checked_by}`, a stronger check than {approved_by}.")
    if title is not None and title != task.title:
        task.title = title
        changed = True

    if changed:
        write_task(task)
        forget(task_root, task_path)
        print(f"Updated {task_md}")
        if status == "approved" and not is_branch and not task.checked_by:
            print(_UNNAMED_NOTE)
        # Propagate status to ancestors
        propagated = propagate_parent_status(task_root, task_path)
        if propagated:
            print(f"Propagated status to {propagated} ancestor(s).")
        if edit:
            print_edit_notes(edit)
    else:
        print("No changes.")


def fix_status_consistency(task_root: Path) -> int:
    """Scan the tree and fix status mismatches.

    For branch (non-leaf) tasks, sets the frontmatter `status` field to
    match the rolled-up status from children.

    Returns the number of tasks fixed.
    """
    root = walk_tree(task_root)
    all_tasks = collect_all_tasks(root)
    fixed_count = 0

    for task in all_tasks:
        changed = False

        # For branch tasks: align frontmatter status with rollup
        if not task.is_leaf:
            rolled_up = compute_status(task)
            if task.status != rolled_up:
                print(f"  fix: {task.path}: status {task.status!r} -> {rolled_up!r} (rolled up from children)")
                task.status = rolled_up
                changed = True
            changed = changed or bool(task.approved_by)

        if changed:
            write_task(task)
            fixed_count += 1

    return fixed_count


def propagate_all(task_root: Path) -> int:
    """Walk the entire tree bottom-up, recomputing all parent statuses.

    Processes branch tasks deepest-first so that by the time a parent is
    processed, all its children already have correct statuses. Also removes each
    `approved_by` that no longer counts, which a merge can leave behind.

    Returns the number of tasks updated.
    """
    from _task_io import _walk_children

    updated: set[Path] = set()
    for task_md in iter_task_markdown_files(task_root):
        try:
            if drop_leftover(task_md, task_root):
                updated.add(task_md)
        except (OSError, ValueError):
            continue  # `superra task check` names it

    root = walk_tree(task_root)
    all_tasks = collect_all_tasks(root)
    # Include root if it has children
    if not root.is_leaf:
        all_tasks.append(root)

    # Only branch tasks need propagation
    branches = [t for t in all_tasks if not t.is_leaf]
    # Sort deepest first so children are correct before parents
    branches.sort(key=lambda t: t.path.count("/"), reverse=True)

    for task in branches:
        # Re-read from disk (children may have been updated in earlier iterations)
        task_md = task.dir_path / "task.md"
        fresh = parse_task(task_md)
        fresh.children = _walk_children(task.dir_path, task_root)

        if fresh.is_leaf:
            continue

        changed = False
        rolled_status = compute_status(fresh)

        if fresh.status != rolled_status:
            fresh.status = rolled_status
            changed = True

        if changed:
            write_task(fresh)
            updated.add(task_md)

    return len(updated)


if __name__ == "__main__":
    raise SystemExit("This file is a library. Use: superra task update or status")
