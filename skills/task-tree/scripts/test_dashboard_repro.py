"""Tests for the reproduction graph, status and build routes."""

from __future__ import annotations

import asyncio
import json
import os
import re
import socket
import subprocess
import threading
import time
from unittest.mock import patch

import pytest

import _dashboard_access
import _dashboard_export
import _dashboard_live
import _dashboard_repro
import _dashboard_state
import plan_dashboard
from conftest import _write_task_md
from dashboard_fixtures import task_root, client, _NODE, _extract_js_defs, _client_for


# ---------------------------------------------------------------------------
# Reproduction view: the two API routes, the export snapshot, the page wiring,
# and the client-side layout
#
# The routes are read-only projections of `_repro.graph_to_dict` and
# `_repro_state.compute_status(...).to_dict()`; these tests pin the projection
# the client depends on (including the dashboard-local `log_tail`) and the
# invariant that reading them never creates runner state in the project.
# ---------------------------------------------------------------------------

REPRO_CONFIG = """\
reproduction:
  vars:
    OUT: build
  env_deps:
    - env.lock
"""


REPRO_INGEST = """\
---
title: "Ingest"
status: in-progress
depends_on: []
---

## Objective

Read the vendor extract.

## Reproduction

```yaml
steps:
  - name: fetch-crsp
    cmd: sh code/fetch.sh
    deps:
      - code/fetch.sh
    outs:
      - "${OUT}/crsp.csv"
  - name: check-ingest
    kind: check
    cmd: sh code/check.sh
    deps:
      - "${OUT}/crsp.csv"
```
"""


REPRO_PANEL = """\
---
title: "Panel"
status: in-progress
depends_on: []
---

## Objective

Build the panel.

## Reproduction

```yaml
steps:
  - name: merge-panel
    cmd: sh code/merge.sh
    deps:
      - "${OUT}/crsp.csv"
      - code/merge.sh
    outs:
      - "${OUT}/panel.csv"
```
"""


@pytest.fixture
def repro_tree(tmp_path):
    """A tree declaring three steps across two owner tasks: a pair (one a check
    step) and a third step consuming the first task's out, so the payload
    carries a cross-task edge and both step kinds."""
    root = tmp_path / "superRA"
    root.mkdir()
    (root / "config.yaml").write_text(REPRO_CONFIG, encoding="utf-8")
    _write_task_md(root / "task.md", "Repro Project", "in-progress",
                   objective="Root.")
    (root / "01-ingest").mkdir()
    (root / "01-ingest" / "task.md").write_text(REPRO_INGEST, encoding="utf-8")
    (root / "02-panel").mkdir()
    (root / "02-panel" / "task.md").write_text(REPRO_PANEL, encoding="utf-8")
    code = tmp_path / "code"
    code.mkdir()
    for name in ("fetch.sh", "check.sh", "merge.sh"):
        (code / name).write_text("#!/bin/sh\n", encoding="utf-8")
    (tmp_path / "env.lock").write_text("sh 5.2\n", encoding="utf-8")
    return root


def _repro_client(task_root):
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient
    _dashboard_state.TASK_ROOT = task_root
    return TestClient(plan_dashboard.app)


class TestReproRoutes:
    @pytest.mark.skipif(not _NODE, reason="Node required")
    @pytest.mark.parametrize("dep,member", [
        ("data/*.csv", "a.csv"), ("data/a.csv", "a.csv"),
        ("data/parts", "parts/a.txt"), ("data/archive/a.csv", "archive"),
    ])
    def test_resolved_lineage_live_and_offline(self, repro_tree, dep, member):
        (repro_tree / "config.yaml").write_text(REPRO_CONFIG.replace("OUT: build", "OUT: data"))
        (repro_tree / "02-panel/task.md").write_text(REPRO_PANEL.replace("panel.csv", "panel.txt"))
        outputs = ["a.csv", "b.txt", ".hidden.csv", "parts/a.txt", "archive"]
        writer, reader = REPRO_INGEST.split("  - name: check-ingest")
        out = '\n'.join('      - "${OUT}/' + name + '"' for name in outputs)
        (repro_tree / "01-ingest/task.md").write_text(
            writer.replace('      - "${OUT}/crsp.csv"', out) + "  - name: check-ingest"
            + reader.replace("${OUT}/crsp.csv", dep))
        with _repro_client(repro_tree) as client:
            graph = client.get("/api/repro/graph").json()
        offline = TestReproExportSnapshot()._fragments(_dashboard_export.render_standalone_html(repro_tree))
        assert graph == offline["/api/repro/graph"]
        path = "${OUT}/" + member
        assert graph["file_matches"][dep] == {path: dep in ("data/*.csv", "data/parts")}
        definitions = _extract_js_defs(["REPRO_FILE_TYPES", "REPRO_TYPE_OF", "reproLeaf",
                                       "reproFileType", "_reproFilesMemo", "reproFiles", "reproEdgeCarries"])
        script = definitions + """
var _reproData = {graph:JSON.parse(require('fs').readFileSync(0,'utf8'))};
var edge = _reproData.graph.step_edges.find(e=>e.to==='check-ingest');
var members = Object.values(reproFiles()).filter(f=>f.producers.includes('fetch-crsp') && f.logical!==edge.via);
console.log(JSON.stringify([reproFiles()[edge.via].members,members.filter(f=>f.readers.includes(edge.to) || reproEdgeCarries(edge,f.logical))
    .map(f=>[f.logical, f.readers, reproEdgeCarries(edge,f.logical)])]));
"""
        output = subprocess.check_output([_NODE, "-e", script], input=json.dumps(graph), text=True)
        children, matched = json.loads(output)
        assert children == ([path] if dep in ("data/*.csv", "data/parts") else [])
        assert matched == [[path, ["check-ingest"], True]]

    def test_parallel_graph_and_status_build_once(self, repro_tree, monkeypatch):
        state = _dashboard_state._build_worktree_state("parallel", repro_tree)
        original = _dashboard_repro.build_graph
        started = threading.Barrier(2)

        def request(route):
            started.wait(timeout=5)
            return route(state)

        def slow_build(*args, **kwargs):
            time.sleep(0.05)
            return original(*args, **kwargs)

        async def pair():
            return await asyncio.gather(
                asyncio.to_thread(request, _dashboard_repro._repro_graph_payload),
                asyncio.to_thread(request, _dashboard_repro._repro_status_payload),
            )

        with patch.object(_dashboard_repro, "build_graph", side_effect=slow_build) as build:
            graph, status = asyncio.run(pair())
            assert len(graph["steps"]) == len(status["steps"]) == 3
            assert build.call_count == 1
            monkeypatch.setattr(_dashboard_repro, "REPRO_GRAPH_TTL", 0)
            _dashboard_repro._repro_graph_payload(state)
            assert build.call_count == 2

    def test_graph_route_serves_the_declared_graph(self, repro_tree):
        with _repro_client(repro_tree) as c:
            body = c.get("/api/repro/graph").json()
        assert [s["name"] for s in body["steps"]] == [
            "fetch-crsp", "check-ingest", "merge-panel",
        ]
        assert [t["path"] for t in body["tasks"]] == ["01-ingest", "02-panel"]
        # Step edges are inferred from files, including across owner tasks.
        assert {(e["from"], e["to"]) for e in body["step_edges"]} == {
            ("fetch-crsp", "check-ingest"), ("fetch-crsp", "merge-panel"),
        }
        merge = [s for s in body["steps"] if s["name"] == "merge-panel"][0]
        assert merge["task"] == "02-panel"
        assert [o["path"]["logical"] for o in merge["outs"]] == ["${OUT}/panel.csv"]
        assert [s["kind"] for s in body["steps"]] == ["build", "check", "build"]

    def test_graph_names_the_code_a_step_does_not_list(self, repro_tree):
        code = repro_tree.parent / "code"
        (code / "merge.sh").write_text(". code/tools.sh\n")
        (code / "tools.sh").write_text("x=1\n")
        with _repro_client(repro_tree) as c:
            graph = c.get("/api/repro/graph").json()
        found = {s["name"]: s["unlisted"] for s in graph["steps"] if "unlisted" in s}
        assert found == {"check-ingest": [{"path": "code/check.sh", "loaded_by": ""}],
                         "merge-panel": [{"path": "code/tools.sh", "loaded_by": "code/merge.sh"}]}
        offline = TestReproExportSnapshot()._fragments(_dashboard_export.render_standalone_html(repro_tree))
        assert offline["/api/repro/graph"] == graph
        kept = repro_tree / ".repro/local/loads.json"  # what each file loads, as another version may write it
        kept.parent.mkdir(parents=True)
        with _repro_client(repro_tree) as c:
            c.get("/api/repro/graph")
        entries = json.loads(kept.read_text())
        kept.write_text(json.dumps({path: [*entry[:2], "other"] for path, entry in entries.items()}))
        with _repro_client(repro_tree) as c:
            assert entries and c.get("/api/repro/graph").json() == graph

    def test_status_route_serves_the_runner_contract(self, repro_tree):
        with _repro_client(repro_tree) as c:
            c.get("/api/repro/graph")
            body = c.get("/api/repro/status").json()
        # A dashboard GET writes no runner state into the project.
        assert not (repro_tree.parent / ".superra-repro").exists() and not (repro_tree / ".repro").exists()
        assert not (repro_tree.parent / ".gitignore").exists()
        assert body["summary"] == {
            "fresh": 0, "stale": 0, "missing": 3, "failed": 0, "unverified": 0,
            "total": 3, "producers": {
                "fresh": 0, "stale": 0, "missing": 0, "failed": 0, "unverified": 0, "total": 0},
        }
        assert body["ok"] is False
        entry = body["steps"][0]
        assert entry["name"] == "fetch-crsp"
        assert entry["status"] == "missing" and entry["reason"] == "never built"
        # The dashboard's own addition: the node detail panel's log tail rides
        # the status payload, so the view needs no third route.
        assert entry["log_tail"] == ""
        for key in ("task", "kind", "cmd", "deps", "outs", "duration"):
            assert key in entry

    @pytest.mark.parametrize("route", ["/api/repro/graph", "/api/repro/status"])
    def test_payload_is_compressed_only_for_a_client_that_accepts_gzip(self, repro_tree, route):
        with _repro_client(repro_tree) as c:
            packed = c.get(route, headers={"Accept-Encoding": "gzip, br"})
            plain = c.get(route, headers={"Accept-Encoding": "identity"})
        assert packed.headers["content-encoding"] == "gzip"
        assert "content-encoding" not in plain.headers
        assert packed.headers["vary"] == plain.headers["vary"] == "Accept-Encoding"
        packed, plain = packed.json(), plain.json()
        assert packed.pop("read_at", 0) <= plain.pop("read_at", 0)
        assert packed == plain and packed["steps"]

    def test_status_route_degrades_when_the_lock_cannot_be_read(
        self, repro_tree, monkeypatch
    ):
        """Without `tomllib` (Python < 3.11) the runner cannot read the lock; the
        payload keeps its shape and names the reason instead of failing."""
        def _boom(*args, **kwargs):
            raise _dashboard_repro.ReproStateError("reading pytask.lock needs Python 3.11+")

        monkeypatch.setattr(_dashboard_repro, "compute_status", _boom)
        with _repro_client(repro_tree) as c:
            resp = c.get("/api/repro/status")
        assert resp.status_code == 200
        body = resp.json()
        assert body["steps"] == [] and body["ok"] is False
        assert body["summary"]["total"] == 0
        assert "Python 3.11" in body["unavailable"]

    def test_tree_with_no_reproduction_sections_serves_empty_payloads(self, task_root):
        with _repro_client(task_root) as c:
            graph = c.get("/api/repro/graph").json()
            status = c.get("/api/repro/status").json()
        assert graph["steps"] == [] and graph["tasks"] == [] and graph["findings"] == []
        assert status["steps"] == [] and status["summary"]["total"] == 0
        assert status["ok"] is True

    def test_findings_travel_once_in_the_graph_payload(self, repro_tree):
        """The view reads findings off the graph; the status payload and the
        dependency block do not repeat them."""
        (repro_tree / "01-ingest" / "task.md").write_text(
            REPRO_INGEST.replace("sh code/fetch.sh", "[unclosed"), encoding="utf-8"
        )
        with _repro_client(repro_tree) as c:
            graph = c.get("/api/repro/graph").json()
            status = c.get("/api/repro/status").json()
        assert graph["findings"]
        assert "findings" not in status
        assert set(graph["dependencies"]) == {"tasks", "archived_tasks", "logical"}
        assert "task_edges" not in graph


