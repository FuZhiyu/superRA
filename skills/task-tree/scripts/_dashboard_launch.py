"""Finding, starting and stopping the background server."""

from __future__ import annotations

import hashlib
import json
import os
import re
import signal
import socket
import subprocess
import sys
import time
import webbrowser
from pathlib import Path
from urllib.parse import quote

import _dashboard_state
import dashboard_remote
from _repro_store import lock_holder, runner_paths
from dashboard_jobs import _log_tail


def _installed_version() -> str | None:
    """The superRA version this code belongs to, or None outside a plugin."""
    for manifest in (".claude-plugin", ".codex-plugin"):
        try:
            found = json.loads((Path(__file__).resolve().parents[3] / manifest / "plugin.json").read_text(encoding="utf-8"))
            return str(found["version"])
        except (OSError, ValueError, KeyError, TypeError, IndexError):
            continue
    return None


VERSION = _installed_version()  # read at start: an update replaces the file under a running server


def _dashboard_url(
    port: int, task_root: Path, host: str = "127.0.0.1", route: str = ""
) -> str:
    """Return the reachable live URL scoped to *task_root*'s selector token."""
    wt_id = quote(_dashboard_state._worktree_id_for_task_root(task_root), safe="")
    return f"http://{_display_host(host)}:{port}/?wt={wt_id}{route}"


def _default_port(task_root: Path, git_common_dir: str | None = None) -> int:
    """The first port to try, 8100-8999, from the repository's identity.

    Every worktree of a repository starts at the same port, so `serve_background`
    finds the one server already running there.
    """
    hash_source = git_common_dir if git_common_dir else str(task_root.resolve())
    return int(hashlib.sha256(hash_source.encode()).hexdigest(), 16) % 900 + 8100


def _repo_id(git_common_dir: str | None, task_root: Path) -> str:
    """Opaque identity of the repository, from the same source as `_default_port`.
    ``/healthz`` reports it, so a launch never reuses another repository's server.
    """
    source = git_common_dir if git_common_dir else str(task_root.resolve())
    return hashlib.sha256(source.encode()).hexdigest()[:16]


def _candidate_ports(base: int, count: int = 50):
    """The ports a launch tries in order, from *base* up. Every worktree of a
    repository walks the same sequence, so all reach the same server.
    """
    for i in range(count):
        port = base + i
        if port > 65535:
            return
        yield port


# ---------------------------------------------------------------------------
# Background supervisor: PID/log files, idempotent launch, stop
# ---------------------------------------------------------------------------
#
# The default ``serve`` is a thin supervisor: it spawns the in-process server
# (``serve()``) as a detached child, waits for the port to bind, writes a PID
# file, prints URL + PID + log path, and returns.  A second launch reuses a
# healthy running server instead of spawning a duplicate; ``stop`` terminates
# it.  PID and log files are keyed to the same repo identity as the port (the
# git common dir), so they are repo-scoped and shared across the repo's
# worktrees — matching one-server-per-repo.


def _runtime_dir(task_root: Path, git_common_dir: str | None = None) -> Path:
    """Directory for this repository's PID and log files, shared by its worktrees."""
    return Path(git_common_dir) if git_common_dir else task_root.resolve()


def _pid_file(task_root: Path, git_common_dir: str | None = None) -> Path:
    return _runtime_dir(task_root, git_common_dir) / "superra-dashboard.pid"


def _log_file(task_root: Path, git_common_dir: str | None = None) -> Path:
    return _runtime_dir(task_root, git_common_dir) / "superra-dashboard.log"


def _read_pid_port(pid_path: Path) -> tuple[int | None, int | None, str | None]:
    """``(pid, port, host)`` recorded in *pid_path*, the address the server bound.

    A field an older file lacks is ``None``; all are when the file is absent or
    unreadable.
    """
    try:
        text = pid_path.read_text(encoding="utf-8").strip()
    except OSError:
        return None, None, None
    parts = text.split()
    try:
        pid = int(parts[0])
    except (IndexError, ValueError):
        return None, None, None
    port: int | None = None
    if len(parts) > 1:
        try:
            port = int(parts[1])
        except ValueError:
            port = None
    host: str | None = parts[2] if len(parts) > 2 else None
    return pid, port, host


