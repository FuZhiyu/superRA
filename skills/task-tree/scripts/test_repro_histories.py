"""Mixed histories of one step, against a plain model of what the step should then read.

A verdict against a step, that a run did not write a file or failed, ends when a run writes the file, the result is
accepted, or the declaration changes. Files that return to those of the last complete run end it only when no run on
the same inputs, and none that had to succeed, speaks against that run.
"""
from __future__ import annotations

import os
import random
from dataclasses import dataclass, field

import pytest

from test_repro_runner import CONFIG, Project, project  # noqa: F401
from test_repro_unwritten import TASK_X

HEAD = TASK_X.split("steps:")[0] + "steps:\n"
STEP = HEAD + """\
  - name: s
    cmd: sh Code/s.sh
    deps:
      - Code/s.sh
      - "data/*.csv"
    outs:
      - "${OUT}/a.txt"
      - path: "${OUT}/b.txt"
        may_skip: %s
```
"""
PRODUCER = HEAD + """\
  - name: u
    cmd: echo x > data/x.csv
    outs:
      - data/x.csv
```
"""
SCRIPT = """\
# version %d
. ./mode
for out in $WRITE; do echo "$out %d" > output/$out.txt; done
eval "$END"
"""
END = {"ok": "exit 0", "fail": "exit 3", "stop": f"(sleep .05; kill -INT {os.getpid()}) & exec sleep 9"}


@dataclass
class Run:
    script: int
    failed: bool = False
    had_to_succeed: bool = False
    left: frozenset = frozenset()  # what a run that ended normally did not write


@dataclass
class Model:
    files: dict = field(default_factory=lambda: {"script": 0, "a": None, "b": None})  # the version each file holds
    exempt: bool = False
    producer: bool = False
    saved: dict | None = None  # the files of the last complete run
    runs: list = field(default_factory=list)  # those that ended since, by themselves
    accepted: tuple | None = None
    before: dict | None = None  # the outputs before the first run that did not finish well, until one does
    stopped: bool = False  # the last run was

    def now(self):
        return dict(self.files), self.producer, self.saved

    def required(self, out):
        return not (out == "b" and self.exempt)

    def held(self):
        """The files whose verdict outlives a return to the files of the last complete run."""
        def against(run, out):
            return run.had_to_succeed if run.failed else out in run.left and run.script == self.saved["script"]

        return {out for out in "ab" if self.saved and self.required(out) and any(
            against(run, out) and all(later.failed or out in later.left for later in self.runs[i:])
            for i, run in enumerate(self.runs))}

    def state(self):
        """(state, the files it names as not written)."""
        last = self.runs[-1] if self.runs else Run(0)
        matches = self.files == self.saved
        if last.failed:
            return ("fresh" if matches and not last.had_to_succeed else "failed"), set()
        if self.accepted == self.now():
            return "fresh", set()
        if None in (self.files["a"], self.files["b"]):
            return "missing", set()
        left = self.held() if matches else {out for out in last.left if self.required(out)}
        if left:
            return "stale", left
        if self.saved is None and not self.accepted:
            return "missing", set()  # never completed
        return ("fresh" if matches else "stale"), set()

    def build(self, force, writes, end):
        if not force and self.state()[0] == "fresh":
            return
        had_to = force or bool(self.accepted and self.accepted != self.now()) or bool(self.held())
        failed_before = bool(self.runs and self.runs[-1].failed)
        if not (failed_before or self.stopped):
            self.before = {out: self.files[out] for out in "ab"}
        self.files.update(dict.fromkeys(writes, self.files["script"]))
        if end == "stop":
            self.stopped = self.stopped or bool(writes) and not failed_before
            return
        self.stopped = False
        absent = None in (self.files["a"], self.files["b"])
        left = frozenset(out for out in "ab" if out not in writes and self.required(out))
        self.accepted = None
        if end == "fail" or absent:
            self.runs.append(Run(self.files["script"], failed=True, had_to_succeed=had_to))
        elif left:
            self.runs.append(Run(self.files["script"], left=left))
        else:
            self.saved, self.runs = dict(self.files), []

    def accept(self):
        half_written = self.stopped and any(self.files[out] != self.before[out] for out in "ab")
        failed = self.runs and self.runs[-1].failed
        if not failed and not half_written and None not in self.files.values() and self.state()[0] != "fresh":
            self.accepted = self.now()


class Played:
    """The same events on a real project."""

    def __init__(self, project):
        self.project, self.model = project, Model()
        project.write("superRA/config.yaml", CONFIG)
        project.write("data/x.csv", "x\n")
        for folder in ("01-a", "02-b", "03-x"):
            (project.root / f"superRA/{folder}/task.md").unlink()
            (project.root / f"superRA/{folder}").rmdir()
        self.lay(self.model.files)
        self.declare()

    def lay(self, files):
        self.model.files = dict(files)
        self.project.write("Code/s.sh", SCRIPT % (files["script"], files["script"]))
        for out in "ab":
            path = self.project.root / f"output/{out}.txt"
            if files[out] is not None:
                self.project.write(f"output/{out}.txt", f"{out} {files[out]}\n")
            elif path.exists():
                path.unlink()

    def declare(self):
        self.project.write("superRA/01-s/task.md", STEP % str(self.model.exempt).lower())

    def play(self, event):
        kind, *args = event
        model, project = self.model, self.project
        if kind == "put":
            self.lay({**model.files, **args[0]})
        elif kind == "undo" and model.saved:
            self.lay(model.saved)
        elif kind == "build":
            force, writes, end = args
            project.write("mode", f'WRITE="{" ".join(writes)}"\nEND="{END[end]}"\n')
            project.run("build", "01-s#s", *(["--force"] if force else []))
            model.build(force, writes, end)
        elif kind == "accept":
            project.run("accept", "01-s#s", "--reason", "x")
            model.accept()
        elif kind == "revoke":
            project.run("revoke", "01-s#s")
            model.accepted = None
        elif kind == "exempt":
            model.exempt = not model.exempt
            self.declare()
        elif kind == "producer":
            model.producer = not model.producer
            if model.producer:
                project.write("superRA/02-u/task.md", PRODUCER)
                assert project.run("build", "02-u#u") == 0
            else:
                (project.root / "superRA/02-u/task.md").unlink()

    def reads(self):
        entry = self.project.status("01-s").entry("s")
        return entry.local_status, {name[-5] for name in entry.unwritten}


def draw(rng):
    writes = rng.choice(["ab", "ab", "a", "b", "", ""])
    return rng.choice([
        ("put", {"script": rng.randrange(3)}), ("put", {rng.choice("ab"): rng.choice([0, 1, 2, None])}),
        ("undo",), ("undo",), ("undo",),
        ("build", False, writes, "ok"), ("build", False, writes, "ok"), ("build", True, writes, "ok"), ("build", True, writes, "ok"),
        ("build", False, writes, "fail"), ("build", True, writes, "fail"), ("build", rng.random() < .5, writes, "stop"),
        ("accept",), ("revoke",), ("exempt",), ("producer",),
    ])


@pytest.mark.parametrize("seed", range(8))
def test_a_mixed_history_reads_as_the_model_says(project, seed):
    """Half of them start with a complete run, half with files that a run before superRA wrote."""
    start = ("put", {"a": 0, "b": 0}) if seed % 2 else ("build", False, "ab", "ok")
    rng, played, history = random.Random(seed), Played(project), [start]
    played.play(start)
    for _ in range(25):
        history.append(draw(rng))
        played.play(history[-1])
        assert played.reads() == played.model.state(), history
