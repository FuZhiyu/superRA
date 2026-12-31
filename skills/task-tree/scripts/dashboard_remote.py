"""Keep the authenticated Serve backend separate from the local dashboard."""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import secrets
import shlex
import socket
import stat
import subprocess
import sys
import time
from contextlib import nullcontext
from pathlib import Path
from urllib.parse import quote, urlsplit

from _config import dashboard_mode


def grant_scope(root: Path, common: str | None) -> str:
    """Replacing a checkout at the same path must not transfer its browser grants."""
    identity = Path(common) if common else root
    if common:
        env = {key: value for key, value in os.environ.items()
               if key not in {"GIT_DIR", "GIT_COMMON_DIR", "GIT_WORK_TREE"}}
        result = subprocess.run(["git", "-C", str(root), "rev-parse", "--git-common-dir"],
                                capture_output=True, text=True, timeout=3, env=env)
        if result.returncode or (root / result.stdout.strip()).resolve() != identity.resolve():
            raise ValueError("Launch from the project owning the requested task tree")
    info = identity.stat()
    key = [str(identity.resolve()), info.st_ino, getattr(info, "st_birthtime", None)]
    return hashlib.sha256(json.dumps(key).encode()).hexdigest()


def allowed(root: Path) -> bool:
    try:
        return dashboard_mode(root) == "auto"
    except (ValueError, OSError):
        return False


def supported(host: str, doc_mode: bool) -> bool:
    return not doc_mode and host == "127.0.0.1" and os.name == "posix" and os.environ.get("SUPERRA_DASHBOARD_LOCAL") != "1"


def wanted(repo_id: str, pid: int) -> bool:
    """Whether the running server serves other devices, or would once Tailscale allows it."""
    try:
        record = json.loads(descriptor(repo_id, pid).read_text())
    except (OSError, ValueError):
        return False
    return not record.get("local") and record.get("reason") != "disabled by configuration"


def _directory() -> Path:
    path = Path.home() / ".local/state/superra/listeners"
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) != 0o700):
        raise ValueError("Dashboard listener directory must be private (0700)")
    return path


def descriptor(repo_id: str, pid: int) -> Path:
    if len(repo_id) != 16 or not all(c in "0123456789abcdef" for c in repo_id):
        raise ValueError("Invalid dashboard repository identity")
    return _directory() / f"{repo_id}-{pid}.json"


def _grants(record):
    from dashboard_auth import Grants

    if not record.get("origin"):
        raise ValueError("No active Tailscale dashboard")
    return Grants(repo_id=record["scope"], **{k: record[k] for k in ("origin", "owner", "node_id", "run_id")})


def announce(repo_id, pid, url, *, local=False, keep_alive=False, enabled=True, new=False, launch=True, link=False, quiet=False):
    """A launch gets a link at a terminal or on request. A detached server never prints one.

    *quiet*: the launch has already said how to update this server, so no notice about its options follows.
    """
    def notice(text):
        if not quiet:
            print("Local only: " + text, file=sys.stderr)

    if os.name != "posix" or os.environ.get("SUPERRA_DASHBOARD_LOCAL") == "1":
        return 0
    try:
        path = descriptor(repo_id, pid)
        if local:
            path.with_suffix(".local").touch(mode=0o600)
        deadline = time.monotonic() + 10
        while True:
            record = json.loads(path.read_text()) if path.exists() else {}
            if record and (not local or record.get("local")):
                break
            if time.monotonic() >= deadline:
                print("The running dashboard did not confirm its Tailscale status. "
                      "Run superra dashboard stop, then superra dashboard.", file=sys.stderr)
                return 1
            time.sleep(.1)
        if keep_alive and not record.get("keep_alive") and not quiet:
            print("Running dashboard has an idle timeout. Stop it before using --keep-alive.", file=sys.stderr)
            return 1
        if enabled and not local and (record.get("local") or record.get("reason") == "disabled by configuration"):
            notice("the original launch disabled Serve. Stop and relaunch from this worktree.")
        elif record.get("origin") and not enabled:
            notice("remote access disabled for this worktree")
        elif record.get("origin"):
            destination = urlsplit(url)
            query = "?" + destination.query if destination.query else ""
            route = destination.fragment
            if launch and record.get("pair_links") and (link or (sys.stdin.isatty() and sys.stdout.isatty())):
                token = _grants(record).pair()
                target = "&route=" + quote(route, safe="") if route else ""
                print("Tailscale: " + record["origin"] + "/auth/link" + query + "#pair=" + token + target)
                print("Private link · one use · expires in 5 minutes")
            else:
                print("Tailscale (paired browsers only): " + record["origin"] + "/" + query + ("#" + route if route else ""))
                if record.get("pair_links"):
                    hint = " --route " + shlex.quote("#" + route) if route else ""
                    print(f"For a one-use link, run superra dashboard --no-open --link{hint} where the output stays private.")
                else:
                    print("Restart the dashboard after upgrading, or pair locally with superra dashboard pair.")
        elif record.get("reason"):
            notice(record["reason"])
        return 0
    except (OSError, ValueError):
        print("Dashboard settings unavailable. Check private state permissions.", file=sys.stderr)
        return 0 if new else 1


