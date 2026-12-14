"""Serve's real process lifecycle against a private, file-backed CLI fixture."""
from __future__ import annotations

import json
import socket
import sys

import pytest

import dashboard_tailscale as ts


@pytest.fixture
def cli(tmp_path, monkeypatch):
    path = tmp_path / "tailscale"
    path.write_text(f"#!{sys.executable}\n" + """
import json, os, signal, sys
from pathlib import Path
directory = Path(__file__).parent
config = directory / 'serve.json'
identity = directory / 'identity.json'
args = sys.argv[1:]
if args == ['status', '--json']:
    print(identity.read_text())
elif args == ['serve', 'status', '--json']:
    print(config.read_text())
else:
    assert len(args) == 3 and args[0] == 'serve' and args[1].startswith('--https=')
    port = args[1].split('=')[1]
    assert args[2].startswith("http://127.0.0.1:")
    current = json.loads(config.read_text())
    key = 'node.example:' + port
    target = os.getenv('FAKE_PROXY', args[2])
    def save():
        tmp = config.with_suffix('.tmp')
        tmp.write_text(json.dumps(current))
        tmp.replace(config)
    def stop(*_):
        current['Foreground'].pop('session')
        save()
        sys.exit()
    signal.signal(signal.SIGTERM, stop)
    current['Foreground']['session'] = {
        'TCP': {port: {'HTTPS': True}},
        'Web': {key: {'Handlers': {'/': {'Proxy': target}}}},
    }
    save()
    signal.pause()
""")
    path.chmod(0o700)
    monkeypatch.setattr(ts, "_cli", lambda: str(path))
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / "identity.json").write_text(json.dumps({
        "BackendState": "Running",
        "Self": {"ID": "node", "DNSName": "node.example.", "UserID": 1, "Online": True},
        "CurrentTailnet": {"MagicDNSEnabled": True}, "CertDomains": ["node.example"],
        "User": {"1": {"LoginName": "owner@example.invalid"}},
    }))
    config = tmp_path / "serve.json"
    config.write_text(json.dumps({
        "TCP": {"443": {"HTTPS": True}},
        "Web": {"node.example:443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:6000"}}}},
        "Foreground": {"unrelated": {"TCP": {"8888": {"HTTPS": True}}}},
    }))
    return config


@pytest.fixture
def listener():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        yield sock


@pytest.mark.parametrize("change", [
    {"Self": None}, {"BackendState": "Stopped"}, {"User": {}}, {"CertDomains": []},
    {"CurrentTailnet": {"MagicDNSEnabled": False}},
])
def test_discovery_fails_closed(cli, change):
    identity = cli.with_name("identity.json")
    identity.write_text(json.dumps(json.loads(identity.read_text()) | change))
    with pytest.raises(ts.Unavailable):
        ts.discover("repo")


def test_identity_and_routes(cli):
    candidate = ts.discover("repo")
    assert candidate == ts.discover("repo")
    assert candidate.owner == "owner@example.invalid"
    assert candidate.origin == f"https://node.example:{candidate.port}"
    identity = cli.with_name("identity.json")
    data = json.loads(identity.read_text())
    data["Self"]["Tags"] = ["tag:server"]
    identity.write_text(json.dumps(data))
    with pytest.raises(ts.Unavailable):
        ts.discover("repo")


@pytest.mark.parametrize("collision", ["background", "foreground", "funnel"])
def test_conflict_before_and_after_discovery(cli, listener, collision):
    candidate = ts.discover("repo")
    config = json.loads(cli.read_text())
    if collision == "funnel":
        config["AllowFunnel"] = {f"node.example:{candidate.port}": True}
    else:
        section = config if collision == "background" else config["Foreground"]["unrelated"]
        section["TCP"][str(candidate.port)] = {"HTTPS": True}
    cli.write_text(json.dumps(config))
    with pytest.raises(ts.Unavailable):
        ts.discover("repo")
    with pytest.raises(ts.Unavailable):
        ts.start(candidate, listener)
    assert json.loads(cli.read_text()) == config


def test_rejects_wrong_target_and_unbound_backend(cli, monkeypatch, listener):
    candidate = ts.discover("repo")
    original = json.loads(cli.read_text())
    with socket.socket() as unbound, pytest.raises(ts.Unavailable):
        ts.start(candidate, unbound)
    monkeypatch.setenv("FAKE_PROXY", "http://127.0.0.1:6000")
    monkeypatch.setattr(ts, "_START_TIMEOUT", 0.75)
    with pytest.raises(ts.Unavailable):
        ts.start(candidate, listener)
    assert json.loads(cli.read_text()) == original


def test_process_holds_port_until_dashboard_disappears(cli, listener):
    before = json.loads(cli.read_text())
    candidate = ts.discover("repo")
    handle = ts.start(candidate, listener)
    try:
        assert handle.healthy()
        with pytest.raises(ts.Unavailable):
            ts.start(candidate, listener)
        identity = cli.with_name("identity.json")
        identity.write_text(identity.read_text().replace("owner@", "other@"))
        assert not handle.healthy()
        addr = listener.getsockname()
        listener.close()
        with socket.socket() as next_app, pytest.raises(OSError):
            next_app.bind(addr)
        # Closing the parent end simulates death without calling close().
        handle.process.stdin.close()
        handle.process.wait(timeout=5)
        assert not handle.alive()
        with socket.socket() as next_app:
            next_app.bind(addr)
    finally:
        handle.close()
    assert json.loads(cli.read_text()) == before


def test_origin_remains_reserved_after_stop(cli, listener):
    # Both repository IDs map to 22673. A terminated route looks available to Serve.
    candidate = ts.discover("repo82")
    assert candidate.port == 22673
    ts.start(candidate, listener).close()
    assert ts.discover("repo82") == candidate
    before = cli.read_bytes()
    with pytest.raises(ts.Unavailable, match="reserved"):
        ts.discover("repo99")
    assert cli.read_bytes() == before
    assert ts.discover("repo82") == candidate

    identity = cli.with_name("identity.json")
    data = identity.read_text()
    identity.write_text(data.replace("owner@", "other@"))
    with pytest.raises(ts.Unavailable, match="reserved"):
        ts.discover("repo82")
    identity.write_text(data.replace("node.example", "other.example"))
    assert ts.discover("repo99").origin == "https://other.example:22673"


def test_invalid_reservation_never_replaced(cli, listener, tmp_path):
    candidate = ts.discover("repo")
    record, = tmp_path.rglob("*.origin")
    record.write_bytes(b"")
    with pytest.raises(ts.Unavailable, match="reserved"):
        ts.start(candidate, listener)
    with pytest.raises(ts.Unavailable, match="reserved"):
        ts.discover("repo")
    assert record.read_bytes() == b""
