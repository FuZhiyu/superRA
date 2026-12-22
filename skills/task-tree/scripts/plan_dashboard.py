#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["fastapi", "uvicorn[standard]", "jinja2", "watchfiles", "pyyaml"]
#
# [tool.uv]
# exclude-newer = "2026-10-10T00:00:00Z"
# ///
"""Live-updating task dashboard server with backward-compatible static generation.

Usage:
    uv run plan_dashboard.py serve [--root superRA/] [--port 8080] [--no-open] [--foreground]
    uv run plan_dashboard.py stop [--root superRA/]
    uv run plan_dashboard.py generate --task-root PATH [--output PATH]

This is the low-level interface. The user-facing `dashboard` argument delegates
here via cli.py; `generate` is the deprecated alias of `dashboard export`.

This script holds the page, task and comment routes and the command line; the
_dashboard_*.py modules beside it hold the rest.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import re
import subprocess
import sys
from contextlib import asynccontextmanager
from pathlib import Path

# ---------------------------------------------------------------------------
# Ensure sibling modules are importable
# ---------------------------------------------------------------------------
sys.path.insert(0, str(Path(__file__).parent))

import _dashboard_access
import _dashboard_export
import _dashboard_files
import _dashboard_launch
import _dashboard_live
import _dashboard_render
import _dashboard_repro
import _dashboard_state
import dashboard_remote
from _task_io import TASK_ROOT_DIRNAME, Task, collect_all_tasks
from _worktree_discovery import get_git_common_dir

# ---------------------------------------------------------------------------
# Optional comment module
# ---------------------------------------------------------------------------
try:
    from _comments import (
        add_comment,
        delete_comment,
        edit_comment,
        load_comments,
        resolve_comment,
    )

    _COMMENTS_AVAILABLE = True
except ImportError:
    _COMMENTS_AVAILABLE = False


# Immutable process ownership: executing this entry script owns the auxiliary
# dashboard process; importing it into pytest or another ASGI host does not.
_dashboard_live._standalone_process_owner = __name__ == "__main__"


def _dashboard_route(value: str) -> str:
    """Only a dashboard fragment may follow the launcher's worktree URL."""
    if not re.fullmatch(r"#/(?!/)[^\s#\\\x00-\x1f\x7f]*", value):
        raise argparse.ArgumentTypeError("Expected a dashboard fragment such as '#/01-sample'.")
    return value


# ---------------------------------------------------------------------------
# FastAPI application
# ---------------------------------------------------------------------------

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, Response

@asynccontextmanager
async def lifespan(app: FastAPI):
    """Seed the launch worktree and run the idle monitor; on shutdown stop it and
    every watcher. A worktree's watcher runs only while it has clients.
    """
    _dashboard_state.rebuild_tree()
    # Warm the lazy-init Jinja env on the loop thread before any request can
    # reach it: /export's blocking render now runs in a threadpool worker
    # (asyncio.to_thread) and would otherwise race a concurrent route handler
    # on the same check-then-set of the module-global cache.
    _dashboard_render._get_jinja_env()
    async def supervise():
        # A launch losing the bind race must never create a Serve route.
        while not _dashboard_live._server.started:
            await asyncio.sleep(.02)
        await _dashboard_state._remote.run()

    remote_task = asyncio.create_task(supervise()) if _dashboard_state._remote is not None else None
    monitor_task = asyncio.create_task(_dashboard_live._idle_monitor(timeout=_dashboard_live.IDLE_TIMEOUT))
    try:
        yield
    finally:
        monitor_task.cancel()
        if remote_task:
            _dashboard_state._remote.stop.set()
            if not _dashboard_live._server.started:
                remote_task.cancel()
            await asyncio.gather(remote_task, return_exceptions=True)
        try:
            await monitor_task
        except asyncio.CancelledError:
            pass
        for wt in list(_dashboard_state._worktree_watchers):
            await _dashboard_live._stop_watcher(wt)


app = FastAPI(lifespan=lifespan)
for part in (_dashboard_render, _dashboard_live, _dashboard_repro, _dashboard_files, _dashboard_export):
    app.include_router(part.router)


