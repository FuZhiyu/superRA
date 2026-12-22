"""Commands take in the targets' producer chain, block steps that need a download, and report online-only data.

Fixtures run real shell steps; `run_times` shows which commands executed.
"""
from __future__ import annotations

import json
import re

import pytest

from _repro_state import DOWNLOAD_NOTES, OUTPUT_CAP, compute_status, read_run_record, write_run_record
from _task_snapshot import frontier_rows
from test_repro_online import Offline, _clear_cache
from test_repro_runner import CHAIN, CONFIG, Project, dir_project, project  # noqa: F401

SOURCES = """\
---
title: "Sources"
status: not-started
depends_on: []
---

## Objective

Three producers.

## Reproduction

```yaml
steps:
  - name: p-fresh
    cmd: sh Code/fresh.sh
    deps:
      - Code/fresh.sh
    outs:
      - output/fresh.txt
  - name: p-stale
    cmd: sh Code/stale.sh
    deps:
      - Code/stale.sh
    outs:
      - output/stale.txt
  - name: p-unv
    cmd: sh Code/unv.sh
    deps:
      - Code/unv.sh
    outs:
      - output/unv.txt
```
"""

USE = """\
---
title: "Use"
status: not-started
depends_on: []
---

## Objective

Combine them with an external input.

## Reproduction

```yaml
steps:
  - name: use
    cmd: sh Code/use.sh
    deps:
      - Code/use.sh
      - Data/ext.csv
      - output/fresh.txt
      - output/stale.txt
      - output/unv.txt
    outs:
      - output/use.txt
```
"""


@pytest.fixture
def fan(tmp_path, monkeypatch):
    """Three producers feeding one consumer, built once, with online-only state simulated."""
    proj = Project(tmp_path / "fan")
    proj.write("superRA/config.yaml", CONFIG)
    proj.write("superRA/01-src/task.md", SOURCES)
    proj.write("superRA/02-use/task.md", USE)
    proj.write("Data/ext.csv", "x,1\n")
    for name in ("fresh", "stale", "unv"):
        proj.write(f"Code/{name}.sh", f"mkdir -p output\necho {name} > output/{name}.txt\n")
    proj.write("Code/use.sh", "cat Data/ext.csv output/*.txt > output/use.txt.tmp\nmv output/use.txt.tmp output/use.txt\n")
    assert proj.run("build", "02-use") == 0
    proj.offline = Offline(monkeypatch, proj.root)
    return proj


def _changed(before: dict, after: dict) -> set[str]:
    return {name for name in after if before.get(name) != after[name]}


def _make_p_unv_unverified(fan) -> None:
    fan.offline.evict("Code/unv.sh")
    _clear_cache(fan)


def test_a_default_build_reruns_a_stale_producer_and_skips_fresh_and_unverified_ones(fan, capsys):
    _make_p_unv_unverified(fan)
    fan.write("Code/stale.sh", "mkdir -p output\necho stale2 > output/stale.txt\n")
    before = fan.run_times()
    capsys.readouterr()
    assert fan.run("build", "02-use") == 0
    assert _changed(before, fan.run_times()) == {"p-stale", "use"}
    out = capsys.readouterr().out
    assert re.search(r"Also building 1 producer\(s\) the targets read:\n  p-stale  \d+\.\ds\n", out)
    assert "p-fresh" not in out  # fresh steps are only counted
    assert "Execution scope: 4 step(s): 1 fresh; 2 stale (1 via upstream): p-stale, use; 1 unverified: p-unv" in out
    assert "4 step(s): 2 executed, 1 unchanged, 1 unverified" in out


def test_force_reruns_the_targets_only(fan, capsys):
    fan.write("Code/stale.sh", "mkdir -p output\necho stale2 > output/stale.txt\n")
    before = fan.run_times()
    assert fan.run("build", "02-use", "--force") == 0
    assert _changed(before, fan.run_times()) == {"p-stale", "use"}  # p-fresh untouched
    before = fan.run_times()
    capsys.readouterr()
    assert fan.run("build", "02-use", "--force") == 0
    assert _changed(before, fan.run_times()) == {"use"}
    assert "Execution scope: 4 step(s): 3 fresh; 1 forced: use" in capsys.readouterr().out


