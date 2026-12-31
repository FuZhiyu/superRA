"""Stopping a build at any moment leaves each step reading what its files support."""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from _repro_acceptance import ReproStateError, accept
from _repro_state import read_lock, read_run_record, write_run_record
from test_repro_acceptance import review
from test_repro_runner import CHAIN, _use_a_sidecar, project  # noqa: F401

SCRIPTS = Path(__file__).parent
WAIT = "touch started\nsleep 30\n"


def start(project, *targets):
    (project.root / "started").unlink(missing_ok=True)
    return subprocess.Popen(
        [sys.executable, str(SCRIPTS / "repro_run.py"), "--task-root", str(project.task_root), "build", *targets],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True)


def when(ready, process):
    deadline = time.time() + 20
    while not ready():
        assert process.poll() is None and time.time() < deadline, "the build ended or hung before the stop"
        time.sleep(0.02)


def stop(project, *targets, ready=None, signals=(signal.SIGTERM,), timeout=15):
    """Build *targets*, stop once *ready* (by default once a script has made `started`), and return what was printed."""
    process = start(project, *targets)
    when(ready or (project.root / "started").exists, process)
    for sig in signals:
        os.killpg(process.pid, sig)
        time.sleep(0.1)
    out, _ = process.communicate(timeout=timeout)
    assert process.returncode == 1
    return out


def refuses(project, target):
    with pytest.raises(ReproStateError) as refusal:
        accept(project.graph(), project.paths, [target], "Looks fine", {})
    return str(refusal.value)


def test_a_stop_before_the_first_output_leaves_the_step_as_it_was(project):
    assert project.run("build", *CHAIN) == 0
    lock, record = project.paths.lock_file.read_bytes(), project.paths.run_file("build-b").read_bytes()
    b = project.read("Code/b.sh")
    project.write("Code/b.sh", WAIT + b)
    before = project.status(*CHAIN).entry("build-b").to_dict()
    out = stop(project, *CHAIN)
    assert "build-b  stopped" in out and "its outputs are as they were before the build" in out
    assert "failed" not in out
    after = project.status(*CHAIN).entry("build-b").to_dict()
    assert after == before and after["status"] == "stale"
    assert project.paths.lock_file.read_bytes() == lock
    assert project.paths.run_file("build-b").read_bytes() == record
    project.write("Code/b.sh", b)
    assert project.states(*CHAIN)["build-b"] == "fresh"


def test_a_step_never_built_still_reads_so_after_a_stop(project):
    project.write("Code/x.sh", WAIT)
    stop(project, "03-x")
    assert project.states()["build-x"] == "missing"
    assert read_run_record(project.paths, "build-x") == {}


def test_a_stop_midway_through_an_output_makes_the_step_stale(project):
    """`>` empties the output it replaces, so the stop leaves part of the new file and none of the old."""
    assert project.run("build", *CHAIN) == 0
    duration = read_run_record(project.paths, "build-b")["duration"]
    project.write("Code/b.sh", "(echo half; touch started; sleep 30; echo rest) > output/b.txt\n")
    out = stop(project, *CHAIN)
    assert "it had started to change its outputs" in out
    assert project.read("output/b.txt") == "half\n"
    entry = project.status(*CHAIN).entry("build-b")
    assert (entry.status, entry.incomplete, entry.last_outcome) == ("stale", True, "stopped")
    assert "stopped after it started to change ${OUT}/b.txt" in entry.reason
    assert entry.duration == duration
    assert project.states(*CHAIN)["check-b"] == "stale"
    assert "incomplete" in refuses(project, "build-b")

    # With the script restored only the output differs, and that is enough.
    project.write("Code/b.sh", "cat output/a.txt output/a.txt > output/b.txt\n")
    assert project.states(*CHAIN)["build-b"] == "stale"
    assert "incomplete" in refuses(project, "build-b")
    assert project.run("build", *CHAIN) == 0
    assert project.status(*CHAIN).ok


def test_a_stop_that_leaves_a_first_output_half_written_never_reads_as_built(project):
    project.write("Code/x.sh", "mkdir -p output; echo half > output/x.txt\n" + WAIT)
    stop(project, "03-x")
    entry = project.status("03-x").entry("build-x")
    assert entry.status == "missing" and entry.incomplete
    assert "build-x" not in read_lock(project.paths.lock_file)


