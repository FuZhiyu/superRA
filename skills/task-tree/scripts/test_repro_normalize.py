"""Tests for output cleaners and the fixed build date (_repro_normalize.py, `repro normalize`)."""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

import _repro_normalize
from _repro_normalize import SOURCE_DATE_EPOCH
from test_repro_runner import CONFIG, Project

needs_uv = pytest.mark.skipif(shutil.which("uv") is None, reason="the PDF cleaner runs through uv")

# A valid one-page PDF whose creation date and trailer ID change on every run,
# as a plotting library's would; a second argument becomes its XMP packet.
MKPDF = """\
import sys, time
stamp = str(time.time_ns()).encode()
content = b"0 0 m 100 100 l S"
xmp = sys.argv[2].encode() if len(sys.argv) > 2 else None
objs = [b"<< /Type /Catalog /Pages 2 0 R%s >>" % (b" /Metadata 6 0 R" if xmp else b""),
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 100 100] /Contents 4 0 R >>",
        b"<< /Length %d >>\\nstream\\n%s\\nendstream" % (len(content), content),
        b"<< /Title (Fig) /CreationDate (D:%s) /Producer (mkpdf) >>" % stamp[:14]]
if xmp:
    objs.append(b"<< /Type /Metadata /Subtype /XML /Length %d >>\\nstream\\n%s\\nendstream" % (len(xmp), xmp))
out, offsets = b"%PDF-1.4\\n", []
for i, obj in enumerate(objs, 1):
    offsets.append(len(out))
    out += b"%d 0 obj\\n" % i + obj + b"\\nendobj\\n"
xref = len(out)
out += b"xref\\n0 %d\\n0000000000 65535 f \\n" % (len(objs) + 1)
out += b"".join(b"%010d 00000 n \\n" % o for o in offsets)
out += (b"trailer\\n<< /Size %d /Root 1 0 R /Info 5 0 R /ID [<%s><%s>] >>\\nstartxref\\n%d\\n%%%%EOF\\n"
        % (len(objs) + 1, stamp.hex().encode()[:32], stamp.hex().encode()[:32], xref))
open(sys.argv[1], "wb").write(out)
"""


def task(name: str, steps: str) -> str:
    return f"""\
---
title: "{name}"
status: not-started
depends_on: []
---

## Objective

{name}.

## Reproduction

```yaml
steps:
{steps}
```
"""


FIG = task("Fig", f"""\
  - name: make-fig
    cmd: mkdir -p output && {sys.executable} Code/mkpdf.py output/fig.pdf && date +%N > output/stamp.txt
    deps:
      - Code/mkpdf.py
    outs:
      - "${{OUT}}/fig.pdf"
      - "${{OUT}}/stamp.txt\"""")

USE = task("Use", """\
  - name: use-fig
    cmd: cat output/fig.pdf output/stamp.txt > output/use.bin
    deps:
      - "${OUT}/fig.pdf"
      - "${OUT}/stamp.txt"
    outs:
      - "${OUT}/use.bin\"""")

STRIP_DIGITS = '"*.txt": "tr -d 0-9 < {path} > {path}.tmp && mv {path}.tmp {path}"'


def configure(proj: Project, *normalize: str) -> None:
    proj.write("superRA/config.yaml", CONFIG + ("  normalize:\n" + "".join(f"    {n}\n" for n in normalize)
                                                if normalize else ""))


@pytest.fixture
def fig_project(tmp_path) -> Project:
    proj = Project(tmp_path / "figproj")
    configure(proj, STRIP_DIGITS)
    proj.write("superRA/01-fig/task.md", FIG)
    proj.write("superRA/02-use/task.md", USE)
    proj.write("Code/mkpdf.py", MKPDF)
    return proj


def fig_bytes(proj: Project) -> bytes:
    return (proj.root / "output" / "fig.pdf").read_bytes()


