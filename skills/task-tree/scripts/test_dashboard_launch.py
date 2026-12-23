"""Tests for the ports, runtime files and background launch of the dashboard."""

from __future__ import annotations

import json
import os
import socket
import time
from pathlib import Path

import pytest

import _dashboard_launch
import _dashboard_state
import cli
import plan_dashboard
from conftest import _serve_tree
from dashboard_fixtures import task_root, _free_port

OLDER = ("This dashboard runs an older superRA. To update it, run `superra dashboard stop`{}, "
         "then open the dashboard the way you usually do.")


class TestRuntimeFileKeying:
    """PID/log files are keyed to the same repo identity as the port."""

    def test_runtime_dir_uses_git_common_dir(self, tmp_path):
        common = tmp_path / "common.git"
        common.mkdir()
        task_root = tmp_path / "wt" / "superRA"
        task_root.mkdir(parents=True)
        assert _dashboard_launch._runtime_dir(task_root, str(common)) == common
        assert _dashboard_launch._pid_file(task_root, str(common)) == (
            common / "superra-dashboard.pid"
        )
        assert _dashboard_launch._log_file(task_root, str(common)) == (
            common / "superra-dashboard.log"
        )

    def test_runtime_dir_falls_back_to_task_root(self, tmp_path):
        task_root = tmp_path / "superRA"
        task_root.mkdir()
        assert _dashboard_launch._runtime_dir(task_root, None) == task_root.resolve()
        assert _dashboard_launch._pid_file(task_root, None) == (
            task_root.resolve() / "superra-dashboard.pid"
        )

    def test_shared_across_worktrees_of_one_repo(self, tmp_path):
        """Two worktrees of the same repo resolve to one PID file."""
        common = tmp_path / "common.git"
        common.mkdir()
        wt_a = tmp_path / "a" / "superRA"
        wt_b = tmp_path / "b" / "superRA"
        wt_a.mkdir(parents=True)
        wt_b.mkdir(parents=True)
        assert _dashboard_launch._pid_file(wt_a, str(common)) == _dashboard_launch._pid_file(
            wt_b, str(common)
        )

    def test_default_port_is_deterministic_even_when_busy(self, tmp_path):
        """The port must not walk off a busy port to the next free one.

        A busy deterministic port means a server may already be there to reuse;
        walking to the next free port is what planted a second server per repo.
        The derivation must be a pure function of the repo identity.
        """
        common = tmp_path / "common.git"
        common.mkdir()
        task_root = tmp_path / "wt" / "superRA"
        task_root.mkdir(parents=True)
        port = _dashboard_launch._default_port(task_root, str(common))
        assert 8100 <= port <= 8999
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", port))
        listener.listen(1)
        try:
            assert _dashboard_launch._default_port(task_root, str(common)) == port, (
                "a busy port must still be returned, not incremented"
            )
        finally:
            listener.close()


class TestPidHelpers:
    """PID-file read/health helpers used by idempotent launch and stop."""

    def test_read_pid_missing_file(self, tmp_path):
        assert _dashboard_launch._read_pid(tmp_path / "nope.pid") is None

    def test_read_pid_garbage(self, tmp_path):
        p = tmp_path / "x.pid"
        p.write_text("not-a-number", encoding="utf-8")
        assert _dashboard_launch._read_pid(p) is None

    def test_read_pid_valid(self, tmp_path):
        p = tmp_path / "x.pid"
        p.write_text("12345\n", encoding="utf-8")
        assert _dashboard_launch._read_pid(p) == 12345

    def test_read_pid_port_roundtrip(self, tmp_path):
        p = tmp_path / "x.pid"
        _dashboard_launch._write_pid_port(p, 12345, 8123, "192.168.1.5")
        assert _dashboard_launch._read_pid_port(p) == (12345, 8123, "192.168.1.5")
        assert _dashboard_launch._read_pid(p) == 12345

    def test_read_pid_port_legacy_pid_only(self, tmp_path):
        """A legacy pid-only file parses as (pid, None, None)."""
        p = tmp_path / "x.pid"
        p.write_text("12345\n", encoding="utf-8")
        assert _dashboard_launch._read_pid_port(p) == (12345, None, None)

    def test_read_pid_port_legacy_pid_and_port_only(self, tmp_path):
        """A legacy pid+port file (predating the host field) parses host as None."""
        p = tmp_path / "x.pid"
        p.write_text("12345 8123\n", encoding="utf-8")
        assert _dashboard_launch._read_pid_port(p) == (12345, 8123, None)

    def test_pid_alive_self(self):
        assert _dashboard_launch._pid_alive(os.getpid()) is True

    def test_pid_alive_dead(self):
        # A very high PID is almost certainly not in use.
        assert _dashboard_launch._pid_alive(2_000_000_000) is False

    def test_running_pid_stale_file_cleaned(self, tmp_path):
        """A PID file naming a dead process is removed and None returned."""
        p = tmp_path / "x.pid"
        p.write_text("2000000000", encoding="utf-8")
        port = _free_port()  # nothing serving here
        assert _dashboard_launch._running_pid(p, port) is None
        assert not p.exists(), "stale PID file should be cleaned up"

    def test_running_pid_alive_but_port_dead(self, tmp_path):
        """A live PID whose port is not serving is treated as stale."""
        p = tmp_path / "x.pid"
        p.write_text(str(os.getpid()), encoding="utf-8")
        port = _free_port()
        assert _dashboard_launch._running_pid(p, port) is None
        assert not p.exists()

    def test_running_pid_probes_recorded_port(self, tmp_path):
        """Reuse probes the PID file's recorded port, not the passed-in port.

        Mirrors the real case where a server bound a different port than a fresh
        derivation would pick (the deterministic port was occupied at launch).
        """
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.bind(("localhost", 0))
        listener.listen(1)
        recorded_port = listener.getsockname()[1]
        try:
            p = tmp_path / "x.pid"
            _dashboard_launch._write_pid_port(p, os.getpid(), recorded_port)
            other_port = _free_port()  # nothing serving
            result = _dashboard_launch._running_pid(p, other_port)
            assert result == (os.getpid(), recorded_port, "127.0.0.1")
        finally:
            listener.close()


