#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pyyaml"]
#
# [tool.uv]
# exclude-newer = "2026-10-10T00:00:00Z"
# ///
"""Console entry point for the task-tree command surface.

Run via `uv run --script cli.py …` (or `python3 cli.py …`). The core is
stdlib-only; pyyaml is declared for the lazy comment-sidecar parsing in
`_comments.py`. The `dashboard` subcommand is NOT routed here at the wrapper
level — the wrapper sends `dashboard` straight to `plan_dashboard.py` so the
web stack never lands on this task hot path; that script calls back into the
parser here. `build_parser` defines every command's options once and each
handler calls the module that does the work. `repro` forwards its arguments
verbatim to `repro_run.py`, which owns that flag surface and re-execs itself
under uv only to read a legacy `pytask.lock` on Python 3.10.
"""

from __future__ import annotations

import argparse
import importlib
import re
import shlex
import sys
from pathlib import Path
from typing import Callable

if __package__:
    from ._task_io import (
        APPROVERS,
        TASK_ROOT_DIRNAME,
        VALID_STATUSES,
        resolve_path,
        resolve_task_root_arg,
    )
    from .dashboard_artifact_workflow import (
        DEFAULT_ARTIFACT_PREFIX,
        DEFAULT_OUTPUT_PATH,
        DEFAULT_RETENTION_DAYS,
        DEFAULT_TASK_ROOT,
        DEFAULT_WORKFLOW_PATH,
        WorkflowConfig,
        install_workflow,
    )
else:  # pragma: no cover - exercised by direct script users, not package imports
    sys.path.insert(0, str(Path(__file__).parent))
    from _task_io import (
        APPROVERS,
        TASK_ROOT_DIRNAME,
        VALID_STATUSES,
        resolve_path,
        resolve_task_root_arg,
    )
    from dashboard_artifact_workflow import (
        DEFAULT_ARTIFACT_PREFIX,
        DEFAULT_OUTPUT_PATH,
        DEFAULT_RETENTION_DAYS,
        DEFAULT_TASK_ROOT,
        DEFAULT_WORKFLOW_PATH,
        WorkflowConfig,
        install_workflow,
    )


def _load(module_name: str):
    """Import a sibling task-tree module (package- or script-relative)."""
    if __package__:
        return importlib.import_module(f"{__package__}.{module_name}")
    return importlib.import_module(module_name)


def _resolved_root_value(root: str | None) -> str:
    if root is not None:
        return root
    detected = resolve_task_root_arg(None)
    if detected is not None:
        return str(detected)
    return TASK_ROOT_DIRNAME


def _wrapper_only_root() -> Path | None:
    """A ``superRA/`` holding only the ``wrapper init`` wrapper, walking up from cwd.

    Autodetect needs a ``task.md`` to recognize a root; the wrapper marks one
    that is initialized but has no task yet, so the first ``task create`` works.
    """
    current = Path.cwd().resolve()
    for directory in (current, *current.parents):
        candidate = directory / TASK_ROOT_DIRNAME
        if (candidate / "superra").is_file():
            return candidate
    return None


def _task_root(root: str | None) -> Path:
    """Resolved task root as a Path for direct mutator-function calls.

    On autodetect failure with no explicit root, exit 1 instead of guessing
    ``superRA`` and surfacing a downstream ``directory does not exist``.
    """
    if root is not None:
        return Path(root)
    detected = resolve_task_root_arg(None)
    wrapper_root = _wrapper_only_root()
    # A nearer wrapper-initialized root wins over a farther autodetected tree.
    if wrapper_root is not None and (
        detected is None or len(wrapper_root.parts) > len(detected.resolve().parts)
    ):
        detected = wrapper_root
    if detected is None:
        print("Error: could not auto-detect task root. Use --root.", file=sys.stderr)
        sys.exit(1)
    return Path(detected)


def _detected_root(root: str | None) -> Path:
    """The given or auto-detected task root, for commands that need tasks to be there already."""
    detected = resolve_task_root_arg(root)
    if detected is None:
        print("Error: could not auto-detect task root. Use --root.", file=sys.stderr)
        sys.exit(1)
    return detected


def _existing_root(root: str | None) -> Path:
    task_root = _detected_root(root)
    if not task_root.exists():
        print(f"Error: task root not found: {task_root}", file=sys.stderr)
        sys.exit(1)
    return task_root