def _read_pid(pid_path: Path) -> int | None:
    """Return the PID recorded in *pid_path*, or None if absent/unreadable."""
    return _read_pid_port(pid_path)[0]


def _write_pid_port(pid_path: Path, pid: int, port: int, host: str = "127.0.0.1") -> None:
    """Record ``"<pid> <port> <host>"`` to *pid_path*."""
    pid_path.write_text(f"{pid} {port} {host}", encoding="utf-8")


def _pid_alive(pid: int) -> bool:
    """Whether process *pid* exists. A finished child of this process is reaped
    first, since it would otherwise still answer the probe.
    """
    if type(pid) is not int or not 0 < pid <= 2_147_483_647:
        return False
    try:
        reaped, _ = os.waitpid(pid, os.WNOHANG)
        if reaped == pid:
            return False
    except ChildProcessError:
        # Not our child — nothing to reap; fall through to the signal probe.
        pass
    except OSError:
        pass
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        # Exists but owned by another user — still alive for our purposes.
        return True
    return True


def _probe_host(host: str) -> str:
    """The address that reaches a server bound to *host*: loopback for a wildcard
    bind, otherwise the interface itself.
    """
    return "127.0.0.1" if host in ("0.0.0.0", "::") else host


def _display_host(host: str) -> str:
    """The host to print in a dashboard URL: ``localhost`` for a loopback or
    wildcard bind, otherwise the interface itself.
    """
    return "localhost" if host in ("127.0.0.1", "::1", "0.0.0.0", "::") else host


def _port_serving(port: int, probe_host: str = "localhost") -> bool:
    """Return True if *probe_host* accepts connections on *port*."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex((probe_host, port)) == 0


def _health(port: int, timeout: float = 0.5, probe_host: str = "127.0.0.1") -> dict | None:
    """What the superRA dashboard on *port* says of itself, or ``None`` when nothing or something else answers."""
    import urllib.request

    try:
        with urllib.request.urlopen(
            f"http://{probe_host}:{port}/healthz", timeout=timeout
        ) as resp:
            if resp.status != 200:
                return None
            payload = json.loads(resp.read(1000).decode("utf-8", "replace"))
    except Exception:
        return None
    if not isinstance(payload, dict) or payload.get("service") != "superra-dashboard":
        return None
    return payload if isinstance(payload.get("pid"), int) else None


def _probe_dashboard(
    port: int, timeout: float = 0.5, probe_host: str = "127.0.0.1"
) -> tuple[int, bool, str | None] | None:
    """``(pid, doc_mode, repo_id)`` of the superRA dashboard on *port*, or ``None``
    when nothing or something else answers. *repo_id* is ``None`` for an older server.
    """
    payload = _health(port, timeout, probe_host)
    if payload is None:
        return None
    return payload["pid"], bool(payload.get("doc_mode", False)), payload.get("repo_id") or None


def _older(version: str | None, than: str | None) -> bool:
    """Whether a server of *version* predates *than*. One that reports no version does."""
    def parts(text):
        return [int(part) for part in re.findall(r"\d+", text)[:3]]
    return bool(than) and (not version or parts(version) < parts(than))


def _options(idle_timeout: float | None, local: bool) -> list[str]:
    """The options that change how long a server runs and who can open it, as a launch would name them."""
    idle = [] if idle_timeout is None else ["--keep-alive"] if idle_timeout == 0 else [f"--idle-timeout {idle_timeout:g}"]
    return idle + (["--local"] if local else [])


def _build_running_in(task_roots) -> bool:
    return any(lock_holder(runner_paths(root.parent, root)) is not None for root in task_roots)


def _wait_for_dashboard(
    port: int,
    timeout: float = 10.0,
    poll: float = 0.1,
    probe_host: str = "127.0.0.1",
) -> tuple[int, bool, str | None] | None:
    """Poll until a dashboard answers on *port*, and return its
    ``(pid, doc_mode, repo_id)`` or ``None`` on timeout.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        probed = _probe_dashboard(port, probe_host=probe_host)
        if probed is not None:
            return probed
        time.sleep(poll)
    return _probe_dashboard(port, probe_host=probe_host)


