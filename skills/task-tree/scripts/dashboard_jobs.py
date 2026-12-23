"""Worktree-local build jobs. The child persists its outcome even if the server exits."""

from __future__ import annotations

import json
import os
import shlex
import signal
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

from _repro_store import (
    ReproStateError, adopt_root_state, atomic_json, ensure_state_dir, lock_holder, runner_paths,
)

RESULT_FILENAME = "dashboard-result.json"
REPRO_LOG_TAIL_BYTES = 64 * 1024
BUILD_JOB_FILENAME = "dashboard-build.json"
BUILD_LOG_FILENAME = "dashboard-build.log"
# A just-spawned runner has not taken the lock yet; trust its live pid this long.
BUILD_STARTUP_GRACE = 30.0
BUILD_LOG_TAIL_LINES = 40
BUILD_DETAIL_LINES = 12
STEP_LOG_LINES = 12  # the end of a failed step's output, kept with the result
_build_start_lock = threading.Lock()


def _build_args(target: str, only: bool, force: bool) -> list[str]:
    """`build` arguments; `--` keeps a target from ever parsing as a flag."""
    return (["--only"] if only else []) + (["--force"] if force else []) + ["--", target]


def _login_env(project_root: Path) -> dict[str, str]:
    """The researcher's login-shell environment, so a build sees the toolchain
    their terminal does (Julia, conda, ``PATH``) rather than this server's,
    which is often an agent hook's.  Falls back to this process's environment."""
    shell = os.environ.get("SHELL") or "/bin/sh"
    marker = b"\0__SUPERRA_ENV__\0"
    env = dict(os.environ)
    try:
        out = subprocess.run(  # noqa: S603 - argv form; the command text is constant
            [shell, "-l", "-i", "-c", "printf '\\0__SUPERRA_ENV__\\0'; env -0"],
            stdin=subprocess.DEVNULL, capture_output=True, timeout=30, check=False,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        out = b""
    _, found, tail = out.partition(marker)
    if found:
        env = {}
        for item in tail.split(b"\0"):
            key, eq, value = item.partition(b"=")
            if eq and key:
                env[key.decode(errors="replace")] = value.decode(errors="replace")
    env["PWD"] = str(project_root)
    env.pop("OLDPWD", None)
    env["PYTHONUNBUFFERED"] = "1"  # the log keeps the runner's line order as it runs
    return env


def _job_file(paths) -> Path:
    return paths.state_dir / BUILD_JOB_FILENAME


def _read_job(paths) -> dict | None:
    try:
        job = json.loads(_job_file(paths).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return job if isinstance(job, dict) else None


def _write_job(paths, job: dict) -> None:
    atomic_json(_job_file(paths), job)


def _job_alive(job: dict | None, holder: int | None) -> bool:
    """True while the page's job is the build running here: its process group holds
    the mutation lock, or it was spawned moments ago and has not taken it yet.
    A recycled pid fails the group check."""
    if not job or "returncode" in job or type(job.get("pid")) is not int:
        return False
    try:
        if job["pid"] <= 0 or os.getpgid(job["pid"]) != job["pid"]:
            return False
    except (OSError, OverflowError):
        return False
    if holder:
        try:
            return os.getpgid(holder) == job["pid"]
        except OSError:
            return False
    return time.time() - job.get("started_at", 0) < BUILD_STARTUP_GRACE


def _reap_build(proc: subprocess.Popen, paths, job: dict) -> None:
    returncode = proc.wait()
    with _build_start_lock:
        current = _read_job(paths)
        if current and current.get("id") == job["id"]:
            if current.get("stop_requested") and returncode == -signal.SIGTERM:
                # The child may have exited before installing its interruption handler.
                current["interrupted"] = True
            _write_job(paths, dict(current, returncode=returncode, ended_at=time.time()))


def _start_build_sync(state, target: str, only: bool, force: bool) -> dict:
    """Spawn one `superra repro build` for the page's worktree; refuse a second."""
    project_root = Path(state.project_root)
    adopt_root_state(project_root, state.task_root)
    paths = runner_paths(project_root, state.task_root)
    args = _build_args(target, only, force)
    with _build_start_lock:
        holder = lock_holder(paths)
        if holder is not None or _job_alive(_read_job(paths), holder):
            raise ReproStateError("another reproduction build or acceptance mutation is running")
        ensure_state_dir(paths)
        paths.logs_dir.mkdir(parents=True, exist_ok=True)
        job_id = uuid.uuid4().hex
        argv = [sys.executable, str(Path(__file__).resolve()), job_id, str(paths.state_dir),
                "--root", str(state.task_root), "build", *args]
        with (paths.logs_dir / BUILD_LOG_FILENAME).open("wb") as log:
            proc = subprocess.Popen(  # noqa: S603 - argv form, shell=False
                argv, cwd=project_root, env=_login_env(project_root),
                stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        job = {
            "id": job_id,
            "pid": proc.pid,
            "target": target,
            "only": only,
            "force": force,
            "command": "superra repro build " + " ".join(
                a if a.startswith("--") else shlex.quote(a) for a in args if a != "--"),
            "started_at": time.time(),
            "log": f"{paths.ref(paths.state_dir)}/logs/{BUILD_LOG_FILENAME}",
        }
        _write_job(paths, job)
    threading.Thread(target=_reap_build, args=(proc, paths, job), daemon=True).start()
    return job


def _run_records(paths) -> dict[str, dict]:
    records = {}
    for record_file in sorted(paths.runs_dir.glob("*.json")):
        try:
            record = json.loads(record_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(record, dict):
            records[record_file.stem] = record
    return records


def _ran_since(job: dict, covered: dict | None, records: dict[str, dict]) -> bool:
    """Whether a step *job* covered has run again. A job that ended before it could name its steps covers them all."""
    return any(record.get("pid") != job.get("pid") and (record.get("started_at") or 0) > job.get("started_at", 0)
               for name, record in records.items() if covered is None or name in covered)


def last_build(paths) -> tuple[str, dict] | None:
    """The page's last finished build and the steps it covered, each with whether it was left current."""
    job = _read_job(paths)
    covered = (_read_result(paths, job) or {}).get("covered") if job else None
    return (job["id"], covered) if covered else None


def outdated_build(last: tuple[str, dict] | None, steps: list[dict]) -> str | None:
    """The id of *last* when a step it covered is current and was not, or the reverse. *steps* must be read after *last*."""
    own = {row["name"]: row["local_status"] == "fresh" for row in steps}
    return last[0] if last and any(left is not None and own.get(name, left) != left for name, left in last[1].items()) else None


def _build_state_sync(state) -> dict:
    """Whether a build is running here, the page's last build, and the executing steps.

    The job is `outdated` once a step it covered has run again, and `ran_at` is when any step last started.
    """
    paths = runner_paths(Path(state.project_root), state.task_root)
    holder = lock_holder(paths)
    job = _read_job(paths)
    records = _run_records(paths)
    running = holder is not None
    if job is not None:
        result = _read_result(paths, job)
        covered = result.pop("covered", None) if result else None
        if result:
            job.update(result)
        job["alive"] = _job_alive(job, holder)
        job["outdated"] = not job["alive"] and _ran_since(job, covered, records)
        running = running or job["alive"]
        tail = _log_tail(paths.logs_dir / BUILD_LOG_FILENAME, BUILD_LOG_TAIL_LINES, REPRO_LOG_TAIL_BYTES)
        if not result:
            # With no result and no reaper, as after the server restarted, the stop request is what is known.
            job["interrupted"] = bool(job.get("interrupted") or (job.get("stop_requested") and not job["alive"]))
            summary = "Stopped before a result was recorded." if job.get("interrupted") else "Build result unavailable. See the log."
            job.update(summary="" if job["alive"] else summary, detail=[])
        job["log_tail"] = tail
    steps = [{"name": name, "started_at": record.get("started_at")} for name, record in records.items()
             if holder and record.get("outcome") in ("running", "pending") and record.get("pid") == holder]
    return {"running": running, "job": job, "steps": steps,
            "ran_at": max((record.get("started_at") or 0 for record in records.values()), default=0)}


def _stop_build_sync(state, expected_id: str | None = None) -> dict:
    paths = runner_paths(Path(state.project_root), state.task_root)
    with _build_start_lock:
        job = _read_job(paths)
        if not _job_alive(job, lock_holder(paths)):
            raise ReproStateError("No build started from the dashboard is running")
        if expected_id is not None and job.get("id") != expected_id:
            raise ReproStateError("Stop skipped. A different build is running.")
        try:
            os.killpg(int(job["pid"]), signal.SIGTERM)  # its own group: start_new_session
        except (OSError, ValueError) as exc:
            raise ReproStateError(f"Could not stop the build: {exc}")
        _write_job(paths, dict(job, stop_requested=True))
    return {"status": "stopping", "pid": job["pid"]}


def _log_tail(log_path: Path, lines: int = 20, max_bytes: int | None = None) -> str:
    """Return the last *lines* lines of the log file, or '' if unreadable.

    *max_bytes* reads only that much from the end of the file, so a caller
    tailing a log it did not write (a build step's stdout can run to megabytes)
    never pulls the whole thing into memory. The first line of a truncated read
    may be a partial line and is dropped.
    """
    try:
        if max_bytes is None:
            text = log_path.read_text(encoding="utf-8", errors="replace")
        else:
            with log_path.open("rb") as handle:
                handle.seek(0, os.SEEK_END)
                size = handle.tell()
                handle.seek(max(0, size - max_bytes))
                chunk = handle.read()
            text = chunk.decode("utf-8", errors="replace")
            if size > max_bytes:
                text = text.split("\n", 1)[-1]
    except OSError:
        return ""
    return "\n".join(text.splitlines()[-lines:])


def _read_result(paths, job):
    try:
        result = json.loads((paths.state_dir / RESULT_FILENAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if isinstance(result, dict) and job.get("id") and result.get("id") == job["id"]:
        return {key: result[key] for key in ("returncode", "ended_at", "summary", "detail", "counts", "interrupted",
                                             "failed", "stopped", "cannot", "behind", "checked", "covered") if key in result}
    return None


def _run_job(job_id, state_dir, argv):
    from repro_run import main

    result = {"id": job_id, "summary": "Build result unavailable. See the log.", "detail": []}
    code = 0
    try:
        main(argv, build_result=result)
    except SystemExit as exc:
        code = exc.code
    for row in result.get("failed", ())[:1]:  # kept here, since a later run rewrites the step's own log
        if row["ran"]:
            row["log"] = _log_tail(Path(state_dir) / "logs" / f"{row['name']}.log", STEP_LOG_LINES, REPRO_LOG_TAIL_BYTES)
    detail = result["detail"]
    if len(detail) > BUILD_DETAIL_LINES:
        detail = detail[:BUILD_DETAIL_LINES] + [f"… {len(detail) - BUILD_DETAIL_LINES} more line(s) in the log"]
    result.update(returncode=code, ended_at=time.time(), detail=[line[:1024] for line in detail],
                  summary=result["summary"][:1024])
    atomic_json(Path(state_dir) / RESULT_FILENAME, result)
    return code


if __name__ == "__main__":
    sys.exit(_run_job(sys.argv[1], sys.argv[2], sys.argv[3:]))