def _check_sibling_slug(sibling_slug: str) -> None:
    if (
        not sibling_slug
        or sibling_slug in {".", ".."}
        or "/" in sibling_slug
        or "\\" in sibling_slug
        or Path(sibling_slug).is_absolute()
    ):
        print(f"Error: dependency must be a sibling slug: {sibling_slug!r}", file=sys.stderr)
        sys.exit(1)


def _dashboard_route(value: str) -> str:
    """Only a dashboard fragment may follow the launcher's worktree URL."""
    if value and not re.fullmatch(r"#/(?!/)[^\s#\\\x00-\x1f\x7f]*", value):
        raise argparse.ArgumentTypeError("Expected a dashboard fragment such as '#/01-sample'.")
    return value


def _run_dashboard(args: argparse.Namespace) -> None:
    command = args.dashboard_command
    if command == "artifact":
        _run_dashboard_artifact(args)
        return
    if command is None and args.link and args.foreground:
        # A foreground server shares its output with its logs.
        args.usage_error("--link is for the default background launch, not --foreground")
    root = Path(_resolved_root_value(args.root))
    try:
        dashboard = _load("plan_dashboard")
        if command == "export":
            dashboard.export(
                root, args.output, args.subtree,
                repo_file_base=args.repo_file_base,
                repo_root_prefix=args.repo_root_prefix,
                # --doc-mode is accepted before the `export` subcommand and after it.
                doc_mode=args.doc_mode or args.export_doc_mode,
                doc_local_links=args.doc_local_links,
            )
        elif command == "stop":
            dashboard.stop(root)
        elif command is None:
            dashboard.launch(
                root,
                port=args.port,
                host=args.host,
                local=args.local,
                keep_alive=args.keep_alive,
                no_open=args.no_open,
                route=args.route or "",
                link=args.link,
                foreground=args.foreground,
                doc_mode=args.doc_mode,
                idle_timeout=getattr(args, "idle_timeout", None),
                repo_id=getattr(args, "repo_id", None),
            )
        else:
            dashboard.manage_browsers(
                root, command,
                port=args.port,
                browser_id=getattr(args, "browser_id", None),
                all_browsers=getattr(args, "all", False),
            )
    except ImportError as exc:
        # cli.py's PEP 723 block deliberately omits the dashboard web stack so
        # the task hot path stays light; the wrapper routes `dashboard` straight
        # to plan_dashboard.py (which declares those deps). Reached only when a
        # caller runs `uv run --script .../cli.py dashboard …` directly.
        script = Path(__file__).with_name("plan_dashboard.py")
        print(
            f"Error: the dashboard needs the web stack ({exc.name}), which "
            f"cli.py does not declare.\n"
            f"Run it through the `superra` wrapper, or invoke the dashboard "
            f"entry script directly:\n"
            f"  uv run --script {script} {shlex.join(args.argv)}",
            file=sys.stderr,
        )
        sys.exit(1)


def _run_dashboard_artifact(args: argparse.Namespace) -> None:
    config = WorkflowConfig(
        task_root=args.task_root,
        output_path=args.output,
        artifact_prefix=args.artifact_prefix,
        retention_days=args.retention_days,
        fail_on_missing_task_root=not args.skip_missing_task_root,
        branch_patterns=tuple(args.branch or ["**"]),
    )
    try:
        result = install_workflow(
            Path(args.repo_root),
            workflow_path=args.workflow_path,
            config=config,
            force=args.force,
            preview_ref=args.preview_ref,
        )
    except (FileExistsError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)
    action = "Created" if result.created else "Updated"
    print(f"{action} {result.path}")
    print(f"Artifact name pattern: {args.artifact_prefix}-<branch-slug>-<ref-hash>")
    print(f"Preview for {args.preview_ref!r}: {result.artifact_name_preview}")


def _run_read(args: argparse.Namespace) -> None:
    _load("task_read").read_task(
        _existing_root(args.root or None).resolve(), args.path,
        show_ancestors=not args.no_ancestors, as_json=args.as_json,
    )


def _run_tree(args: argparse.Namespace) -> None:
    root = _existing_root(args.root or None)
    _load("task_query").show_tree(root, status=args.status, as_json=args.as_json)


