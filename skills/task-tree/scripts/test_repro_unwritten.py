"""A step whose last run left one of its outputs as it was never reads fresh."""
from __future__ import annotations

import json
import os

import pytest

from _repro_acceptance import accept, receipt_path
from _repro_state import HashCache, read_lock, read_run_record, spec_hash, write_run_record
from test_repro_runner import CHAIN, CONFIG, TASK_A, TASK_B, TASK_GEN, TASK_X, Project, _use_a_sidecar, project  # noqa: F401
from test_repro_stop import WAIT, start, when

A, B = "${OUT}/a.txt", "${OUT}/b.txt"
LAZY_B = "[ -e skip ] || cat output/a.txt output/a.txt > output/b.txt\n"


def lazy(project):
    """A fresh chain whose `build-b` writes nothing once `skip` exists, which no step lists."""
    project.write("Code/b.sh", LAZY_B)
    assert project.run("build", *CHAIN) == 0
    project.write("skip", "")


def allow_skip(project, text=TASK_B, out=B, value="true"):
    project.write("superRA/02-b/task.md", text.replace(f'    outs:\n      - "{out}"\n',
                                                       f'    outs:\n      - path: "{out}"\n        may_skip: {value}\n'))


def test_a_forced_build_that_writes_nothing_makes_a_fresh_step_stale(project, capsys):
    lazy(project)
    lock, receipt = project.paths.lock_file.read_bytes(), receipt_path(project.paths, "build-b").read_bytes()
    capsys.readouterr()
    assert project.run("build", "02-b#build-b", "--force") == 1
    out = capsys.readouterr().out
    assert "◐ build-b  unwritten" in out and f"did not write {B}" in out and "2 step(s): 1 unwritten, 1 unchanged" in out
    entry = project.status(*CHAIN).entry("build-b")
    assert (entry.status, entry.reason, entry.unwritten) == ("stale", f"the last run did not write {B}", [B])
    assert project.paths.lock_file.read_bytes() == lock
    assert receipt_path(project.paths, "build-b").read_bytes() == receipt
    assert project.run("build", *CHAIN) == 1  # still owed, and still not written
    (project.root / "skip").unlink()
    assert project.run("build", *CHAIN) == 0
    assert set(project.states(*CHAIN).values()) == {"fresh"}


def test_later_steps_do_not_run_on_the_old_file_and_read_affected(project, capsys):
    assert project.run("build", *CHAIN) == 0
    before = project.run_times()
    project.write("Code/b.sh", "echo 'nothing to write'\n")
    capsys.readouterr()
    assert project.run("build", "02-b#check-b") == 1
    out = capsys.readouterr().out
    assert "so the step reads stale and later steps do not run" in out and "1 unwritten, 1 unchanged, 1 skipped" in out
    assert project.run_times()["check-b"] == before["check-b"]
    project.run("status", *CHAIN)
    lines = {line.split()[1]: line for line in capsys.readouterr().out.splitlines() if "build-b" in line or "check-b" in line}
    assert "affected" in lines["check-b"] and "by build-b" in lines["check-b"]
    assert "stale" in lines["build-b"] and f"dependency Code/b.sh changed; the last run did not write {B}" in lines["build-b"]


@pytest.mark.parametrize("command", ["build", "status", "explain"])
def test_the_command_line_names_the_four_ways_out(project, capsys, command):
    lazy(project)
    project.run("build", "02-b#build-b", "--force")
    if command != "build":
        capsys.readouterr()
        project.run(command, "02-b#build-b")
    out = capsys.readouterr().out
    for way in ("Correct the script", "take the file off the step's `outs`", "superra repro accept", "may_skip: true"):
        assert out.count(way) == 1


@pytest.mark.parametrize("write", [
    "cat output/a.txt output/a.txt > output/b.txt",               # the same bytes again
    "cp -p saved.txt output/b.txt",                               # a copy that keeps the old date
    "python3 -c \"import shutil; shutil.copy2('saved.txt', 'output/b.txt')\"",
    "cp -p saved.txt new.txt; mv new.txt output/b.txt",           # another file under the same name
    "cp -p saved.txt new.txt; rm output/b.txt; ln new.txt output/b.txt",
    "ln -sf ../saved.txt output/b.txt",
], ids=["same-bytes", "cp-p", "copy2", "rename", "hard-link", "symlink"])
def test_writing_the_same_file_again_counts_as_written(project, write):
    assert project.run("build", *CHAIN) == 0
    copied = project.write("saved.txt", project.read("output/b.txt"))
    os.utime(copied, ns=(0, (project.root / "output/b.txt").stat().st_mtime_ns))
    project.write("Code/b.sh", write + "\n")
    for _ in range(2):  # the second run finds its own earlier copy
        assert project.run("build", "02-b", "--force") == 0
        assert project.states(*CHAIN)["build-b"] == "fresh"


