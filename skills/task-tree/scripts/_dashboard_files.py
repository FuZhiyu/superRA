"""Project files and task attachments: serving, previewing and opening them."""

from __future__ import annotations

import asyncio
import mimetypes
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path, PurePosixPath
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, Response, StreamingResponse

import _dashboard_access
import _dashboard_repro
import _dashboard_state
from _dashboard_state import WorktreeState
import _artifacts as artifacts
import _data_preview
import _online_only

router = APIRouter()

# Executable used for a ``target: "editor"`` open, overridable for a VS Code fork
# (``cursor``, ``code-insiders``, ``codium``).
EDITOR_ENV_VAR = "SUPERRA_EDITOR"
DEFAULT_EDITOR = "code"


# --- Route: GET /files/{path} ----------------------------------------------

FILES_SANDBOX = "sandbox allow-scripts allow-popups allow-forms allow-modals allow-downloads"


def _project_path(state: WorktreeState, path: str) -> Path:
    """The real file behind *path*, when the dashboard may serve or open it.

    Readable: anything reached by walking down the project tree, following the
    symlinks in it (a symlinked data folder is the researcher's own inclusion),
    or a path the reproduction graph declares, and anything inside one.  ``..``
    is refused outright: written out it can climb back through a symlinked
    folder that the OS resolves somewhere else.
    """
    if "\0" in path:
        raise HTTPException(status_code=400, detail="Invalid path")
    if ".." in PurePosixPath(path).parts:
        raise HTTPException(status_code=403, detail="Access denied")
    root = Path(state.project_root)
    target = Path(os.path.normpath(root / path))
    if not (target.is_relative_to(root) or any(
        target == declared or target.is_relative_to(declared)
        for declared in _declared_repro_paths(state)
    )):
        raise HTTPException(status_code=403, detail="Access denied")
    return target.resolve()


def _declared_repro_paths(state: WorktreeState) -> set[Path]:
    """Absolute paths the reproduction graph names outside the project root."""
    try:
        graph = _dashboard_repro._repro_graph(state)
    except Exception:
        return set()
    refs = [ref for step in graph.steps for ref in (
        *step.deps, *(o.path for o in step.outs), *(o.sidecar for o in step.outs if o.sidecar),
    )]
    return {Path(os.path.normpath(ref.resolved)) for ref in refs if os.path.isabs(ref.resolved)}


@router.get("/files/{path:path}")
async def serve_file(path: str, request: Request):
    """Serve files from the project root (for image embeds in markdown)."""
    state = await _dashboard_state.resolve_worktree(request)
    resolved = await asyncio.to_thread(_project_path, state, path)
    if not resolved.is_file():
        raise HTTPException(status_code=404, detail="File not found")

    # A project page that runs scripts gets an opaque origin, so it cannot pass
    # the same-origin gate of the routes that start processes or write files.
    media_type = mimetypes.guess_type(resolved.name)[0] or ""
    renders = media_type == "text/html" or media_type.endswith("xml")  # HTML, SVG, XHTML, any XML
    return FileResponse(str(resolved), headers={"Content-Security-Policy": FILES_SANDBOX} if renders else None)


# --- Route: GET /api/file-peek ---------------------------------------------
#
# The step-file hover card and in-page file view.  Answers from one stat plus a
# bounded head read, so the cost is flat in file size; the entry carries the same
# ``previewable`` / ``download_only`` policy as a task attachment, and the page
# loads the file itself from /files/ only when it is previewable.  An online-only
# file or folder (Dropbox, Box, iCloud...) answers from the stat alone: reading
# or listing it would download it.

PEEK_HEAD_BYTES = 4096
PEEK_DIR_ENTRIES = 1000
_PEEK_TEXT_KINDS = {"text", "markdown", "python", "julia", "r"}