def manage(repo_id, pid, command, browser_id, show_all):
    def database(path):
        return _grants(json.loads(path.read_text()))

    if command == "pair":
        grants = database(descriptor(repo_id, pid))
        if not sys.stdout.isatty():
            raise ValueError("Run dashboard pair in a private interactive terminal")
        print(grants.pair())
        return

    # Include earlier identities so switching profiles cannot revive a revoked grant.
    stores = [database(path) for path in _directory().glob(f"{repo_id}-*.last")]
    if command == "browsers":
        rows = [row for grants in stores for row in grants.browsers()]
        for row in rows if show_all else rows[:10]:
            print(row["id"], "expires", time.strftime("%Y-%m-%d %H:%M %Z", time.localtime(row["expires"])))
        if len(rows) > 10 and not show_all:
            print(f"{len(rows)-10} more. Use dashboard browsers --all to list them.")
        elif not rows:
            print("No paired browsers.")
    else:
        count = sum(grants.revoke(browser_id) for grants in stores)
        if not count and browser_id != "all":
            raise ValueError("Unknown browser ID")
        print("Revoked:", count)


class Remote:
    """One loopback-only ASGI listener per live route, on the dashboard event loop."""

    def __init__(self, app, root, repo_id, local, keep_alive, url, common=None):
        self.app, self.root, self.repo_id = app, root, repo_id
        self.local, self.keep_alive, self.url = local, keep_alive, url
        self.common = common
        self.scope = grant_scope(root, common)
        self.path = descriptor(repo_id, os.getpid())
        self.veto = self.path.with_suffix(".local")
        self.path.unlink(missing_ok=True)
        self.veto.unlink(missing_ok=True)
        self.stop = asyncio.Event()
        self.handle = self.server = self.task = None
        self.last = None

    def permits(self, root: Path) -> bool:
        """Cached paths can start pointing at a different checkout while serving."""
        try:
            return grant_scope(root, self.common) == self.scope and allowed(root)
        except (OSError, ValueError, subprocess.SubprocessError):
            return False

    def report(self, **fields):
        data = dict(local=self.local, keep_alive=self.keep_alive, pair_links=True, **fields)
        if self.last != data:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data))
            tmp.replace(self.path)
            if data.get("origin"):
                tmp.write_text(json.dumps(data))
                digest = hashlib.sha256(data["origin"].encode()).hexdigest()
                tmp.replace(self.path.parent / f"{self.repo_id}-{digest}.last")
            initial = self.last is None
            self.last = data
            announce(self.repo_id, os.getpid(), self.url, launch=initial)

    async def open(self, transport):
        import uvicorn
        from dashboard_auth import DashboardAuth

        class Backend(uvicorn.Server):
            # Only the primary listener owns process signal handlers.
            capture_signals = staticmethod(nullcontext)

        scope = self.scope
        target = await asyncio.to_thread(transport.discover, scope)
        fields = dict(owner=target.owner, origin=target.origin, node_id=target.node_id,
                      run_id=secrets.token_hex(16))
        auth = DashboardAuth(self.app, repo_id=scope, **fields)
        config = uvicorn.Config(auth, lifespan="off", proxy_headers=False, access_log=False,
                                ws="none", timeout_graceful_shutdown=1, log_config=None)
        self.server = Backend(config)
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            self.task = asyncio.create_task(self.server.serve(sockets=[listener.dup()]))
            while not self.server.started:
                if self.task.done():
                    raise transport.Unavailable("private backend failed to start")
                await asyncio.sleep(.01)
            self.handle = await asyncio.to_thread(transport.start, target, listener)
        self.report(scope=scope, **fields)

    async def close(self):
        if self.server:
            self.server.should_exit = True
        if self.handle:
            await asyncio.to_thread(self.handle.close)
            self.handle = None
        if self.task:
            await asyncio.gather(self.task, return_exceptions=True)
            self.task = self.server = None

    async def run(self):
        import dashboard_tailscale as transport

        check_at = 0
        try:
            while not self.stop.is_set():
                self.local |= self.veto.exists()
                try:
                    mode = "off" if self.local else await asyncio.to_thread(dashboard_mode, self.root)
                    if mode == "off":
                        await self.close()
                        self.report(reason="disabled by configuration" if not self.local else "")
                        check_at = 0
                    elif self.handle and (not self.handle.alive() or self.task.done()):
                        raise transport.Unavailable("Serve stopped")
                    elif time.monotonic() >= check_at:
                        check_at = time.monotonic() + 20
                        if await asyncio.to_thread(grant_scope, self.root, self.common) != self.scope:
                            raise transport.Unavailable("Launch checkout changed. Restart the dashboard.")
                        if not self.handle:
                            await self.open(transport)
                        elif not await asyncio.to_thread(self.handle.healthy):
                            raise transport.Unavailable("Serve route or Tailscale identity changed")
                except (transport.Unavailable, OSError, ValueError, subprocess.SubprocessError) as exc:
                    await self.close()
                    self.report(reason=str(exc) if isinstance(exc, transport.Unavailable)
                                else "check dashboard configuration and local permissions")
                try:
                    await asyncio.wait_for(self.stop.wait(), timeout=1)
                except asyncio.TimeoutError:
                    pass
        finally:
            await self.close()
            self.path.unlink(missing_ok=True)
            self.veto.unlink(missing_ok=True)