def _run_frontier(args: argparse.Namespace) -> None:
    _load("task_query").show_frontier(_existing_root(args.root or None), as_json=args.as_json)


def _run_dag(args: argparse.Namespace) -> None:
    root = _existing_root(args.root or None)
    _load("task_query").show_dag(root, args.subtree, as_json=args.as_json)


def _run_check(args: argparse.Namespace) -> None:
    root = _existing_root(args.root)
    _load("task_check").report(
        root, category=args.category, as_json=args.as_json, show_all=args.show_all,
    )


def _run_create(args: argparse.Namespace) -> None:
    task_root = _task_root(args.root)
    _load("task_create").create_task(
        task_root=task_root,
        task_path=args.path,
        title=args.title,
        objective=args.objective or "",
        details=args.details or "",
        depends_on=args.depends_on,
    )


def _run_update(args: argparse.Namespace) -> None:
    task_root = _task_root(args.root)
    _load("task_update").update_task(
        task_root=task_root,
        task_path=args.path,
        status=args.status,
        title=args.title,
        approved_by=args.approved_by,
    )


def _run_status_cascade(args: argparse.Namespace) -> None:
    task_root = _task_root(args.root)
    _load("task_update").update_task(
        task_root=task_root,
        task_path=args.path,
        status=args.status,
        cascade=True,
        approved_by=args.approved_by,
    )


def _run_status_propagate(args: argparse.Namespace) -> None:
    task_root = _detected_root(args.root)
    print(f"Propagating parent statuses in {task_root}...")
    updated = _load("task_update").propagate_all(task_root)
    print(f"Updated {updated} parent task(s)." if updated else "All parent statuses already consistent.")


def _run_status_fix(args: argparse.Namespace) -> None:
    task_root = _detected_root(args.root)
    print(f"Scanning {task_root} for status consistency issues...")
    fixed = _load("task_update").fix_status_consistency(task_root)
    print(f"Fixed {fixed} task(s)." if fixed else "No inconsistencies found.")


def _run_result_add(args: argparse.Namespace) -> None:
    task_root = _task_root(args.root)
    _load("task_add_result").add_result(
        task_root=task_root,
        task_path=args.path,
        finding=args.finding,
        figure=args.figure,
        figure_caption=args.figure_caption or "",
        note=args.note,
    )


def _run_dep(args: argparse.Namespace) -> None:
    _check_sibling_slug(args.sibling_slug)
    task_root = _task_root(args.root)
    _load("task_link").link_task(
        task_root=task_root,
        task_path=args.path,
        depends_on=args.sibling_slug,
        remove=args.dep_command == "remove",
    )


def _run_task_move(args: argparse.Namespace) -> None:
    task_root = _task_root(args.root)
    _load("task_rename").rename_task(task_root, args.from_path, args.to_path)


def _run_move(args: argparse.Namespace) -> None:
    _run_task_move(args)


def _run_rename(args: argparse.Namespace) -> None:
    root_value = _resolved_root_value(args.root)
    task_root = Path(root_value)
    try:
        from_parent = resolve_path(task_root, args.from_path).parent
        to_parent = resolve_path(task_root, args.to_path).parent
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)
    if from_parent != to_parent:
        print("Error: task rename is same-parent only; use `task move` for cross-parent moves", file=sys.stderr)
        sys.exit(1)
    _run_task_move(args)


def _run_comment(args: argparse.Namespace) -> None:
    comments = _load("task_comment")
    task_root = Path(_resolved_root_value(args.root))
    if args.comment_command == "list":
        comments.list_comments(task_root, args.path, show_all=args.show_all, as_json=args.as_json)
    elif args.comment_command == "resolve":
        comments.toggle_resolved(task_root, args.path, args.comment_id)
    else:
        comments.list_unresolved(task_root, as_json=args.as_json)