def _running_pid(pid_path: Path, port: int) -> tuple[int, int, str] | None:
    """``(pid, port, host)`` of the dashboard the PID file names, or ``None``.

    The process must be alive and serving at the recorded address; *port* and
    loopback fill in for fields an older file lacks. A stale file is deleted.
    """
    pid, recorded_port, recorded_host = _read_pid_port(pid_path)
    if pid is None:
        return None
    probe_port = recorded_port if recorded_port is not None else port
    host = recorded_host if recorded_host is not None else "127.0.0.1"
    if _pid_alive(pid) and _port_serving(probe_port, _probe_host(host)):
        return pid, probe_port, host
    # Stale PID file — remove it so a fresh launch is not blocked.
    pid_path.unlink(missing_ok=True)
    return None


def _wait_for_bind(port: int, timeout: float = 10.0, poll: float = 0.1) -> bool:
    """Poll *port* until it accepts connections or *timeout* elapses."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _port_serving(port):
            return True
        time.sleep(poll)
    return _port_serving(port)


def _open_browser_async(url: str) -> None:
    """Open *url* in a browser without blocking the caller."""
    import threading

    def _open():
        time.sleep(1.0)
        webbrowser.open(url)

    threading.Thread(target=_open, daemon=True).start()


def serve_background(
    task_root: Path,
    port: int,
    git_common_dir: str | None = None,
    *,
    host: str = "127.0.0.1",
    open_browser: bool = True,
    bind_timeout: float = 10.0,
    idle_timeout: float | None = None,
    doc_mode: bool = False,
    local: bool = False,
    route: str = "",
    link: bool = False,
) -> int:
    """Launch or reuse this repository's detached dashboard server.

    Returns an exit code: 0 when a server is running, non-zero when a new one does
    not answer within *bind_timeout*.

    There is one server per repository. The PID file finds it first. Otherwise each
    candidate port is probed: our own dashboard is reused and its PID file repaired,
    another repository's or a foreign process is passed over, and the first free
    port gets the new server. A server of an older superRA is replaced on its own
    port when nothing but its version would change and no build is running;
    otherwise it stays and one line says why. If a concurrent launch wins that port, this one's
    child is terminated and the winner reused.
    """
    pid_path = _pid_file(task_root, git_common_dir)
    log_path = _log_file(task_root, git_common_dir)
    repo_id = _repo_id(git_common_dir, task_root)
    probe_host = _probe_host(host)

    def _remote_status(pid, url, bound_host, *, new=False):
        if doc_mode or bound_host != "127.0.0.1":
            return 0
        return dashboard_remote.announce(repo_id, pid, url, local=local, keep_alive=idle_timeout == 0,
                                         enabled=dashboard_remote.allowed(task_root), new=new, link=link)

    def _announce_reuse(reuse_pid: int, reuse_port: int, reuse_host: str) -> int:
        reuse_url = _dashboard_url(reuse_port, task_root, reuse_host, route)
        if host == "127.0.0.1" and reuse_host != host:
            print("Error: a non-local dashboard is running. Stop it before relaunching.", file=sys.stderr)
            return 1
        if _remote_status(reuse_pid, reuse_url, reuse_host):
            return 1
        print(f"Dashboard already running at {reuse_url} (PID {reuse_pid})")
        if open_browser:
            webbrowser.open(reuse_url)
        return 0

    def _replaced(old_pid: int, old_port: int, old_host: str) -> bool:
        """Stop our server when it is of an older superRA and this launch would start it the same way."""
        serving = _health(old_port, probe_host=_probe_host(old_host))
        if old_host != host or serving is None or serving["pid"] != old_pid or not _older(serving.get("version"), VERSION):
            return False
        if _build_running_in({task_root, *_dashboard_state._discovered_worktree_map().values()}):
            print(f"A build is running, so the dashboard stays on the older superRA. "
                  f"Launch it again after the build to update it to {VERSION}.")
            return False
        old, new = serving.get("options"), _options(idle_timeout, local)
        old_remote = dashboard_remote.wanted(repo_id, old_pid)
        new_remote = dashboard_remote.supported(host, doc_mode) and not local and dashboard_remote.allowed(task_root)
        if old == new and old_remote == new_remote:
            return _terminate(old_pid)
        why = ("it does not say how it was started" if old is None
               else f"it was started with {' '.join(old) or 'no options'}" if old != new
               else "other devices can open it, and could not if it restarted from here" if old_remote
               else "other devices cannot open it, and could if it restarted from here")
        command = ["superra dashboard", *dict.fromkeys([*(old or ()), *new]), *(["--doc-mode"] if doc_mode else []),
                   *([f"--host {host}"] if host != "127.0.0.1" else [])]
        print(f"The dashboard stays on an older superRA, because {why}. "
              f"To replace it, run: superra dashboard stop && {' '.join(command)}")
        return False

    def _report_mode_conflict(
        conflict_port: int, conflict_host: str, existing_doc_mode: bool
    ) -> int:
        url = f"http://{_display_host(conflict_host)}:{conflict_port}"
        print(
            f"Error: {url} is already serving a "
            f"{'doc-mode' if existing_doc_mode else 'task-mode'} dashboard for "
            f"this repo; stop it or launch with an explicit --port",
            file=sys.stderr,
        )
        return 1

    def _spawn(target_port: int) -> int:
        """Spawn a detached server on *target_port*, wait for it, handle races."""
        url = _dashboard_url(target_port, task_root, host, route)
        # ``start_new_session`` puts the child in its own session so it outlives
        # the launching shell; stdio is redirected to the log file (no TTY).
        cmd = [
            sys.executable,
            str(Path(__file__).resolve().with_name("plan_dashboard.py")),
            "serve",
            "--foreground",
            "--root",
            str(task_root),
            "--port",
            str(target_port),
            "--host",
            host,
            "--repo-id",
            repo_id,
            "--no-open",
        ]
        if local:
            cmd.append("--local")
        if doc_mode:
            cmd.append("--doc-mode")
        if idle_timeout is not None:
            cmd += ["--idle-timeout", str(idle_timeout)]
        pid_path.parent.mkdir(parents=True, exist_ok=True)
        log_fh = open(log_path, "ab")
        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=log_fh,
                stderr=log_fh,
                start_new_session=True,
                cwd=str(Path.cwd()),
            )
        finally:
            log_fh.close()

        served = _wait_for_dashboard(
            target_port, timeout=bind_timeout, probe_host=probe_host
        )
        if served is None:
            # No superRA dashboard came up: our child crashed, or a foreign
            # process grabbed the port between the probe and the bind.  Don't
            # leave a lingering child; surface the log tail.
            if proc.poll() is None:
                _terminate(proc.pid)
            if _port_serving(target_port, probe_host):
                print(
                    f"Error: {url} is held by a non-dashboard process; stop it "
                    f"or launch with an explicit --port",
                    file=sys.stderr,
                )
            else:
                print(
                    f"Error: dashboard failed to bind {url} within {bind_timeout:.0f}s",
                    file=sys.stderr,
                )
            tail = _log_tail(log_path)
            if tail:
                print("--- log tail ---", file=sys.stderr)
                print(tail, file=sys.stderr)
            return 1

        served_pid, served_doc_mode, served_repo = served
        if served_pid == proc.pid:
            # Our child won the port.
            _write_pid_port(pid_path, proc.pid, target_port, host)
            print(f"Dashboard running at {url} (PID {proc.pid})")
            print(f"Logs: {log_path}")
            if _remote_status(proc.pid, url, host, new=True):
                return 1
            if open_browser:
                webbrowser.open(url)
            return 0

        # A different superRA dashboard is serving the port — we lost a
        # concurrent launch race (or one came up between the walk and the bind).
        # Terminate the redundant child so it does not linger, then reuse the
        # winner only when it is our repo and mode; otherwise report the
        # conflict rather than adopting another repo's (or mode's) server.
        if proc.poll() is None:
            _terminate(proc.pid)
        if (served_repo is None or served_repo == repo_id) and served_doc_mode == doc_mode:
            _write_pid_port(pid_path, served_pid, target_port, host)
            return _announce_reuse(served_pid, target_port, host)
        print(
            f"Error: {url} was taken by another server during launch; retry or "
            f"launch with an explicit --port",
            file=sys.stderr,
        )
        return 1

    # Layer 1 — PID file: the repo-keyed record of the exact port (and host) a
    # server bound (which may differ from a fresh derivation after a collision
    # walk).  Reuse unless the probe positively shows a different repo (PID
    # recycled — stale file) or a different serve mode.  A probe that can't
    # answer — e.g. a server predating /healthz — still reuses on the file's
    # healthy verdict.
    existing = _running_pid(pid_path, port)
    if existing is not None:
        existing_pid, existing_port, existing_host = existing
        probed = _probe_dashboard(existing_port, probe_host=_probe_host(existing_host))
        if probed is None:
            return _announce_reuse(existing_pid, existing_port, existing_host)
        _, probed_doc, probed_repo = probed
        if probed_repo is not None and probed_repo != repo_id:
            # Our recorded PID was recycled by a different repo's dashboard: the
            # file is stale.  Drop it and fall through to the collision walk.
            pid_path.unlink(missing_ok=True)
        elif probed_doc == doc_mode:
            if _replaced(existing_pid, existing_port, existing_host):
                return _spawn(existing_port)
            return _announce_reuse(existing_pid, existing_port, existing_host)
        else:
            # Report against the recorded interface. Falling through to the
            # invocation host could miss this server and start a second mode.
            return _report_mode_conflict(existing_port, existing_host, probed_doc)

    # Layer 2 — repo-aware candidate walk from the deterministic port.
    for index, candidate in enumerate(_candidate_ports(port)):
        probed = _probe_dashboard(candidate, probe_host=probe_host)
        if probed is not None:
            probed_pid, probed_doc, probed_repo = probed
            # A repo-id-less server (predating /healthz identity) is trusted as
            # ours only on the start port: under the old launcher a colliding
            # different repo would have walked off a busy port, so it never sat
            # on our start port; adjacent ports carry no such guarantee.
            is_our_repo = probed_repo == repo_id or (probed_repo is None and index == 0)
            if is_our_repo:
                if probed_doc == doc_mode:
                    if _replaced(probed_pid, candidate, host):
                        return _spawn(candidate)
                    _write_pid_port(pid_path, probed_pid, candidate, host)
                    return _announce_reuse(probed_pid, candidate, host)
                # Our repo already serves this port in the other mode; the PID
                # file is per-repo (not per-mode), so a second server can't
                # coexist.  Report rather than spawn a conflicting duplicate.
                return _report_mode_conflict(candidate, host, probed_doc)
            # A different repo (hash collision) or foreign dashboard — advance.
            continue
        if _port_serving(candidate, probe_host):
            # A foreign, non-dashboard process holds the port — advance.
            continue
        # First free candidate — spawn here.
        return _spawn(candidate)

    print(
        f"Error: no free port found near {port} for the dashboard; launch with "
        f"an explicit --port",
        file=sys.stderr,
    )
    return 1


def _terminate(pid: int, timeout: float = 5.0) -> bool:
    """Terminate *pid* (SIGTERM, then SIGKILL) and wait for it to exit.

    Returns True if the process is gone afterward.
    """
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return True
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _pid_alive(pid):
            return True
        time.sleep(0.1)
    # Escalate.
    try:
        os.kill(pid, signal.SIGKILL)
    except ProcessLookupError:
        return True
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _pid_alive(pid):
            return True
        time.sleep(0.1)
    return not _pid_alive(pid)


def stop_background(task_root: Path, git_common_dir: str | None = None) -> int:
    """Stop this repository's background server and remove its PID file. Returns 0
    also when none is running.
    """
    pid_path = _pid_file(task_root, git_common_dir)
    pid = _read_pid(pid_path)
    if pid is None:
        print("No dashboard server is running.")
        return 0
    if not _pid_alive(pid):
        print("No dashboard server is running (stale PID file removed).")
        pid_path.unlink(missing_ok=True)
        return 0
    if _terminate(pid):
        print(f"Stopped dashboard server (PID {pid}).")
        pid_path.unlink(missing_ok=True)
        return 0
    print(f"Error: could not stop dashboard server (PID {pid}).", file=sys.stderr)
    return 1
