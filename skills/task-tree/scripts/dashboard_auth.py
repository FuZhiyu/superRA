"""Owner verification and per-browser grants on the private Serve listener."""
from __future__ import annotations

import asyncio
from collections import deque
from contextlib import closing, contextmanager
import hashlib
import json
import os
from pathlib import Path
import secrets
import sqlite3
import stat
import time
from urllib.parse import urlsplit

from starlette.datastructures import MutableHeaders
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response

PAIR_SECONDS = 300
BROWSER_SECONDS = 7 * 24 * 3600
ASSETS = Path(__file__).parent / "pairing"


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


class Grants:
    """Shared by the local CLI and server. Only hashes go to disk."""

    def __init__(self, *, origin: str, owner: str, node_id: str, repo_id: str, run_id: str):
        if not all((owner, node_id, repo_id, run_id)) or not origin.startswith("https://"):
            raise ValueError("Incomplete dashboard identity")
        directory = Path.home() / ".local" / "state" / "superra" / "dashboard"
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = directory.lstat()
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
                or stat.S_IMODE(info.st_mode) != 0o700):
            raise ValueError("Dashboard state must be owner-only")
        key = _digest(json.dumps([origin, owner, node_id, repo_id]))
        self.path = directory / (key + ".sqlite3")
        self.run_id = run_id
        fd = os.open(self.path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                    or stat.S_IMODE(info.st_mode) != 0o600):
                raise ValueError("Dashboard grants must be owner-only")
        finally:
            os.close(fd)
        with self._db() as db:
            db.execute("CREATE TABLE IF NOT EXISTS pending (digest TEXT PRIMARY KEY, run TEXT, expires INT)")
            db.execute("CREATE TABLE IF NOT EXISTS browser (id TEXT PRIMARY KEY, digest TEXT UNIQUE, "
                       "created INT, expires INT)")

    @contextmanager
    def _db(self):
        with closing(sqlite3.connect(self.path, timeout=1)) as db, db:
            yield db

    def pair(self) -> str:
        token = secrets.token_urlsafe(24)
        with self._db() as db:
            db.execute("DELETE FROM pending")
            db.execute("INSERT INTO pending VALUES (?, ?, ?)",
                       (_digest(token), self.run_id, int(time.time()) + PAIR_SECONDS))
        return token

    def redeem(self, token: str, *, paired: bool = False) -> str | None:
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            now = int(time.time())
            consumed = db.execute("DELETE FROM pending WHERE digest=? AND run=? AND expires>?",
                                  (_digest(token), self.run_id, now)).rowcount
            if paired or not consumed:
                return None
            grant = secrets.token_urlsafe(32)
            db.execute("DELETE FROM browser WHERE expires<=?", (now,))
            db.execute("INSERT INTO browser VALUES (?, ?, ?, ?)",
                       (secrets.token_hex(8), _digest(grant), now, now + BROWSER_SECONDS))
            return grant

    def browsers(self) -> list[dict]:
        with self._db() as db:
            db.row_factory = sqlite3.Row
            rows = db.execute("SELECT id, created, expires FROM browser WHERE expires>? ORDER BY created",
                              (time.time(),))
            return [dict(row) for row in rows]

    def revoke(self, browser_id: str) -> int:
        with self._db() as db:
            if browser_id == "all":
                db.execute("DELETE FROM pending")
                return db.execute("DELETE FROM browser").rowcount
            return db.execute("DELETE FROM browser WHERE id=?", (browser_id,)).rowcount

    def identify(self, grant: str) -> str | None:
        if not grant:
            return None
        with self._db() as db:
            row = db.execute("SELECT id FROM browser WHERE digest=? AND expires>?",
                             (_digest(grant), time.time())).fetchone()
            return row[0] if row else None


def _single(headers, name: str) -> str:
    values = headers.getlist(name)
    return values[0] if len(values) == 1 else ""