def test_putting_the_old_output_back_clears_a_stop(project):
    assert project.run("build", *CHAIN) == 0
    b = project.read("Code/b.sh")
    project.write("Code/b.sh", "echo half > output/b.txt\n" + WAIT)
    stop(project, *CHAIN)
    project.write("Code/b.sh", b)
    project.write("output/b.txt", "hello\nhello\n")
    assert project.status(*CHAIN).ok


def test_a_second_stop_before_any_output_does_not_hide_the_first(project):
    _use_a_sidecar(project)
    assert project.run("build", "01-a") == 0
    a = project.read("Code/a.sh")
    project.write("Code/a.sh", "echo half > output/a.txt\n" + WAIT)
    stop(project, "01-a")
    project.write("Code/a.sh", WAIT)
    stop(project, "01-a")
    assert project.status("01-a").entry("build-a").incomplete
    project.write("Code/a.sh", a)
    assert project.states("01-a")["build-a"] == "stale"
    assert "incomplete" in refuses(project, "build-a")


@pytest.mark.parametrize("end", ["stopped", "failed"])
def test_a_half_written_output_behind_a_sidecar_is_seen(project, end):
    """The sidecar still holds the old hash, so only the file itself shows the change."""
    _use_a_sidecar(project)
    assert project.run("build", "01-a") == 0
    a = project.read("Code/a.sh")
    project.write("Code/a.sh", "echo half > output/a.txt\n" + (WAIT if end == "stopped" else "exit 1\n"))
    if end == "stopped":
        stop(project, "01-a")
    else:
        assert project.run("build", "01-a") == 1
    project.write("Code/a.sh", a)
    entry = project.status("01-a").entry("build-a")
    assert entry.status == ("stale" if end == "stopped" else "failed")
    refuses(project, "build-a")
    assert project.run("build", "01-a") == 0
    assert project.read("output/a.txt") == "hello\n"
    assert project.status("01-a").ok


def test_a_stop_between_steps_keeps_the_finished_one(project):
    project.write("Code/b.sh", WAIT + project.read("Code/b.sh"))
    out = stop(project, *CHAIN)
    assert "build-a  executed" in out and "1 executed, 1 stopped, 1 skipped" in out
    states = project.states(*CHAIN)
    assert states == {"build-a": "fresh", "build-b": "missing", "check-b": "missing"}


def test_a_step_that_failed_beside_a_stopped_one_stays_failed(project):
    project.write("Code/x.sh", "exit 7\n")
    project.write("Code/a.sh", WAIT)
    failed = lambda: ((project.root / "started").exists()
                      and read_run_record(project.paths, "build-x").get("outcome") == "failed")
    out = stop(project, ".", "-j", "2", ready=failed)
    assert "build-x  failed" in out and "build-a  stopped" in out
    states = project.states()
    assert states["build-x"] == "failed" and states["build-a"] == "missing"


@pytest.mark.parametrize("touches_output", [False, True])
def test_a_stop_does_not_clear_an_earlier_failure(project, touches_output):
    assert project.run("build", "03-x") == 0
    project.write("Code/x.sh", "echo boom\nexit 7\n")
    assert project.run("build", "03-x") == 1
    record = read_run_record(project.paths, "build-x")
    project.write("Code/x.sh", ("echo half > output/x.txt\n" if touches_output else "") + WAIT)
    stop(project, "03-x")
    assert read_run_record(project.paths, "build-x") == record
    assert project.states()["build-x"] == "failed"
    assert "boom" in project.read(project.paths.log_ref("build-x"))
    assert "failed" in refuses(project, "build-x")


def test_a_script_that_ignores_the_stop_is_killed_and_writes_nothing_later(project):
    assert project.run("build", "03-x") == 0
    project.write("Code/x.sh", "trap '' TERM\n(trap '' TERM; sleep 8; echo late > output/x.txt) &\n"
                               "touch started\nsleep 8; echo late > output/x.txt\n")
    began = time.time()
    stop(project, "03-x", signals=(signal.SIGTERM, signal.SIGTERM, signal.SIGINT))
    assert time.time() - began < 9.5
    time.sleep(max(0, began + 9.5 - time.time()))
    assert project.read("output/x.txt") == "x\n"