def test_a_folder_is_written_when_one_of_its_files_is(tmp_path):
    project = Project(tmp_path / "gen")
    project.write("superRA/config.yaml", CONFIG)
    project.write("superRA/02-gen/task.md", TASK_GEN)
    project.write("Code/gen.sh", "mkdir -p output/parts/deep\necho a > output/parts/deep/a.txt\necho b > output/parts/b.txt\n")
    assert project.run("build", ".") == 0
    project.write("Code/gen.sh", "echo a > output/parts/deep/a.txt\n")
    assert project.run("build", ".") == 0 and project.states()["z-gen"] == "fresh"
    project.write("Code/gen.sh", "rm output/parts/b.txt\n")  # a deletion writes no file
    assert project.run("build", ".") == 1
    assert project.status().entry("z-gen").unwritten == ["${OUT}/parts"]
    project.write("Code/gen.sh", "rm -rf output/parts/*\n")  # an empty folder holds no old result
    assert project.run("build", ".") == 0 and project.states()["z-gen"] == "fresh"
    assert project.run("build", ".", "--force") == 0


def test_a_sidecar_written_again_does_not_stand_for_its_output(project):
    _use_a_sidecar(project)
    project.write("Code/a.sh", "mkdir -p output\n[ -e skip ] || echo hello > output/a.txt\ndate > output/a.txt.sha256\n")
    assert project.run("build", "01-a") == 0
    project.write("skip", "")
    assert project.run("build", "01-a", "--force") == 1
    assert project.status("01-a").entry("build-a").unwritten == [A]
    (project.root / "skip").unlink()
    assert project.run("build", "01-a") == 0 and project.states("01-a") == {"build-a": "fresh"}


def test_a_file_only_its_cleaner_rewrites_is_not_written(project):
    project.write("superRA/config.yaml", CONFIG + '  normalize:\n    "b.txt": "sh Code/clean.sh"\n')
    project.write("Code/clean.sh", 'echo cleaned > "$1"\n')
    lazy(project)
    assert project.run("build", "02-b#build-b", "--force") == 1
    assert project.status(*CHAIN).entry("build-b").unwritten == [B]


def test_a_first_run_over_an_old_file_is_stale_until_it_is_accepted(project, capsys):
    project.write("output/a.txt", "from an earlier version\n")
    project.write("Code/a.sh", "exit 0\n")
    assert project.run("build", "01-a") == 1
    assert "build-a" not in read_lock(project.paths.lock_file)
    entry = project.status("01-a").entry("build-a")
    assert (entry.status, entry.reason) == ("stale", f"the last run did not write {A}")
    capsys.readouterr()
    assert project.run("accept", "01-a", "--reason", "Checked by hand") == 0
    assert f"output {A} not written by the last run" in capsys.readouterr().out
    entry = project.status("01-a").entry("build-a")
    assert (entry.status, entry.unwritten, entry.acceptance["reason"]) == ("fresh", [], "Checked by hand")
    assert project.run("revoke", "01-a") == 0
    assert project.states("01-a") == {"build-a": "stale"}


def test_a_file_deleted_after_such_a_run_reads_missing(project, capsys):
    project.write("output/a.txt", "from an earlier version\n")
    a = project.read("Code/a.sh")
    project.write("Code/a.sh", "exit 0\n")
    assert project.run("build", "01-a") == 1
    (project.root / "output/a.txt").unlink()
    entry = project.status("01-a").entry("build-a")
    assert (entry.status, entry.reason, entry.unwritten) == ("missing", f"output {A} is missing", [])
    capsys.readouterr()
    project.run("status", "01-a")
    assert "⊘ build-a  missing" in capsys.readouterr().out
    assert project.run("accept", "01-a", "--reason", "x") == 1
    project.write("Code/a.sh", a)
    assert project.run("build", "01-a") == 0 and project.states("01-a") == {"build-a": "fresh"}


def test_an_output_missing_after_the_run_is_still_a_failure(project):
    project.write("Code/a.sh", "exit 0\n")
    assert project.run("build", "01-a") == 1
    assert project.states("01-a") == {"build-a": "failed"}