# ---------------------------------------------------------------------------
# TestReproBuildRoutes — POST /api/repro/build runs `superra repro build` for a
# graph card, GET reports it, POST /api/repro/build/stop ends it, and GET
# /api/repro/explain answers the hover card.  The build route executes the
# commands the tree declares, so its refusals are pinned as tightly as its
# lifecycle.
# ---------------------------------------------------------------------------

def _read_repro_actions_flag(html: str) -> str:
    m = re.search(r"window\.REPRO_ACTIONS = (\w+);", html)
    assert m, "REPRO_ACTIONS not injected"
    return m.group(1)


def _wait_for(predicate, timeout=20.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.1)
    raise AssertionError("condition not reached in time")


class TestReproBuildRoutes:
    @pytest.fixture
    def tree(self, repro_tree, monkeypatch):
        """The repro fixture with a fetch step that writes its out after *SLOW* seconds,
        served on a loopback authority, building with this process's environment."""
        code = repro_tree.parent / "code"
        (code / "fetch.sh").write_text(
            '#!/bin/sh\nsleep "${SLOW:-0}"\nmkdir -p build\necho crsp > build/crsp.csv\n', encoding="utf-8")
        monkeypatch.setattr(_dashboard_state, "DOC_MODE", False)
        monkeypatch.setattr(_dashboard_repro.dashboard_jobs, "_login_env", lambda root: dict(os.environ, PWD=str(root)))
        monkeypatch.delenv("SLOW", raising=False)
        return repro_tree

    def _client(self, task_root, base_url="http://127.0.0.1:8995"):
        return _client_for(task_root, base_url=base_url)

    def _finish(self, c):
        return _wait_for(lambda: (lambda s: s if not s["running"] and s["job"] and "returncode" in s["job"] else None)(
            c.get("/api/repro/build").json()))

    # --- Render-time flag -------------------------------------------------

    def test_flag_true_for_live_page_even_off_loopback(self, tree, monkeypatch):
        with self._client(tree) as c:
            assert _read_repro_actions_flag(c.get("/").text) == "true"

    def test_flag_false_in_doc_mode_and_export(self, tree, monkeypatch):
        monkeypatch.setattr(_dashboard_state, "DOC_MODE", True)
        with self._client(tree) as c:
            assert _read_repro_actions_flag(c.get("/").text) == "false"
        monkeypatch.setattr(_dashboard_state, "DOC_MODE", False)
        html = _dashboard_export.generate_dashboard(tree).read_text("utf-8")
        assert _read_repro_actions_flag(html) == "false"

    # --- Refusals ---------------------------------------------------------

    def test_refuses_what_is_not_a_same_origin_request_for_a_graph_target(self, tree, monkeypatch):
        spawned = []
        monkeypatch.setattr(_dashboard_repro.dashboard_jobs, "_start_build_sync", lambda *a: spawned.append(a) or {})
        with self._client(tree) as c:
            ok = {"target": "01-ingest"}
            assert c.post("/api/repro/build", content=json.dumps(ok),
                          headers={"content-type": "text/plain"}).status_code == 415
            assert c.post("/api/repro/build", json=ok,
                          headers={"sec-fetch-site": "cross-site"}).status_code == 403
            assert c.post("/api/repro/build", json=ok,
                          headers={"host": "evil.example.com:8995"}).status_code == 403
            for bad in ("--force", "-j", "nope", "", " 01-ingest", "01-ingest\n", 7, None):
                assert c.post("/api/repro/build", json={"target": bad}).status_code == 400, bad
            assert not spawned
            assert c.post("/api/repro/build", json=ok).status_code == 200
            monkeypatch.setattr(_dashboard_state, "DOC_MODE", True)
            assert c.post("/api/repro/build", json=ok).status_code == 403
            assert c.post("/api/repro/build/stop", json={}).status_code == 403
        assert [a[1:] for a in spawned] == [("01-ingest", False, False)]

    def test_trusted_authority_names_this_machine_only(self, monkeypatch):
        monkeypatch.setenv(_dashboard_access.BUILD_HOSTS_ENV_VAR, "studio.tail1234.ts.net")
        own = socket.gethostname()
        for host in ("127.0.0.1:8995", "localhost", "[::1]:80", "100.64.0.7:8995",
                     own, own.split(".")[0] + ":8995", "studio.tail1234.ts.net"):
            assert _dashboard_access._is_trusted_authority(host), host
        for host in ("evil.example.com", "evil.example.com:8995", "", own + ".evil.example.com"):
            assert not _dashboard_access._is_trusted_authority(host), host

    def test_trusted_authority_includes_the_explicit_host_name(self, monkeypatch):
        """`--host <name>` prints that name in the startup URL, so the server
        must accept it as the Host of its own page."""
        assert not _dashboard_access._is_trusted_authority("mac.tailnet.example:8995")
        monkeypatch.setattr(_dashboard_state, "SERVE_HOST", "mac.tailnet.example")
        assert _dashboard_access._is_trusted_authority("mac.tailnet.example:8995")
        assert not _dashboard_access._is_trusted_authority("evil.example.com")

    def test_target_is_one_argv_element_after_the_separator(self):
        assert _dashboard_repro.dashboard_jobs._build_args("02-panel", True, True) == ["--only", "--force", "--", "02-panel"]
        assert _dashboard_repro.dashboard_jobs._build_args("01-ingest#fetch-crsp", False, False) == ["--", "01-ingest#fetch-crsp"]

    # --- Lifecycle --------------------------------------------------------

    def test_build_runs_reports_and_refreshes_state(self, tree):
        with self._client(tree) as c:
            assert c.get("/api/repro/build").json() | {"known": None} == {
                "enabled": True, "running": False, "job": None, "ran_at": 0, "known": None}
            r = c.post("/api/repro/build", json={"target": "01-ingest#fetch-crsp"})
            assert r.status_code == 200, r.text
            assert r.json()["command"] == "superra repro build '01-ingest#fetch-crsp'"
            state = self._finish(c)
            read = c.get("/api/repro/status").json()
            status = {e["name"]: e for e in read["steps"]}
        assert state["job"]["returncode"] == 0
        assert state["job"]["summary"] == "1 step(s): 1 executed"
        assert state["known"]["states"] == {"fetch-crsp": "fresh", "merge-panel": "never run", "check-ingest": "never run"}
        assert state["ran_at"] < state["known"]["at"] < read["read_at"]
        assert status["fetch-crsp"]["status"] == "fresh"
        assert status["fetch-crsp"]["duration"] is not None

    def test_a_check_works_out_the_states_once_although_records_keep_changing(self, tree, monkeypatch):
        state = _dashboard_state._build_worktree_state("busy", tree)
        paths = _dashboard_repro.runner_paths(tree.parent, tree)
        original, calls = _dashboard_repro.known_status, []

        def busy(*args):
            calls.append(1)
            paths.runs_dir.mkdir(parents=True, exist_ok=True)
            (paths.runs_dir / f"{len(calls)}.json").write_text("{}")
            os.utime(paths.runs_dir, (time.time() + 1, time.time() + 1))
            return original(*args)

        monkeypatch.setattr(_dashboard_repro, "known_status", busy)
        first = _dashboard_repro._known_states(state)
        assert len(calls) == 1
        assert _dashboard_repro._known_states(state)["at"] > first["at"] and len(calls) == 2, "the next check takes it again"

    def test_only_request_scopes_the_build_and_a_blocked_build_lists_its_files(self, tree):
        """`only` reaches the runner as `--only`; a build whose step the download gate
        blocks returns the gate's file list as `detail`."""
        (tree.parent / "code" / "fetch.sh").unlink()
        with self._client(tree) as c:
            r = c.post("/api/repro/build", json={"target": "01-ingest#fetch-crsp", "only": True})
            assert r.status_code == 200, r.text
            assert r.json()["command"] == "superra repro build --only '01-ingest#fetch-crsp'"
            assert r.json()["only"] is True
            job = self._finish(c)["job"]
        assert job["returncode"] == 1
        assert job["summary"] == "1 step(s): 1 blocked"
        assert job["detail"][0].startswith("⊘ 1 step(s) cannot run here: 1 file(s) they read are not on this machine.")
        assert job["detail"][1].split()[:2] == ["code/fetch.sh", "-"]
        assert "no step produces it" in job["detail"][1]

    def test_failure_survives_log_replacement_and_rejects_an_old_result(self, tree):
        jobs = _dashboard_repro.dashboard_jobs
        paths = jobs.runner_paths(tree.parent, tree)
        (tree.parent / "code/fetch.sh").write_text("exit 42\n")
        with self._client(tree) as c:
            c.post("/api/repro/build", json={"target": "01-ingest"})
            job = self._finish(c)["job"]
            assert job["returncode"] == 1 and job["counts"] == {"failed": 1, "skipped": 1}
            assert "fetch-crsp" in job["detail"][0]
            (paths.logs_dir / jobs.BUILD_LOG_FILENAME).write_text("1 step(s): 1 executed\n")
            after = c.get("/api/repro/build").json()["job"]
            assert after["summary"] == job["summary"] and after["detail"] == job["detail"]
            # Simulate a new job under the same lock as the previous job's reaper.
            with jobs._build_start_lock:
                jobs._write_job(paths, dict(jobs._read_job(paths), id="next", returncode=1))
            assert "unavailable" in c.get("/api/repro/build").json()["job"]["summary"]

    def test_job_diagnostics_are_bounded(self, tmp_path, monkeypatch):
        import repro_run
        jobs = _dashboard_repro.dashboard_jobs
        def fail(argv, *, build_result):
            build_result.update(summary="error", detail=["x" * 5000] * 20)
            raise SystemExit(1)
        monkeypatch.setattr(repro_run, "main", fail)
        assert jobs._run_job("id", tmp_path, []) == 1
        detail = json.loads((tmp_path / jobs.RESULT_FILENAME).read_text())["detail"]
        assert len(detail) == jobs.BUILD_DETAIL_LINES + 1
        assert max(map(len, detail)) <= 1024 and "8 more" in detail[-1]

    def test_running_build_reads_running_refuses_a_second_and_stops(self, tree, monkeypatch):
        monkeypatch.setenv("SLOW", "30")
        with self._client(tree) as c:
            assert c.post("/api/repro/build", json={"target": "01-ingest"}).status_code == 200
            state = _wait_for(lambda: (lambda s: s if s["known"]["started"] else None)(c.get("/api/repro/build").json()))
            assert state["running"] and state["job"]["alive"]
            assert list(state["known"]["started"]) == ["fetch-crsp"]
            entry = {e["name"]: e for e in c.get("/api/repro/status").json()["steps"]}["fetch-crsp"]
            assert entry["running"] is True and entry["reason"] == "building now"
            assert entry["status"] != "failed"
            second = c.post("/api/repro/build", json={"target": "02-panel"})
            assert second.status_code == 409
            assert "another reproduction build" in second.json()["detail"]
            late = c.post("/api/repro/build/stop", json={"id": "earlier"})
            assert late.status_code == 409 and "different build" in late.json()["detail"]
            assert c.get("/api/repro/build").json()["job"]["alive"]
            assert c.post("/api/repro/build/stop", json={"id": state["job"]["id"]}).status_code == 200
            state = self._finish(c)
            entry = {e["name"]: e for e in c.get("/api/repro/status").json()["steps"]}["fetch-crsp"]
        assert state["job"]["returncode"] != 0
        assert state["job"]["interrupted"] is True
        assert entry["status"] == "missing"  # as before the build: it had written nothing
        with self._client(tree) as c:
            assert c.post("/api/repro/build/stop", json={}).status_code == 409

    def test_stop_before_the_runner_installs_its_handler(self, tree, monkeypatch):
        from types import SimpleNamespace

        jobs = _dashboard_repro.dashboard_jobs
        paths = jobs.runner_paths(tree.parent, tree)
        jobs.ensure_state_dir(paths)
        job = {"id": "starting", "pid": 123, "target": "01-ingest"}
        jobs._write_job(paths, job)
        signals = []
        monkeypatch.setattr(jobs, "_job_alive", lambda current, holder: "returncode" not in current)
        monkeypatch.setattr(jobs.os, "killpg", lambda pid, sig: signals.append((pid, sig)))
        with self._client(tree) as c:
            assert c.post("/api/repro/build/stop", json={"id": job["id"]}).status_code == 200
            assert signals == [(job["pid"], jobs.signal.SIGTERM)]
            jobs._reap_build(SimpleNamespace(wait=lambda: -jobs.signal.SIGTERM), paths, job)
            state = c.get("/api/repro/build").json()
        assert not state["running"] and not state["known"]["started"]
        assert state["job"]["interrupted"] is True
        assert state["job"]["summary"] == "Stopped before a result was recorded."

    def test_a_build_outside_the_dashboard_refuses_the_page(self, tree):
        """A CLI build holds the lock: the page cannot start or stop one, and a
        step a crashed build left in flight is not running."""
        from _repro_store import ensure_state_dir, mutation_lock, runner_paths, write_run_record
        paths = runner_paths(tree.parent)
        ensure_state_dir(paths)
        write_run_record(paths, "fetch-crsp", {"outcome": "running", "started_at": 1.0, "pid": 999999})
        with mutation_lock(paths), self._client(tree) as c:
            state = c.get("/api/repro/build").json()
            assert state["running"] is True and state["known"]["started"] == {}
            entry = {e["name"]: e for e in c.get("/api/repro/status").json()["steps"]}["fetch-crsp"]
            assert entry["status"] == "missing" and entry["running"] is False
            assert c.post("/api/repro/build", json={"target": "01-ingest"}).status_code == 409
            assert c.post("/api/repro/build/stop", json={}).status_code == 409

    def test_a_build_outlives_the_server_that_started_it_and_can_still_be_stopped(self, tree, monkeypatch):
        # The first server is gone when the build ends, so nothing records its exit.
        monkeypatch.setattr(_dashboard_repro.dashboard_jobs, "_reap_build", lambda proc, paths, job: proc.wait())
        monkeypatch.setenv("SLOW", "30")
        with self._client(tree) as c:
            started = c.post("/api/repro/build", json={"target": "01-ingest"}).json()
            _wait_for(lambda: c.get("/api/repro/build").json()["known"]["started"])
        with self._client(tree) as c:
            state = c.get("/api/repro/build").json()
            assert state["running"] and state["job"]["id"] == started["id"]
            assert c.post("/api/repro/build/stop", json={"id": started["id"]}).status_code == 200
            job = _wait_for(lambda: (lambda s: None if s["running"] else s["job"])(c.get("/api/repro/build").json()))
            entry = {e["name"]: e for e in c.get("/api/repro/status").json()["steps"]}["fetch-crsp"]
        assert job["interrupted"] and job["stopped"][0]["name"] == "fetch-crsp"
        assert entry["status"] == "missing"

    def test_a_failure_names_its_step_and_carries_the_end_of_its_log(self, tree):
        (tree.parent / "code/fetch.sh").write_text("for i in $(seq 40); do echo line $i; done\necho 'no column named ret' >&2\nexit 3\n")
        with self._client(tree) as c:
            c.post("/api/repro/build", json={"target": "02-panel"})
            job = self._finish(c)["job"]
        failed = job["failed"][0]
        assert failed["name"] == "fetch-crsp" and not job["stopped"]
        tail = failed["log"].splitlines()
        assert tail[-1] == "no column named ret" and "line 40" in tail and "line 1" not in tail
        assert len(tail) <= _dashboard_repro.dashboard_jobs.STEP_LOG_LINES

    # --- Accept -----------------------------------------------------------

    def _stale(self, tree):
        """Build the ingest task, then add a comment to its fetch script."""
        import repro_run
        with pytest.raises(SystemExit) as done:
            repro_run.main(["--root", str(tree), "build", "01-ingest"])
        assert not done.value.code
        script = tree.parent / "code/fetch.sh"
        script.write_text(script.read_text() + "# reworded\n")

    def _preview(self, c, target="01-ingest#fetch-crsp"):
        return c.post("/api/repro/accept/preview", json={"target": target}).json()

    def _records(self, tree):
        return {str(p.relative_to(tree)): p.read_bytes() for p in sorted((tree / ".repro").rglob("*"))
                if p.is_file() and "local" not in p.parts}

    def test_accept_has_the_protections_of_build(self, tree, monkeypatch):
        self._stale(tree)
        before = self._records(tree)
        body = {"target": "01-ingest#fetch-crsp", "reason": "Only a comment changed.", "seen": "x"}
        with self._client(tree) as c:
            for url in ("/api/repro/accept/preview", "/api/repro/accept"):
                assert c.post(url, content=json.dumps(body), headers={"content-type": "text/plain"}).status_code == 415
                assert c.post(url, json=body, headers={"sec-fetch-site": "cross-site"}).status_code == 403
                assert c.post(url, json=body, headers={"host": "evil.example.com:8995"}).status_code == 403
                for bad in ("--reason", "nope", "", None, 7):
                    assert c.post(url, json=dict(body, target=bad)).status_code == 400, bad
                monkeypatch.setattr(_dashboard_state, "DOC_MODE", True)
                assert c.post(url, json=body).status_code == 403
                monkeypatch.setattr(_dashboard_state, "DOC_MODE", False)
        assert self._records(tree) == before

    def test_accept_needs_a_reason_and_the_files_the_reader_saw(self, tree):
        self._stale(tree)
        before = self._records(tree)
        with self._client(tree) as c:
            seen = self._preview(c)["seen"]
            def accept(**change):
                return c.post("/api/repro/accept", json={"target": "01-ingest#fetch-crsp", "reason": "Only a comment.", "seen": seen, **change})
            for reason in ("", "  \n ", None, 3):
                refused = accept(reason=reason)
                assert refused.status_code == 400 and "why the result still holds" in refused.json()["detail"]
            assert accept(seen=None).status_code == 400
            script = tree.parent / "code/fetch.sh"
            script.write_text(script.read_text() + "echo changed >> build/crsp.csv\n")
            late = accept()
            assert late.status_code == 409 and "changed" in late.json()["detail"]
            assert self._records(tree) == before
            assert accept(seen=self._preview(c)["seen"]).status_code == 200
            entry = {e["name"]: e for e in c.get("/api/repro/status").json()["steps"]}["fetch-crsp"]
            assert entry["status"] == "fresh" and entry["acceptance"]["reason"] == "Only a comment."
            assert "nothing to accept" in self._preview(c)["refusal"]

    def test_the_preview_names_an_output_the_last_run_did_not_write(self, tree):
        self._stale(tree)
        (tree.parent / "code/fetch.sh").write_text("echo nothing\n")
        import repro_run
        with pytest.raises(SystemExit) as done:
            repro_run.main(["--root", str(tree), "build", "01-ingest#fetch-crsp"])
        assert done.value.code == 1
        with self._client(tree) as c:
            entry = {e["name"]: e for e in c.get("/api/repro/status").json()["steps"]}["fetch-crsp"]
            assert (entry["status"], entry["unwritten"]) == ("stale", ["${OUT}/crsp.csv"])
            preview = self._preview(c)
            assert preview["unwritten"] == ["${OUT}/crsp.csv"]
            assert c.post("/api/repro/accept", json={"target": "01-ingest#fetch-crsp", "reason": "The file is right.",
                                                     "seen": preview["seen"]}).status_code == 200
            entry = {e["name"]: e for e in c.get("/api/repro/status").json()["steps"]}["fetch-crsp"]
            assert (entry["status"], entry["unwritten"]) == ("fresh", [])

    def test_the_preview_lists_every_change_the_acceptance_covers(self, tree):
        self._stale(tree)
        out = tree.parent / "build/crsp.csv"
        out.write_bytes(b"\0" * 2_000_000)
        task = tree / "01-ingest/task.md"
        task.write_text(task.read_text().replace("cmd: sh code/fetch.sh", "cmd: sh  code/fetch.sh"))
        with self._client(tree) as c:
            changes = {(row["node"], row["kind"]): row for row in self._preview(c)["changes"]}
        assert set(changes) == {("code/fetch.sh", "dependency"), ("${OUT}/crsp.csv", "output"), ("fetch-crsp::spec", "spec")}
        assert "+# reworded" in changes["code/fetch.sh", "dependency"]["diff"]
        assert changes["${OUT}/crsp.csv", "output"]["diff"] is None
        assert not any(row["accepted"] for row in changes.values())

    def test_the_page_records_the_bytes_the_command_records(self, tree, monkeypatch):
        import _repro_acceptance
        import repro_run
        from types import SimpleNamespace
        self._stale(tree)
        monkeypatch.setattr(_repro_acceptance, "time", SimpleNamespace(time=lambda: 1.5, monotonic=time.monotonic))
        before, target, reason = self._records(tree), "01-ingest#fetch-crsp", "Only a comment: “ret” – same."
        with self._client(tree) as c:
            assert c.post("/api/repro/accept", json={"target": target, "reason": reason, "seen": self._preview(c)["seen"]}).status_code == 200
        page = self._records(tree)
        assert page != before
        for name in page:
            (tree / name).unlink()
        for name, data in before.items():
            (tree / name).write_bytes(data)
        repro_run.main(["--root", str(tree), "accept", target, "--reason", reason])
        assert self._records(tree) == page

    @pytest.mark.parametrize("script,says", [
        ("exit 3\n", "failed"),
        ("printf half > build/crsp.csv\ntouch started\nsleep 30\n", "stopped"),
    ])
    def test_accept_is_refused_after_a_failure_or_a_half_written_output(self, tree, script, says):
        self._stale(tree)
        (tree.parent / "code/fetch.sh").write_text(script)
        with self._client(tree) as c:
            seen = self._preview(c)["seen"]
            job = c.post("/api/repro/build", json={"target": "01-ingest#fetch-crsp"}).json()
            if says == "stopped":
                _wait_for((tree.parent / "started").exists)
                assert c.post("/api/repro/build/stop", json={"id": job["id"]}).status_code == 200
            self._finish(c)
            refused = c.post("/api/repro/accept", json={"target": "01-ingest#fetch-crsp", "reason": "It is fine.", "seen": seen})
            assert refused.status_code == 409 and says in refused.json()["detail"]
            assert says in self._preview(c)["refusal"]
            entry = {e["name"]: e for e in c.get("/api/repro/status").json()["steps"]}["fetch-crsp"]
        assert entry["status"] == ("failed" if says == "failed" else "stale")

    def test_stop_refuses_a_job_whose_pid_is_not_the_build(self, tree):
        """A job left without an exit code, whose pid now names another process,
        is not stopped."""
        from _repro_store import ensure_state_dir, runner_paths
        paths = runner_paths(tree.parent)
        ensure_state_dir(paths)
        _dashboard_repro.dashboard_jobs._write_job(paths, {"pid": os.getpid(), "target": "01-ingest", "started_at": 1.0})
        with self._client(tree) as c:
            assert c.get("/api/repro/build").json()["job"]["alive"] is False
            assert c.post("/api/repro/build/stop", json={}).status_code == 409

    def test_project_pages_are_served_sandboxed(self, tree):
        for name in ("page.html", "page.xht", "feed.rss", "fig.svg", "data.xml"):
            (tree.parent / name).write_text("<script>fetch('/api/repro/build')</script>", encoding="utf-8")
        (tree.parent / "fig.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        with self._client(tree) as c:
            for name in ("page.html", "page.xht", "feed.rss", "fig.svg", "data.xml"):
                policy = c.get(f"/files/{name}").headers.get("content-security-policy", "")
                assert policy.startswith("sandbox allow-scripts"), name
                assert "allow-same-origin" not in policy
            assert "content-security-policy" not in c.get("/files/fig.png").headers

    # --- Explain ----------------------------------------------------------

    def test_explain_answers_for_a_task_or_step_and_writes_nothing(self, tree):
        with self._client(tree) as c:
            task = c.get("/api/repro/explain", params={"target": "02-panel"})
            step = c.get("/api/repro/explain", params={"target": "01-ingest#fetch-crsp"})
            path = c.get("/api/repro/explain", params={"target": "code/fetch.sh"})
            unknown = c.get("/api/repro/explain", params={"target": "nope"})
        assert task.status_code == 200 and task.json()["kind"] == "task"
        assert [s["name"] for s in task.json()["steps"]] == ["merge-panel"]
        assert step.status_code == 200 and step.json()["steps"][0]["status"] == "missing"
        assert path.status_code == 200 and path.json()["kind"] == "path"
        assert path.json()["consumers"] == ["01-ingest#fetch-crsp"] and path.json()["producer"] is None
        assert path.json()["current_evidence"]
        assert unknown.status_code == 400
        assert not (tree.parent / ".superra-repro").exists() and not (tree / ".repro").exists()


    @pytest.mark.parametrize("output,dep,present,refused", [
        ("${OUT}/crsp.csv", "${OUT}/crsp.csv", None, True),
        ("${OUT}/crsp.csv", "build/crsp.csv", None, True),
        ("${OUT}/parts", "build/parts/a.csv", "build/parts/b.csv", True),
        ("${OUT}/crsp.csv", "build/*.csv", None, True),
        ("${OUT}/crsp.csv", "build/*.csv", "build/other.csv", False),
        ("${OUT}/crsp.csv", "build", None, False),
    ])
    def test_only_estimate_matches_whole_build_refusal(self, tree, output, dep, present, refused):
        import repro_run

        (tree / "01-ingest/task.md").write_text(REPRO_INGEST.replace("${OUT}/crsp.csv", output))
        panel = REPRO_PANEL.replace("${OUT}/crsp.csv", dep).replace("${OUT}/panel.csv", "report.csv")
        panel = panel.replace("  - name: merge-panel", """  - name: independent
    kind: check
    cmd: sh code/check.sh
    deps:
      - code/check.sh
  - name: merge-panel""")
        (tree / "02-panel/task.md").write_text(panel)
        marker = tree.parent / "sibling-ran"
        (tree.parent / "code/check.sh").write_text("touch sibling-ran\n")
        if present:
            (tree.parent / present).parent.mkdir(parents=True)
            (tree.parent / present).write_text("saved")
        with self._client(tree) as c:
            assert c.get("/api/repro/status").json()["steps"]
            with patch.object(_dashboard_repro, "_repro_graph", side_effect=AssertionError("rescanned graph")), \
                 patch.object(repro_run.HashCache, "path_state", side_effect=AssertionError("rescanned input")):
                assert c.get("/api/repro/estimate?target=02-panel").json()[""]["run"]
            estimate = c.get("/api/repro/estimate?target=02-panel&only=1").json()["only"]
        result = {}
        with pytest.raises(SystemExit) as exit_code:
            repro_run.main(["--root", str(tree), "build", "02-panel", "--only"], build_result=result)
        assert exit_code.value.code == 1
        assert marker.exists() is not refused
        if refused:
            assert estimate["refused"] and not estimate["run"] and not estimate["maybe"]
            assert [row["files"] for row in estimate["cannot"]] == [[dep]]
            assert "missing saved inputs" in result["summary"] and dep in result["summary"]
        else:
            assert not estimate["refused"] and [row["name"] for row in estimate["run"]] == ["independent"]
            assert result["counts"] == {"executed": 1, "blocked": 1}

    def test_slow_status_keeps_its_own_graph_after_cache_refresh(self, tree, monkeypatch):
        (tree / "02-panel/task.md").write_text(REPRO_PANEL.replace("${OUT}/crsp.csv", "build/crsp.csv"))
        state = _dashboard_state._build_worktree_state("slow", tree)
        original = _dashboard_repro.compute_status
        reading, release = threading.Event(), threading.Event()

        def paused(graph, *args, **kwargs):
            reading.set()
            assert release.wait(5)
            return original(graph, *args, **kwargs)

        async def resolve(_request):
            return state

        async def scenario():
            pending = asyncio.create_task(_dashboard_repro._repro_status_within_budget(state))
            try:
                assert await asyncio.to_thread(reading.wait, 5)
                (tree / "config.yaml").write_text(REPRO_CONFIG.replace("OUT: build", "OUT: new"))
                refreshed = await asyncio.to_thread(_dashboard_repro._repro_graph_payload, state)
                assert all(edge["to"] != "merge-panel" for edge in refreshed["step_edges"])
            finally:
                release.set()
            assert (await pending)["steps"]
            plans = await _dashboard_repro.repro_estimate(None, "02-panel")
            assert [row["name"] for row in plans[""]["run"]] == ["fetch-crsp", "merge-panel"]
            only = await _dashboard_repro.repro_estimate(None, "02-panel", True)
            assert only["only"]["refused"] and only["only"]["run"] == []

        monkeypatch.setattr(_dashboard_repro, "_repro_status_slots", {})
        monkeypatch.setattr(_dashboard_state, "resolve_worktree", resolve)
        monkeypatch.setattr(_dashboard_repro, "compute_status", paused)
        monkeypatch.setattr(_dashboard_repro, "REPRO_GRAPH_TTL", 0)
        monkeypatch.setattr(_dashboard_repro, "REPRO_STATUS_BUDGET", 10)
        asyncio.run(scenario())

    def test_estimates_reuse_the_completed_snapshot(self, tree, monkeypatch):
        with self._client(tree) as c:
            assert c.get("/api/repro/status").json()["steps"]
            def unexpected(*args, **kwargs):
                pytest.fail("menu re-scanned project")
            monkeypatch.setattr(_dashboard_repro, "compute_status", unexpected)
            monkeypatch.setattr(_dashboard_repro, "_repro_graph", unexpected)
            url = "/api/repro/estimate?target=02-panel"
            estimates = c.get(url).json()
            assert len(estimates[""]["run"]) == len(estimates["force"]["run"]) == 2
            assert "only" not in estimates
            assert c.get("/api/repro/estimate?target=nope").status_code == 400
            _dashboard_repro._invalidate_repro_status(_dashboard_state._launch_wt_id)
            assert c.get(url).json() == {}

    def test_plans_name_what_runs_what_may_and_what_cannot(self):
        from _repro import Graph, Step
        from build_plan import estimates
        graph = Graph(steps=[Step("a", "t1"), Step("b", "t2"), Step("c", "t2/sub"),
                             Step("x", "t2"), Step("y", "t2")],
                      step_edges=[("a", "b", "file"), ("a", "y", "file")])
        cloud = [dict(node="D/cloud.csv", why="online-only here", size=2048, producers=[])]
        steps = [
            dict(name="a", status="stale", duration=2, unavailable=[]),
            dict(name="b", status="stale", local_status="fresh", origin="a", duration=1, unavailable=[]),
            dict(name="c", status="missing", unavailable=[]),
            dict(name="x", status="unverified", duration=3, unavailable=cloud),
            dict(name="y", status="stale", local_status="unverified", origin="a", duration=4, unavailable=cloud)]

        def plan(target, mode):
            found = estimates(graph, steps, target)[mode]
            return [{row["name"]: row.get("duration", row.get("files")) for row in found[part]}
                    for part in ("run", "maybe", "cannot")]
        assert plan("t2#b", "") == [{"a": 2}, {"b": 1}, {}]
        assert plan("t2#b", "force") == [{"a": 2, "b": 1}, {}, {}]
        stuck = {"x": ["D/cloud.csv"], "y": ["D/cloud.csv"]}
        assert plan("t2", "") == [{"a": 2, "c": None}, {"b": 1}, stuck]
        assert plan("t2", "force") == [{"a": 2, "b": 1, "c": None}, {}, stuck]
        assert plan("t2#x", "force") == [{}, {}, {"x": ["D/cloud.csv"]}]
        steps[0].update(status="failed", unavailable=cloud)
        assert plan("t2#b", "force")[0] == {}

    def test_a_named_check_always_runs_and_its_producers_only_when_needed(self):
        from _repro import Graph, Step
        from build_plan import estimates
        graph = Graph(steps=[Step("a", "t"), Step("c", "t", kind="check")], step_edges=[("a", "c", "file")])
        for accepted in ({}, {"acceptance": {"reason": "reviewed"}}):
            steps = [dict(name="a", status="fresh", unavailable=[], duration=2),
                     dict(name="c", status="fresh", unavailable=[], duration=1, **accepted)]
            plans = estimates(graph, steps, "t#c")
            assert [row["name"] for row in plans[""]["run"]] == ["c"]
            assert estimates(graph, steps, "t")[""]["run"] == []  # a task's own build skips a check that is current

    @pytest.mark.skipif(_NODE is None, reason="node not available")
    def test_the_plan_is_told_in_sentences(self):
        defs = _extract_js_defs(["reproDuration", "formatArtifactBytes", "REPRO_PLAN_CAP", "reproPlanList",
                                 "reproRowFiles", "reproNeeds", "reproPlanTime", "reproBehindHTML", "reproPlanHTML"])
        script = defs + r"""
function reproStepLink(n){return n;} function reproFileLink(f){return f;}
console.log(JSON.stringify(JSON.parse(require('fs').readFileSync(0,'utf8')).map(function(p){
  return reproPlanHTML(p[0],p[1]).replace(/<\/(h4|li|p)>/g,'|').replace(/<[^>]*>/g,'');
})));
"""
        step = lambda name, duration=None: dict(name=name, duration=duration)  # noqa: E731
        empty = dict(run=[], maybe=[], cannot=[], refused=False)
        lacks = dict(name="x", files=["D/cloud.csv"], file_count=1, bytes=2048, after=None)
        plans = [(dict(empty, run=[step("a", 2), step("c")], maybe=[step("b", 1)]), "task"),
                 (empty, "step"), (dict(empty, cannot=[lacks, dict(lacks, name="y", files=[], file_count=0, after="x")]), "task"),
                 (dict(empty, run=[step("a")], behind=["p"]), "step"), (dict(empty, behind=["p", "q"]), "step"), (None, "step")]
        out = json.loads(subprocess.check_output([_NODE, "-e", script], input=json.dumps(plans), text=True))
        assert out == [
            "Will run|a 2.0 s|c|May run, if the files they read change|b 1.0 s|"
            "At most about 3.0 s, plus the steps with no recorded time, going by the last runs. No recorded time for c.|",
            "Nothing will run. This result is already current.|",
            "Nothing will run.|Cannot run here|x needs D/cloud.csv (2.0 KiB), which is not on this machine.|y waits for x.|",
            "Will run|a|No recorded time for a.|This step will still read affected, because an earlier step is not current: p.|",
            "Nothing will run, because nothing here has changed.|It still reads affected, because an earlier step is not current: p, q.|",
            "The list of steps could not be worked out. You can still start the build.|"]

    @pytest.mark.parametrize("dep,output", [("parts/a.csv","parts"), ("parts/*.csv","parts/a.csv"),
                                            ("parts/a.csv","parts/a.csv")])
    def test_blocked_producer_with_and_without_saved_files(self, dep, output):
        from _repro import Graph, Step, Out, PathRef
        from build_plan import estimates
        graph = Graph(steps=[Step("P", "t", outs=[Out(PathRef(output, output))]),
                             Step("B", "t", outs=[Out(PathRef("parts/b.csv", "parts/b.csv"))]),
                             Step("C", "t")], step_edges=[("P","C",dep), ("B","C",dep)])
        steps = [dict(name="P", status="missing", unavailable=[dict(node="ext", why="offline", producers=[])]),
                 dict(name="B", status="stale", duration=2, unavailable=[]),
                 dict(name="C", status="missing", unavailable=[])]
        def runs(plan):
            return [row["name"] for row in plan["run"] + plan["maybe"]]
        assert runs(estimates(graph, steps, "t")[""]) == ["B", "C"]  # saved input remains
        for why in ("missing", "online-only here"):
            steps[-1]["unavailable"] = [dict(node=output, why=why, producers=["P"])]
            plan = estimates(graph, steps, "t")[""]
            assert runs(plan) == ["B"]
            assert [(row["name"], row["files"], row["after"]) for row in plan["cannot"]] == [("P", ["ext"], None), ("C", [], "P")]
        steps[0]["unavailable"] = []
        assert runs(estimates(graph, steps, "t")[""]) == ["P", "B", "C"]

    def test_a_forced_step_counts_as_rewriting_what_the_next_one_reads(self):
        """A step stale only through a file that a forced step writes again may turn out current."""
        from _repro import Graph, Out, PathRef, Step
        from build_plan import estimates
        graph = Graph(steps=[Step("a", "t", outs=[Out(PathRef("a.csv", "a.csv"))]), Step("b", "t")], step_edges=[("a", "b", "a.csv")])
        steps = [dict(name="a", status="fresh", unavailable=[], changes=[]),
                 dict(name="b", status="stale", unavailable=[], changes=[dict(node="a.csv", kind="dependency", change="changed")])]
        found = estimates(graph, steps, "t#b")
        assert [[row["name"] for row in found[""][part]] for part in ("run", "maybe")] == [["b"], []]
        steps[0]["status"] = "stale"
        assert [[row["name"] for row in estimates(graph, steps, "t#b")[""][part]] for part in ("run", "maybe")] == [["a"], ["b"]]
        steps[0]["status"] = "fresh"
        from build_plan import plan
        forced = plan(graph, ["a", "b"], ["a"], {row["name"]: row for row in steps})
        assert (forced.run, forced.maybe) == ({"a"}, {"b"})

    def test_only_does_not_skip_through_an_unselected_step(self):
        from _repro import Graph, Step
        from build_plan import behind, estimates, plan
        graph = Graph(steps=[Step("A", "t"), Step("B", "other"), Step("C", "t")],
                      step_edges=[("A","B","a"), ("B","C","b")])
        steps = [dict(name="A", status="failed", unavailable=[dict(node="ext", why="offline", producers=[])]),
                 dict(name="B", status="fresh", unavailable=[]),
                 dict(name="C", status="stale", unavailable=[])]
        entries = {row["name"]: row for row in steps}
        assert plan(graph, ["A", "C"], [], entries).run == {"C"} and estimates(graph, steps, "t")[""]["run"] == []
        assert behind(graph, ["A", "C"], entries) == [] and behind(graph, ["C"], entries) == ["A"]


class TestReproExportSnapshot:
    def _fragments(self, html):
        match = re.search(r"var STANDALONE_FRAGMENTS = (\{.*?\});\n", html, re.S)
        assert match, "standalone export carries no fragment map"
        return json.loads(match.group(1))

    def test_repeated_details_share_source_indices_across_live_and_export(self, repro_tree):
        path = repro_tree / "02-panel/task.md"
        path.write_text(REPRO_PANEL + """
## Planner Guidance

````markdown
```repro
## Not a heading
```
````

```repro
name: first
cmd: echo first
```

## Details

```repro
name: second
cmd: echo second
```
""")
        with _repro_client(repro_tree) as c:
            node = c.get("/node/02-panel").text
            graph = c.get("/api/repro/graph").json()
        export = self._fragments(_dashboard_export.render_standalone_html(repro_tree))
        assert export["/node/02-panel"] == node
        assert 'data-section="Not a heading"' not in node
        assert 'data-section="Planner Guidance" data-repro-section="Details" data-repro-start="0"' in node
        assert 'data-section="Details" data-repro-section="Details" data-repro-start="1"' in node
        assert export["/api/repro/graph"] == graph
        assert [(s["name"], s["details_index"]) for s in graph["steps"] if "details_index" in s] == [
            ("first", 0), ("second", 1)
        ]

    def test_export_embeds_the_graph_and_status_snapshot(self, repro_tree):
        fragments = self._fragments(
            _dashboard_export.render_standalone_html(repro_tree)
        )
        graph = fragments["/api/repro/graph"]
        status = fragments["/api/repro/status"]
        assert [s["name"] for s in graph["steps"]] == [
            "fetch-crsp", "check-ingest", "merge-panel",
        ]
        assert [s["name"] for s in status["steps"]] == [
            "fetch-crsp", "check-ingest", "merge-panel",
        ]
        assert status["summary"]["missing"] == 3


class TestReproLockWatch:
    """A build rewrites the committed lock, which in a project not yet migrated
    sits at the project root, outside the watched task root. The watcher adds
    that one file and turns a change to it into the `repro-updated` broadcast
    the view refreshes on."""

    def _reset(self):
        _dashboard_state._worktree_cache.clear()
        _dashboard_state._worktree_clients.clear()
        _dashboard_state._worktree_watchers.clear()
        _dashboard_state._worktree_locks.clear()

    def test_watcher_signals_details_add_change_remove_and_skips_prose(self, repro_tree, monkeypatch):
        import watchfiles

        state = _dashboard_state._build_worktree_state("methods", repro_tree)
        queue = asyncio.Queue()
        monkeypatch.setitem(_dashboard_state._worktree_clients, "methods", {queue})
        path = repro_tree / "task.md"
        original = path.read_text()
        details = original + "\n## Details\n\nMethod.\n\n```repro\nname: extra\ncmd: echo hi\n```\n"

        def edit(text):
            path.write_text(text)
            asyncio.run(_dashboard_live._rebuild_and_broadcast(state, {(watchfiles.Change.modified, str(path))}))
            events = [queue.get_nowait() for _ in range(queue.qsize())]
            return any("event: repro-updated" in event for event in events)

        assert edit(details)
        assert _dashboard_repro._repro_graph(state).step("extra").details_index == 0
        assert not edit(details.replace("Method.", "New prose."))
        assert edit(details.replace("echo hi", "echo again"))
        assert _dashboard_repro._repro_graph(state).step("extra").cmd == "echo again"
        assert edit(original)
        assert _dashboard_repro._repro_graph(state).step("extra") is None

    def test_a_new_folder_event_finds_the_task_already_inside(self, repro_tree, monkeypatch):
        """Linux can report only the folder when its task.md is written at once."""
        import watchfiles

        state = _dashboard_state._build_worktree_state("methods", repro_tree)
        monkeypatch.setitem(_dashboard_state._worktree_cache, "methods", state)
        queue = asyncio.Queue()
        monkeypatch.setitem(_dashboard_state._worktree_clients, "methods", {queue})

        def reloads(folder):
            asyncio.run(_dashboard_live._rebuild_and_broadcast(state, {(watchfiles.Change.added, str(folder))}))
            events = [queue.get_nowait() for _ in range(queue.qsize())]
            return any("event: full-reload" in event for event in events)

        folder = repro_tree / "new" / "nested"
        folder.mkdir(parents=True)
        assert not reloads(folder.parent)
        _write_task_md(folder.parent / "task.md", "New", "not-started")
        _write_task_md(folder / "task.md", "Nested", "not-started")
        assert reloads(folder.parent)
        assert {"new", "new/nested"} <= set(_dashboard_state._worktree_cache["methods"].task_index)

    def test_the_graph_cache_follows_the_state_directory(self, tmp_path):
        """A check step's stamp path is fixed when the graph is built; a moved state directory must rebuild it."""
        self._reset()
        root = tmp_path / "superRA"
        root.mkdir()
        _write_task_md(root / "task.md", "Root", "not-started", objective="seed")
        state = _dashboard_state._build_worktree_state("wt-a", root)
        before = _dashboard_repro._repro_tree_signature(state)
        (tmp_path / ".superra-repro").mkdir()  # the state is now the root-level folder, until the runner moves it
        moved = _dashboard_repro._repro_tree_signature(state)
        assert moved != before
        # A merge brings a root-level record in beside task-root ones: the graph carries a finding for it.
        (root / ".repro").mkdir()
        (root / ".repro" / "lock.json").write_text('{"version": 2, "steps": {}}\n', encoding="utf-8")
        (tmp_path / "repro-acceptance").mkdir()
        assert ("repro-acceptance",) in _dashboard_repro._repro_tree_signature(state)

    @pytest.mark.parametrize("lock_ref", ["superRA/.repro/lock.json", "repro-lock.json"])
    def test_lock_change_broadcasts_repro_updated(self, tmp_path, lock_ref):
        import watchfiles

        loop = asyncio.new_event_loop()
        self._reset()
        root = tmp_path / "superRA"
        root.mkdir()
        _write_task_md(root / "task.md", "Root", "not-started", objective="seed")
        _dashboard_state._worktree_cache["wt-a"] = _dashboard_state._build_worktree_state(
            "wt-a", root
        )
        queue: asyncio.Queue[str] = asyncio.Queue(maxsize=256)
        _dashboard_state._worktree_clients["wt-a"] = {queue}

        async def _test():
            state = _dashboard_state._worktree_cache["wt-a"]
            lock = tmp_path / lock_ref
            lock.parent.mkdir(parents=True, exist_ok=True)
            lock.write_text('{"version": 2, "steps": {}}\n', encoding="utf-8")
            await _dashboard_live._rebuild_and_broadcast(
                state, {(watchfiles.Change.modified, str(lock))}
            )
            assert not queue.empty()
            assert "event: repro-updated" in queue.get_nowait()
            # The lock is not a task file: no tree rebuild rode along with it.
            assert queue.empty()

        try:
            loop.run_until_complete(_test())
        finally:
            self._reset()
            loop.close()


# ---------------------------------------------------------------------------
# Reproduction findings rendering (node-backed)
# ---------------------------------------------------------------------------

def _run_repro_render_node(harness_body):
    defs = _extract_js_defs([
        "REPRO_RING", "REPRO_BOX", "reproMarkLine", "reproMarkFill", "REPRO_STATES", "REPRO_STATE_BY_KEY", "REPRO_SETTLED", "REPRO_OPEN_STATES",
        "reproSettled", "reproStateWord", "reproStateMark", "reproDisplayState", "REPRO_CLOUD",
        "reproStatusIndex", "reproChannels", "reproUnverifiedCause", "reproAbsentExternal", "reproRollup", "reproTaskTitle", "reproHeadHTML",
        "reproProject", "reproWithin", "reproButton", "workspaceGraph", "workspaceTaskMatches", "workspaceLineage",
        "workspaceFilterCount", "workspaceStepIndex", "workspaceStepMatches", "workspaceFiltersForHash", "reproScopeHTML", "workspaceStepLabel", "reproStepMark", "reproStepLink",
        "reproTasks", "reproStronglyConnected", "reproCycleMembers", "reproHierarchy",
        "reproHierarchyLayout", "reproGraphHTML", "reproEdgeLabel", "reproLogicalOnly", "parentPath",
        "reproLegendHTML", "reproFindingsHTML", "reproNodeId", "reproDuration",
        "reproRef", "REPRO_KIND_WORDS", "reproRefKind", "reproRefLead", "reproNote", "reproInTask", "reproStepNote", "reproTaskNote", "reproTaskMark", "reproTaskStatus", "reproTaskLink", "navRowStatus", "navNodeId", "workspaceTaskIndex", "workspaceTaskTitle",
        "onReproClick", "reproNavigate", "reproHash", "fileFocusAnchor", "_projectMap",
        "_reproBuild", "reproActionsOn", "reproExplainable", "reproStepTarget", "reproTaskTarget",
        "reproNodeLabelHTML", "reproTimeHTML", "reproKindHTML", "reproCardHTML", "reproCountWords", "reproSentenceHTML", "_reproCardHeights", "reproMeasureCards", "reproLayoutCards", "_reproHeadHeights", "REPRO_KEY", "reproChipHTML", "reproBuildStatusHTML",
        "REPRO_FILE_TYPES", "REPRO_TYPE_OF", "reproLeaf", "reproFileType", "reproFileTypeTag",
        "_reproFilesMemo", "reproFiles", "reproEdgeCarries", "_reproHiddenTypes", "reproEdgeTypes", "reproTypeFilter", "reproTypeMenuHTML", "reproStepCode",
        "escapeHtml", "escapeAttr",
    ])
    # drawReproView writes into a container and rebinds handlers; the harness
    # supplies just enough DOM and module state for the pure render path.
    shim = (
        "var _workspaceFilters={status:{neg:false,values:[]},steps:[],scope:{in:[],out:[]},lineage:[]};\n"
        "var _reproSelected='', _reproData=null, pathTitles={}, SEARCH_INDEX=[];\n"
        "var window={}; var _reproNav={selected:'',expanded:[]};\n"
        "var _reproNotice='', _reproLayoutCache=null, _reproViewNext='open', _reproPreserve='';\n"
        "var activeArtifactPath='',currentView='reproduction',activePath='', ACTIVE_WT='fixture', location={hash:''};\n"
        "var history={pushState:function(s,t,url){location.hash=url;}};\n"
        "var document={getElementById:function(id){return id==='view-reproduction'?box:null;}};\n"
        "function reproPortOwner(){return null;}\n"
        "function reproReadHeights(){}\n"
        "function reproReaderControls(){}\n"
        "function reproBindViewport(){}\n"
        "function reproBindEdges(){}\n"
        "function reproSizeWorkspace(){}\n"
        "function reproFit(){}\n"
        "function reproOpen(){}\n"
        "function reproTransform(){}\n"
        "function reproBindHead(){}\n"
        "function reproBindExplain(){}\n"
        "function renderReproDetail(){}\n"
        "function reproApplySelection(){}\n"
    )
    body = _extract_js_defs(["drawReproView"])
    proc = subprocess.run(
        [_NODE, "-e", shim + defs + "\n" + body + "\n" + harness_body],
        capture_output=True, text=True, timeout=20,
    )
    assert proc.returncode == 0, f"node failed:\n{proc.stderr}"
    return json.loads(proc.stdout.strip().splitlines()[-1])


@pytest.mark.skipif(_NODE is None, reason="node not available")
class TestReproStatusBudget:
    """`/api/repro/status` shares one computation per worktree and answers
    within a time budget, since a computation with changed files to hash can
    run for minutes."""

    @pytest.fixture
    def status(self, tmp_path, monkeypatch):
        """A worktree state, the queue of one connected page, and a stand-in
        computation that counts its calls and waits while `hold` is set."""
        root = tmp_path / "superRA"
        root.mkdir()
        _write_task_md(root / "task.md", "Root", "not-started", objective="seed")
        state = _dashboard_state._build_worktree_state("wt-status", root)
        queue: asyncio.Queue[str] = asyncio.Queue(maxsize=16)
        monkeypatch.setitem(_dashboard_state._worktree_clients, "wt-status", {queue})
        monkeypatch.setattr(_dashboard_repro, "_repro_status_slots", {})
        monkeypatch.setattr(_dashboard_repro, "REPRO_STATUS_BUDGET", 0.05)
        calls, release = [], threading.Event()
        release.set()

        def compute(_state, _run):
            calls.append(len(calls) + 1)
            number = calls[-1]
            assert release.wait(5)
            return {"steps": [{"name": f"run-{number}"}], "ok": True}

        monkeypatch.setattr(_dashboard_repro, "_repro_status_payload", compute)
        return state, queue, calls, release

    def _run(self, coroutine):
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(coroutine)
        finally:
            loop.close()

    def test_concurrent_requests_share_one_computation(self, status):
        state, _queue, calls, _release = status

        async def scenario():
            return await asyncio.gather(*(_dashboard_repro._repro_status_within_budget(state) for _ in range(3)))

        answers = self._run(scenario())
        assert calls == [1]
        assert all(a == {"steps": [{"name": "run-1"}], "ok": True} for a in answers)

    def test_a_slow_computation_answers_empty_then_announces_its_result(self, status):
        state, queue, calls, release = status

        async def scenario():
            release.clear()
            early = await _dashboard_repro._repro_status_within_budget(state)
            assert early["refreshing"] is True and early["steps"] == []
            assert queue.empty()
            release.set()
            announced = await asyncio.wait_for(queue.get(), 5)
            assert "event: repro-updated" in announced
            # The refetch that announcement causes is answered without a new computation.
            return await _dashboard_repro._repro_status_within_budget(state)

        late = self._run(scenario())
        assert late == {"steps": [{"name": "run-1"}], "ok": True}
        assert calls == [1]

    def test_a_slow_computation_answers_with_the_previous_result(self, status):
        state, queue, calls, release = status

        async def scenario():
            first = await _dashboard_repro._repro_status_within_budget(state)
            assert "refreshing" not in first
            release.clear()
            stale = await _dashboard_repro._repro_status_within_budget(state)
            release.set()
            await asyncio.wait_for(queue.get(), 5)
            return stale

        stale = self._run(scenario())
        assert stale == {"steps": [{"name": "run-1"}], "ok": True, "refreshing": True}
        assert calls == [1, 2]

    def test_a_request_after_a_state_change_does_not_join_an_older_computation(self, status):
        state, queue, calls, release = status

        async def scenario():
            release.clear()
            await _dashboard_repro._repro_status_within_budget(state)  # run 1 is in flight
            _dashboard_repro._invalidate_repro_status("wt-status")
            await _dashboard_repro._repro_status_within_budget(state)  # starts run 2
            release.set()
            await asyncio.wait_for(queue.get(), 5)
            await asyncio.wait_for(queue.get(), 5)
            return await _dashboard_repro._repro_status_within_budget(state)

        answer = self._run(scenario())
        assert calls == [1, 2]
        assert answer == {"steps": [{"name": "run-2"}], "ok": True}

    def test_state_changes_during_a_slow_computation_read_one_at_a_time(self, status, monkeypatch):
        """A run superseded while an older one reads never reads itself; the newest
        starts when the reader ends, and later requests get its result."""
        state, queue, calls, release = status
        compute = _dashboard_repro._repro_status_payload
        reading, most = [0], [0]

        def counted(_state, _run):
            reading[0] += 1
            most[0] = max(most[0], reading[0])
            try:
                return compute(_state, _run)
            finally:
                reading[0] -= 1

        monkeypatch.setattr(_dashboard_repro, "_repro_status_payload", counted)

        async def scenario():
            release.clear()
            for _ in range(3):  # run 1 reads; runs 2 and 3 wait
                stale = await _dashboard_repro._repro_status_within_budget(state)
                assert stale["refreshing"] is True
                _dashboard_repro._invalidate_repro_status("wt-status")
            waiting = await _dashboard_repro._repro_status_within_budget(state)  # run 4
            assert waiting["refreshing"] is True
            release.set()
            for _ in range(4):
                await asyncio.wait_for(queue.get(), 5)
            return await _dashboard_repro._repro_status_within_budget(state)

        answer = self._run(scenario())
        assert most == [1]
        assert calls == [1, 2]
        assert answer == {"steps": [{"name": "run-2"}], "ok": True}

    def test_a_slow_failure_is_reported_once_and_not_recomputed(self, status, monkeypatch):
        state, queue, _calls, release = status
        failures = []

        def boom(_state, _run):
            failures.append(1)
            assert release.wait(5)
            raise RuntimeError("lock unreadable")

        monkeypatch.setattr(_dashboard_repro, "_repro_status_payload", boom)

        async def scenario():
            release.clear()
            early = await _dashboard_repro._repro_status_within_budget(state)
            assert early["refreshing"] is True
            release.set()
            await asyncio.wait_for(queue.get(), 5)
            return [await _dashboard_repro._repro_status_within_budget(state) for _ in range(3)]

        answers = self._run(scenario())
        assert failures == [1]
        assert all("lock unreadable" in a["unavailable"] and "refreshing" not in a for a in answers)

    def test_a_late_failure_keeps_the_last_computed_result(self, status, monkeypatch):
        state, queue, calls, release = status
        good = _dashboard_repro._repro_status_payload

        def boom(_state, _run):
            assert release.wait(5)
            raise RuntimeError("lock unreadable")

        async def scenario():
            await _dashboard_repro._repro_status_within_budget(state)  # run 1 computes
            monkeypatch.setattr(_dashboard_repro, "_repro_status_payload", boom)
            release.clear()
            await _dashboard_repro._repro_status_within_budget(state)  # fails late
            release.set()
            await asyncio.wait_for(queue.get(), 5)
            _dashboard_repro._repro_status_slots["wt-status"].late_until = 0.0  # the late window has passed
            monkeypatch.setattr(_dashboard_repro, "_repro_status_payload", good)
            release.clear()
            waiting = await _dashboard_repro._repro_status_within_budget(state)
            release.set()
            await asyncio.wait_for(queue.get(), 5)
            return waiting

        waiting = self._run(scenario())
        assert waiting == {"steps": [{"name": "run-1"}], "ok": True, "refreshing": True}

    def test_a_poll_that_sees_a_build_end_starts_a_new_computation(self, status):
        state, _queue, calls, _release = status

        async def scenario():
            await _dashboard_repro._repro_status_within_budget(state)
            slot = _dashboard_repro._repro_status_slots["wt-status"]
            before = slot.generation
            _dashboard_repro._note_build_state("wt-status", True)
            assert slot.generation == before
            _dashboard_repro._note_build_state("wt-status", False)
            assert slot.generation == before + 1
            _dashboard_repro._note_build_state("wt-status", False)
            assert slot.generation == before + 1

        self._run(scenario())
        assert calls == [1]

    def test_a_failed_computation_fails_the_request_that_waited(self, status, monkeypatch):
        state, _queue, _calls, _release = status

        def boom(_state, _run):
            raise RuntimeError("status failed")

        monkeypatch.setattr(_dashboard_repro, "_repro_status_payload", boom)
        with pytest.raises(RuntimeError, match="status failed"):
            self._run(_dashboard_repro._repro_status_within_budget(state))
        assert _dashboard_repro._repro_status_slots["wt-status"].run is None


class TestReproStateChannels:
    def test_each_card_carries_one_state_and_the_key_explains_every_word(self):
        """Mark, edge, fill and word agree; only a cloud says online-only."""
        out = _run_repro_render_node(
            "var box={innerHTML:'',querySelector:function(){return null;}};"
            "var steps=['clean','merge','join','rows','gate'].map(function(n){return {name:n,task:n==='rows'?'cloud':'est',kind:n==='gate'?'check':'build',deps:[],outs:[]};});"
            "var cloud=[{node:'survey.csv',role:'dependency',outcome:'unknown',online_only:true}];"
            "var data={graph:{steps:steps,step_edges:[{from:'clean',to:'merge',via:'a'},{from:'clean',to:'join',via:'a'}],findings:[],"
            "  dependencies:{tasks:[{path:'est',title:'Est',status:'in-progress'},{path:'cloud',title:'Cloud',status:'in-progress'}],logical:[]}},"
            "  status:{steps:[{name:'clean',status:'stale'},{name:'merge',status:'stale',local_status:'fresh',origin:'clean'},"
            "    {name:'join',status:'stale',local_status:'unverified',origin:'clean',files:cloud},{name:'rows',status:'unverified',files:cloud},{name:'gate',status:'fresh'}]}};"
            "_reproNav.expanded=['est','cloud'];drawReproView(box, data);"
            "console.log(JSON.stringify({html: box.innerHTML}));"
        )
        html = out["html"]
        cards = {name: cls for cls, name in re.findall(r'class="repro-node ([^"]*)"[^>]*data-step="([^"]*)"', html)}
        assert cards == {"clean": "rp-stale", "merge": "rp-affected", "join": "rp-affected", "rows": "rp-unverified",
                         "gate": "rp-passed is-check"}
        assert "affected · online-only" in html and "repro-cloud-tag" in html
        assert "unverified · online-only" in html
        assert "external" not in html and "upstream" not in html
        for word in ("fresh", "passed", "stale", "affected", "failed", "accepted", "unverified"):
            assert f'data-state="{word}"' in html
        assert "rp-unknown" not in html


@pytest.mark.skipif(_NODE is None, reason="node not available")
class TestReproFindingsRendering:
    def test_a_broken_task_card_is_marked_and_links_its_finding(self):
        """A task whose section failed to parse draws no steps; its card must not
        read like a task with none declared, and a depends_on-only edge must not
        read like a file edge."""
        out = _run_repro_render_node(
            "var box={innerHTML:'',querySelector:function(){return null;}};"
            "var data={graph:{steps:[],step_edges:[],"
            "  findings:[{severity:'error',task_path:'broken',message:'bad yaml'}],"
            "  dependencies:{tasks:[{path:'broken',title:'Broken',status:'in-progress'},"
            "    {path:'notes',title:'Notes',status:'in-progress'}],"
            "  logical:[{kind:'logical',from:'broken',to:'notes',declaration:'notes/task.md depends_on: broken'}]}},"
            "  status:{steps:[]}};"
            "drawReproView(box, data);"
            "console.log(JSON.stringify({html: box.innerHTML}));"
        )
        html = out["html"]
        assert 'class="rp-task is-error' in html
        assert 'data-rp-action="finding" data-value="broken"' in html
        assert 'data-finding-task="broken"' in html
        assert 'class="rp-wire is-logical"' in html


def test_the_file_check_never_lists_an_online_only_folder_or_opens_a_file(tmp_path, monkeypatch):
    import os
    import _online_only
    from _repro_evidence import stamps
    from _repro_store import runner_paths
    folder = tmp_path / "data"
    folder.mkdir()
    (folder / "a.csv").write_text("1\n")
    keys = {("data", False), ("data/*.csv", True), (str(folder / "a.csv"), False), ("gone", False)}
    paths = runner_paths(tmp_path)
    monkeypatch.setattr("builtins.open", lambda *a, **k: pytest.fail("opened a file"))
    first = stamps(keys, paths)
    assert first == stamps(keys, paths) and [key for key in keys if first[key] is None] == [("gone", False)]
    os.utime(folder / "a.csv", (1, 1))
    changed = stamps(keys, paths)
    assert {key for key in keys if changed[key] != first[key]} == keys - {("gone", False)}
    monkeypatch.setattr(_online_only, "file_flags", lambda info: _online_only.SF_DATALESS)
    monkeypatch.setattr(os, "walk", lambda *a, **k: pytest.fail("listed a folder"))
    assert stamps({("data", False)}, paths) == {("data", False): "online-only"}