class TestBackgroundLaunch:
    """End-to-end process-management tests for serve_background / stop_background.

    Each test launches a real detached server with a sub-second idle timeout
    (passed to the child via its ``--idle-timeout`` arg) so the test is
    self-cleaning even if an assertion bails early.  Kept few and deterministic
    per planner guidance.
    """

    def test_idempotent_second_launch_reuses_server(self, tmp_path, capsys):
        pytest.importorskip("uvicorn")
        task_root = _serve_tree(tmp_path)
        common = tmp_path / "common.git"
        common.mkdir()
        port = _free_port()
        pid_path = _dashboard_launch._pid_file(task_root, str(common))
        log_path = _dashboard_launch._log_file(task_root, str(common))
        try:
            assert _dashboard_launch.serve_background(
                task_root, port, str(common), open_browser=False
            ) == 0
            pid1 = _dashboard_launch._read_pid(pid_path)
            assert pid1 is not None and _dashboard_launch._pid_alive(pid1)
            assert _dashboard_launch._port_serving(port)
            expected_url = _dashboard_launch._dashboard_url(port, task_root)
            assert capsys.readouterr().out == (
                f"Dashboard running at {expected_url} (PID {pid1})\n"
                f"Logs: {log_path}\n"
            )
            # Second launch must reuse, not spawn a duplicate.
            assert _dashboard_launch.serve_background(
                task_root, port, str(common), open_browser=False
            ) == 0
            pid2 = _dashboard_launch._read_pid(pid_path)
            assert capsys.readouterr().out == (
                f"Dashboard already running at {expected_url} (PID {pid1})\n"
            )
            assert pid1 == pid2, "second launch spawned a different process"
            assert _dashboard_launch._pid_alive(pid1)
        finally:
            _dashboard_launch.stop_background(task_root, str(common))

    def test_new_and_reused_server_open_the_browser_once_per_request(self, tmp_path, monkeypatch):
        pytest.importorskip("uvicorn")
        task_root = _serve_tree(tmp_path)
        common = tmp_path / "common.git"
        common.mkdir()
        port = _free_port()
        url = _dashboard_launch._dashboard_url(port, task_root)
        opened = []
        monkeypatch.setattr(_dashboard_launch.webbrowser, "open", opened.append)
        try:
            for count in (1, 2):
                assert _dashboard_launch.serve_background(task_root, port, str(common), open_browser=True) == 0
                assert opened == [url] * count
        finally:
            _dashboard_launch.stop_background(task_root, str(common))

    def test_repo_reuse_opens_invoking_worktree(self, tmp_path, monkeypatch):
        """A repo-shared server launched from A must reopen scoped to B."""
        pytest.importorskip("uvicorn")
        (tmp_path / "worktree-a").mkdir()
        (tmp_path / "worktree-b").mkdir()
        tree_a = _serve_tree(tmp_path / "worktree-a")
        tree_b = _serve_tree(tmp_path / "worktree-b")
        common = tmp_path / "common.git"
        common.mkdir()
        port = _free_port()
        opened: list[str] = []
        monkeypatch.setattr(_dashboard_launch.webbrowser, "open", lambda url: opened.append(url))
        try:
            assert _dashboard_launch.serve_background(
                tree_a, port, str(common), open_browser=False
            ) == 0
            assert _dashboard_launch.serve_background(
                tree_b, port, str(common), open_browser=True, route="#/01-test"
            ) == 0
            expected = _dashboard_launch._dashboard_url(port, tree_b) + "#/01-test"
            assert opened == [expected]
        finally:
            _dashboard_launch.stop_background(tree_a, str(common))

    def test_scoped_url_encodes_collision_safe_selector(self, tmp_path, monkeypatch):
        task_root = tmp_path / "shared name" / "superRA"
        task_root.mkdir(parents=True)
        monkeypatch.setattr(
            _dashboard_state,
            "_discovered_worktree_map",
            lambda: {"parent one/shared name": task_root},
        )
        assert _dashboard_launch._dashboard_url(8123, task_root) == (
            "http://localhost:8123/?wt=parent%20one%2Fshared%20name"
        )

    def test_serve_route_is_only_a_dashboard_fragment(self):
        route = "#/01-study?file=figures%2Fprice%20plot.pdf&anchor=panel"
        parser = cli.build_parser()
        assert parser.parse_args(["dashboard", "--route", route]).route == route
        for bad in ["https://example.org/", "#//example.org", "text", "#/a\nother", "#/a#extra"]:
            with pytest.raises(SystemExit) as exc:
                parser.parse_args(["dashboard", "--route", bad])
            assert exc.value.code == 2

    def test_serve_link_is_refused_for_a_foreground_server(self):
        with pytest.raises(SystemExit) as exc:
            cli.main(["dashboard", "--link", "--foreground"])
        assert exc.value.code == 2

    def test_stop_terminates_and_removes_pid(self, tmp_path):
        pytest.importorskip("uvicorn")
        task_root = _serve_tree(tmp_path)
        common = tmp_path / "common.git"
        common.mkdir()
        port = _free_port()
        pid_path = _dashboard_launch._pid_file(task_root, str(common))
        assert _dashboard_launch.serve_background(
            task_root, port, str(common), open_browser=False
        ) == 0
        pid = _dashboard_launch._read_pid(pid_path)
        rc = _dashboard_launch.stop_background(task_root, str(common))
        assert rc == 0
        assert not pid_path.exists(), "PID file should be removed on stop"
        # Process should be gone.
        deadline = time.monotonic() + 5.0
        while _dashboard_launch._pid_alive(pid) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert not _dashboard_launch._pid_alive(pid)
        assert not _dashboard_launch._port_serving(port)

    def test_stop_noop_when_nothing_running(self, tmp_path):
        task_root = _serve_tree(tmp_path)
        common = tmp_path / "common.git"
        common.mkdir()
        # No server, no PID file — clean no-op.
        assert _dashboard_launch.stop_background(task_root, str(common)) == 0

    def test_stale_pid_file_does_not_block_launch(self, tmp_path):
        pytest.importorskip("uvicorn")
        task_root = _serve_tree(tmp_path)
        common = tmp_path / "common.git"
        common.mkdir()
        port = _free_port()
        pid_path = _dashboard_launch._pid_file(task_root, str(common))
        # Plant a stale PID file (dead process).
        pid_path.write_text("2000000000", encoding="utf-8")
        try:
            rc = _dashboard_launch.serve_background(
                task_root, port, str(common), open_browser=False
            )
            assert rc == 0, "stale PID file should not block a fresh launch"
            pid = _dashboard_launch._read_pid(pid_path)
            assert pid is not None and pid != 2000000000
            assert _dashboard_launch._pid_alive(pid)
        finally:
            _dashboard_launch.stop_background(task_root, str(common))

    def test_bind_failure_surfaces_nonzero(self, tmp_path):
        """A child that cannot bind its port → non-zero exit, no PID file.

        Occupies a port with a bound-but-not-listening socket: uvicorn cannot
        bind it (address in use) and the child exits, while TCP connects are
        refused so the supervisor's bind poll never sees a false "serving".  The
        supervisor must time out, surface the error, and return non-zero rather
        than leaving a dead background process.
        """
        pytest.importorskip("uvicorn")
        task_root = _serve_tree(tmp_path)
        common = tmp_path / "common.git"
        common.mkdir()
        # Bind but do not listen → port is occupied, connects are refused.
        # Bind loopback to match the child's default --host 127.0.0.1 bind, so
        # the child genuinely collides (a 0.0.0.0 blocker would not block a later
        # 127.0.0.1 bind on macOS, letting the child bind loopback and "succeed").
        blocker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        blocker.bind(("127.0.0.1", 0))
        port = blocker.getsockname()[1]
        assert not _dashboard_launch._port_serving(port), "blocker should refuse connects"
        try:
            rc = _dashboard_launch.serve_background(
                task_root, port, str(common), open_browser=False, bind_timeout=3.0
            )
            assert rc != 0, "bind failure should produce a non-zero exit code"
            # No PID file left naming a dead background process.
            assert not _dashboard_launch._pid_file(task_root, str(common)).exists()
        finally:
            blocker.close()
            _dashboard_launch.stop_background(task_root, str(common))

    def test_background_server_self_exits_when_idle(self, tmp_path):
        """A backgrounded server with no clients self-exits within the idle window.

        Launches a real detached child with a short ``idle_timeout`` so the
        self-exit happens in a couple of seconds, then asserts the process and
        port are gone without an explicit stop.  This proves background-default
        is safe to leak: the detached server self-cleans like any other.
        """
        pytest.importorskip("uvicorn")
        task_root = _serve_tree(tmp_path)
        common = tmp_path / "common.git"
        common.mkdir()
        port = _free_port()
        pid_path = _dashboard_launch._pid_file(task_root, str(common))
        try:
            assert _dashboard_launch.serve_background(
                task_root, port, str(common), open_browser=False, idle_timeout=0.5
            ) == 0
            pid = _dashboard_launch._read_pid(pid_path)
            assert pid is not None
            # Genuinely detached and reachable from the parent process.
            assert _dashboard_launch._port_serving(port)
            # No client opened — it self-exits within the (shrunk) idle window.
            deadline = time.monotonic() + 10.0
            while _dashboard_launch._pid_alive(pid) and time.monotonic() < deadline:
                time.sleep(0.1)
            assert not _dashboard_launch._pid_alive(pid), "background server did not self-exit"
            assert not _dashboard_launch._port_serving(port)
        finally:
            _dashboard_launch.stop_background(task_root, str(common))

    def test_probe_reuse_when_pid_file_missing(self, tmp_path):
        """A live server with no PID file is reused via /healthz, not duplicated.

        Reproduces the core duplicate-spawn: a server is genuinely serving the
        repo port but this launch sees no valid PID file (a foreground launch
        writes none; a background file can be lost or removed while the process
        lives).  The relaunch must recover the running server via its /healthz
        identity, repair the PID file, and spawn no second process.
        """
        pytest.importorskip("uvicorn")
        task_root = _serve_tree(tmp_path)
        common = tmp_path / "common.git"
        common.mkdir()
        port = _free_port()
        pid_path = _dashboard_launch._pid_file(task_root, str(common))
        try:
            assert _dashboard_launch.serve_background(
                task_root, port, str(common), open_browser=False
            ) == 0
            pid1 = _dashboard_launch._read_pid(pid_path)
            assert pid1 is not None and _dashboard_launch._pid_alive(pid1)
            # Simulate the missing/stale PID file while the server stays alive.
            pid_path.unlink()
            rc = _dashboard_launch.serve_background(
                task_root, port, str(common), open_browser=False
            )
            assert rc == 0, "probe reuse should succeed without spawning"
            assert pid_path.exists(), "probe reuse must repair the PID file"
            pid2 = _dashboard_launch._read_pid(pid_path)
            assert pid2 == pid1, "reuse must recover the running PID, not spawn a duplicate"
            assert _dashboard_launch._pid_alive(pid1)
        finally:
            _dashboard_launch.stop_background(task_root, str(common))

    def test_a_launch_replaces_an_older_server_unless_a_build_is_running(self, tmp_path, monkeypatch, capsys):
        pytest.importorskip("uvicorn")
        from _repro_store import ensure_state_dir, mutation_lock, runner_paths
        task_root = _serve_tree(tmp_path)
        common = tmp_path / "common.git"
        common.mkdir()
        port = _free_port()
        monkeypatch.setattr(_dashboard_state, "_discovered_worktree_map", lambda: {})

        def launch():
            assert _dashboard_launch.serve_background(task_root, port, str(common), open_browser=False) == 0
            pid, bound, _ = _dashboard_launch._read_pid_port(_dashboard_launch._pid_file(task_root, str(common)))
            assert bound == port and _dashboard_launch._health(port)["pid"] == pid
            return pid, capsys.readouterr().out

        try:
            first, _ = launch()
            assert _dashboard_launch._health(port)["version"] == _dashboard_launch.VERSION
            assert launch()[0] == first, "the same version is reused, from whichever worktree it is launched"
            monkeypatch.setattr(_dashboard_launch, "VERSION", "999.0.0")
            paths = runner_paths(task_root.parent, task_root)
            ensure_state_dir(paths)
            with mutation_lock(paths):
                pid, said = launch()
                assert pid == first and OLDER.format(" after the build ends") in said
            pid, said = launch()
            assert pid != first and not _dashboard_launch._pid_alive(first) and "Dashboard running at" in said
        finally:
            _dashboard_launch.stop_background(task_root, str(common))

    @pytest.mark.parametrize("record, expected", [
        ({"origin": "https://host.example.ts.net:8443"}, True), ({"reason": "Tailscale is not running"}, True),
        ({"reason": "disabled by configuration"}, False), ({"local": True, "reason": ""}, False), (None, False)])
    def test_a_running_server_says_whether_other_devices_may_open_it(self, tmp_path, monkeypatch, record, expected):
        monkeypatch.setenv("HOME", str(tmp_path))
        remote = _dashboard_launch.dashboard_remote
        if record is not None:
            remote.descriptor("0" * 16, 1).write_text(json.dumps(record))
        assert remote.wanted("0" * 16, 1) is expected

    def test_an_older_server_stays_when_this_launch_would_start_it_differently(self, tmp_path, monkeypatch, capsys):
        pytest.importorskip("uvicorn")
        task_root = _serve_tree(tmp_path)
        common = tmp_path / "common.git"
        common.mkdir()
        port = _free_port()
        monkeypatch.setattr(_dashboard_state, "_discovered_worktree_map", lambda: {})

        def launch(**options):
            assert _dashboard_launch.serve_background(task_root, port, str(common), open_browser=False, **options) == 0
            return _dashboard_launch._health(port)["pid"], capsys.readouterr().out.splitlines()[0]

        try:
            first, _ = launch(idle_timeout=0)
            monkeypatch.setattr(_dashboard_launch, "VERSION", "999.0.0")
            for options in ({}, {"idle_timeout": 0, "local": True}):
                assert launch(**options) == (first, OLDER.format(""))
            # Remote access is off in tests, so stand in for what the running server and this worktree allow.
            for running, here in ((True, False), (False, True)):
                with monkeypatch.context() as patch:
                    patch.setattr(_dashboard_launch.dashboard_remote, "wanted", lambda *_: running)
                    patch.setattr(_dashboard_launch.dashboard_remote, "supported", lambda *_: here)
                    patch.setattr(_dashboard_launch.dashboard_remote, "allowed", lambda *_: here)
                    assert launch(idle_timeout=0) == (first, OLDER.format(""))
            health = _dashboard_launch._health
            with monkeypatch.context() as patch:  # a version that reports no options
                patch.setattr(_dashboard_launch, "_health", lambda *a, **k: {
                    key: value for key, value in health(*a, **k).items() if key != "options"})
                assert launch(idle_timeout=0) == (first, OLDER.format(""))
            pid, said = launch(idle_timeout=0)
            assert pid != first and "older superRA" not in said
        finally:
            _dashboard_launch.stop_background(task_root, str(common))

    @pytest.mark.parametrize("record, launch, notice", [
        ({"reason": "disabled by configuration"}, {"keep_alive": True}, "idle timeout"),
        ({"reason": "disabled by configuration"}, {}, "Local only"), ({"reason": "Tailscale is not running"}, {}, "Local only"),
        ({"origin": "https://host.example.ts.net:8443"}, {"enabled": False}, "Local only")])
    def test_the_line_about_an_older_server_is_the_only_notice(self, tmp_path, monkeypatch, capsys, record, launch, notice):
        monkeypatch.setenv("HOME", str(tmp_path))
        monkeypatch.delenv("SUPERRA_DASHBOARD_LOCAL")
        remote = _dashboard_launch.dashboard_remote
        remote.descriptor("0" * 16, 1).write_text(json.dumps(record))
        remote.announce("0" * 16, 1, "http://127.0.0.1:8100/", **launch)
        assert notice in capsys.readouterr().err
        assert remote.announce("0" * 16, 1, "http://127.0.0.1:8100/", quiet=True, **launch) == 0
        assert capsys.readouterr() == ("", "")

    @pytest.mark.parametrize("running,installed,older", [
        (None, "0.7.0", True), ("0.6.9", "0.7.0", True), ("0.9.0", "0.10.0", True),
        ("0.7.0", "0.7.0", False), ("0.8.0", "0.7.0", False), (None, None, False)])
    def test_only_an_older_server_is_replaced(self, running, installed, older):
        assert _dashboard_launch._older(running, installed) is older

    def test_lost_race_terminates_child_and_reuses_winner(self, tmp_path, monkeypatch):
        """A launch that loses the concurrent bind race reuses the winner and
        leaves no lingering child.

        Both reuse layers miss (no server found pre-spawn), the child is spawned,
        but by the time the port serves a dashboard a *different* PID answers
        /healthz — a concurrent launch won.  The redundant child must be
        terminated (not left alive-but-not-listening) and the winner reused.
        """
        task_root = _serve_tree(tmp_path)
        common = tmp_path / "common.git"
        common.mkdir()
        port = 34567
        pid_path = _dashboard_launch._pid_file(task_root, str(common))

        class _FakeProc:
            pid = 55555

            def poll(self):
                return None  # our child is alive (a lingering loser)

        winner_repo = _dashboard_launch._repo_id(str(common), task_root)
        monkeypatch.setattr(_dashboard_state, "_discovered_worktree_map", lambda: {})
        monkeypatch.setattr(_dashboard_launch.subprocess, "Popen", lambda cmd, **kw: _FakeProc())
        monkeypatch.setattr(_dashboard_launch, "_running_pid", lambda *a, **k: None)
        monkeypatch.setattr(_dashboard_launch, "_probe_dashboard", lambda *a, **k: None)
        # The winner is our own repo (same repo id) — a same-repo race, so we
        # reuse it rather than spawn a second server.
        monkeypatch.setattr(
            _dashboard_launch, "_wait_for_dashboard", lambda *a, **k: (77777, False, winner_repo)
        )
        terminated: list[int] = []
        monkeypatch.setattr(
            _dashboard_launch, "_terminate", lambda pid, **k: (terminated.append(pid), True)[1]
        )

        rc = _dashboard_launch.serve_background(
            task_root, port, str(common), open_browser=False
        )
        assert rc == 0, "the race loser should reuse the winner and succeed"
        assert 55555 in terminated, "the redundant losing child must be terminated"
        assert _dashboard_launch._read_pid(pid_path) == 77777, "PID file should name the winner"

    def test_failed_child_does_not_linger(self, tmp_path, monkeypatch):
        """When no dashboard comes up, a still-alive child is terminated, not left."""
        task_root = _serve_tree(tmp_path)
        common = tmp_path / "common.git"
        common.mkdir()

        class _FakeProc:
            pid = 55555

            def poll(self):
                return None  # child alive but never brought the dashboard up

        monkeypatch.setattr(_dashboard_state, "_discovered_worktree_map", lambda: {})
        monkeypatch.setattr(_dashboard_launch.subprocess, "Popen", lambda cmd, **kw: _FakeProc())
        monkeypatch.setattr(_dashboard_launch, "_running_pid", lambda *a, **k: None)
        monkeypatch.setattr(_dashboard_launch, "_probe_dashboard", lambda *a, **k: None)
        monkeypatch.setattr(_dashboard_launch, "_wait_for_dashboard", lambda *a, **k: None)
        terminated: list[int] = []
        monkeypatch.setattr(
            _dashboard_launch, "_terminate", lambda pid, **k: (terminated.append(pid), True)[1]
        )

        rc = _dashboard_launch.serve_background(
            task_root, 34568, str(common), open_browser=False
        )
        assert rc == 1
        assert 55555 in terminated, "a child that never serves must not be left lingering"

    def test_task_mode_launch_does_not_reuse_doc_mode_server(
        self, tmp_path, monkeypatch, capsys
    ):
        """A task-mode launch must never adopt a same-repo --doc-mode server.

        The PID file is per-repo, not per-mode, so a second server can't coexist:
        the repo-aware walk detects our repo already serving the port in the
        other mode and reports a conflict without spawning or reusing.
        """
        task_root = _serve_tree(tmp_path)
        common = tmp_path / "common.git"
        common.mkdir()
        port = 34569
        repo = _dashboard_launch._repo_id(str(common), task_root)
        # The recorded server uses a non-loopback interface while this invocation
        # leaves --host at its loopback default. The PID fast path must report the
        # conflict against the recorded host rather than miss it in layer 2.
        recorded_host = "100.64.0.1"
        monkeypatch.setattr(
            _dashboard_launch, "_running_pid", lambda *a, **k: (12321, port, recorded_host)
        )
        monkeypatch.setattr(
            _dashboard_launch, "_probe_dashboard", lambda *a, **k: (12321, True, repo)
        )
        spawned: list[list[str]] = []

        def _fake_popen(cmd, **kw):
            spawned.append(cmd)
            raise AssertionError("must not spawn a conflicting cross-mode server")

        monkeypatch.setattr(_dashboard_launch.subprocess, "Popen", _fake_popen)

        rc = _dashboard_launch.serve_background(
            task_root, port, str(common), doc_mode=False, open_browser=False
        )
        assert not spawned, "task-mode launch must not spawn atop a doc-mode server"
        assert rc == 1, "a same-repo cross-mode conflict should be reported"
        assert capsys.readouterr().err == (
            f"Error: http://{recorded_host}:{port} is already serving a doc-mode "
            "dashboard for this repo; stop it or launch with an explicit --port\n"
        )

    def test_different_repo_on_port_advances_to_next_free_port(self, tmp_path, monkeypatch):
        """A *different* repo colliding on our start port must not be reused or
        killed: probe reuse requires a repo-id match, so our launch advances to
        the next free port and spawns its own server there.
        """
        task_root = _serve_tree(tmp_path)
        common = tmp_path / "common.git"
        common.mkdir()
        base = 34600
        our_repo = _dashboard_launch._repo_id(str(common), task_root)

        # A different repo's dashboard holds the start port; the next port is free.
        def _fake_probe(p, *a, **k):
            if p == base:
                return (99999, False, "a-different-repo-id")
            return None

        monkeypatch.setattr(_dashboard_launch, "_probe_dashboard", _fake_probe)
        monkeypatch.setattr(_dashboard_launch, "_running_pid", lambda *a, **k: None)
        # The start port is occupied (by the other repo); adjacent ports are free.
        monkeypatch.setattr(_dashboard_launch, "_port_serving", lambda p, *a, **k: p == base)

        spawned: list[list[str]] = []

        class _FakeProc:
            pid = 55555

            def poll(self):
                return None

        def _fake_popen(cmd, **kw):
            spawned.append(cmd)
            return _FakeProc()

        monkeypatch.setattr(_dashboard_state, "_discovered_worktree_map", lambda: {})
        monkeypatch.setattr(_dashboard_launch.subprocess, "Popen", _fake_popen)
        monkeypatch.setattr(
            _dashboard_launch, "_wait_for_dashboard", lambda *a, **k: (55555, False, our_repo)
        )
        terminated: list[int] = []
        monkeypatch.setattr(
            _dashboard_launch, "_terminate", lambda pid, **k: (terminated.append(pid), True)[1]
        )

        pid_path = _dashboard_launch._pid_file(task_root, str(common))
        rc = _dashboard_launch.serve_background(
            task_root, base, str(common), open_browser=False
        )
        assert rc == 0
        assert spawned, "our launch must spawn its own server"
        cmd = spawned[0]
        assert cmd[cmd.index("--port") + 1] == str(base + 1), (
            "must take the next free port, not the colliding repo's start port"
        )
        assert 99999 not in terminated, "the other repo's server must not be killed"
        assert _dashboard_launch._read_pid(pid_path) == 55555

    def test_colliding_repos_each_get_own_server(self, tmp_path):
        """End-to-end: two different repos sharing a start port each run their
        own server; the second does not adopt (or later kill) the first's.
        """
        pytest.importorskip("uvicorn")
        (tmp_path / "a").mkdir()
        (tmp_path / "b").mkdir()
        tree_a = _serve_tree(tmp_path / "a")
        tree_b = _serve_tree(tmp_path / "b")
        common_a = tmp_path / "a.git"
        common_a.mkdir()
        common_b = tmp_path / "b.git"
        common_b.mkdir()
        port = _free_port()
        pid_a = _dashboard_launch._pid_file(tree_a, str(common_a))
        pid_b = _dashboard_launch._pid_file(tree_b, str(common_b))
        try:
            # Repo A takes the shared start port.
            assert _dashboard_launch.serve_background(
                tree_a, port, str(common_a), open_browser=False
            ) == 0
            a_pid = _dashboard_launch._read_pid(pid_a)
            assert a_pid is not None and _dashboard_launch._pid_alive(a_pid)
            a_probe = _dashboard_launch._probe_dashboard(port)
            assert a_probe is not None
            a_repo = a_probe[2]

            # Repo B collides on the same start port. It must not reuse A; it
            # walks to an adjacent free port and spawns its own server.
            assert _dashboard_launch.serve_background(
                tree_b, port, str(common_b), open_browser=False
            ) == 0
            b_pid, b_port, _b_host = _dashboard_launch._read_pid_port(pid_b)
            assert b_pid is not None and b_pid != a_pid, "B must not adopt A's server"
            assert b_port != port, "B must bind an adjacent port, not A's"
            assert _dashboard_launch._pid_alive(a_pid), "A must be untouched by B's launch"
            # A still serves its own identity on the shared port.
            a_probe2 = _dashboard_launch._probe_dashboard(port)
            assert a_probe2 is not None and a_probe2[0] == a_pid and a_probe2[2] == a_repo
            # B serves its own, distinct identity on its own port.
            b_probe = _dashboard_launch._probe_dashboard(b_port)
            assert b_probe is not None and b_probe[0] == b_pid and b_probe[2] != a_repo
        finally:
            _dashboard_launch.stop_background(tree_a, str(common_a))
            _dashboard_launch.stop_background(tree_b, str(common_b))

    @staticmethod
    def _local_nonloopback_ip() -> str | None:
        """A non-loopback IPv4 address of this host, or None if unavailable.

        A UDP "connect" needs no actual reachability (UDP does not handshake)
        and yields this host's outbound-interface IP, reproducing the bug
        scenario: a server bound to *only* that interface, unreachable via
        127.0.0.1.
        """
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
        except OSError:
            return None
        finally:
            s.close()
        return ip if ip != "127.0.0.1" else None

    def test_nonloopback_host_launch_binds_reports_and_reuses(
        self, tmp_path, monkeypatch, capsys
    ):
        """A background launch bound to a non-loopback --host must be seen by
        the launcher's own readiness probe (not just by a loopback-only one),
        report a URL reachable at the bound host, and be reused (not re-spawned
        or killed) by an immediate second launch with the same --host.
        """
        pytest.importorskip("uvicorn")
        ip = self._local_nonloopback_ip()
        if ip is None:
            pytest.skip("no non-loopback interface available on this host")

        task_root = _serve_tree(tmp_path)
        common = tmp_path / "common.git"
        common.mkdir()
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.bind((ip, 0))
            port = listener.getsockname()[1]
        pid_path = _dashboard_launch._pid_file(task_root, str(common))
        log_path = _dashboard_launch._log_file(task_root, str(common))
        pid: int | None = None
        try:
            rc = _dashboard_launch.serve_background(
                task_root, port, str(common), host=ip, open_browser=False
            )
            assert rc == 0, "launch bound to a non-loopback host must succeed"
            pid = _dashboard_launch._read_pid(pid_path)
            assert pid is not None and _dashboard_launch._pid_alive(pid)
            expected_url = _dashboard_launch._dashboard_url(port, task_root, ip)
            assert capsys.readouterr().out == (
                f"Dashboard running at {expected_url} (PID {pid})\n"
                f"Logs: {log_path}\n"
            )
            # The server is bound only to `ip`: reachable there, not via loopback
            # — this is exactly the scenario a loopback-only probe would miss.
            assert _dashboard_launch._probe_dashboard(port, probe_host=ip) is not None
            assert _dashboard_launch._probe_dashboard(port, probe_host="127.0.0.1") is None

            # An immediate re-launch with the same args must reuse, not spawn.
            spawned: list[list[str]] = []
            real_popen = _dashboard_launch.subprocess.Popen

            def _tracking_popen(cmd, **kw):
                if (
                    len(cmd) > 2
                    and cmd[1] == str(Path(plan_dashboard.__file__).resolve())
                    and cmd[2] == "serve"
                ):
                    spawned.append(cmd)
                return real_popen(cmd, **kw)

            monkeypatch.setattr(_dashboard_launch.subprocess, "Popen", _tracking_popen)
            rc2 = _dashboard_launch.serve_background(
                task_root, port, str(common), host=ip, open_browser=False
            )
            assert rc2 == 0
            assert capsys.readouterr().out == (
                f"Dashboard already running at {expected_url} (PID {pid})\n"
            )
            assert not spawned, "reuse must not spawn a second server"
            assert _dashboard_launch._read_pid(pid_path) == pid, "reuse must keep the same PID"
        finally:
            _dashboard_launch.stop_background(task_root, str(common))
            if pid is not None:
                assert not _dashboard_launch._pid_alive(pid)