async def _local_app(scope, receive, send):
    # A Serve mapping to a reused local port must not expose the local UI.
    if scope["type"] == "http" and _dashboard_state.SERVE_HOST == "127.0.0.1":
        headers = dict(scope["headers"])
        if (any(k.startswith((b"tailscale-", b"x-forwarded-")) or k == b"forwarded"
                for k in headers)
                or not _dashboard_access._is_loopback_host(_dashboard_access._authority_host(headers.get(b"host", b"").decode("latin1")))):
            return await Response(status_code=403)(scope, receive, send)
    await app(scope, receive, send)


@app.get("/healthz")
async def healthz():
    """Identify this process as a superRA dashboard.

    The launcher reads the PID, serve mode and repository identity here, so it can
    reuse a server whose PID file is missing and never adopts another repository's
    dashboard on the same port.
    """
    return {
        "service": "superra-dashboard",
        "pid": os.getpid(),
        "doc_mode": _dashboard_state.DOC_MODE,
        "repo_id": _dashboard_state.REPO_ID,
    }


# --- Route: GET / ----------------------------------------------------------

@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    """Serve the full dashboard page."""
    state = await _dashboard_state.resolve_worktree(request)
    if state.root_task is None:
        raise HTTPException(status_code=500, detail="Task tree not initialized")
    env = _dashboard_render._get_jinja_env()
    template = env.get_template("base.html")
    all_tasks = collect_all_tasks(state.root_task)
    # The page is bound to the resolved worktree: the client carries ``wt_id`` as
    # ``?wt=`` on every server fetch and on its SSE connect, and PROJECT_ROOT
    # (the VS Code link base) follows it.  Empty for the launch worktree so the
    # default URL stays clean (``/`` with no ``?wt=``).
    wt_id = "" if state.wt_id == _dashboard_state._launch_wt_id else state.wt_id
    resolved_root = str(state.task_root.resolve())
    html = template.render(
        root_task=state.root_task,
        all_tasks=all_tasks,
        asset_version=_dashboard_render._asset_version(),
        project_root=state.project_root,
        resolved_root=resolved_root,
        root_prefix=Path(resolved_root).name,
        wt_id=wt_id,
        doc_mode=_dashboard_state.DOC_MODE,
        local_open=_dashboard_access._is_local_viewer(request),
        remote=request.scope.get("superra.remote", False),
        repro_actions=_dashboard_repro._repro_actions_enabled(),
        search_index=_dashboard_render._live_search_index(state, all_tasks),
    )
    return await _dashboard_render._encoded_response(request, html, "text/html")


# --- Route: GET /nav (navigation-only tree fragment) -----------------------

@app.get("/nav", response_class=HTMLResponse)
async def nav_fragment(request: Request):
    """The sidebar tree without task bodies: two levels inline, deeper ones lazy."""
    state = await _dashboard_state.resolve_worktree(request)
    if state.root_task is None:
        raise HTTPException(status_code=500, detail="Task tree not initialized")
    html = await asyncio.to_thread(_dashboard_render._render_root_or_children, state.root_task)
    return await _dashboard_render._encoded_response(request, html, "text/html")


# --- Comment routes --------------------------------------------------------
# These use /api/ prefix to avoid ambiguity with the other catch-all
# {path:path} routes (/nav/{path}, /node/{path}), which are greedy and would
# swallow /task/x/comments as path="x/comments".  Templates should call
# /api/task/PATH/comments etc.

def _comments_summary_sync(root_task: Task) -> dict[str, int]:
    """Blocking core of ``/api/comments/summary``: one ``comments.yaml`` read per
    task.  Builds a local dict only, so it is safe to run off-loop."""
    result: dict[str, int] = {}

    def _walk(task: Task) -> None:
        comments = load_comments(task.dir_path)
        unresolved = sum(1 for c in comments if not c.resolved)
        if unresolved > 0:
            result[task.path] = unresolved
        for child in task.children:
            _walk(child)

    _walk(root_task)
    return result


@app.get("/api/comments/summary")
async def comments_summary(request: Request):
    """Return ``{taskPath: unresolvedCount}`` for all tasks with unresolved comments."""
    if not _COMMENTS_AVAILABLE:
        raise HTTPException(status_code=501, detail="Comments module not available")
    state = await _dashboard_state.resolve_worktree(request)
    if state.root_task is None:
        raise HTTPException(status_code=500, detail="Task tree not initialized")

    return await asyncio.to_thread(_comments_summary_sync, state.root_task)