def _run_migrate(args: argparse.Namespace) -> None:
    migrate = _load("plan_migrate")
    if args.migrate_command == "from-plan":
        try:
            migrate.migrate(
                Path(args.plan_md),
                Path(args.results_md) if args.results_md else None,
                Path(args.output or TASK_ROOT_DIRNAME),
            )
        except ValueError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            sys.exit(1)
        return
    root = _resolved_root_value(args.root)
    if not root:  # an empty path would upgrade the current directory
        print("Error: --root needs a path", file=sys.stderr)
        sys.exit(1)
    if args.migrate_command == "upgrade-status":
        migrate.upgrade_status(Path(root), dry_run=args.dry_run)
    else:
        migrate.upgrade_v1_to_v2(Path(root))


def _run_hook(args: argparse.Namespace) -> None:
    _load("task_hook").main()


def _run_wrapper(args: argparse.Namespace) -> None:
    resolver = _load("wrapper_resolver")
    if args.wrapper_command == "init":
        print(f"Wrote {resolver.write_wrapper(args.root)}")
    elif args.output:
        print(f"Wrote {resolver.write_hook_shim(Path(args.output))}")
    else:
        sys.stdout.write(resolver.render_hook_shim())


def _set_runner(parser: argparse.ArgumentParser, runner: Callable[[argparse.Namespace], None]) -> None:
    parser.set_defaults(runner=runner)


def _add_root(parser: argparse.ArgumentParser, default=None) -> None:
    parser.add_argument(
        "--root",
        default=default,
        help=f"Path to the task root directory (default: auto-detect, preferring {TASK_ROOT_DIRNAME})",
    )


