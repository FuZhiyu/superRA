#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["fastapi", "uvicorn[standard]", "jinja2", "watchfiles", "pyyaml"]
#
# [tool.uv]
# exclude-newer = "2026-10-10T00:00:00Z"
# ///
"""Task dashboard: the live server and the standalone export.

    uv run --script plan_dashboard.py dashboard [export | stop | …] [options]

cli.py defines the options. This script holds the page, task and comment routes
and the functions behind each command; the _dashboard_*.py modules beside it
hold the rest.
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
from contextlib import asynccontextmanager
from pathlib import Path

# ---------------------------------------------------------------------------
# Ensure sibling modules are importable
# ---------------------------------------------------------------------------
sys.path.insert(0, str(Path(__file__).parent))

import _approval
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

    The launcher reads the PID, serve mode, repository identity, version and options here,
    so it can reuse a server whose PID file is missing, never adopts another
    repository's dashboard on the same port, and replaces an older server.
    """
    return {
        "service": "superra-dashboard",
        "pid": os.getpid(),
        "doc_mode": _dashboard_state.DOC_MODE,
        "repo_id": _dashboard_state.REPO_ID,
        "version": _dashboard_launch.VERSION,
        "options": _dashboard_state.OPTIONS,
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


async def _approval_target(path: str, request: Request) -> tuple[Path, str]:
    """The task tree and task of an approval request, where this server lets the page change anything."""
    if not _dashboard_repro._repro_actions_enabled():
        raise HTTPException(status_code=403, detail="Approval is disabled on this server")
    state = await _dashboard_state.resolve_worktree(request)
    if _dashboard_state._find_task(state, path) is None:
        raise HTTPException(status_code=404, detail=f"Task not found: {path}")
    return Path(state.task_root), path


@app.get("/api/task/{path:path}/approval")
async def approval_state(path: str, request: Request):
    """Whether the researcher can approve the task now, read from its file (`_approval.read_state`)."""
    target = await _approval_target(path, request)
    try:
        return await asyncio.to_thread(_approval.read_state, *target)
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=409, detail=f"The task file cannot be read: {exc}")


@app.post("/api/task/{path:path}/approval")
async def change_approval(path: str, request: Request):
    """Approve the task as the researcher (`action: approve` with the `seen` version), or undo an approval.

    A refusal is a 409 whose detail the page shows; nothing is then written.
    """
    body = await _dashboard_access._same_origin_json(request, _dashboard_access._is_trusted_authority)
    target = await _approval_target(path, request)
    action, seen = body.get("action"), body.get("seen")
    if not isinstance(action, str) or action not in _approval.AFTER:
        raise HTTPException(status_code=400, detail="Expected the action approve or undo")
    try:
        return await asyncio.to_thread(_approval.change, *target, action, seen if isinstance(seen, str) else "")
    except _approval.Refused as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=409, detail=f"The task file cannot be read or written: {exc}")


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


# Switching worktrees is a client navigation to another ``?wt=`` URL. No route
# changes the worktree for other pages.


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


def launch(
    root: Path,
    *,
    port: int | None = None,
    host: str = "127.0.0.1",
    local: bool = False,
    keep_alive: bool = False,
    no_open: bool = False,
    route: str = "",
    link: bool = False,
    foreground: bool = False,
    doc_mode: bool = False,
    idle_timeout: float | None = None,
    repo_id: str | None = None,
) -> None:
    """Start the live dashboard for *root*: in this terminal, or by default in the background.

    The background launcher passes *idle_timeout* and *repo_id* to the server it spawns.
    """
    if keep_alive:
        idle_timeout = 0
    if local and host != "127.0.0.1":
        sys.exit("--local requires the default loopback host")
    root = root.resolve()
    _dashboard_state.TASK_ROOT = root
    _dashboard_state.DOC_MODE = doc_mode
    _dashboard_state.OPTIONS = {"idle_timeout": idle_timeout, "local": local}

    if not root.exists():
        print(f"Error: task root not found: {root}", file=sys.stderr)
        sys.exit(1)

    git_common_dir = get_git_common_dir()
    # Report the launcher-supplied identity when present so /healthz matches
    # the token the supervisor probes against; else derive it here.
    _dashboard_state.REPO_ID = repo_id or _dashboard_launch._repo_id(git_common_dir, root)
    derived_port = port is None
    if derived_port:
        port = _dashboard_launch._default_port(root, git_common_dir)

    if not foreground:
        # Default: detach a background server, wait for bind, return.
        sys.exit(_dashboard_launch.serve_background(
            root,
            port,
            git_common_dir,
            host=host,
            open_browser=not no_open,
            idle_timeout=idle_timeout,
            doc_mode=doc_mode,
            local=local,
            route=route,
            link=link,
        ))

    # Blocking console mode: logs on stdout, Ctrl+C or idle self-exit.
    url = _dashboard_launch._dashboard_url(port, root, host, route)
    if idle_timeout is not None:
        _dashboard_live.IDLE_TIMEOUT = idle_timeout
    if dashboard_remote.supported(host, doc_mode):
        try:
            _dashboard_state._remote = dashboard_remote.Remote(
                app, root, _dashboard_state.REPO_ID, local, _dashboard_live.IDLE_TIMEOUT == 0, url, git_common_dir)
        except (ValueError, OSError, subprocess.SubprocessError):
            print("Local only: check dashboard state permissions", file=sys.stderr)
    source = f" (port derived from {git_common_dir or root})" if derived_port else ""
    print(f"Starting dashboard at {url}{source}")
    print(f"Watching: {root}")
    if not no_open:
        _dashboard_launch._open_browser_async(url)
    serve(port, host=host)