class DashboardAuth:
    """ASGI boundary for a dedicated loopback listener behind Tailscale Serve."""

    def __init__(self, app, *, origin, owner, node_id, repo_id, run_id):
        self.app = app
        self.origin = origin
        self.authority = urlsplit(origin).netloc
        self.owner = owner
        self.grants = Grants(origin=origin, owner=owner, node_id=node_id, repo_id=repo_id, run_id=run_id)
        self.attempts = deque(maxlen=20)
        self.assets = {name: (ASSETS / name).read_bytes()
                       for name in ("login.html", "login.js", "worker.js")}

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            return await self.app(scope, receive, send)
        if scope["type"] != "http":
            return await send({"type": "websocket.close", "code": 1008})

        async def protected_send(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["Cache-Control"] = "no-store"
                headers["Referrer-Policy"] = "no-referrer"
                headers["X-Content-Type-Options"] = "nosniff"
                headers["X-Frame-Options"] = "SAMEORIGIN"
            await send(message)

        request = Request(scope, receive)
        result = await self._check(request)
        if isinstance(result, Response):
            return await result(scope, receive, protected_send)
        # Never forward credentials to the app or its exception handlers.
        headers = [(key, value) for key, value in scope["headers"] if key != b"authorization"]
        scope = {**scope, "superra.remote": True, "scheme": "https", "headers": headers}
        if scope["path"] == "/events":
            await self._stream(scope, receive, protected_send, result)
        else:
            await self.app(scope, receive, protected_send)

    async def _check(self, request: Request) -> Response | str:
        headers = request.headers
        path = request.scope["path"]
        denied = Response(status_code=403)
        if (request.client is not None and request.client.host != "127.0.0.1"):
            return denied
        if (_single(headers, "host").lower() != self.authority
                or _single(headers, "tailscale-user-login") != self.owner):
            return denied
        if request.method not in ("GET", "HEAD") and (
                _single(headers, "origin") != self.origin
                or headers.get("sec-fetch-site", "same-origin") != "same-origin"):
            return denied
        if path in ("/healthz", "/api/open"):
            return denied
        if ("service-worker" in headers or headers.get("sec-fetch-dest") == "serviceworker") and path != "/auth/worker.js":
            return denied
        if path in ("/auth/login.js", "/auth/worker.js") and request.method == "GET":
            response = Response(self.assets[path.split("/")[-1]], media_type="application/javascript")
            if path == "/auth/worker.js":
                response.headers["Service-Worker-Allowed"] = "/"
            return response
        auth = _single(headers, "authorization")
        grant = auth[7:] if auth.startswith("Bearer ") else ""
        browser_id = await asyncio.to_thread(self.grants.identify, grant)
        if path == "/auth/pair" and request.method == "POST":
            return await self._pair(request, paired=bool(browser_id))
        if not browser_id or path == "/auth/link":
            if request.method == "GET" and "text/html" in headers.get("accept", ""):
                return HTMLResponse(self.assets["login.html"], headers={
                    "X-SuperRA-Pair": "paired" if browser_id else "required",
                    "Content-Security-Policy":
                    "default-src 'none'; script-src 'self'; worker-src 'self'; style-src 'unsafe-inline'; "
                    "connect-src 'self'; form-action 'none'; base-uri 'none'; frame-ancestors 'none'"})
            return Response(status_code=401)
        if path == "/auth/logout" and request.method == "POST":
            await asyncio.to_thread(self.grants.revoke, browser_id)
            return Response(status_code=204)
        return grant

    async def _pair(self, request, *, paired):
        now = time.monotonic()
        if len(self.attempts) == self.attempts.maxlen and now - self.attempts[0] < 60:
            return Response(status_code=429)
        self.attempts.append(now)
        if request.headers.get("content-type", "").split(";")[0] != "application/json":
            return Response(status_code=415)
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > 1024:
                return Response(status_code=413)
            body.extend(chunk)
        try:
            token = json.loads(body).get("token")
        except (AttributeError, ValueError):
            return Response(status_code=400)
        if not isinstance(token, str) or not token.isascii():
            return Response(status_code=400)
        grant = await asyncio.to_thread(self.grants.redeem, token, paired=paired)
        if paired:
            # A returning browser keeps its original grant even if the link expired.
            return Response(status_code=204)
        return JSONResponse({"grant": grant}) if grant else Response(status_code=401)

    async def _stream(self, scope, receive, send, grant):
        # Recheck before delivery and close even an idle stream within a second.
        async def checked_send(message):
            if message["type"] == "http.response.body" and message.get("body"):
                if not await asyncio.to_thread(self.grants.identify, grant):
                    raise asyncio.CancelledError
            await send(message)

        stream = asyncio.create_task(self.app(scope, receive, checked_send))
        try:
            while not stream.done():
                done, _ = await asyncio.wait({stream}, timeout=1)
                if not done and not await asyncio.to_thread(self.grants.identify, grant):
                    stream.cancel()
            if not stream.cancelled():
                return stream.result()
            await send({"type": "http.response.body", "body": b""})
        finally:
            stream.cancel()
            await asyncio.gather(stream, return_exceptions=True)