class TestServeBindHost:
    """The unauthenticated server must bind loopback by default and only open up
    on an explicit ``--host`` opt-in.  Background-by-default makes an all-
    interfaces bind a long-lived ambient exposure (file reads via /files, the
    full task tree via /export, disk writes via the comment routes), so the
    default must be 127.0.0.1.  These pin the bound host without standing up a
    real socket by capturing the ``uvicorn.Config`` that ``serve()`` builds."""

    def _capture_config(self, monkeypatch, **serve_kwargs):
        pytest.importorskip("uvicorn")
        import uvicorn

        captured = {}

        class _FakeServer:
            def __init__(self, config):
                captured["host"] = config.host

            def run(self):
                pass  # do not actually bind

        monkeypatch.setattr(uvicorn, "Server", _FakeServer)
        plan_dashboard.serve(12345, **serve_kwargs)
        return captured["host"]

    def test_serve_defaults_to_loopback(self, monkeypatch):
        assert self._capture_config(monkeypatch) == "127.0.0.1"

    def test_serve_honors_explicit_host(self, monkeypatch):
        assert self._capture_config(monkeypatch, host="0.0.0.0") == "0.0.0.0"

    def test_background_spawn_forwards_host(self, tmp_path, monkeypatch):
        """serve_background must pass its --host through to the detached child so
        the background path's bind matches the foreground path's."""
        pytest.importorskip("uvicorn")
        task_root = _serve_tree(tmp_path)
        common = tmp_path / "common.git"
        common.mkdir()
        captured = {}

        class _FakeProc:
            pid = 999999

            def poll(self):
                return None

        def _fake_popen(cmd, **kw):
            captured["cmd"] = cmd
            return _FakeProc()

        monkeypatch.setattr(_dashboard_state, "_discovered_worktree_map", lambda: {})
        monkeypatch.setattr(_dashboard_launch.subprocess, "Popen", _fake_popen)
        # No pre-existing server (layer 1/2 reuse skipped), and the post-spawn
        # /healthz wait reports our fake child as the winner so no real poll runs.
        monkeypatch.setattr(_dashboard_launch, "_running_pid", lambda *a, **k: None)
        monkeypatch.setattr(_dashboard_launch, "_probe_dashboard", lambda *a, **k: None)
        monkeypatch.setattr(
            _dashboard_launch, "_wait_for_dashboard", lambda *a, **k: (999999, False, None)
        )
        _dashboard_launch.serve_background(
            task_root, 23456, str(common), host="0.0.0.0", open_browser=False
        )
        cmd = captured["cmd"]
        assert "--host" in cmd and cmd[cmd.index("--host") + 1] == "0.0.0.0"

    def test_background_spawn_keeps_the_link_request_from_the_server(self, tmp_path, monkeypatch):
        """The launch announces a requested link itself. The detached child writes
        to the log file, so the request must never reach it."""
        pytest.importorskip("uvicorn")
        task_root = _serve_tree(tmp_path)
        common = tmp_path / "common.git"
        common.mkdir()
        captured = {}

        class _FakeProc:
            pid = 999999

            def poll(self):
                return None

        def _fake_popen(cmd, **kw):
            captured["cmd"] = cmd
            return _FakeProc()

        def _announce(*args, **kwargs):
            captured["announce"] = kwargs
            return 0

        monkeypatch.setattr(_dashboard_state, "_discovered_worktree_map", lambda: {})
        monkeypatch.setattr(_dashboard_launch.subprocess, "Popen", _fake_popen)
        monkeypatch.setattr(_dashboard_launch, "_running_pid", lambda *a, **k: None)
        monkeypatch.setattr(_dashboard_launch, "_probe_dashboard", lambda *a, **k: None)
        monkeypatch.setattr(
            _dashboard_launch, "_wait_for_dashboard", lambda *a, **k: (999999, False, None)
        )
        monkeypatch.setattr(_dashboard_launch.dashboard_remote, "announce", _announce)
        assert _dashboard_launch.serve_background(
            task_root, 23456, str(common), open_browser=False, link=True
        ) == 0
        assert "--link" not in captured["cmd"]
        assert captured["announce"]["link"] is True

    def test_serve_cli_default_host_is_loopback(self):
        """The CLI surface defaults --host to loopback (string assertion on the
        argparse default, mirroring the help text)."""
        ns = cli.build_parser().parse_args(["dashboard"])
        assert ns.host == "127.0.0.1"

    def test_foreground_emits_and_opens_scoped_url(self, tmp_path, monkeypatch):
        task_root = _serve_tree(tmp_path)
        port = 23457
        opened: list[str] = []
        monkeypatch.setattr(_dashboard_state, "TASK_ROOT", _dashboard_state.TASK_ROOT)
        monkeypatch.setattr(_dashboard_state, "DOC_MODE", _dashboard_state.DOC_MODE)
        monkeypatch.setattr(_dashboard_state, "REPO_ID", _dashboard_state.REPO_ID)
        monkeypatch.setattr(plan_dashboard, "get_git_common_dir", lambda: None)
        monkeypatch.setattr(plan_dashboard, "serve", lambda *args, **kwargs: None)
        monkeypatch.setattr(_dashboard_launch, "_open_browser_async", opened.append)

        plan_dashboard.main([
            "serve", "--foreground", "--root", str(task_root), "--port", str(port),
        ])

        expected = _dashboard_launch._dashboard_url(port, task_root)
        assert opened == [expected]