def manage_browsers(root: Path, action: str, *, port: int | None = None,
                    browser_id: str | None = None, all_browsers: bool = False) -> None:
    """`pair`, `browsers` or `revoke` on the dashboard running for *root*."""
    root, common = root.resolve(), get_git_common_dir()
    repo_id = _dashboard_launch._repo_id(common, root)
    pid = 0
    if action == "pair":
        pid, known_port, _ = _dashboard_launch._read_pid_port(_dashboard_launch._pid_file(root, common))
        if port is not None:
            pid, known_port = None, port
        port = known_port or _dashboard_launch._default_port(root, common)
        probe = _dashboard_launch._probe_dashboard(port)
        if not probe or probe[1] or probe[2] != repo_id or (pid and pid != probe[0]):
            sys.exit("No matching local dashboard. Run superra dashboard first.")
        pid = probe[0]
    try:
        dashboard_remote.manage(repo_id, pid, action, browser_id, all_browsers)
    except (ValueError, OSError, KeyError) as exc:
        sys.exit("No matching Tailscale dashboard." if isinstance(exc, OSError) else str(exc))


def stop(root: Path) -> None:
    """Stop the background dashboard of this repo."""
    sys.exit(_dashboard_launch.stop_background(root.resolve(), get_git_common_dir()))


def export(root: Path, output: str = "", subtree: str = "", **options) -> None:
    """Write the standalone page; *options* go to `generate_dashboard`."""
    if not root.exists():
        print(f"Error: task root not found: {root}", file=sys.stderr)
        sys.exit(1)
    try:
        _dashboard_export.generate_dashboard(root, Path(output) if output else None, root=subtree or None, **options)
    except KeyError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)


# `generate` calls the tree --task-root and the exported part of it --root.
_GENERATE_OPTIONS = {"--task-root": "--root", "--plan-root": "--root", "--root": "--subtree"}
_GENERATE_USAGE = ("usage: plan_dashboard.py generate --task-root TREE [--root SUBTREE] [options]\n"
                   "Older name of `superra dashboard export`, whose --root and --subtree these are.")


def main(argv: list[str] | None = None) -> None:
    """Hand the arguments to cli.py, which defines the options and calls back here.

    The wrapper passes `dashboard …`. The other verbs are this script's own:
    `serve` starts the server, as the background launcher does, and `generate`
    is the older name of `dashboard export`.
    """
    import cli

    raw = list(sys.argv[1:] if argv is None else argv) or ["--help"]
    verb = raw[0]
    if verb == "generate":
        options = [arg.partition("=") for arg in raw[1:]]
        if not {name for name, _, _ in options} & {"--task-root", "--plan-root"}:
            helped = {"-h", "--help"} & set(raw)
            print(_GENERATE_USAGE + "\n", file=sys.stdout if helped else sys.stderr)
            if not helped:
                sys.exit(2)
        raw = ["export", *(_GENERATE_OPTIONS.get(name, name) + eq + value for name, eq, value in options)]
    elif verb in ("dashboard", "serve"):
        raw = raw[1:]
    cli.main(["dashboard", *raw], server_child=verb == "serve")


if __name__ == "__main__":
    # cli.py imports this module by name: hand it the running one, not a second app.
    sys.modules["plan_dashboard"] = sys.modules["__main__"]
    main()