@needs_uv
def test_a_rerun_that_changes_nothing_visible_reproduces_its_bytes(fig_project):
    assert fig_project.run("build", ".") == 0
    first = fig_bytes(fig_project)
    assert b"mkpdf" not in first and b"CreationDate" not in first and b"/Title" in first
    before = fig_project.run_times()

    assert fig_project.run("build", "01-fig", "--force") == 0
    assert fig_bytes(fig_project) == first
    after = fig_project.run_times()
    assert after["make-fig"] != before["make-fig"]
    assert after["use-fig"] == before["use-fig"]
    assert fig_project.states(".") == {"make-fig": "fresh", "use-fig": "fresh"}


@needs_uv
def test_cleaning_a_direct_run_returns_its_step_to_fresh(fig_project):
    fig_project.run("build", ".")
    subprocess.run([sys.executable, "Code/mkpdf.py", "output/fig.pdf"], cwd=fig_project.root, check=True)
    assert fig_project.states(".")["make-fig"] == "stale"

    assert fig_project.run("normalize", str(fig_project.root / "output" / "fig.pdf")) == 0
    assert fig_project.states(".") == {"make-fig": "fresh", "use-fig": "fresh"}


@needs_uv
def test_normalize_by_target_cleans_the_steps_declared_outputs(fig_project, capsys):
    fig_project.run("build", ".")
    subprocess.run([sys.executable, "Code/mkpdf.py", "output/fig.pdf"], cwd=fig_project.root, check=True)
    capsys.readouterr()
    assert fig_project.run("normalize", "01-fig", "--json") == 0
    result = json.loads(capsys.readouterr().out)
    assert result["changed"] == ["${OUT}/fig.pdf"]
    assert result["unchanged"] == ["${OUT}/stamp.txt"]


def test_off_leaves_pdfs_as_written(fig_project):
    configure(fig_project, '"*.pdf": off')
    assert fig_project.run("build", "01-fig") == 0
    assert b"CreationDate" in fig_bytes(fig_project)


def test_star_off_turns_every_cleaner_off(fig_project):
    configure(fig_project, '"*": off', STRIP_DIGITS)
    assert fig_project.run("build", "01-fig") == 0
    assert b"CreationDate" in fig_bytes(fig_project)
    assert any(c.isdigit() for c in fig_project.read("output/stamp.txt"))


def test_a_project_command_cleans_matching_outputs(fig_project):
    configure(fig_project, '"*.pdf": off', STRIP_DIGITS)
    fig_project.run("build", ".")
    assert fig_project.read("output/stamp.txt") == "\n"
    before = fig_project.run_times()
    fig_project.run("build", "01-fig", "--force")
    assert fig_project.run_times()["use-fig"] == before["use-fig"]


def test_a_failing_project_command_fails_the_step(fig_project, capsys):
    configure(fig_project, '"*.pdf": off', '"stamp.txt": "test -z"')
    assert fig_project.run("build", "01-fig") == 1
    out = capsys.readouterr().out
    assert "exited 1 on ${OUT}/stamp.txt" in out
    assert fig_project.states("01-fig")["make-fig"] != "fresh"


def test_cleaners_reach_files_inside_a_directory_output(tmp_path):
    proj = Project(tmp_path / "dirproj")
    configure(proj, '"*.txt": "tr -d 0-9 < {path} > {path}.tmp && mv {path}.tmp {path}"')
    proj.write("superRA/01-gen/task.md", task("Gen", """\
  - name: gen
    cmd: mkdir -p output/parts && date +%N > output/parts/a.txt
    outs:
      - "${OUT}/parts\""""))
    assert proj.run("build", ".") == 0
    assert proj.read("output/parts/a.txt") == "\n"


def test_a_cleaned_directory_out_rewrites_the_sidecar_its_step_wrote(tmp_path):
    proj = Project(tmp_path / "dirproj")
    configure(proj, STRIP_DIGITS)
    proj.write("superRA/01-gen/task.md", task("Gen", """\
  - name: gen
    cmd: mkdir -p output/parts && date +%N > output/parts/a.txt && echo mine > output/parts.sha256
    outs:
      - path: "${OUT}/parts"
        sidecar: "${OUT}/parts.sha256\""""))
    assert proj.run("build", ".") == 0
    assert proj.read("output/parts.sha256").endswith("  ${OUT}/parts\n")