def test_a_failed_run_before_or_after_it_leaves_a_rerun_owed(project):
    lazy(project)
    b = project.read("Code/b.sh")
    project.write("Code/b.sh", "exit 3\n")
    assert project.run("build", *CHAIN) == 1
    project.write("Code/b.sh", "exit 0\n")
    assert project.run("build", *CHAIN) == 1
    assert project.status(*CHAIN).entry("build-b").unwritten == [B]
    project.write("Code/b.sh", b)
    assert project.run("build", "02-b#build-b", "--force") == 1  # the inputs of the saved build again
    project.write("Code/b.sh", "exit 3\n")
    assert project.run("build", *CHAIN) == 1
    project.write("Code/b.sh", b)
    assert project.states(*CHAIN)["build-b"] == "failed"  # restoring the script does not settle it
    (project.root / "skip").unlink()
    assert project.run("build", *CHAIN) == 0 and project.states(*CHAIN)["build-b"] == "fresh"


def test_a_stop_keeps_what_the_run_before_it_did_not_write(project):
    lazy(project)
    assert project.run("build", "02-b#build-b", "--force") == 1
    project.write("Code/b.sh", WAIT)
    process = start(project, *CHAIN)
    when((project.root / "started").exists, process)
    running = read_run_record(project.paths, "build-b")
    assert running["outcome"] == "running" and running["unwritten"] == [B]  # what a killed build would leave
    process.terminate()
    process.communicate(timeout=15)
    entry = project.status(*CHAIN).entry("build-b")
    assert entry.unwritten == [B] and entry.status == "stale"


def test_a_stop_after_the_same_bytes_were_written_keeps_it_too(project):
    lazy(project)
    assert project.run("build", "02-b#build-b", "--force") == 1
    record = read_run_record(project.paths, "build-b")
    write_run_record(project.paths, "build-b", {**record, "outcome": "stopped", "outputs_before": {
        B: HashCache().file_hash(project.root / "output/b.txt")}})
    entry = project.status(*CHAIN).entry("build-b")
    assert (entry.status, entry.reason) == ("stale", f"the last run that finished did not write {B}")


def test_parallel_steps_are_judged_each_on_its_own(tmp_path, capsys):
    project = Project(tmp_path / "many")
    project.write("superRA/config.yaml", CONFIG)
    steps = "".join(
        f"  - name: s{i}\n    cmd: '{'true' if i % 3 == 0 else f'echo {i} > output/{i}.txt'}'\n    outs: [output/{i}.txt]\n"
        f"  - name: t{i}\n    cmd: cp output/{i}.txt output/t{i}.txt\n    deps: [output/{i}.txt]\n    outs: [output/t{i}.txt]\n"
        for i in range(6))
    project.write("superRA/01-many/task.md", TASK_X.split("steps:")[0] + "steps:\n" + steps + "```\n")
    for i in range(6):
        project.write(f"output/{i}.txt", "old\n")
    assert project.run("build", ".", "-j", "4") == 1
    assert "12 step(s): 8 executed, 2 unwritten, 2 skipped" in capsys.readouterr().out
    assert project.states() == {**{f"s{i}": "stale" if i % 3 == 0 else "fresh" for i in range(6)},
                                **{f"t{i}": "missing" if i % 3 == 0 else "fresh" for i in range(6)}}


def test_restoring_the_files_of_the_saved_build_makes_the_step_current(project):
    assert project.run("build", *CHAIN) == 0
    b = project.read("Code/b.sh")
    project.write("Code/b.sh", "exit 0\n")
    assert project.run("build", *CHAIN) == 1
    project.write("Code/b.sh", b)
    assert project.states(*CHAIN) == {"build-a": "fresh", "build-b": "fresh", "check-b": "fresh"}


@pytest.mark.parametrize("forced, status", [("[ -e skip ] || cat output/a.txt output/a.txt > output/b.txt\n", "stale"),
                                            ("[ ! -e skip ] || exit 3\ncat output/a.txt output/a.txt > output/b.txt\n", "failed")],
                         ids=["unwritten", "failed"])
def test_undoing_an_edit_does_not_clear_what_a_repeated_run_showed(project, forced, status):
    project.write("Code/b.sh", forced)
    assert project.run("build", *CHAIN) == 0
    project.write("skip", "")
    assert project.run("build", "02-b#build-b", "--force") == 1 and project.states(*CHAIN)["build-b"] == status
    for text in ("exit 0\n", "echo again\n"):  # runs on other inputs that write nothing either
        project.write("Code/b.sh", text)
        assert project.run("build", "02-b#build-b") == 1
    project.write("Code/b.sh", forced)
    entry = project.status(*CHAIN).entry("build-b")
    assert (entry.status, entry.unwritten) == ("stale", [B])
    (project.root / "skip").unlink()
    assert project.run("build", *CHAIN) == 0 and project.states(*CHAIN)["build-b"] == "fresh"