@app.get("/api/search-index")
async def search_index(request: Request):
    """The search index of the requested worktree, which the client fetches again
    after a structural reload. See `_build_search_index`.
    """
    state = await _dashboard_state.resolve_worktree(request)
    if state.root_task is None:
        raise HTTPException(status_code=500, detail="Task tree not initialized")
    all_tasks = collect_all_tasks(state.root_task)
    return await _dashboard_render._json_response(request, _dashboard_render._live_search_index(state, all_tasks))


@app.post("/api/task/{path:path}/comment")
async def create_comment(path: str, request: Request):
    """Create a comment on a task, from a same-origin JSON request only."""
    if not _COMMENTS_AVAILABLE:
        raise HTTPException(status_code=501, detail="Comments module not available")
    body = await _dashboard_access._same_origin_json(request, _dashboard_access._is_trusted_authority)
    task = _dashboard_state._find_task(await _dashboard_state.resolve_worktree(request), path)
    if task is None:
        raise HTTPException(status_code=404, detail=f"Task not found: {path}")
    comment = add_comment(
        task_dir=task.dir_path,
        section=body.get("section", ""),
        block_index=body.get("block_index", 0),
        text_preview=body.get("text_preview", ""),
        body=body.get("body", ""),
        author=body.get("author"),
    )
    return {"id": comment.id, "status": "created"}


@app.get("/api/task/{path:path}/comments")
async def list_comments(path: str, request: Request):
    """List comments for a task."""
    if not _COMMENTS_AVAILABLE:
        raise HTTPException(status_code=501, detail="Comments module not available")
    task = _dashboard_state._find_task(await _dashboard_state.resolve_worktree(request), path)
    if task is None:
        raise HTTPException(status_code=404, detail=f"Task not found: {path}")
    comments = load_comments(task.dir_path)
    return [
        {
            "id": c.id,
            "author": c.author,
            "timestamp": c.timestamp,
            "resolved": c.resolved,
            "body": c.body,
            "anchor": {
                "section": c.anchor.section,
                "block_index": c.anchor.block_index,
                "text_preview": c.anchor.text_preview,
            },
        }
        for c in comments
    ]


@app.patch("/api/task/{path:path}/comment/{comment_id}")
async def toggle_comment(path: str, comment_id: int, request: Request):
    """Toggle resolved status or edit body of a comment.

    Without a JSON body (or empty body): toggle resolved.
    With JSON ``{"body": "..."}`` : update the comment text.
    """
    if not _COMMENTS_AVAILABLE:
        raise HTTPException(status_code=501, detail="Comments module not available")
    _dashboard_access._same_origin_headers(request, _dashboard_access._is_trusted_authority)
    task = _dashboard_state._find_task(await _dashboard_state.resolve_worktree(request), path)
    if task is None:
        raise HTTPException(status_code=404, detail=f"Task not found: {path}")

    # Try to read a JSON body; if absent or empty, fall back to resolve toggle
    try:
        data = await request.json()
    except Exception:
        data = {}

    if "body" in data:
        result = edit_comment(task.dir_path, comment_id, data["body"])
        if result is None:
            raise HTTPException(status_code=404, detail=f"Comment not found: {comment_id}")
        return {"id": result.id, "body": result.body}

    result = resolve_comment(task.dir_path, comment_id)
    if result is None:
        raise HTTPException(status_code=404, detail=f"Comment not found: {comment_id}")
    return {"id": result.id, "resolved": result.resolved}


