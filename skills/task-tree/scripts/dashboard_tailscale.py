"""Supervise a private, foreground-only Tailscale Serve route."""
from __future__ import annotations

import hashlib
import json
import os
import re
import select
import shutil
import socket
import stat
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

_START_TIMEOUT = 5


class Unavailable(RuntimeError):
    """A safe explanation for keeping the dashboard local."""


@dataclass(frozen=True)
class Candidate:
    cli: str
    owner: str
    node_id: str
    hostname: str
    port: int
    repo_id: str = ""

    @property
    def origin(self) -> str:
        return f"https://{self.hostname}:{self.port}"


def _cli() -> str:
    if os.name == "posix":
        binary = shutil.which("tailscale")
        if binary and os.path.isabs(binary):
            return binary
        for name in ("Tailscale.app", "Tailscale.localized/Tailscale.app"):
            path = Path("/Applications") / name / "Contents/MacOS/Tailscale"
            if os.access(path, os.X_OK):
                return str(path)
    raise Unavailable("Tailscale CLI unavailable")


def _status(cli: str, *prefix: str) -> dict:
    try:
        result = subprocess.run(
            [cli, *prefix, "status", "--json"], stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=3, check=True,
        )
        value = json.loads(result.stdout)
        if isinstance(value, dict):
            return value
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
    raise Unavailable("Cannot verify Tailscale status")


def _identity(cli: str, port: int, repo_id: str) -> Candidate:
    status = _status(cli)
    try:
        me = status["Self"]
        if (status["BackendState"] != "Running" or me["Online"] is not True
                or me.get("Tags") or status["CurrentTailnet"]["MagicDNSEnabled"] is not True):
            raise Unavailable("Tailscale needs a connected, user-owned device and MagicDNS")
        owner = status["User"][str(me["UserID"])]["LoginName"]
        node = me["ID"]
        host = me["DNSName"].removesuffix(".")
        certs = status.get("CertDomains")
        if (not re.fullmatch(r"[A-Za-z0-9.-]+", host)
                or not isinstance(certs, list) or host not in certs):
            raise Unavailable("Tailscale HTTPS certificates unavailable")
        if all(isinstance(s, str) and s and s.isprintable() and s == s.strip() for s in (node, owner)):
            return Candidate(cli, owner, node, host, port, repo_id)
    except (KeyError, AttributeError, TypeError):
        pass
    raise Unavailable("Cannot verify Tailscale owner")


def _route(cli: str, port: int) -> dict | None:
    """Return the sole foreground config on this port. A background route is never ours."""
    status = _status(cli, "serve")
    result = None
    try:
        for config in (status, *status.get("Foreground", {}).values()):
            tcp = str(port) in config.get("TCP", {}).keys()
            web = any(key.endswith(f":{port}") for key in config.get("Web", {}).keys())
            funnel = any(key.endswith(f":{port}") and enabled
                         for key, enabled in config.get("AllowFunnel", {}).items())
            if funnel or ((tcp or web) and (config is status or result is not None)):
                raise Unavailable("Dashboard HTTPS port already in use")
            if tcp or web:
                result = config
        return result
    except (AttributeError, TypeError):
        raise Unavailable("Cannot verify Tailscale Serve routes") from None


def _reservation(candidate: Candidate, *, create: bool = False) -> None:
    """A browser worker can outlive the route. Never reassign its HTTPS origin."""
    if not candidate.repo_id:
        raise Unavailable("Dashboard repository identity missing")
    origin = hashlib.sha256(candidate.origin.lower().encode()).hexdigest()
    identity = json.dumps([candidate.repo_id, candidate.node_id, candidate.owner]).encode()
    binding = hashlib.sha256(identity).digest()
    directory = Path.home() / ".local" / "state" / "superra" / "dashboard"
    path = directory / (origin + ".origin")
    try:
        if create:
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = directory.lstat()
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
                or stat.S_IMODE(info.st_mode) != 0o700):
            raise Unavailable("Dashboard state must be owner-only")
        if create:
            try:
                fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            except FileExistsError:
                pass
            else:
                with os.fdopen(fd, "wb") as file:
                    file.write(binding)
                    file.flush()
                    os.fsync(fd)
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                    or stat.S_IMODE(info.st_mode) != 0o600
                    or os.read(fd, len(binding) + 1) != binding):
                raise Unavailable("Dashboard HTTPS origin reserved or invalid")
        finally:
            os.close(fd)
    except OSError:
        raise Unavailable("Cannot verify dashboard HTTPS origin reservation") from None


