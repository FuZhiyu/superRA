"""Exercise the remote listener without ever publishing a Tailscale route."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import time

import pytest
from starlette.responses import JSONResponse
from starlette.testclient import TestClient

import dashboard_auth as auth

ORIGIN = "https://example.invalid:9443"
OWNER = "owner@example.invalid"
IDENTITY = dict(origin=ORIGIN, owner=OWNER, repo_id="fixture", node_id="node", run_id="run")
HEADERS = {"Origin": ORIGIN, "Tailscale-User-Login": OWNER}


async def application(scope, receive, send):
    assert scope["superra.remote"]
    assert b"authorization" not in dict(scope["headers"])
    await JSONResponse({"project": True})(scope, receive, send)


@pytest.fixture
def dashboard(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    return auth.DashboardAuth(application, **IDENTITY)


@pytest.fixture
def client(dashboard):
    return TestClient(dashboard, base_url=ORIGIN, headers=HEADERS, client=("127.0.0.1", 12345))


def pair(client, dashboard):
    response = client.post("/auth/pair", json={"token": dashboard.grants.pair()})
    assert response.status_code == 200
    assert "set-cookie" not in response.headers
    assert response.headers["cache-control"] == "no-store"
    client.headers["Authorization"] = "Bearer " + response.json()["grant"]


@pytest.mark.parametrize("path", ["/", "/files/test", "/api/worktrees", "/export", "/events",
                                  "/api/artifact-frame", "/api/data-preview", "/api/repro/build",
                                  "/api/task/01-data/approval"])
def test_project_requires_paired_owner(client, dashboard, path):
    assert client.get(path).status_code == 401
    pair(client, dashboard)
    assert client.get(path).json() == {"project": True}
    del client.headers["Tailscale-User-Login"]
    assert client.get(path, headers={"X-Forwarded-User": OWNER}).status_code == 403
    for hdr in [{"Tailscale-User-Login": "another"}, {"Tailscale-User-Login": OWNER, "Host": "localhost"},
                [("Tailscale-User-Login", OWNER), ("Tailscale-User-Login", OWNER)]]:
        assert client.get(path, headers=hdr).status_code == 403


def test_pairing_page_and_protected_routes(client, dashboard):
    page = client.get("/?wt=chosen", headers={"accept": "text/html"})
    assert 'id="token"' in page.text and "chosen" not in page.text
    assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
    assert client.get("/auth/login.js").status_code == 200
    assert client.get("/auth/worker.js").headers["service-worker-allowed"] == "/"
    pair(client, dashboard)
    assert client.get("/healthz").status_code == 403
    assert client.post("/api/open", json={}).status_code == 403
    for path in ["/files/script.js", "/auth/login.js"]:
        assert client.get(path, headers={"service-worker": "script"}).status_code == 403
    assert client.get("/auth/worker.js", headers={"service-worker": "script"}).status_code == 200
    other = TestClient(dashboard, base_url=ORIGIN, headers=client.headers)
    assert other.get("/").status_code == 403


def test_csrf_and_pairing_limits(client, dashboard):
    token = dashboard.grants.pair()
    assert client.post("/auth/pair", json={"token": token}, headers={"Origin": "null"}).status_code == 403
    assert client.post("/auth/pair", content="{}").status_code == 415
    assert client.post("/auth/pair", json={"token": "x" * 2048}).status_code == 413
    pair(client, dashboard)
    for method in ("POST", "PATCH", "DELETE"):
        for headers in [{"Origin": "https://example.invalid:4444"}, {"Sec-Fetch-Site": "same-site"},
                        {"Origin": "https://other.invalid", "X-Forwarded-Host": "example.invalid:9443"}]:
            assert client.request(method, "/api/comment", headers=headers).status_code == 403
        assert client.request(method, "/api/comment").status_code == 200
    for _ in range(20):
        result = client.post("/auth/pair", json={"token": "wrong"})
    assert result.status_code == 429


def test_race_expiry_and_storage_permissions(dashboard, monkeypatch):
    grants = dashboard.grants
    token = grants.pair()
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(grants.redeem, (token, token)))
    assert results.count(None) == 1
    grant = next(filter(None, results))
    assert token.encode() not in grants.path.read_bytes()
    assert grant.encode() not in grants.path.read_bytes()
    browsers = grants.browsers()
    assert len(browsers) == 1 and browsers[0]["expires"] - browsers[0]["created"] == 604800
    now = time.time()
    next_token = grants.pair()
    monkeypatch.setattr(time, "time", lambda: now + 301)
    assert grants.redeem(next_token) is None
    assert grants.identify(grant) == browsers[0]["id"]
    monkeypatch.setattr(time, "time", lambda: now + 604801)
    assert grants.identify(grant) is None
    assert not grants.browsers()
    grants.path.chmod(0o644)
    with pytest.raises(ValueError, match="owner-only"):
        auth.Grants(**IDENTITY)


def test_restart_and_revocation(dashboard):
    grants = dashboard.grants
    grant = grants.redeem(grants.pair())
    pending = grants.pair()
    for key, value in [("node_id", "other"), ("owner", "other"), ("repo_id", "other"),
                       ("origin", "https://example.invalid:9444")]:
        other = auth.Grants(**{**IDENTITY, key: value})
        assert not other.identify(grant) and not other.redeem(pending)
    restarted = auth.Grants(**{**IDENTITY, "run_id": "new"})
    assert restarted.redeem(pending) is None
    browser = restarted.identify(grant)
    assert browser
    second = restarted.redeem(restarted.pair())
    assert restarted.revoke(browser) == 1
    assert not grants.identify(grant)
    assert grants.identify(second)
    pending = restarted.pair()
    assert restarted.revoke("all") == 1
    assert not restarted.redeem(pending)
    assert not grants.identify(second)


def test_logout(client, dashboard):
    pair(client, dashboard)
    assert client.post("/auth/logout").status_code == 204
    assert client.get("/").status_code == 401


def test_link_preserves_existing_grant_and_requires_owner(client, dashboard):
    pair(client, dashboard)
    before = dashboard.grants.browsers()
    token = dashboard.grants.pair()
    other = {"Tailscale-User-Login": "other"}
    assert client.get("/auth/link", headers={**other, "Accept": "text/html"}).status_code == 403
    assert client.post("/auth/pair", json={"token": token}, headers=other).status_code == 403
    page = client.get("/auth/link", headers={"Accept": "text/html"})
    assert page.headers["x-superra-pair"] == "paired"
    assert client.post("/auth/pair", json={"token": token}).status_code == 204
    assert dashboard.grants.redeem(token) is None
    assert client.post("/auth/pair", json={"token": token}).status_code == 204
    assert dashboard.grants.browsers() == before
    del client.headers["Authorization"]
    assert client.post("/auth/pair", json={"token": token}).status_code == 401


@pytest.mark.parametrize("idle", [True, False])
def test_revocation_interrupts_stream(dashboard, idle):
    async def events(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"first", "more_body": True})
        dashboard.grants.revoke("all")
        if idle:
            await asyncio.sleep(30)
        await send({"type": "http.response.body", "body": b"second"})
    dashboard.app = events
    grant = dashboard.grants.redeem(dashboard.grants.pair())
    scope = {"type": "http", "method": "GET", "path": "/events", "headers": [
        (b"host", b"example.invalid:9443"), (b"tailscale-user-login", OWNER.encode()),
        (b"authorization", b"Bearer " + grant.encode())]}
    messages = []

    async def capture(message):
        messages.append(message)
    asyncio.run(asyncio.wait_for(dashboard(scope, None, capture), timeout=3))
    assert [msg.get("body") for msg in messages] == [None, b"first", b""]