def _file_peek(resolved: Path, path: str) -> dict:
    try:
        info = resolved.stat()
    except OSError:
        return {"exists": False}
    if _online_only.is_online_only(resolved, info):
        return {"exists": True, "online_only": True, "kind": "directory" if resolved.is_dir() else "file",
                # A legacy Dropbox placeholder reports size 0, so only SF_DATALESS knows its size.
                "size": info.st_size if _online_only.file_flags(info) & _online_only.SF_DATALESS and not resolved.is_dir() else None,
                "mtime_ns": info.st_mtime_ns}
    if resolved.is_dir():
        with os.scandir(resolved) as entries:
            count = sum(1 for _, _ in zip(range(PEEK_DIR_ENTRIES + 1), entries))
        return {"exists": True, "kind": "directory", "entries": min(count, PEEK_DIR_ENTRIES),
                "entries_capped": count > PEEK_DIR_ENTRIES, "mtime_ns": info.st_mtime_ns}
    if not resolved.is_file():
        return {"exists": True, "kind": "special", "mtime_ns": info.st_mtime_ns}
    try:
        entry = artifacts.describe_resolved(resolved, path)
    except FileNotFoundError:
        return {"exists": False}
    peek = {"exists": True, **entry.as_dict(),
            "max_preview_bytes": artifacts.DEFAULT_ARTIFACT_LIMITS.max_preview_bytes}
    if peek["kind"] == "html":  # only an attachment renders in the artifact frame
        peek.update(kind="text", previewable=False, download_only=True)
    if peek["kind"] in _PEEK_TEXT_KINDS:
        try:
            with open(resolved, "rb") as fh:
                head = fh.read(PEEK_HEAD_BYTES)
        except OSError:
            return peek
        if b"\0" not in head:
            peek["head"] = head.decode("utf-8", errors="replace")
            peek["truncated"] = info.st_size > len(head)
    return peek


@router.get("/api/file-peek")
async def file_peek(request: Request, path: str = ""):
    """One project file as an attachment-shaped entry plus its opening bytes."""
    state = await _dashboard_state.resolve_worktree(request)
    resolved = await asyncio.to_thread(_project_path, state, path)
    return await asyncio.to_thread(_file_peek, resolved, path)