def build_parser(*, server_child: bool = False) -> argparse.ArgumentParser:
    """The one definition of every command's options, except `repro` (see repro_run.py).

    *server_child* adds what the dashboard launcher tells the server it spawns.
    """
    parser = argparse.ArgumentParser(prog="superra", description="superRA task-tree CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    dashboard = sub.add_parser("dashboard", help="Start or export the task dashboard")
    _add_root(dashboard)
    dashboard.add_argument("--port", type=int, default=None, help="Server port")
    dashboard.add_argument(
        "--host",
        default="127.0.0.1",
        help=(
            "Interface to bind (default: 127.0.0.1, loopback only). "
            "The server is unauthenticated and runs the tree's builds; "
            "pass --host 0.0.0.0 only to "
            "deliberately expose it on a trusted LAN."
        ),
    )
    dashboard.add_argument("--local", action="store_true", help="Use only the local dashboard, without Tailscale Serve")
    dashboard.add_argument("--keep-alive", action="store_true", help="Never stop on its own; by default the server stops after twelve hours with no open page and no build running")
    dashboard.add_argument("--no-open", action="store_true", help="Skip auto-opening the browser")
    dashboard.add_argument("--route", type=_dashboard_route, help="Open a dashboard fragment such as '#/01-sample' after pairing")
    dashboard.add_argument("--link", action="store_true",
                           help="Print the one-use pairing link even when output is not a terminal; "
                                "use only where the output stays private")
    dashboard.add_argument(
        "--foreground",
        action="store_true",
        help="Run blocking in this terminal with logs on stdout (default: background)",
    )
    dashboard.add_argument(
        "--doc-mode",
        action="store_true",
        help="Render as a documentation site (suppress task-workflow chrome)",
    )
    if server_child:
        dashboard.add_argument("--idle-timeout", type=float, help=argparse.SUPPRESS)
        # The launcher's own identity token, so /healthz reports what its reuse probe expects.
        dashboard.add_argument("--repo-id", help=argparse.SUPPRESS)
    # A subcommand's own default would replace a `--root` given before it.
    dash_sub = dashboard.add_subparsers(dest="dashboard_command")
    for action, help_text in (("pair", "Issue a one-time browser token in this terminal"),
                              ("browsers", "List paired browsers"), ("revoke", "Revoke a browser ID or all")):
        subcommand = dash_sub.add_parser(action, help=help_text)
        _add_root(subcommand, argparse.SUPPRESS)
        if action == "pair":
            subcommand.add_argument("--port", type=int, default=argparse.SUPPRESS, help="Local port of a foreground dashboard")
        if action == "revoke":
            subcommand.add_argument("browser_id", metavar="ID|all")
        elif action == "browsers":
            subcommand.add_argument("--all", action="store_true")
    export = dash_sub.add_parser("export", help="Export a static dashboard HTML file")
    _add_root(export, argparse.SUPPRESS)
    export.add_argument("--output", default="", help="Output HTML path")
    export.add_argument("--subtree", default="", help="Task path to scope the export")
    export.add_argument(
        "--repo-file-base",
        default="",
        help="Repository browser base for file links, e.g. https://github.com/owner/repo/blob/sha",
    )
    export.add_argument(
        "--repo-file-prefix",
        dest="repo_root_prefix",
        default="",
        help="Resolved root's path relative to the repo root for --repo-file-base "
             "links, e.g. docs/showcase-demo. Default: the root basename.",
    )
    export.add_argument(
        "--doc-mode",
        action="store_true",
        dest="export_doc_mode",
        help="Render as a documentation site (suppress task-workflow chrome)",
    )
    export.add_argument(
        "--doc-local-link",
        dest="doc_local_links",
        action="append",
        default=[],
        metavar="BASENAME",
        help="Doc-mode only: a sibling artifact (e.g. demo-tree.html) the build "
             "emits beside the site; body links to it stay relative. Repeatable.",
    )
    artifact = dash_sub.add_parser("artifact", help="Set up dashboard artifact publishing")
    artifact_sub = artifact.add_subparsers(dest="artifact_command", required=True)
    artifact_setup = artifact_sub.add_parser(
        "setup",
        help="Install the managed GitHub Actions workflow for dashboard artifacts",
    )
    artifact_setup.add_argument("--repo-root", default=".", help="Repository root to write into")
    artifact_setup.add_argument(
        "--workflow-path",
        default=DEFAULT_WORKFLOW_PATH,
        help="Workflow path relative to the repository root",
    )
    artifact_setup.add_argument(
        "--task-root",
        default=DEFAULT_TASK_ROOT,
        help=f"Task root path the workflow exports (default: {DEFAULT_TASK_ROOT})",
    )
    artifact_setup.add_argument(
        "--output",
        default=DEFAULT_OUTPUT_PATH,
        help=f"Dashboard HTML output path inside the workflow (default: {DEFAULT_OUTPUT_PATH})",
    )
    artifact_setup.add_argument(
        "--artifact-prefix",
        default=DEFAULT_ARTIFACT_PREFIX,
        help=f"Artifact name prefix (default: {DEFAULT_ARTIFACT_PREFIX})",
    )
    artifact_setup.add_argument(
        "--retention-days",
        type=int,
        default=DEFAULT_RETENTION_DAYS,
        help=f"Artifact retention in days (default: {DEFAULT_RETENTION_DAYS})",
    )
    artifact_setup.add_argument(
        "--branch",
        action="append",
        default=[],
        help='Push branch pattern to include in the workflow trigger; repeatable (default: "**")',
    )
    artifact_setup.add_argument(
        "--skip-missing-task-root",
        action="store_true",
        help="Make the workflow exit successfully when the task root is absent",
    )
    artifact_setup.add_argument(
        "--force",
        action="store_true",
        help="Overwrite an existing non-superRA-managed workflow file",
    )
    artifact_setup.add_argument(
        "--preview-ref",
        default="current-branch",
        help="Reference name used only for printing an artifact-name preview",
    )
    stop = dash_sub.add_parser("stop", help="Stop the background dashboard server for this repo")
    _add_root(stop, argparse.SUPPRESS)
    _set_runner(dashboard, _run_dashboard)
    dashboard.set_defaults(usage_error=dashboard.error)

    task = sub.add_parser("task", help="Read, query, and mutate task trees")
    task_sub = task.add_subparsers(dest="task_command", required=True)

    read = task_sub.add_parser("read", help="Read one task with inherited context")
    read.add_argument("path", help="Task path relative to the task root")
    _add_root(read)
    read.add_argument("--no-ancestors", action="store_true", help="Skip ancestor context")
    read.add_argument("--json", action="store_true", dest="as_json", help="Output JSON")
    _set_runner(read, _run_read)

    tree = task_sub.add_parser("tree", help="Print the task tree")
    _add_root(tree)
    tree.add_argument("--status", help="Filter by effective status")
    tree.add_argument("--json", action="store_true", dest="as_json", help="Output JSON")
    _set_runner(tree, _run_tree)

    frontier = task_sub.add_parser("frontier", help="List dispatchable leaf tasks")
    _add_root(frontier)
    frontier.add_argument("--json", action="store_true", dest="as_json", help="Output JSON")
    _set_runner(frontier, _run_frontier)

    dag = task_sub.add_parser("dag", help="Render a Mermaid dependency DAG")
    dag.add_argument("subtree", nargs="?", default="", help="Optional subtree path")
    dag.add_argument("--json", action="store_true", dest="as_json")
    _add_root(dag)
    _set_runner(dag, _run_dag)

    check = task_sub.add_parser("check", help="Run read-only task tree diagnostics")
    _add_root(check)
    check.add_argument("--json", action="store_true", dest="as_json", help="Output JSON")
    check.add_argument("--category", choices=["status", "dependency", "rollup", "sync-impact", "reproduction", "links"], help="Check one category")
    check.add_argument("--all", action="store_true", dest="show_all", help="List every finding instead of a capped list per category")
    _set_runner(check, _run_check)

    create = task_sub.add_parser("create", help="Create a task directory")
    create.add_argument("path", help="Task path relative to the task root")
    _add_root(create)
    create.add_argument("--title", required=True, help="Task title")
    create.add_argument("--objective", default="", help="Task objective")
    create.add_argument("--details", "--guidance", default="", help="Optional Details text")
    create.add_argument("--depends-on", nargs="*", default=[], help="Sibling dependencies")
    _set_runner(create, _run_create)

    update = task_sub.add_parser("update", help="Update task frontmatter fields")
    update.add_argument("path", help="Task path relative to the task root")
    _add_root(update)
    update.add_argument("--status", choices=VALID_STATUSES, help="Set task status")
    update.add_argument("--approved-by", choices=APPROVERS, help="Record who checked an approved task")
    update.add_argument("--title", help="Set task title")
    _set_runner(update, _run_update)

    status = task_sub.add_parser("status", help="Cascade or propagate task statuses")
    status_sub = status.add_subparsers(dest="status_command", required=True)
    cascade = status_sub.add_parser("cascade", help="Cascade an allowed status through a branch")
    cascade.add_argument("path", help="Branch task path")
    _add_root(cascade)
    cascade.add_argument("--status", required=True, choices=VALID_STATUSES, help="Status to cascade")
    cascade.add_argument("--approved-by", choices=APPROVERS, help="Record who checked the approved tasks")
    _set_runner(cascade, _run_status_cascade)
    propagate = status_sub.add_parser("propagate", help="Propagate parent statuses from children")
    _add_root(propagate)
    _set_runner(propagate, _run_status_propagate)
    fix = status_sub.add_parser("fix", help="Fix branch status fields to match child rollups")
    _add_root(fix)
    _set_runner(fix, _run_status_fix)

    result = task_sub.add_parser("result", help="Update task results")
    result_sub = result.add_subparsers(dest="result_command", required=True)
    result_add = result_sub.add_parser("add", help="Append a finding, figure, or note")
    result_add.add_argument("path", help="Task path")
    _add_root(result_add)
    result_add.add_argument("--finding", help="Key finding to append")
    result_add.add_argument("--figure", help="Figure path")
    result_add.add_argument("--figure-caption", default="", help="Figure caption")
    result_add.add_argument("--note", help="Note to append")
    _set_runner(result_add, _run_result_add)

    dep = task_sub.add_parser("dep", help="Manage sibling dependencies")
    dep_sub = dep.add_subparsers(dest="dep_command", required=True)
    dep_add = dep_sub.add_parser("add", help="Add a sibling dependency")
    dep_add.add_argument("path", help="Task path")
    dep_add.add_argument("sibling_slug", help="Sibling dependency slug")
    _add_root(dep_add)
    _set_runner(dep_add, _run_dep)
    dep_remove = dep_sub.add_parser("remove", help="Remove a sibling dependency")
    dep_remove.add_argument("path", help="Task path")
    dep_remove.add_argument("sibling_slug", help="Sibling dependency slug")
    _add_root(dep_remove)
    _set_runner(dep_remove, _run_dep)

    move = task_sub.add_parser("move", help="Move or rename a task directory")
    move.add_argument("from_path", help="Current task path")
    move.add_argument("to_path", help="New task path")
    _add_root(move)
    _set_runner(move, _run_move)

    rename = task_sub.add_parser("rename", help="Compatibility alias for task move")
    rename.add_argument("from_path", help="Current task path")
    rename.add_argument("to_path", help="New task path")
    _add_root(rename)
    _set_runner(rename, _run_rename)

    comment = task_sub.add_parser("comment", help="Read and resolve task comments")
    comment_sub = comment.add_subparsers(dest="comment_command", required=True)
    comment_list = comment_sub.add_parser("list", help="List comments for a task")
    comment_list.add_argument("path", help="Task path")
    _add_root(comment_list)
    comment_list.add_argument("--all", action="store_true", dest="show_all", help="Show resolved comments")
    comment_list.add_argument("--json", action="store_true", dest="as_json", help="Output JSON")
    _set_runner(comment_list, _run_comment)
    comment_resolve = comment_sub.add_parser("resolve", help="Toggle resolved status")
    comment_resolve.add_argument("path", help="Task path")
    comment_resolve.add_argument("comment_id", type=int, help="Comment ID")
    _add_root(comment_resolve)
    _set_runner(comment_resolve, _run_comment)
    comment_tree = comment_sub.add_parser("tree", help="Show unresolved comment counts")
    _add_root(comment_tree)
    comment_tree.add_argument("--json", action="store_true", dest="as_json", help="Output JSON")
    _set_runner(comment_tree, _run_comment)

    migrate = task_sub.add_parser("migrate", help="Migrate or upgrade task trees")
    migrate_sub = migrate.add_subparsers(dest="migrate_command", required=True)
    from_plan = migrate_sub.add_parser("from-plan", help="Migrate PLAN.md / RESULTS.md to a task tree")
    from_plan.add_argument("--plan-md", required=True, help="Path to PLAN.md")
    from_plan.add_argument("--results-md", default="", help="Optional RESULTS.md path")
    from_plan.add_argument("--output", default="", help="Output task root")
    _set_runner(from_plan, _run_migrate)
    upgrade = migrate_sub.add_parser("upgrade", help="Upgrade an existing task tree")
    _add_root(upgrade)
    _set_runner(upgrade, _run_migrate)
    upgrade_status = migrate_sub.add_parser("upgrade-status", help="Upgrade legacy status fields")
    _add_root(upgrade_status)
    upgrade_status.add_argument("--dry-run", action="store_true", help="Show status upgrades without writing")
    _set_runner(upgrade_status, _run_migrate)

    hook = task_sub.add_parser("hook", help="Run task-tree hooks")
    hook_sub = hook.add_subparsers(dest="hook_command", required=True)
    post_tool_use = hook_sub.add_parser("post-tool-use", help="Run the PostToolUse hook")
    _set_runner(post_tool_use, _run_hook)

    # Registered for `superra --help` only: `main` hands every `repro` argument
    # to repro_run.py before argparse runs, so the flag surface has one owner.
    sub.add_parser(
        "repro",
        help="Build and inspect the reproduction graph (`superra repro --help`)",
        add_help=False,
    )

    wrapper = sub.add_parser("wrapper", help="Generate the resolver-carrying task-tree CLI wrapper")
    wrapper_sub = wrapper.add_subparsers(dest="wrapper_command", required=True)
    wrapper_init = wrapper_sub.add_parser(
        "init", help="Write an executable resolver wrapper into the task root"
    )
    wrapper_init.add_argument(
        "--root",
        default=None,
        help=f"Task root to write the wrapper into (default: auto-detect, preferring {TASK_ROOT_DIRNAME})",
    )
    _set_runner(wrapper_init, _run_wrapper)
    wrapper_render_hook = wrapper_sub.add_parser(
        "render-hook", help="Print or write the generated hooks/task-hook shim"
    )
    wrapper_render_hook.add_argument(
        "--output", default="", help="Write the shim to PATH (and chmod +x) instead of stdout"
    )
    _set_runner(wrapper_render_hook, _run_wrapper)

    return parser


def main(argv: list[str] | None = None, *, server_child: bool = False) -> None:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "repro":
        _load("repro_run").main(argv[1:])
        return
    parser = build_parser(server_child=server_child)
    args = parser.parse_args(argv)
    args.argv = argv
    runner = getattr(args, "runner", None)
    if runner is None:
        parser.print_help()
        sys.exit(2)
    runner(args)


if __name__ == "__main__":
    main()