@app.delete("/api/task/{path:path}/comment/{comment_id}")
async def remove_comment(path: str, comment_id: int, request: Request):
    """Delete a comment."""
    if not _COMMENTS_AVAILABLE:
        raise HTTPException(status_code=501, detail="Comments module not available")
    _dashboard_access._same_origin_headers(request, _dashboard_access._is_trusted_authority)
    task = _dashboard_state._find_task(await _dashboard_state.resolve_worktree(request), path)
    if task is None:
        raise HTTPException(status_code=404, detail=f"Task not found: {path}")
    deleted = delete_comment(task.dir_path, comment_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Comment not found: {comment_id}")
    return {"status": "deleted"}


@app.get("/api/worktrees")
async def list_worktrees(request: Request):
    """Discovered worktrees with their task-tree info, latest activity first.

    Each entry's ``wt_id`` is its ``?wt=`` name. ``launch_wt_id`` names the default;
    the client reads the current one from its own URL.
    """
    result = await asyncio.to_thread(_dashboard_state._list_worktrees_sync)
    if request.scope.get("superra.remote"):
        def visible(entry):
            root = entry.get("plan_root") or Path(entry["path"]) / TASK_ROOT_DIRNAME
            return _dashboard_state._remote.permits(Path(root))
        result["worktrees"] = await asyncio.to_thread(lambda: list(filter(visible, result["worktrees"])))
    return result


# The former ``POST /api/worktree/switch`` is retired.  "Switching" is now a
# client navigation to a different ``?wt=`` URL (per-request resolution, task 03);
# there is no global mutation and no all-clients full-reload broadcast.  The
# selector's onchange pushes a new ``?wt=`` and re-renders that worktree in place.


# --- Route: GET /nav/{path} (nav-only lazy children) -----------------------
# {path:path} is greedy — MUST come after comment routes, or it would swallow
# suffixes like /comments or /comment/123.  Returns body-free children so deep
# sidebar nodes lazy-load without pulling task bodies.

@app.get("/nav/{path:path}", response_class=HTMLResponse)
async def get_nav(path: str, request: Request):
    """Return a navigation-only fragment with the children of the task at *path*."""
    task = _dashboard_state._find_task(await _dashboard_state.resolve_worktree(request), path)
    if task is None:
        raise HTTPException(status_code=404, detail=f"Task not found: {path}")
    html = await asyncio.to_thread(_dashboard_render._render_nav_children, task)
    return await _dashboard_render._encoded_response(request, html, "text/html")


# --- Route: GET /node/{path} (active-node body-only partial) ----------------
# {path:path} is greedy; keep after the comment routes.  Renders only the body
# half (meta pills + sections) of a single task, byte-for-byte the same section
# markup the index emits, so the client's renderMarkdown/loadComments consume it
# unchanged.

@app.get("/node/{path:path}", response_class=HTMLResponse)
async def get_node(path: str, request: Request):
    """Return the body-only HTML fragment for the task at *path*."""
    state = await _dashboard_state.resolve_worktree(request)
    task = _dashboard_state._find_task(state, path)
    if task is None:
        raise HTTPException(status_code=404, detail=f"Task not found: {path}")
    html = _dashboard_render._render_node_body(task, state.project_root)
    return HTMLResponse(content=html)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def serve(port: int, host: str = "127.0.0.1") -> None:
    """Run the dashboard server on *port*, blocking until it exits.

    This listener is unauthenticated: it exposes the project's files, takes comment
    edits and can run the tree's declared commands, so it binds loopback unless
    ``--host`` says otherwise. The Tailscale Serve backend authenticates browsers.
    Both ``serve --foreground`` and the background child run through here.
    """
    import uvicorn

    _dashboard_state.SERVE_HOST = host
    config = uvicorn.Config(_local_app, host=host, port=port, log_level="info", proxy_headers=False)
    _dashboard_live._server = uvicorn.Server(config)
    try:
        _dashboard_live._server.run()
    finally:
        _dashboard_live._server = None


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Task dashboard: live server or static HTML generation.",
    )
    subparsers = parser.add_subparsers(dest="command")

    # --- serve ---
    serve_p = subparsers.add_parser("serve", help="Start the live dashboard server")
    serve_p.add_argument(
        "--root",
        default=f"{TASK_ROOT_DIRNAME}/",
        help=f"Path to the task root directory (default: {TASK_ROOT_DIRNAME}/ in cwd)",
    )
    serve_p.add_argument(
        "--port",
        type=int,
        default=None,
        help="Server port (default: deterministic port derived from task root)",
    )
    serve_p.add_argument(
        "--host",
        default="127.0.0.1",
        help=(
            "Interface to bind (default: 127.0.0.1, loopback only). "
            "The server is unauthenticated, serves project files, and runs the "
            "tree's builds; pass "
            "--host 0.0.0.0 only to deliberately expose it on a trusted LAN."
        ),
    )
    serve_p.add_argument(
        "--no-open",
        action="store_true",
        help="Skip auto-opening the browser",
    )
    serve_p.add_argument("--route", type=_dashboard_route, default=None,
                         help="Open a dashboard fragment such as '#/01-sample' after pairing")
    serve_p.add_argument("--link", action="store_true",
                         help="Print the one-use pairing link even when output is not a terminal; "
                              "use only where the output stays private")
    serve_p.add_argument(
        "--foreground",
        action="store_true",
        help="Run blocking in this terminal with logs on stdout (default: background)",
    )
    serve_p.add_argument(
        "--doc-mode",
        action="store_true",
        help="Render as a documentation site (suppress task-workflow chrome)",
    )
    serve_p.add_argument(
        "--idle-timeout",
        type=float,
        default=None,
        # Override the idle self-exit window (seconds).  Internal/testing knob:
        # the supervisor passes a sub-second value to a spawned child so a
        # background self-exit can be observed deterministically.
        help=argparse.SUPPRESS,
    )
    serve_p.add_argument(
        "--repo-id",
        default=None,
        # Repo identity reported by /healthz.  Internal: the background
        # supervisor passes the identity it derived so the child reports the
        # same token the launcher's reuse probe matches against (a child
        # re-deriving from cwd could diverge).  Omitted for a manual foreground
        # launch, which then derives its own.
        help=argparse.SUPPRESS,
    )

    serve_p.add_argument("--local", action="store_true", help="Disable Tailscale Serve for this run")
    serve_p.add_argument("--keep-alive", action="store_true", help="Disable idle shutdown")
    for action in ("pair", "browsers", "revoke"):
        control = subparsers.add_parser(action)
        control.add_argument("--root", default=f"{TASK_ROOT_DIRNAME}/")
        if action == "pair":
            control.add_argument("--port", type=int)
        if action == "revoke":
            control.add_argument("browser_id")
        if action == "browsers":
            control.add_argument("--all", action="store_true")

    # --- stop ---
    stop_p = subparsers.add_parser(
        "stop", help="Stop the background dashboard server for this repo"
    )
    stop_p.add_argument(
        "--root",
        default=f"{TASK_ROOT_DIRNAME}/",
        help=f"Path to the task root directory (default: {TASK_ROOT_DIRNAME}/ in cwd)",
    )

    # --- generate (backward compat) ---
    gen_p = subparsers.add_parser("generate", help="Generate a static HTML dashboard")
    gen_p.add_argument(
        "--task-root",
        "--plan-root",
        required=True,
        help="Path to the task root directory",
    )
    gen_p.add_argument(
        "--output",
        default="",
        help="Output HTML path (default: <task-root>/dashboard.html)",
    )
    gen_p.add_argument(
        "--root",
        dest="subtree_root",
        default="",
        help="Task path to scope the export to (default: whole tree)",
    )
    gen_p.add_argument(
        "--repo-file-base",
        default="",
        help="Repository browser base for file links, e.g. https://github.com/owner/repo/blob/sha",
    )
    gen_p.add_argument(
        "--repo-file-prefix",
        dest="repo_root_prefix",
        default="",
        help="Resolved root's path relative to the repo root for --repo-file-base "
             "links, e.g. docs/showcase-demo. Default: the root basename.",
    )
    gen_p.add_argument(
        "--doc-mode",
        action="store_true",
        help="Render as a documentation site (suppress task-workflow chrome)",
    )
    gen_p.add_argument(
        "--doc-local-link",
        dest="doc_local_links",
        action="append",
        default=[],
        metavar="BASENAME",
        help="Doc-mode only: a sibling artifact (e.g. demo-tree.html) the build "
             "emits beside the site; body links to it stay relative instead of "
             "being rebased to --repo-file-base. Repeatable.",
    )

    args = parser.parse_args(argv)
    if getattr(args, "link", False) and args.foreground:
        # A foreground server shares its output with its logs.
        parser.error("--link is for the default background launch, not --foreground")
    return args