def test_the_scope_line_names_failed_and_interrupted_steps_and_prints_on_a_dry_run(fan, capsys):
    fan.write("Code/stale.sh", "exit 1\n")
    assert fan.run("build", "02-use") == 1
    write_run_record(fan.paths, "p-fresh", {"outcome": "running", "pid": 0})  # an interrupted run
    capsys.readouterr()
    assert fan.run("build", "02-use", "--dry-run") == 0
    assert ("Execution scope: 4 step(s): 1 fresh; 1 stale (1 via upstream): use; 2 failed: p-fresh, p-stale"
            in capsys.readouterr().out)


@pytest.mark.parametrize("loss", ["online-only", "absent"])
def test_a_step_that_must_read_a_file_not_on_disk_is_blocked_and_the_rest_builds(fan, capsys, loss):
    fan.write("Code/stale.sh", "mkdir -p output\necho stale2 > output/stale.txt\n")
    fan.write("Code/use.sh", fan.read("Code/use.sh") + "# edited\n")
    if loss == "online-only":
        fan.offline.evict("Data/ext.csv")
    else:
        (fan.root / "Data/ext.csv").unlink()
    before = fan.run_times()
    capsys.readouterr()
    assert fan.run("build", "02-use") == 1
    assert _changed(before, fan.run_times()) == {"p-stale"}  # the stale producer reads none of them
    out = capsys.readouterr().out
    assert "⊘ 1 step(s) cannot run here: 1 file(s) they read are not on this machine." in out
    line = (r"Data/ext.csv\s+4 B\s+online-only here" if loss == "online-only"
            else r"Data/ext.csv\s+-\s+not on disk, and no step produces it")
    assert re.search(line + r"  \(read by use\)", out)
    assert (DOWNLOAD_NOTES in out) == (loss == "online-only")
    assert "use  blocked" not in out  # the list above already names it
    assert out.strip().endswith("4 step(s): 1 executed, 2 unchanged, 1 blocked")
    assert read_run_record(fan.paths, "use")["outcome"] == "success"  # no failed run recorded


def _block_p_unv(fan) -> None:
    """p-unv must rerun, since its script's size changed, and cannot: the script is online-only."""
    fan.write("Code/unv.sh", "mkdir -p output\necho unverified > output/unv.txt\n")
    fan.offline.evict("Code/unv.sh")
    _clear_cache(fan)


def test_steps_below_a_blocked_step_build_on_its_existing_outputs(fan, capsys):
    _block_p_unv(fan)
    fan.write("Code/use.sh", fan.read("Code/use.sh") + "# edited\n")
    before = fan.run_times()
    capsys.readouterr()
    assert fan.run("build", "02-use") == 1
    assert _changed(before, fan.run_times()) == {"use"}
    out = capsys.readouterr().out
    assert re.search(r"⊘ 1 step\(s\) cannot run here: 1 file\(s\) they read are not on this machine\. .*\n\s+Code/unv.sh\s+\S+ B\s+online-only here  \(read by p-unv\)", out)
    assert out.strip().endswith("4 step(s): 1 executed, 2 unchanged, 1 blocked")
    report = compute_status(fan.graph(), fan.paths, targets=["02-use"], upstream=True)
    use = report.entry("use")
    assert (use.status, use.local_status, use.origin) == ("stale", "fresh", "p-unv")

    before = fan.run_times()  # stale only through the blocked producer: nothing to rerun
    assert fan.run("build", "02-use") == 1
    assert fan.run_times() == before


def test_a_blocked_step_whose_last_run_failed_skips_the_steps_below_it(fan, capsys):
    fan.write("Code/unv.sh", "exit 1\n")
    assert fan.run("build", "02-use") == 1
    fan.write("Code/use.sh", fan.read("Code/use.sh") + "# edited\n")
    fan.offline.evict("Code/unv.sh")
    before = fan.run_times()
    capsys.readouterr()
    assert fan.run("build", "02-use") == 1
    assert fan.run_times() == before
    out = capsys.readouterr().out
    assert "not on this machine. Their last run failed, so the steps that read their outputs are skipped." in out
    assert "✗ p-unv  failed\n  its last run failed and it cannot rerun here" in out
    assert out.strip().endswith("4 step(s): 2 unchanged, 1 failed, 1 skipped")