@pytest.mark.parametrize("wrote", [False, True])
def test_a_build_that_was_itself_killed_reads_like_a_stop(project, wrote):
    assert project.run("build", "03-x") == 0
    x = project.read("Code/x.sh")
    project.write("Code/x.sh", ("echo half > output/x.txt\n" if wrote else "") + "echo $$ > pid.txt\n" + WAIT)
    process = start(project, "03-x")
    when((project.root / "started").exists, process)
    os.killpg(process.pid, signal.SIGKILL)
    process.communicate(timeout=10)
    os.killpg(os.getpgid(int(project.read("pid.txt"))), signal.SIGKILL)  # the step outlives a killed build; end it here
    assert read_run_record(project.paths, "build-x")["outcome"] == "running"
    project.write("Code/x.sh", x)
    entry = project.status("03-x").entry("build-x")
    assert (entry.status, entry.last_outcome) == ("stale" if wrote else "fresh", "stopped")
    if wrote:
        assert "incomplete" in refuses(project, "build-x")


def test_an_acceptance_outlives_a_stop_that_changed_nothing_but_not_one_that_did(project):
    assert project.run("build", *CHAIN) == 0
    a = project.read("Code/a.sh") + "# harmless\n"
    project.write("Code/a.sh", a)
    review(project)
    project.write("Code/a.sh", WAIT + a)
    stop(project, "01-a")
    project.write("Code/a.sh", a)
    entry = project.status("01-a").entry("build-a")
    assert entry.status == "fresh" and entry.acceptance

    project.write("Code/a.sh", "echo half > output/a.txt\n" + WAIT)
    stop(project, "01-a")
    project.write("Code/a.sh", a)
    entry = project.status("01-a").entry("build-a")
    assert entry.status == "stale" and not entry.acceptance


def test_a_check_named_by_itself_always_runs_and_its_producers_only_when_needed(project, capsys):
    assert project.run("build", *CHAIN) == 0
    before = project.run_times()
    for target in ("check-b", "02-b#check-b"):
        assert project.run("build", target) == 0
        after = project.run_times()
        assert {name for name in after if after[name] != before[name]} == {"check-b"}
        before = after
    assert project.run("build", "02-b") == 0
    assert project.run_times() == before
    capsys.readouterr()
    assert project.run("build", "check-b", "--dry-run") == 0
    assert "Would execute 1 step(s):\n  check-b" in capsys.readouterr().out


def test_an_accepted_check_named_by_itself_runs(project):
    assert project.run("build", *CHAIN) == 0
    project.write("superRA/02-b/task.md", project.read("superRA/02-b/task.md").replace(
        "test -s output/b.txt", "test -s output/b.txt && true"))
    accept(project.graph(), project.paths, ["check-b"], "Same test", {})
    before = project.run_times()
    assert project.run("build", "02-b") == 0 and project.run_times() == before
    assert project.run("build", "check-b") == 0
    assert project.run_times()["check-b"] > before["check-b"]
    assert not project.status(*CHAIN).entry("check-b").acceptance


def test_a_failed_run_keeps_the_last_recorded_time(project):
    assert project.run("build", "03-x") == 0
    duration = read_run_record(project.paths, "build-x")["duration"]
    project.write("Code/x.sh", "sleep 0.5\nexit 3\n")
    assert project.run("build", "03-x") == 1
    record = json.loads(project.paths.run_file("build-x").read_text())
    assert record["duration"] == duration and record["exit_code"] == 3


def test_a_build_that_ran_nothing_names_the_file_it_needs(project, capsys):
    assert project.run("build", "03-x") == 0
    capsys.readouterr()
    assert project.run("build", "03-x") == 0
    assert "Nothing ran: every step is already fresh." in capsys.readouterr().out
    (project.root / "Code/x.sh").unlink()
    assert project.run("build", "03-x") == 0
    assert "Nothing ran. build-x needs Code/x.sh, which is not on this machine." in capsys.readouterr().out


def test_a_live_record_of_a_dead_build_is_not_running(project):
    assert project.run("build", "03-x") == 0
    write_run_record(project.paths, "build-x", {"outcome": "pending", "pid": 999999})
    entry = project.status("03-x").entry("build-x")
    assert (entry.status, entry.running, entry.last_outcome) == ("fresh", False, "stopped")