def test_a_missing_uv_warns_and_keeps_the_step(fig_project, monkeypatch, capsys):
    monkeypatch.setattr(_repro_normalize.shutil, "which", lambda name: None)
    assert fig_project.run("build", "01-fig") == 0
    assert "1 output(s) left as written (uv not found" in capsys.readouterr().out
    assert b"CreationDate" in fig_bytes(fig_project)
    assert fig_project.states("01-fig")["make-fig"] == "fresh"


@needs_uv
@pytest.mark.skipif(shutil.which("qpdf") is None, reason="encrypting the fixture needs qpdf")
def test_an_encrypted_pdf_is_left_as_written(fig_project, capsys):
    fig_project.write("Code/mkpdf.py", MKPDF + "import subprocess; subprocess.run(['qpdf', '--encrypt', 'u', 'o', '256', "
                      "'--', '--replace-input', sys.argv[1]], check=True)\n")
    assert fig_project.run("build", "01-fig") == 0
    assert "1 output(s) left as written (encrypted)" in capsys.readouterr().out


def test_steps_see_a_fixed_build_date_unless_one_is_set(fig_project, monkeypatch):
    fig_project.write("superRA/03-date/task.md", task("Date", """\
  - name: date
    cmd: mkdir -p output && echo $SOURCE_DATE_EPOCH > output/date.txt
    outs:
      - "${OUT}/date.txt\""""))
    configure(fig_project)
    monkeypatch.delenv("SOURCE_DATE_EPOCH", raising=False)
    fig_project.run("build", "03-date")
    assert fig_project.read("output/date.txt") == f"{SOURCE_DATE_EPOCH}\n"

    monkeypatch.setenv("SOURCE_DATE_EPOCH", "1700000000")
    fig_project.run("build", "03-date", "--force")
    assert fig_project.read("output/date.txt") == "1700000000\n"


def test_an_unknown_builtin_is_a_config_error(fig_project):
    configure(fig_project, '"*.png": builtin:png')
    messages = [f.message for f in fig_project.graph().findings if f.severity == "error"]
    assert any("unknown cleaner 'builtin:png'" in m for m in messages)


def test_normalize_never_downloads_an_online_only_file(fig_project, monkeypatch, capsys):
    fig_project.write("output/fig.pdf", "placeholder")
    monkeypatch.setattr(_repro_normalize, "path_online_only", lambda path: True)
    assert fig_project.run("normalize", str(fig_project.root / "output" / "fig.pdf")) == 0
    assert "online-only; download to clean" in capsys.readouterr().err
    assert fig_project.read("output/fig.pdf") == "placeholder"


def test_normalize_by_path_matches_globs_on_the_declared_path(fig_project, tmp_path):
    outside = tmp_path / "ext"
    configure(fig_project, '"*.pdf": off', '"${EXT}/*.txt": "tr -d 0-9 < {path} > {path}.tmp && mv {path}.tmp {path}"')
    fig_project.write("superRA/config.yaml", fig_project.read("superRA/config.yaml").replace(
        "    OUT: output\n", f"    OUT: output\n    EXT: {outside}\n"))
    fig_project.write("superRA/03-ext/task.md", task("Ext", f"""\
  - name: ext
    cmd: mkdir -p {outside} && date +%N > {outside}/n.txt
    outs:
      - "${{EXT}}/n.txt\""""))
    assert fig_project.run("build", "03-ext") == 0
    assert (outside / "n.txt").read_text() == "\n"
    subprocess.run(f"date +%N > {outside}/n.txt", shell=True, check=True)
    assert fig_project.states("03-ext")["ext"] == "stale"

    assert fig_project.run("normalize", str(outside / "n.txt")) == 0
    assert fig_project.states("03-ext")["ext"] == "fresh"

    subprocess.run(f"date +%N > {outside}/n.txt", shell=True, check=True)
    assert fig_project.run("normalize", str(outside)) == 0  # a directory holding the out
    assert fig_project.states("03-ext")["ext"] == "fresh"