def test_a_dry_run_never_costs_a_step_whose_input_no_running_step_writes(fan, capsys):
    """`use` sits below a producer that would run and a blocked one whose output is gone."""
    _block_p_unv(fan)
    (fan.root / "output/unv.txt").unlink()
    fan.write("Code/stale.sh", "mkdir -p output\necho stale2 > output/stale.txt\n")
    capsys.readouterr()
    assert fan.run("build", "02-use", "--dry-run") == 1
    out = capsys.readouterr().out
    assert re.search(r"⊘ use  blocked\n  1 input\(s\) not on this machine:\n\s+output/unv.txt\s+-\s+missing\n", out)
    assert re.search(r"Would execute 1 step\(s\):\n  p-stale  ", out)
    before = fan.run_times()
    assert fan.run("build", "02-use") == 1  # the real build agrees
    assert _changed(before, fan.run_times()) == {"p-stale"}


def test_a_dry_run_blocks_a_step_below_a_blocked_producer_whose_output_is_online_only(fan, capsys):
    (fan.root / "Code/unv.sh").unlink()  # forced, p-unv cannot run without its script
    fan.offline.evict("output/unv.txt")
    capsys.readouterr()
    assert fan.run("build", ".", "--force", "--dry-run", "-j", "2") == 1
    out = capsys.readouterr().out
    assert re.search(r"⊘ use  blocked\n  1 input\(s\) not on this machine:\n\s+output/unv.txt\s+\S+ B\s+online-only here\n", out)
    assert re.search(r"Would execute 2 step\(s\):\n  p-fresh  \S+\n  p-stale  ", out)


REPORT = """\
---
title: "Report"
status: not-started
depends_on: []
---

## Objective

Read the combined file.

## Reproduction

```yaml
steps:
  - name: report
    cmd: cat output/use.txt > output/report.txt
    deps:
      - output/use.txt
    outs:
      - output/report.txt
```
"""


def test_a_dry_run_skips_the_readers_of_a_step_that_failed_and_cannot_rerun(fan, capsys):
    """`use` wrote its output and failed; below a runnable producer it still cannot start, so `report` is skipped."""
    fan.write("superRA/03-report/task.md", REPORT)
    assert fan.run("build", ".") == 0
    fan.write("Code/use.sh", "cat Data/ext.csv output/fresh.txt output/stale.txt output/unv.txt > output/use.txt\nexit 9\n")
    assert fan.run("build", ".") == 1
    (fan.root / "Code/unv.sh").unlink()
    fan.offline.evict("output/unv.txt")
    capsys.readouterr()
    assert fan.run("build", ".", "--force", "--dry-run", "-j", "2") == 1
    out = capsys.readouterr().out
    assert "✗ use  cannot run\n  its last run failed and it cannot rerun here" in out
    assert "✗ report  cannot run\n  ancestor use did not complete" in out
    assert re.search(r"Would execute 2 step\(s\):\n  p-fresh  \S+\n  p-stale  ", out)


GLOB_SOURCE = """\
---
title: "Parts"
status: not-started
depends_on: []
---

## Objective

Write a part.

## Reproduction

```yaml
steps:
  - name: part
    cmd: mkdir -p output/parts && echo a > output/parts/a.csv
    outs:
      - output/parts/a.csv
```
"""

GLOB_READERS = """\
---
title: "Readers"
status: not-started
depends_on: []
---

## Objective

Read the parts by glob and by folder.

## Reproduction

```yaml
steps:
  - name: by-glob
    cmd: cat output/parts/*.csv > output/glob.txt
    deps:
      - output/parts/*.csv
    outs:
      - output/glob.txt
  - name: by-folder
    cmd: cat output/parts/a.csv > output/folder.txt
    deps:
      - output/parts
    outs:
      - output/folder.txt
```
"""


def test_a_dry_run_on_a_clean_checkout_costs_readers_of_a_generated_glob_or_folder(tmp_path, capsys):
    proj = Project(tmp_path / "globs")
    proj.write("superRA/config.yaml", CONFIG)
    proj.write("superRA/01-parts/task.md", GLOB_SOURCE)
    proj.write("superRA/02-readers/task.md", GLOB_READERS)
    # The status payload names each input not on this machine with the steps that write it, however it is spelled.
    waits = {e.step.name: e.unavailable for e in proj.status(".").entries}
    assert waits["part"] == []
    assert {(row["node"], tuple(row["producers"])) for row in waits["by-glob"]} == {
        ("output/parts/*.csv", ("part",)), ("output/parts/a.csv", ("part",))}
    assert {tuple(row["producers"]) for row in waits["by-folder"]} == {("part",)}
    capsys.readouterr()
    assert proj.run("build", ".", "--dry-run") == 0
    assert "Would execute 3 step(s):" in capsys.readouterr().out
    assert proj.run("build", ".") == 0
    assert all(e.unavailable == [] for e in proj.status(".").entries)