@pytest.mark.parametrize("dep", ["data/*.csv", "data"])
def test_a_new_producer_of_an_input_does_not_clear_what_a_repeated_run_showed(project, dep):
    a = "      - Code/a.sh\n"
    project.write("superRA/01-a/task.md", TASK_A.replace(a, f'{a}      - "{dep}"\n'))
    project.write("Code/a.sh", "[ -e skip ] || cat data/*.csv > output/a.txt\n")
    project.write("data/x.csv", "x\n")
    assert project.run("build", "01-a") == 0
    project.write("superRA/03-u/task.md", TASK_X.replace("build-x", "make-x").replace("sh Code/x.sh", "echo x > data/x.csv")
                  .replace("${OUT}/x.txt", "data/x.csv").replace("    deps:\n      - Code/x.sh\n", ""))
    assert project.run("build", "03-u") == 0 and project.states("01-a")["build-a"] == "fresh"
    project.write("skip", "")
    assert project.run("build", "01-a#build-a", "--force") == 1
    entry = project.status("01-a").entry("build-a")
    assert (entry.status, entry.unwritten) == ("stale", [A])


def test_a_later_successful_build_from_another_computer_settles_it(project):
    """The run record is local. The lock a merge brings in names a build that did write the file."""
    lazy(project)
    project.run("build", "02-b#build-b", "--force")
    assert project.states(*CHAIN)["build-b"] == "stale"
    record = read_run_record(project.paths, "build-b")
    write_run_record(project.paths, "build-b", {**record, "lock": "the digest of the entry it replaced"})
    assert project.states(*CHAIN)["build-b"] == "fresh"


def test_an_exempt_output_may_be_left_as_it_is(project):
    lazy(project)
    signature = spec_hash(project.graph().by_name["build-b"])
    allow_skip(project)
    assert spec_hash(project.graph().by_name["build-b"]) == signature
    assert project.states(*CHAIN)["build-b"] == "fresh"  # adding it
    assert project.run("build", "02-b#build-b", "--force") == 0
    project.write("superRA/02-b/task.md", TASK_B)
    assert project.states(*CHAIN)["build-b"] == "fresh"  # and removing it
    assert project.run("build", "02-b#build-b", "--force") == 1
    allow_skip(project)
    assert project.states(*CHAIN)["build-b"] == "fresh"  # it also settles a run that came before it


def test_an_exemption_is_true_or_false(project):
    allow_skip(project, value="maybe")
    assert any("'may_skip' of ${OUT}/b.txt must be true or false" in f.message for f in project.graph().findings)


def test_an_exempt_output_beside_a_required_one(project):
    project.write("superRA/02-b/task.md", TASK_B.replace(
        f'    outs:\n      - "{B}"\n', f'    outs:\n      - path: "{B}"\n        may_skip: true\n      - "${{OUT}}/c.txt"\n'))
    project.write("Code/b.sh", "[ -e output/b.txt ] || echo b > output/b.txt\n[ -e skip ] || echo c > output/c.txt\n")
    assert project.run("build", *CHAIN) == 0
    project.write("skip", "")
    assert project.run("build", "02-b#build-b", "--force") == 1
    assert project.status(*CHAIN).entry("build-b").unwritten == ["${OUT}/c.txt"]


def test_acceptance_ends_with_the_next_change(project):
    lazy(project)
    project.run("build", "02-b#build-b", "--force")
    accept(project.graph(), project.paths, ["02-b#build-b"], "The file is right", {})
    assert project.states(*CHAIN)["build-b"] == "fresh"
    assert json.loads((project.paths.acceptance_dir / "build-b.json").read_text())["basis"] == "reviewed"
    project.write("output/b.txt", "edited\n")
    assert project.states(*CHAIN)["build-b"] == "stale"


def test_a_record_from_before_this_rule_keeps_its_state(project):
    assert project.run("build", *CHAIN) == 0
    for name in ("build-a", "build-b", "check-b"):
        assert not {"unwritten", "owed", "lock"} & read_run_record(project.paths, name).keys()
    assert set(project.states(*CHAIN).values()) == {"fresh"}