def test_normalize_reports_a_running_build_without_a_traceback(fig_project, monkeypatch, capsys):
    import repro_run
    from contextlib import contextmanager

    @contextmanager
    def held(paths):
        raise repro_run.ReproStateError("another build holds the runner lock")
        yield
    monkeypatch.setattr(repro_run, "mutation_lock", held)
    fig_project.write("output/stamp.txt", "1\n")
    assert fig_project.run("normalize", str(fig_project.root / "output" / "stamp.txt")) == 1
    assert "Error: another build holds the runner lock" in capsys.readouterr().err


def test_normalize_refuses_an_invalid_config(fig_project, capsys):
    configure(fig_project, '"*.txt": builtin:txt')
    fig_project.write("output/stamp.txt", "1\n")
    assert fig_project.run("normalize", str(fig_project.root / "output" / "stamp.txt")) == 1
    assert "unknown cleaner 'builtin:txt'" in capsys.readouterr().err


@needs_uv
def test_a_malformed_xmp_packet_skips_one_file_not_the_batch(tmp_path):
    good, bad = tmp_path / "good.pdf", tmp_path / "bad.pdf"
    subprocess.run([sys.executable, "-c", MKPDF, str(good)], check=True)
    subprocess.run([sys.executable, "-c", MKPDF, str(bad), "<not xml"], check=True)
    script = _repro_normalize.BUILTINS["builtin:pdf"]
    result = subprocess.run(["uv", "run", "-q", "--script", str(script), "--json", str(bad), str(good)],
                            check=True, capture_output=True, text=True)
    records = {r["path"]: r for r in json.loads(result.stdout)}
    assert records[str(bad)] == {"path": str(bad), "result": "skipped", "reason": "malformed XMP metadata"}
    assert records[str(good)]["result"] == "normalized"


SIDECAR = task("Num", """\
  - name: num
    cmd: mkdir -p output && echo 123 > output/n.txt
    outs:
      - path: "${OUT}/n.txt"
        sidecar: "${OUT}/n.sha256"
  - name: copy
    cmd: cp output/n.txt output/copy.txt
    deps:
      - "${OUT}/n.txt"
    outs:
      - "${OUT}/copy.txt\"""")


def test_normalize_rewrites_the_sidecar_of_an_out_it_changes(tmp_path):
    proj = Project(tmp_path / "sidecar")
    configure(proj, '"*.pdf": off')
    proj.write("superRA/01-num/task.md", SIDECAR)
    assert proj.run("build", ".") == 0
    configure(proj, '"*.pdf": off', STRIP_DIGITS)

    assert proj.run("normalize", str(proj.root / "output" / "n.txt")) == 0
    assert proj.read("output/n.txt") == "\n"
    digest = _repro_normalize._digest(proj.root / "output" / "n.txt")
    assert proj.read("output/n.sha256") == f"{digest}  ${{OUT}}/n.txt\n"
    assert proj.states(".")["copy"] == "stale"


def test_changing_a_cleaner_restales_the_steps_it_applies_to(fig_project):
    configure(fig_project, '"*.pdf": off')
    assert fig_project.run("build", "01-fig") == 0
    configure(fig_project, '"*.pdf": off', '"*.csv": "true"')
    assert fig_project.states("01-fig")["make-fig"] == "fresh"  # no out matches the new entry

    configure(fig_project, '"*.pdf": off', STRIP_DIGITS)
    entry = fig_project.status("01-fig").entry("make-fig")
    assert (entry.status, entry.reason) == ("stale", "the output cleaners changed")
    assert fig_project.run("build", "01-fig") == 0
    assert fig_project.read("output/stamp.txt") == "\n"
    assert fig_project.states("01-fig")["make-fig"] == "fresh"