def test_status_names_a_file_missing_inside_a_directory_out_with_its_producer(dir_project):
    """`a-use` reads one file of the folder `z-gen` writes; the folder is there, that file is not."""
    assert dir_project.run("build", ".") == 0
    (dir_project.root / "output/parts/a.txt").unlink()
    [row] = dir_project.status(".").entry("a-use").unavailable
    assert (row["why"], row["producers"]) == ("missing", ["z-gen"])
    assert dir_project.status(".").entry("z-gen").unavailable == []


def test_a_dry_run_waits_for_every_producer_before_costing_a_step(fan, capsys):
    """With `-j`, a runnable producer can settle before the blocked one whose last run failed."""
    fan.write("Code/unv.sh", "exit 1\n")
    assert fan.run("build", "02-use") == 1
    fan.write("Code/stale.sh", "mkdir -p output\necho stale2 > output/stale.txt\n")
    fan.offline.evict("Code/unv.sh")
    capsys.readouterr()
    assert fan.run("build", "02-use", "--dry-run", "-j", "3") == 1
    out = capsys.readouterr().out
    assert "✗ use  cannot run\n  ancestor p-unv did not complete" in out
    assert re.search(r"Would execute 1 step\(s\):\n  p-stale  ", out)


def test_a_dry_run_costs_the_steps_that_run_then_lists_the_blocked_files_and_exits_1(fan, capsys):
    fan.write("Code/stale.sh", "mkdir -p output\necho stale2 > output/stale.txt\n")
    fan.write("Code/use.sh", fan.read("Code/use.sh") + "# edited\n")
    (fan.root / "Data/ext.csv").unlink()
    before = fan.run_times()
    capsys.readouterr()
    assert fan.run("build", "02-use", "--dry-run") == 1
    assert fan.run_times() == before
    out = capsys.readouterr().out
    assert re.search(r"Would execute 1 step\(s\):\n  p-stale  \d+\.\ds\n"
                     r"Last recorded cost: .*\n.*\n"
                     r"⊘ 1 step\(s\) cannot run here: 1 file\(s\) they read are not on this machine\. .*\n"
                     r"\s+Data/ext.csv\s+-\s+not on disk, and no step produces it  \(read by use\)$", out.strip())
    assert "✗" not in out


def test_steps_that_did_not_run_are_only_counted(fan, capsys):
    capsys.readouterr()
    assert fan.run("build", "02-use") == 0
    out = capsys.readouterr().out
    assert "unchanged" not in out.replace("4 step(s): 4 unchanged", "")
    assert out.strip().endswith("4 step(s): 4 unchanged")


def test_a_step_stale_only_after_its_producer_ran_is_blocked_at_its_start(fan, capsys):
    fan.offline.evict("Data/ext.csv")  # cached: `use` still reads fresh, so the gate does not list it
    fan.write("Code/stale.sh", "mkdir -p output\necho stale2 > output/stale.txt\n")
    before = fan.run_times()
    capsys.readouterr()
    assert fan.run("build", "02-use") == 1  # Offline fails the test if anything opens Data/ext.csv
    assert _changed(before, fan.run_times()) == {"p-stale"}
    out = capsys.readouterr().out
    assert re.search(r"⊘ use  blocked\n  1 input\(s\) not on this machine:\n"
                     r"  \s+Data/ext.csv\s+4 B\s+online-only here\n  " + re.escape(DOWNLOAD_NOTES), out)
    assert read_run_record(fan.paths, "use")["outcome"] == "success"  # no failed run recorded


def test_accept_names_the_stale_producer_and_the_next_status_exits_3(fan, capsys):
    fan.write("Code/stale.sh", "mkdir -p output\necho stale2 > output/stale.txt\n")
    fan.write("Code/use.sh", fan.read("Code/use.sh") + "# comment only\n")
    capsys.readouterr()
    assert fan.run("accept", "02-use", "--reason", "reviewed", "--dry-run", "--json") == 0
    assert json.loads(capsys.readouterr().out)["behind"] == [{"name": "p-stale", "task": "01-src", "status": "stale"}]
    assert fan.run("accept", "02-use", "--reason", "reviewed") == 0
    out = capsys.readouterr().out
    assert "Accepted 1 step(s)" in out
    assert ("1 producer(s) behind the accepted step(s) are not fresh; the accepted step(s) read stale "
            "until they are built or accepted:\n  p-stale (stale)") in out
    assert fan.run("status", "02-use") == 3