def _preview_data_file(path: Path, extension: str, cancelled=None, *, hover=False):
    try:
        info = path.stat()
    except OSError:
        raise HTTPException(status_code=404, detail="File unavailable.") from None
    if _online_only.is_online_only(path, info):
        raise HTTPException(status_code=409, detail="This file is online-only.")
    if extension not in _data_preview.EXTENSIONS or not path.is_file():
        raise HTTPException(status_code=415, detail="This file format has no table preview.")
    try:
        data = (_data_preview.read_csv(path) if extension == ".csv"
                else _data_preview.read_binary(path, extension, cancelled))
        if hover:
            data["columns"] = data["columns"][:5]
            data["types"] = data["types"][:5]
            data["rows"] = [row[:5] for row in data["rows"][:5]]
        return Response(_data_preview.preview_json(data), media_type="application/json")
    except (_data_preview.PreviewError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except (OSError, subprocess.SubprocessError):
        raise HTTPException(status_code=422, detail="Could not open a preview for this file.") from None


@router.post("/api/data-preview")
async def data_preview(request: Request):
    body = await _dashboard_access._same_origin_json(request, _dashboard_access._is_trusted_authority)
    path = body.get("path")
    if not isinstance(path, str) or not path:
        raise HTTPException(status_code=400, detail="Expected a file path.")
    state = await _dashboard_state.resolve_worktree(request)
    resolved = await asyncio.to_thread(_project_path, state, path)
    extension = Path(path).suffix.lower()
    # The JSON body is fully consumed. A disconnect releases the single binary
    # reader slot when a hover ends or an embedded table leaves the reader.
    cancelled = threading.Event()
    async def watch_disconnect():
        while (await request.receive())["type"] != "http.disconnect":
            pass
        cancelled.set()

    watcher = asyncio.create_task(watch_disconnect())
    try:
        return await asyncio.to_thread(_preview_data_file, resolved, extension, cancelled,
                                       hover=body.get("hover") is True)
    finally:
        cancelled.set()
        watcher.cancel()
        await asyncio.gather(watcher, return_exceptions=True)


# --- Route: POST /api/open -------------------------------------------------
#
# Opening a file on the researcher's own machine is something the page cannot do:
# a browser can only fire a `vscode://` URI, which names one editor and cannot say
# "in this workspace".  The dashboard's server is by construction on the
# researcher's machine, so it is the component that can hand a path to the OS.


def _editor_executable() -> str | None:
    """Resolve the editor CLI, or None when none is on PATH."""
    return shutil.which(os.environ.get(EDITOR_ENV_VAR) or DEFAULT_EDITOR)


def _spawn(argv: list[str]) -> None:
    """Launch *argv* detached from this server's stdio.  No shell: the argument
    vector goes straight to ``execvp``, so a path never reaches a command line."""
    subprocess.Popen(  # noqa: S603 - argv form, shell=False
        argv,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _open_native_sync(path: Path) -> None:
    """Hand *path* to the OS default application for its type."""
    if sys.platform.startswith("win"):
        os.startfile(str(path))  # type: ignore[attr-defined]  # noqa: S606 - no shell
        return
    _spawn(["open" if sys.platform == "darwin" else "xdg-open", str(path)])


def _open_editor_sync(exe: str, folder: Path, path: Path) -> None:
    """Open *path* in the editor window already holding *folder*.

    The folder argument binds the file to that window; without it the editor uses
    whichever window was last focused.
    """
    _spawn([exe, str(folder), str(path)])


@router.post("/api/open")
async def open_local_path(request: Request):
    """Open a project-root-relative path on the server's host.

    ``target`` is ``"native"`` (the default application) or ``"editor"`` (this
    worktree's editor window). With no editor CLI on PATH the editor target answers
    ``{"status": "fallback", "uri": "vscode://file/…"}`` for the page to follow.
    *path* must already be percent-decoded.

    The route starts processes, so it accepts only same-origin JSON from a browser
    on this machine. The read and comment routes stay open to other machines.
    """
    if not _dashboard_access._is_local_viewer(request):
        raise HTTPException(status_code=403, detail="Opening files here is only for a browser on this machine")

    body = await _dashboard_access._same_origin_json(
        request, lambda authority: _dashboard_access._names_this_machine(request, _dashboard_access._authority_host(authority))
    )

    rel = body.get("path")
    target = body.get("target") or "native"
    if not isinstance(rel, str) or not rel:
        raise HTTPException(status_code=400, detail="Missing or invalid path")
    if target not in ("native", "editor"):
        raise HTTPException(status_code=400, detail=f"Unknown target: {target}")

    state = await _dashboard_state.resolve_worktree(request)
    project_resolved = Path(state.project_root).resolve()
    resolved = await asyncio.to_thread(_project_path, state, rel)
    # Files only, matching /files/.  A directory is not a surface the page sends,
    # and on macOS an .app bundle is a directory that `open` would execute.
    if not resolved.is_file():
        raise HTTPException(status_code=404, detail="File not found")

    if target == "editor":
        exe = await asyncio.to_thread(_editor_executable)
        if exe is None:
            return {"status": "fallback", "uri": f"vscode://file/{resolved}"}
        await asyncio.to_thread(_open_editor_sync, exe, project_resolved, resolved)
    else:
        await asyncio.to_thread(_open_native_sync, resolved)
    return {"status": "opened", "target": target}


# --- Companion-file routes -------------------------------------------------
# Query parameters keep the owning task and artifact path explicit instead of
# adding another greedy catch-all route beside /nav/{path} and /node/{path}.


def _raise_artifact_http_error(exc: Exception) -> None:
    if isinstance(exc, artifacts.ArtifactSecurityError):
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if isinstance(exc, artifacts.ArtifactPathError):
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if isinstance(exc, FileNotFoundError):
        raise HTTPException(status_code=404, detail="Artifact not found") from exc
    raise exc


@router.get("/api/artifacts")
async def artifact_manifest(request: Request, task: str = ""):
    """Return the bounded companion manifest for one task in the selected worktree."""
    state = await _dashboard_state.resolve_worktree(request)
    owner = _dashboard_state._find_task(state, task)
    if owner is None:
        raise HTTPException(status_code=404, detail=f"Task not found: {task}")
    manifest = await asyncio.to_thread(
        artifacts.build_manifest, state.task_root, owner
    )
    if manifest.get("unavailable_reason"):
        raise HTTPException(status_code=404, detail="Task has no artifact workspace")
    return manifest


async def _artifact_item(request: Request, task: str, path: str):
    """The worktree, owning task, and description of one requested companion."""
    state = await _dashboard_state.resolve_worktree(request)
    owner = _dashboard_state._find_task(state, task)
    if owner is None:
        raise HTTPException(status_code=404, detail=f"Task not found: {task}")
    try:
        resolved = await asyncio.to_thread(
            artifacts.resolve_artifact, state.task_root, owner, path
        )
        item = artifacts.describe_resolved(resolved, path)
    except (
        artifacts.ArtifactPathError,
        artifacts.ArtifactSecurityError,
        FileNotFoundError,
    ) as exc:
        _raise_artifact_http_error(exc)
        raise AssertionError("unreachable")
    return state, owner, item


async def _artifact_preview_bytes(state, owner, path: str, item) -> bytes:
    """One companion's bytes under the preview cap, or the 413 that names it."""
    too_large = HTTPException(
        status_code=413,
        detail={
            "reason": "preview-byte-limit",
            "size": item.size,
            "max_bytes": artifacts.DEFAULT_ARTIFACT_LIMITS.max_preview_bytes,
        },
    )
    if not item.previewable:
        raise too_large
    try:
        return await asyncio.to_thread(
            artifacts.read_artifact_bytes,
            state.task_root,
            owner,
            path,
            max_bytes=artifacts.DEFAULT_ARTIFACT_LIMITS.max_preview_bytes,
        )
    except artifacts.ArtifactTooLargeError as exc:
        raise too_large from exc
    except (
        artifacts.ArtifactSecurityError,
        FileNotFoundError,
    ) as exc:
        _raise_artifact_http_error(exc)
        raise AssertionError("unreachable")


@router.get("/api/artifact")
async def artifact_content(
    request: Request,
    task: str = "",
    path: str = "",
    download: bool = False,
):
    """Preview or download one companion from its owning task and worktree.

    HTML or XML, by media type, always downloads here: an HTML attachment
    renders only through ``/api/artifact-frame``.
    """
    state, owner, item = await _artifact_item(request, task, path)
    as_download = download or item.download_only or artifacts.renders_markup(item.mime)
    headers = {
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "no-store",
    }
    if not as_download:
        raw = await _artifact_preview_bytes(state, owner, path, item)
        headers["Content-Disposition"] = (
            f"inline; filename*=UTF-8''{quote(item.name, safe='')}"
        )
        return Response(content=raw, media_type=item.mime, headers=headers)

    try:
        handle = await asyncio.to_thread(
            artifacts.open_artifact_file,
            state.task_root,
            owner,
            path,
        )
    except (
        artifacts.ArtifactSecurityError,
        FileNotFoundError,
    ) as exc:
        _raise_artifact_http_error(exc)
        raise AssertionError("unreachable")
    headers["Content-Disposition"] = (
        f"attachment; filename*=UTF-8''{quote(item.name, safe='')}"
    )
    return StreamingResponse(
        artifacts.iter_artifact_file(handle),
        media_type=item.mime,
        headers=headers,
    )


@router.get("/api/artifact-frame")
async def artifact_frame(
    request: Request,
    task: str = "",
    path: str = "",
    theme: str = "",
):
    """Render one HTML companion for the pane's iframe or a new tab.

    The response's own CSP sandboxes it without ``allow-same-origin``, so the
    page runs in an opaque origin whether or not a frame wraps it.
    """
    state, owner, item = await _artifact_item(request, task, path)
    if item.kind != "html":
        raise HTTPException(status_code=404, detail="Not an HTML attachment")
    raw = await _artifact_preview_bytes(state, owner, path, item)
    return Response(
        content=artifacts.inject_theme_script(raw, theme),
        media_type="text/html",
        headers={
            "Content-Security-Policy": f"sandbox {artifacts.HTML_FRAME_SANDBOX}; {artifacts.HTML_FRAME_CSP}",
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
            "Content-Disposition": f"inline; filename*=UTF-8''{quote(item.name, safe='')}",
        },
    )