def test_only_names_the_earlier_step_and_never_calls_an_affected_result_fresh(project, capsys):
    assert project.run("build", *CHAIN) == 0
    project.write("Code/a.sh", project.read("Code/a.sh") + "echo more >> output/a.txt\n")
    capsys.readouterr()
    waits = "The result still reads affected, because an earlier step is not fresh: build-a. Build without --only to include it."
    assert project.run("build", "02-b#build-b", "--only", "--dry-run") == 0
    dry = capsys.readouterr().out
    assert "Nothing to execute: the steps you named have not changed." in dry and waits in dry
    assert project.run("build", "02-b#build-b", "--only") == 0
    built = capsys.readouterr().out
    assert "Nothing ran: the steps you named have not changed." in built and waits in built
    assert "fresh." not in built.replace(waits, "") and "fresh" not in dry.replace(waits, "").partition("Nothing")[2]
    project.write("Code/b.sh", project.read("Code/b.sh") + "# reworded\n")
    before = project.run_times()
    assert project.run("build", "02-b", "--only", "--dry-run") == 0
    dry = capsys.readouterr().out
    assert "Would execute 1 step(s):\n  build-b" in dry and "May execute 1 more, if the files they read change:\n  check-b" in dry
    assert project.run_times() == before


def test_a_check_that_ran_although_an_earlier_step_could_not_names_that_step(project, capsys):
    assert project.run("build", *CHAIN) == 0
    for name in ("Code/a.sh", "output/a.txt"):
        (project.root / name).unlink()
    capsys.readouterr()
    assert project.run("build", "02-b#check-b") == 1
    out = capsys.readouterr().out
    assert "check-b  executed" in out
    assert "The result still reads affected, because an earlier step is not fresh: build-a, build-b.\n" in out


def test_the_only_plan_compares_a_saved_input_behind_a_sidecar(project, capsys):
    """The sidecar still matches, so only the comparison `--only` makes finds the changed bytes."""
    from _repro_state import compute_status
    from build_plan import only_estimate
    _use_a_sidecar(project)
    assert project.run("build", *CHAIN) == 0
    project.write("output/a.txt", "changed without updating sidecar\n")
    everything = [entry.to_dict() for entry in project.status().entries]
    assert {row["name"]: row["status"] for row in everything}["build-b"] == "fresh"
    alone = compute_status(project.graph(), project.paths, targets=["02-b#build-b"])
    assert [row["name"] for row in only_estimate(project.graph(), alone, everything, "02-b#build-b")["run"]] == ["build-b"]
    capsys.readouterr()
    assert project.run("build", "02-b#build-b", "--only", "--dry-run") == 0
    assert "Would execute 1 step(s):\n  build-b" in capsys.readouterr().out


def test_a_retried_failure_counts_as_rewriting_what_the_next_step_reads(project, capsys):
    assert project.run("build", *CHAIN) == 0
    a = project.read("Code/a.sh")
    project.write("Code/a.sh", "echo half > output/a.txt\nexit 3\n")
    assert project.run("build", "01-a", "--force") == 1
    project.write("Code/a.sh", a)
    capsys.readouterr()
    assert project.run("build", "02-b#build-b", "--dry-run") == 0
    out = capsys.readouterr().out
    assert "Would execute 1 step(s):\n  build-a" in out and "May execute 1 more, if the files they read change:\n  build-b" in out


def test_a_step_last_built_alone_may_turn_out_current_when_its_input_is_restored(project, capsys):
    """`--only` read the changed input, and rebuilding the earlier step brings back the bytes it read."""
    _use_a_sidecar(project)
    assert project.run("build", *CHAIN) == 0
    assert project.run("build", "02-b#build-b", "--only", "--force") == 0
    a, before = project.read("output/a.txt"), project.run_times()
    project.write("output/a.txt", "by hand\n")
    project.write("output/a.txt.sha256", "0" * 64 + "  a.txt\n")
    row = project.status("02-b").entry("build-b").to_dict()
    assert {(change["node"], change["kind"]) for change in row["changes"]} == {("${OUT}/a.txt", "dependency"), ("${OUT}/a.txt", "boundary")}
    capsys.readouterr()
    assert project.run("build", "02-b#build-b", "--dry-run") == 0
    out = capsys.readouterr().out
    assert "Would execute 1 step(s):\n  build-a" in out and "May execute 1 more, if the files they read change:\n  build-b" in out
    assert project.run("build", "02-b#build-b") == 0
    after = project.run_times()
    assert project.read("output/a.txt") == a and after["build-a"] != before["build-a"] and after["build-b"] == before["build-b"]