def test_an_accepted_consumer_reruns_only_when_its_rebuilt_producer_changes_bytes(fan):
    fan.write("Code/use.sh", fan.read("Code/use.sh") + "# comment only\n")
    assert fan.run("accept", "02-use", "--reason", "reviewed") == 0
    fan.write("Code/stale.sh", fan.read("Code/stale.sh") + "# comment only\n")
    before = fan.run_times()
    assert fan.run("build", "02-use") == 0
    assert _changed(before, fan.run_times()) == {"p-stale"}  # identical bytes: the acceptance stands
    fan.write("Code/stale.sh", "mkdir -p output\necho stale2 > output/stale.txt\n")
    before = fan.run_times()
    assert fan.run("build", "02-use") == 0
    assert _changed(before, fan.run_times()) == {"p-stale", "use"}


def test_the_frontier_flags_a_stale_producer_but_not_an_unverified_one(project, monkeypatch):
    assert project.run("build", *CHAIN) == 0
    project.write("Code/a.sh", project.read("Code/a.sh").replace("hello", "HELLO"))  # same size
    rows = {row["path"]: row for row in frontier_rows(project.graph(), project.task_root)}
    assert [(i["producer"], i["state"], i["build"]) for i in rows["02-b"]["inputs"]] == [
        ("01-a#build-a", "stale", "superra repro build 02-b")]
    Offline(monkeypatch, project.root).evict("Code/a.sh")
    _clear_cache(project)
    assert project.status("01-a").entry("build-a").status == "unverified"
    rows = {row["path"]: row for row in frontier_rows(project.graph(), project.task_root)}
    assert rows["02-b"]["inputs"] == []


def test_upstream_behaves_exactly_like_the_default(fan, capsys):
    fan.write("Code/stale.sh", "mkdir -p output\necho stale2 > output/stale.txt\n")
    outputs = {}
    for flags in ((), ("--upstream",)):
        capsys.readouterr()
        codes = [fan.run("status", "02-use", *flags), fan.run("status", "02-use", "--json", *flags),
                 fan.run("build", "02-use", "--dry-run", *flags)]
        outputs[flags] = codes, capsys.readouterr().out
    assert outputs[()] == outputs[("--upstream",)]
    assert outputs[()][0] == [3, 3, 0]
    assert fan.run("status", "02-use", "--only", "--upstream") == 2  # contradictory


def test_status_reports_unverified_producers_on_one_line_with_size_and_boundary(project, monkeypatch, capsys):
    assert project.run("build", *CHAIN) == 0
    Offline(monkeypatch, project.root).evict("Code/a.sh")
    _clear_cache(project)
    size = (project.root / "Code/a.sh").stat().st_size
    capsys.readouterr()
    assert project.run("status", "02-b#check-b") == 0
    out = capsys.readouterr().out
    assert "2 producer(s) behind them: 1 fresh, 1 unverified" in out
    assert f"○ 1 producer(s) unverified, {size} B online-only here; tracing stops at build-a" in out
    assert re.search(rf"Files this machine cannot check \(1\):\n\s+Code/a.sh\s+{size} B\s+online-only here\n"
                     + re.escape(DOWNLOAD_NOTES), out)
    assert project.run("status", "02-b#check-b", "--json") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert [p["name"] for p in payload["producers"]] == ["build-a", "build-b"]


def test_unverified_producers_without_a_known_size_say_so(project, monkeypatch, capsys):
    assert project.run("build", *CHAIN) == 0
    Offline(monkeypatch, project.root).placeholder("Code/a.sh")
    _clear_cache(project)
    capsys.readouterr()
    assert project.run("status", "02-b#check-b") == 0
    assert ("○ 1 producer(s) unverified, 1 online-only file(s) of unknown size here; tracing stops at build-a"
            in capsys.readouterr().out)


# ---------------------------------------------------------------------------
# Output stays bounded on a chain longer than the cap
# ---------------------------------------------------------------------------