def test_the_default_cleaners_leave_existing_spec_hashes_alone(fig_project):
    configure(fig_project)
    plain = {s.name: _repro_normalize_spec(s) for s in fig_project.graph().steps}
    configure(fig_project, '"*.pdf": builtin:pdf')
    assert {s.name: _repro_normalize_spec(s) for s in fig_project.graph().steps} == plain
    assert all(spec.count(":") == 1 for spec in plain.values())


def _repro_normalize_spec(step) -> str:
    from _repro_state import spec_hash
    return spec_hash(step)


def test_changing_a_cleaner_restales_a_directory_out(tmp_path):
    proj = Project(tmp_path / "dirproj")
    configure(proj)
    proj.write("superRA/01-gen/task.md", task("Gen", """\
  - name: gen
    cmd: mkdir -p output/parts && date +%N > output/parts/a.txt
    outs:
      - "${OUT}/parts\""""))
    assert proj.run("build", ".") == 0
    assert proj.states(".")["gen"] == "fresh"  # the cleaners recorded after the run see the directory
    configure(proj, STRIP_DIGITS)
    assert proj.states(".")["gen"] == "stale"
    assert proj.run("build", ".") == 0
    assert proj.read("output/parts/a.txt") == "\n"
    assert proj.states(".")["gen"] == "fresh"


def test_an_interrupted_build_stops_a_running_cleaner(fig_project):
    configure(fig_project, '"*.pdf": off', '"stamp.txt": "echo $$ > cleaner.pid; sleep 3; echo cleaned > {path}"')
    scripts = Path(_repro_normalize.__file__).parent
    process = subprocess.Popen([sys.executable, str(scripts / "repro_run.py"), "--task-root",
                                str(fig_project.task_root), "build", "01-fig"],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
    pid_file = fig_project.root / "cleaner.pid"
    deadline = time.time() + 20
    while not pid_file.exists() and time.time() < deadline:
        time.sleep(0.05)
    time.sleep(0.2)
    os.kill(process.pid, signal.SIGTERM)  # the build alone, as a harness timeout sends it
    process.communicate(timeout=15)
    assert process.returncode == 1
    with pytest.raises(ProcessLookupError):
        os.kill(int(pid_file.read_text()), 0)
    time.sleep(3.5)
    assert fig_project.read("output/stamp.txt") != "cleaned\n"
    assert fig_project.states("01-fig")["make-fig"] == "missing"


@pytest.mark.parametrize("script, target", [
    ('echo 999 > "$1"; exit 1\n', "output/n.txt"),  # the failing cleaner wrote first
    ('case "$1" in *a.txt) echo 999 > "$1";; *) exit 1;; esac\n', "output/parts"),  # a later file failed
])
def test_a_failed_normalize_still_rewrites_the_sidecars_it_changed(tmp_path, script, target):
    proj = Project(tmp_path / "failing")
    configure(proj, '"*.pdf": off', '"*.txt": "sh Code/clean.sh"')
    proj.write("Code/clean.sh", "true\n")
    proj.write("superRA/01-num/task.md", task("Num", """\
  - name: num
    cmd: mkdir -p output/parts && echo 123 > output/n.txt && echo 1 > output/parts/a.txt && echo 2 > output/parts/b.txt
    outs:
      - path: "${OUT}/n.txt"
        sidecar: "${OUT}/n.sha256"
      - path: "${OUT}/parts"
        sidecar: "${OUT}/parts.sha256"
  - name: copy
    cmd: cat output/n.txt output/parts/a.txt > output/copy.txt
    deps:
      - "${OUT}/n.txt"
      - "${OUT}/parts"
    outs:
      - "${OUT}/copy.txt\""""))
    assert proj.run("build", ".") == 0
    proj.write("Code/clean.sh", script)  # the configuration itself is unchanged

    assert proj.run("normalize", str(proj.root / target)) == 1
    assert proj.states(".") == {"num": "stale", "copy": "stale"}