def _outdated(project, monkeypatch, *targets):
    """Build as the page does, in a process of its own; then a function that says why its message is outdated:
    a later run started, a step's state changed."""
    from types import SimpleNamespace
    import _dashboard_repro
    import dashboard_jobs
    monkeypatch.setattr(_dashboard_repro, "_repro_graph", lambda state: project.graph())
    state = SimpleNamespace(project_root=str(project.root), task_root=project.task_root)
    paths, job = project.paths, {"id": str(time.time()), "started_at": time.time()}
    child = subprocess.Popen([sys.executable, dashboard_jobs.__file__, job["id"], str(paths.state_dir),
                              "--root", str(project.task_root), "build", *targets],
                             cwd=project.root, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    (paths.state_dir / dashboard_jobs.BUILD_JOB_FILENAME).write_text(json.dumps({**job, "pid": child.pid}))
    child.wait(60)

    def outdated():
        return (dashboard_jobs._build_state_sync(state)["job"]["outdated"],
                _dashboard_repro._repro_status_payload(state)["outdated_build"] == job["id"])
    return outdated


def test_a_message_is_outdated_once_a_later_run_started_or_a_state_changed(project, monkeypatch):
    assert project.run("build", "03-x") == 0
    b = project.read("Code/b.sh")
    outdated = _outdated(project, monkeypatch, *CHAIN)
    assert outdated() == (False, False)
    project.write("Code/b.sh", b + "# reworded\n")
    assert outdated() == (False, True)
    project.write("Code/b.sh", b)
    assert outdated() == (False, False)
    assert project.run("build", "03-x", "--dry-run") == 0
    assert outdated() == (False, False), "a dry run runs nothing"
    assert project.run("build", "03-x", "--force") == 0
    assert outdated() == (True, False), "a later run of a step the build did not cover"
    outdated = _outdated(project, monkeypatch, *CHAIN)
    assert outdated() == (False, False)
    assert project.run("build", *CHAIN) == 0
    assert outdated() == (True, False), "a later run that found nothing to do"


def test_a_failed_build_keeps_its_message_when_it_restored_an_input_of_a_skipped_step(project, monkeypatch):
    """The skipped step reads two outputs: the build restores one, and the step that writes the other fails."""
    steps = "".join(f"  - name: make-{name}\n    cmd: sh Code/{name}.sh\n    deps:\n"
                    + "".join(f"      - {dep}\n" for dep in (f"Code/{name}.sh", *deps)) + f"    outs:\n      - output/{name}.txt\n"
                    for name, deps in (("p", ()), ("q", ()), ("r", ("output/p.txt", "output/q.txt"))))
    project.write("superRA/04-c/task.md",
                  f"---\ntitle: C\nstatus: not-started\n---\n\n## Reproduction\n\n```yaml\nsteps:\n{steps}```\n")
    for name, line in (("p", "echo p > output/p.txt"), ("q", "echo q > output/q.txt"), ("r", "cat output/p.txt output/q.txt > output/r.txt")):
        project.write(f"Code/{name}.sh", line + "\n")
    assert project.run("build", "04-c") == 0
    (project.root / "output/p.txt").unlink()
    project.write("Code/q.sh", "exit 3\n")
    outdated = _outdated(project, monkeypatch, "04-c")
    assert read_run_record(project.paths, "make-q")["outcome"] == "failed"
    assert project.status("04-c").entry("make-r").local_status == "fresh", "its files match again"
    assert outdated() == (False, False)
    project.write("Code/q.sh", "echo q > output/q.txt\n")
    assert outdated() == (False, True)


def test_a_build_reports_whether_the_check_it_was_asked_for_ran(project):
    def result(*targets):
        import repro_run
        found = {}
        with pytest.raises(SystemExit):
            repro_run.main(["--task-root", str(project.task_root), "build", *targets], build_result=found)
        return found
    assert result("02-b#check-b")["checked"] is True
    assert result("02-b")["checked"] is None
    project.write("Code/b.sh", "exit 3\n")
    assert result("02-b#check-b")["checked"] is False