def _long_chain(tmp_path, length: int) -> Project:
    """s01 → … → s<length>: the last step in its own task, the rest in 01-chain."""
    steps = ["  - name: s01\n    cmd: sh Code/seed.sh\n    deps:\n      - Code/seed.sh\n"
             "    outs:\n      - output/s01.txt\n"]
    for i in range(2, length):
        steps.append(f"  - name: s{i:02}\n    cmd: cp output/s{i - 1:02}.txt output/s{i:02}.txt\n"
                     f"    deps:\n      - output/s{i - 1:02}.txt\n    outs:\n      - output/s{i:02}.txt\n")
    head = '---\ntitle: "{t}"\nstatus: not-started\ndepends_on: []\n---\n\n## Objective\n\n{t}.\n\n## Reproduction\n\n```yaml\nsteps:\n'
    proj = Project(tmp_path / "long")
    proj.write("superRA/config.yaml", CONFIG)
    proj.write("superRA/01-chain/task.md", head.format(t="Chain") + "".join(steps) + "```\n")
    proj.write("superRA/02-end/task.md", head.format(t="End") + (
        f"  - name: s{length:02}\n    cmd: cp output/s{length - 1:02}.txt output/s{length:02}.txt\n"
        f"    deps:\n      - output/s{length - 1:02}.txt\n    outs:\n      - output/s{length:02}.txt\n```\n"))
    proj.write("Code/seed.sh", "mkdir -p output\necho seed > output/s01.txt\n")
    return proj


def test_default_status_and_build_output_stays_within_the_cap(tmp_path, capsys):
    length = OUTPUT_CAP + 5
    chain = _long_chain(tmp_path, length)
    assert chain.run("build", "02-end") == 0
    out = capsys.readouterr().out
    scope = next(line for line in out.splitlines() if line.startswith("Execution scope:"))
    assert scope.startswith(f"Execution scope: {length} step(s): {length} missing: s01, ")
    assert scope.endswith(f"and {length - OUTPUT_CAP} more (`superra repro status 02-end --json` lists them)")
    preview = out.split("Also building")[1].split("✓")[0].strip().splitlines()
    assert preview[0] == f"{length - 1} producer(s) the targets read:"
    assert len(preview) == OUTPUT_CAP + 2
    assert preview[-1] == (f"  … and {length - 1 - OUTPUT_CAP} more producer(s); "
                           "`superra repro build 02-end --dry-run` lists them")

    chain.write("Code/seed.sh", "mkdir -p output\necho changed > output/s01.txt\n")
    assert chain.run("status", "02-end") == 3
    text = capsys.readouterr().out
    assert len(text.strip().splitlines()) <= OUTPUT_CAP + 7  # + the stale-rule decision lines
    assert f"{length - 1} producer(s) behind them: {length - 1} stale" in text
    assert re.search(r"~ s01\s+stale\s+dependency Code/seed.sh changed", text)  # where staleness starts, first
    assert (f"  … and {length - 1 - OUTPUT_CAP} more producer(s) not fresh; "
            "`superra repro status 02-end --json` lists them") in text

    assert chain.run("status", "02-end", "--json") == 3
    payload = json.loads(capsys.readouterr().out)
    assert [s["name"] for s in payload["steps"]] == [f"s{length:02}"]
    assert len(payload["producers"]) == length - 1
    assert {(p["status"], p["local_status"]) for p in payload["producers"]} == {("stale", "stale"), ("stale", "fresh")}
    assert payload["ok"] is False
    assert payload["summary"]["total"] == 1 and payload["summary"]["stale"] == 1
    assert payload["summary"]["producers"]["total"] == length - 1

    capsys.readouterr()
    assert chain.run("build", "02-end") == 0  # only s01 reruns; identical copies downstream rerun as inputs change
    out = capsys.readouterr().out
    assert "Also building 1 producer(s)" in out
    assert f"Execution scope: {length} step(s): {length} stale ({length - 1} via upstream): s01, " in out


def test_report_lookups_reuse_one_index_and_keep_the_first_match(project):
    from dataclasses import replace

    class Counted(list):
        scans = 0

        def __iter__(self):
            self.scans += 1
            return super().__iter__()

    report = compute_status(project.graph(), project.paths, targets=["02-b"], upstream=True)
    first = report.entries[0]
    assert report.entry(first.step.name) is first
    entries = Counted([*report.entries, replace(first)])
    other = replace(report, entries=entries)
    for name in report.by_name:
        assert other.entry(name) is report.entry(name)
    assert other.entry("absent") is None
    assert entries.scans == 1