def main(argv: list[str] | None = None) -> None:
    raw = sys.argv[1:] if argv is None else argv
    if raw and raw[0] == "dashboard":
        # The task-tree wrapper routes the user-facing `dashboard …` surface
        # here (so the web stack stays off cli.py's hot path) but the surface
        # translation (export→generate, default→serve, artifact, root
        # auto-detect) is single-sourced in cli.py. Delegate to it; cli's
        # dashboard handler re-enters this module in-process with the
        # serve/stop/generate argv it speaks.
        import cli

        cli.main(raw)
        return

    args = parse_args(argv)

    if args.command == "serve":
        if args.keep_alive:
            args.idle_timeout = 0
        if args.local and args.host != "127.0.0.1":
            sys.exit("--local requires the default loopback host")
        _dashboard_state.TASK_ROOT = Path(args.root).resolve()
        _dashboard_state.DOC_MODE = args.doc_mode

        if not _dashboard_state.TASK_ROOT.exists():
            print(f"Error: task root not found: {_dashboard_state.TASK_ROOT}", file=sys.stderr)
            sys.exit(1)

        git_common_dir = get_git_common_dir()
        # Report the launcher-supplied identity when present so /healthz matches
        # the token the supervisor probes against; else derive it here.
        _dashboard_state.REPO_ID = args.repo_id or _dashboard_launch._repo_id(git_common_dir, _dashboard_state.TASK_ROOT)
        port = args.port if args.port is not None else _dashboard_launch._default_port(_dashboard_state.TASK_ROOT, git_common_dir)
        url = _dashboard_launch._dashboard_url(port, _dashboard_state.TASK_ROOT, args.host, args.route or "")

        if args.foreground:
            # Blocking console mode: logs on stdout, Ctrl+C or idle self-exit.
            if args.idle_timeout is not None:
                _dashboard_live.IDLE_TIMEOUT = args.idle_timeout
            if (not _dashboard_state.DOC_MODE and args.host == "127.0.0.1" and os.name == "posix"
                    and os.environ.get("SUPERRA_DASHBOARD_LOCAL") != "1"):
                try:
                    _dashboard_state._remote = dashboard_remote.Remote(app, _dashboard_state.TASK_ROOT, _dashboard_state.REPO_ID, args.local, _dashboard_live.IDLE_TIMEOUT == 0, url, git_common_dir)
                except (ValueError, OSError, subprocess.SubprocessError):
                    print("Local only: check dashboard state permissions", file=sys.stderr)
            if args.port is None:
                source = git_common_dir if git_common_dir else str(_dashboard_state.TASK_ROOT)
                print(f"Starting dashboard at {url} (port derived from {source})")
            else:
                print(f"Starting dashboard at {url}")
            print(f"Watching: {_dashboard_state.TASK_ROOT}")
            if not args.no_open:
                _dashboard_launch._open_browser_async(url)
            serve(port, host=args.host)
        else:
            # Default: detach a background server, wait for bind, return.
            rc = _dashboard_launch.serve_background(
                _dashboard_state.TASK_ROOT,
                port,
                git_common_dir,
                host=args.host,
                open_browser=not args.no_open,
                idle_timeout=args.idle_timeout,
                doc_mode=args.doc_mode,
                local=args.local,
                route=args.route or "",
                link=args.link,
            )
            sys.exit(rc)

    elif args.command in ("pair", "browsers", "revoke"):
        root, common = Path(args.root).resolve(), get_git_common_dir()
        repo_id = _dashboard_launch._repo_id(common, root)
        pid = 0
        if args.command == "pair":
            pid, port, _ = _dashboard_launch._read_pid_port(_dashboard_launch._pid_file(root, common))
            if args.port is not None:
                pid, port = None, args.port
            port = port or _dashboard_launch._default_port(root, common)
            probe = _dashboard_launch._probe_dashboard(port)
            if not probe or probe[1] or probe[2] != repo_id or (pid and pid != probe[0]):
                sys.exit("No matching local dashboard. Run superra dashboard first.")
            pid = probe[0]
        try:
            dashboard_remote.manage(repo_id, pid, args.command, getattr(args, "browser_id", None),
                                    getattr(args, "all", False))
        except (ValueError, OSError, KeyError) as exc:
            sys.exit("No matching Tailscale dashboard." if isinstance(exc, OSError) else str(exc))

    elif args.command == "stop":
        task_root = Path(args.root).resolve()
        git_common_dir = get_git_common_dir()
        rc = _dashboard_launch.stop_background(task_root, git_common_dir)
        sys.exit(rc)

    elif args.command == "generate":
        task_root = Path(args.task_root)
        if not task_root.exists():
            print(f"Error: task root not found: {task_root}", file=sys.stderr)
            sys.exit(1)
        output = Path(args.output) if args.output else None
        subtree_root = args.subtree_root or None
        try:
            _dashboard_export.generate_dashboard(
                task_root, output, root=subtree_root,
                repo_file_base=args.repo_file_base,
                repo_root_prefix=args.repo_root_prefix,
                doc_mode=args.doc_mode,
                doc_local_links=args.doc_local_links,
            )
        except KeyError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            sys.exit(1)

    else:
        # No subcommand given — print help
        parse_args(["--help"])


if __name__ == "__main__":
    main()