def discover(repo_id: str) -> Candidate:
    """Keep each repository on a stable origin across launches."""
    cli = _cli()
    port = 20000 + int(hashlib.sha256(repo_id.encode()).hexdigest(), 16) % 10000
    candidate = _identity(cli, port, repo_id)
    if _route(cli, port) is not None:
        raise Unavailable("Dashboard HTTPS port already in use")
    _reservation(candidate, create=True)
    return candidate


def _matches(candidate: Candidate, target: str) -> bool:
    route = _route(candidate.cli, candidate.port)
    authority = f"{candidate.hostname}:{candidate.port}"
    return bool(route and route.get("TCP") == {str(candidate.port): {"HTTPS": True}}
                and route.get("Web") == {authority: {"Handlers": {"/": {"Proxy": target}}}})


@dataclass
class Handle:
    candidate: Candidate
    target: str
    process: subprocess.Popen

    def alive(self) -> bool:
        return self.process.poll() is None and not self.process.stdin.closed

    def healthy(self) -> bool:
        c = self.candidate
        try:
            _reservation(c)
            return (self.alive() and _identity(c.cli, c.port, c.repo_id) == c
                    and _matches(c, self.target) and self.alive())
        except Unavailable:
            return False

    def close(self) -> None:
        self.process.stdin.close()
        try:
            self.process.wait(timeout=4)
        except subprocess.TimeoutExpired:
            # The guard must retain its duplicate listener until withdrawal.
            pass


def start(candidate: Candidate, listener: socket.socket) -> Handle:
    """Publish only a separately authenticated, already listening IPv4 loopback socket."""
    try:
        host, port = listener.getsockname()
        if host != "127.0.0.1" or not port or listener.type != socket.SOCK_STREAM:
            raise Unavailable("Private dashboard listener required")
        _reservation(candidate)
        if _identity(candidate.cli, candidate.port, candidate.repo_id) != candidate:
            raise Unavailable("Tailscale owner changed during startup")
        target = f"http://127.0.0.1:{port}"
        fd = listener.fileno()
        process = subprocess.Popen(
            [sys.executable, "-I", str(Path(__file__).resolve()), str(fd),
             candidate.cli, str(candidate.port), target],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            pass_fds=(fd,), start_new_session=True,
        )
    except (OSError, ValueError):
        raise Unavailable("Cannot start private dashboard listener") from None
    handle = Handle(candidate, target, process)
    try:
        deadline = time.monotonic() + _START_TIMEOUT
        # Do not mistake another launch's matching route for ours while the
        # guard is still attempting to lock the port.
        with process.stdout as ready:
            if not select.select([ready], [], [], _START_TIMEOUT)[0] or ready.read(1) != b"1":
                raise Unavailable("Tailscale Serve port unavailable")
        while handle.alive() and time.monotonic() < deadline:
            if _matches(candidate, target):
                if handle.healthy():
                    return handle
                break
            time.sleep(0.1)
        raise Unavailable("Tailscale Serve did not confirm a private HTTPS route")
    except BaseException:
        handle.close()
        raise


def _supervise(fd: int, cli: str, port: int, target: str) -> None:
    """EOF on stdin includes dashboard crashes. Keep the backend port until Serve lets go."""
    import fcntl
    import tempfile

    # Serialize competing launches on this HTTPS port before the last conflict check.
    lock = Path(tempfile.gettempdir()) / f"superra-serve-{os.getuid()}-{port}.lock"
    with os.fdopen(os.open(lock, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600), "r+b") as file:
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if _route(cli, port) is not None or select.select([0], [], [], 0)[0]:
            return
        child = subprocess.Popen(
            [cli, "serve", f"--https={port}", target], stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, pass_fds=(fd,),
        )
        try:
            os.write(1, b"1")
            while child.poll() is None and not select.select([0], [], [], 0.25)[0]:
                pass
        finally:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()
        while True:
            try:
                status = _status(cli, "serve")
                # Match the complete target, including the closing quote.
                if json.dumps(target) not in json.dumps(status):
                    return
            except Unavailable:
                pass
            time.sleep(1)


if __name__ == "__main__":
    _supervise(int(sys.argv[1]), sys.argv[2], int(sys.argv[3]), sys.argv[4])
