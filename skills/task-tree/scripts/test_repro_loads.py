"""superRA names the project code that a step runs and does not list, and stays silent about everything else."""
from __future__ import annotations

import json
import subprocess
import sys

import pytest

from _repro import build_graph
from _repro_loads import unlisted_code
from _repro_state import spec_hash
from task_check import run_checks

RUN = {".py": "python3", ".R": "Rscript", ".r": "Rscript", ".do": "stata -b do", ".sh": "bash", ".qmd": "quarto render"}


def lay(root, files):
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def declare(root, script="code/a.py", *, cmd=None, more="", config="", listed=()):
    deps = "".join(f"\n  - {dep}" for dep in ([] if cmd else [script]) + list(listed))
    cmd = cmd or f"{RUN[script[script.rindex('.'):]]} {script}"
    lay(root, {"superRA/task.md": '---\ntitle: "Root"\nstatus: not-started\ndepends_on: []\n---\n\n## Objective\n\nX.\n',
               "superRA/01-a/task.md": '---\ntitle: "A"\nstatus: not-started\ndepends_on: []\n---\n\n## Objective\n\nX.\n\n'
               f"## Details\n\n```repro\nname: make\ncmd: {cmd}\ndeps:{deps or ' []'}\nouts: [out.csv]\n{more}```\n"})
    if config:
        lay(root, {"superRA/config.yaml": config})


def found(root):
    graph = build_graph(root / "superRA", project_root=root)
    assert not [f for f in graph.findings if f.severity == "error"]
    return {u.path: u.loaders for u in unlisted_code(graph, root)}


def names(root):
    return sorted(found(root))


# (script, its text, other files, what the step should list)
LOADS = {
    "py-import": ("code/a.py", "import helpers\n", {"code/helpers.py": "x = 1"}, ["code/helpers.py"]),
    "py-several": ("code/a.py", "import os, helpers as h, more\n", {"code/helpers.py": "x", "code/more.py": "x"},
                   ["code/helpers.py", "code/more.py"]),
    "py-from-package": ("code/a.py", "from lib import (\n    clean,  # tidy\n    plots as p,\n)\n",
                        {"code/lib/__init__.py": "", "code/lib/clean.py": "x", "code/lib/plots.py": "x"},
                        ["code/lib/clean.py", "code/lib/plots.py"]),
    "py-package-init": ("code/a.py", "import lib.clean\n", {"code/lib/__init__.py": "x = 1", "code/lib/clean.py": "x"},
                        ["code/lib/__init__.py", "code/lib/clean.py"]),
    "py-relative": ("code/a.py", "import lib.b\n", {"code/lib/b.py": "from . import c\nfrom .d import e", "code/lib/c.py": "x",
                                                     "code/lib/d.py": "e = 1"}, ["code/lib/b.py", "code/lib/c.py", "code/lib/d.py"]),
    "py-in-function": ("code/a.py", "def f():\n    import helpers\n", {"code/helpers.py": "x"}, ["code/helpers.py"]),
    "py-sys-path": ("code/a.py", "import sys\nfrom pathlib import Path\nHERE = Path(__file__).resolve().parent\n"
                    "sys.path.insert(0, str(HERE.parent / 'shared'))\nimport helpers\n", {"shared/helpers.py": "x"}, ["shared/helpers.py"]),
    "py-sys-path-os": ("code/a.py", "import os, sys\nsys.path.append(os.path.join(os.path.dirname(__file__), '..', 'shared'))\n"
                       "import helpers\n", {"shared/helpers.py": "x"}, ["shared/helpers.py"]),
    "py-src": ("code/a.py", "from mypkg.io import read\n", {"src/mypkg/__init__.py": "", "src/mypkg/io.py": "x"}, ["src/mypkg/io.py"]),
    "r-source": ("code/a.R", 'source("code/helpers.R")\n', {"code/helpers.R": "x"}, ["code/helpers.R"]),
    "r-beside": ("code/a.R", "source('helpers.R', local = TRUE)\n", {"code/helpers.R": "x"}, ["code/helpers.R"]),
    "r-here": ("code/a.R", 'source(here::here("code", "helpers.R"))\n', {"code/helpers.R": "x"}, ["code/helpers.R"]),
    "r-file-path": ("code/a.R", 'dir <- "code"\nsource(file.path(dir, "helpers.R"))\nsource(file = paste0(dir, "/more.R"))\n',
                    {"code/helpers.R": "x", "code/more.R": "x"}, ["code/helpers.R", "code/more.R"]),
    "qmd": ("code/a.qmd", 'Text source("code/no.R")\n\n```{r}\nsource("code/helpers.R")\n```\n',
            {"code/helpers.R": "x", "code/no.R": "x"}, ["code/helpers.R"]),
    "do-do": ("code/a.do", "clear all\ndo code/helpers\n", {"code/helpers.do": "x"}, ["code/helpers.do"]),
    "do-run": ("code/a.do", 'quietly run "code/my helpers.do" 2000\n', {"code/my helpers.do": "x"}, ["code/my helpers.do"]),
    "do-include": ("code/a.do", "capture noisily include `\"code/helpers.do\"'\n", {"code/helpers.do": "x"}, ["code/helpers.do"]),
    "do-global": ("code/a.do", 'global code "code"\nlocal f = "helpers"\ndo "$code/`f\'.do"\ndo ${code}/more.do\n',
                  {"code/helpers.do": "x", "code/more.do": "x"}, ["code/helpers.do", "code/more.do"]),
    "do-pwd": ("code/a.do", "global root \"`c(pwd)'\"\ndo \"$root/code/helpers.do\"\n", {"code/helpers.do": "x"}, ["code/helpers.do"]),
    "do-delimit": ("code/a.do", "#delimit ;\ndo\n  code/helpers.do ;\n#delimit cr\n", {"code/helpers.do": "x"}, ["code/helpers.do"]),
    "sh-source": ("code/a.sh", "set -e\nsource code/helpers.sh\n. code/more.sh\n", {"code/helpers.sh": "x", "code/more.sh": "x"},
                  ["code/helpers.sh", "code/more.sh"]),
    "sh-dirname": ("code/a.sh", '. "$(dirname "$0")/helpers.sh"\n', {"code/helpers.sh": "x"}, ["code/helpers.sh"]),
    "sh-script-dir": ("code/a.sh", 'DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"\n[ -f x ] && source "$DIR/../lib/helpers.sh"\n',
                      {"lib/helpers.sh": "x"}, ["lib/helpers.sh"]),
}


@pytest.mark.parametrize("case", LOADS.values(), ids=LOADS)
def test_a_loaded_file_is_named(tmp_path, case):
    script, text, files, expected = case
    lay(tmp_path, {script: text, **files})
    declare(tmp_path, script)
    assert names(tmp_path) == expected
    declare(tmp_path, script, listed=[f'"{path}"' for path in expected])
    assert names(tmp_path) == []


SILENT = {
    "py-installed": ("code/a.py", "import pandas\nfrom sklearn.linear_model import Lasso\n", {".venv/lib/site-packages/pandas.py": "x"}),
    "py-installed-in-project": ("code/a.py", "import sys\nsys.path.insert(0, 'venv/lib')\nimport helpers\n", {"venv/lib/helpers.py": "x"}),
    "py-standard-library": ("code/a.py", "import json, statistics\nfrom random import choice\n",
                            {"code/json.py": "x", "statistics.py": "x", "src/random.py": "x"}),
    "py-no-such-file": ("code/a.py", "import helpers\nfrom . import nothing\n", {"other/helpers.py": "x"}),
    "py-data-folder": ("code/a.py", "import pandas\n", {"pandas/readme.txt": "x"}),
    "py-in-a-text": ("code/a.py", '"""Usage\n\nimport helpers\n"""\n# import helpers\nx = "import helpers"\n', {"code/helpers.py": "x"}),
    "py-type-checking": ("code/a.py", "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    import helpers\n", {"code/helpers.py": "x"}),
    "py-empty-init": ("code/a.py", "import lib\n", {"code/lib/__init__.py": ""}),
    "r-comment": ("code/a.R", '# source("code/helpers.R")\n', {"code/helpers.R": "x"}),
    "r-url": ("code/a.R", 'source("https://example.org/helpers.R")\nlibrary(helpers)\n', {"helpers.R": "x"}),
    "r-unknown": ("code/a.R", 'source(paste0(Sys.getenv("X"), "helpers.R"))\nfor (f in fs) source(f)\ndata$source("code/helpers.R")\n',
                  {"code/helpers.R": "x", "helpers.R": "x"}),
    "do-comment": ("code/a.do", "* do code/helpers.do\n// do code/helpers.do\n/* \ndo code/helpers.do\n*/\n", {"code/helpers.do": "x"}),
    "do-unknown": ("code/a.do", 'do "$nowhere/helpers.do"\ndo "`1\'.do"\nssc install helpers\n', {"helpers.do": "x", "code/helpers.do": "x"}),
    "sh-unknown": ("code/a.sh", 'source "$HOMEWARD/helpers.sh"\n. ~/.profile\n# source code/helpers.sh\necho source code/helpers.sh\n',
                   {"code/helpers.sh": "x", "helpers.sh": "x"}),
}


@pytest.mark.parametrize("case", SILENT.values(), ids=SILENT)
def test_no_false_alarm(tmp_path, case):
    script, text, files = case
    lay(tmp_path, {script: text, **files})
    declare(tmp_path, script)
    assert names(tmp_path) == []


def test_a_file_that_a_loaded_file_loads_is_followed_to_its_loader(tmp_path):
    lay(tmp_path, {"code/a.R": 'source("code/b.R")\n', "code/b.R": 'source("code/c.R")\nsource("code/a.R")\n', "code/c.R": "x"})
    declare(tmp_path, "code/a.R")
    assert found(tmp_path) == {"code/b.R": ("code/a.R",), "code/c.R": ("code/b.R", "code/a.R")}
    declare(tmp_path, "code/a.R", listed=["code/b.R"])
    assert found(tmp_path) == {"code/c.R": ("code/b.R", "code/a.R")}


@pytest.mark.parametrize("entry", ["code/lib", "code/lib/*.py", '"code/**/*.py"'])
def test_a_folder_or_a_pattern_lists_or_ignores_what_it_holds(tmp_path, entry):
    lay(tmp_path, {"code/a.py": "from lib import b\n", "code/lib/b.py": "from lib import c\n", "code/lib/c.py": "x"})
    declare(tmp_path)
    assert names(tmp_path) == ["code/lib/b.py", "code/lib/c.py"]
    declare(tmp_path, listed=[entry])
    assert names(tmp_path) == []
    declare(tmp_path, more=f"ignored_deps: [{entry}]\n")
    assert names(tmp_path) == []


def test_an_ignored_file_is_not_followed(tmp_path):
    lay(tmp_path, {"code/a.py": "import b\n", "code/b.py": "import c\n", "code/c.py": "x"})
    declare(tmp_path, more="ignored_deps: [code/b.py]\n")
    assert names(tmp_path) == []


def test_neither_the_warning_nor_the_decision_changes_the_build_signature(tmp_path):
    lay(tmp_path, {"code/a.py": "x = 1\n", "code/b.py": "x"})

    def signature():
        (step,) = build_graph(tmp_path / "superRA", project_root=tmp_path).steps
        return spec_hash(step), step.to_dict()

    declare(tmp_path)
    before = signature()
    lay(tmp_path, {"code/a.py": "import b\n"})
    assert names(tmp_path) == ["code/b.py"] and signature() == before
    declare(tmp_path, more="ignored_deps: [code/b.py]\n")
    assert names(tmp_path) == [] and signature() == before


def test_a_script_that_the_command_runs_is_named(tmp_path):
    lay(tmp_path, {"code/a.sh": "source code/b.sh\n", "code/b.sh": "x"})
    declare(tmp_path, cmd="bash code/a.sh && cat code/no.sh")
    assert found(tmp_path) == {"code/a.sh": (), "code/b.sh": ("code/a.sh",)}


def test_a_file_the_step_writes_itself_is_not_named(tmp_path):
    lay(tmp_path, {"code/a.sh": "echo x > code/made.sh\n. code/made.sh\n", "code/made.sh": "x"})
    declare(tmp_path, "code/a.sh")
    assert names(tmp_path) == ["code/made.sh"]
    task = tmp_path / "superRA/01-a/task.md"
    task.write_text(task.read_text().replace("[out.csv]", "[out.csv, code/made.sh]"))
    assert names(tmp_path) == []


def test_code_under_a_variable_folder_is_spelled_with_the_variable(tmp_path):
    project = tmp_path / "project"
    lay(tmp_path, {"shared/a.py": "import helpers\n", "shared/helpers.py": "x", "elsewhere/b.py": "x"})
    declare(project, "${CODE}/a.py", config="reproduction:\n  vars:\n    CODE: ../shared\n")
    assert names(project) == ["${CODE}/helpers.py"]
    lay(tmp_path, {"shared/a.py": "import sys\nsys.path.append('../elsewhere')\nimport b\n"})
    assert names(project) == []


def test_julia_includes_stay_with_the_loader(tmp_path):
    lay(tmp_path, {"code/a.jl": 'include("b.jl")\n', "code/b.jl": "x = 1\n"})
    declare(tmp_path, cmd="julia code/a.jl", listed=["code/a.jl"])
    assert names(tmp_path) == []


def test_an_edited_file_is_read_again(tmp_path):
    lay(tmp_path, {"code/a.py": "import b\n", "code/b.py": "x", "code/other.py": "x"})
    declare(tmp_path)
    assert names(tmp_path) == ["code/b.py"]
    lay(tmp_path, {"code/a.py": "import other\n"})
    assert names(tmp_path) == ["code/other.py"]


MESSAGE = ("step 'make': code/a.py loads code/b.py, which the step does not list, so a change to it goes unnoticed. "
           'Add "- code/b.py" to deps, or to ignored_deps if it cannot change the result')


def test_task_check_names_the_script_the_file_and_the_line_to_add(tmp_path):
    lay(tmp_path, {"code/a.py": "import b\n", "code/b.py": "x", "out.csv": "1"})
    declare(tmp_path)
    (finding,) = run_checks(tmp_path / "superRA")
    assert (finding.severity, finding.category, finding.task_path, finding.message) == ("warning", "reproduction", "01-a", MESSAGE)
    declare(tmp_path, listed=["code/b.py"])
    assert run_checks(tmp_path / "superRA") == []


def test_a_step_with_several_unlisted_files_gets_one_bounded_warning(tmp_path):
    from _task_validate import OUTPUT_CAP
    lay(tmp_path, {"code/a.py": "import b\nimport c\n", "code/b.py": "x", "code/c.py": "import d", "code/d.py": "x", "out.csv": "1"})
    declare(tmp_path)
    (finding,) = run_checks(tmp_path / "superRA")
    assert finding.message == (
        "step 'make' does not list 3 code files that it uses, so a change to them goes unnoticed. Add each to deps, or to ignored_deps "
        'if it cannot change the result: "- code/b.py" (code/a.py loads it), "- code/c.py" (code/a.py loads it), "- code/d.py" (code/c.py loads it)')
    count = OUTPUT_CAP + 3
    lay(tmp_path, {f"code/m{n}.py": "x" for n in range(count)} | {"code/a.py": "".join(f"import m{n}\n" for n in range(count))})
    (finding,) = run_checks(tmp_path / "superRA")
    assert finding.message.count('"- ') == OUTPUT_CAP and finding.message.endswith("and 3 more that the next check names")


# ---------------------------------------------------------------------------
# The agent's hook feedback
# ---------------------------------------------------------------------------

def edit(root, path, text=None, session="s1"):
    """Edit a file and return what the hook says about unlisted code."""
    from test_edit_detect import SCRIPTS_DIR
    if text is not None:
        lay(root, {path: text})
    payload = {"session_id": session, "cwd": str(root), "hook_event_name": "PostToolUse", "tool_name": "Edit",
               "tool_input": {"file_path": str(root / path)}}
    done = subprocess.run([sys.executable, str(SCRIPTS_DIR / "task_hook.py")], input=json.dumps(payload), text=True,
                          capture_output=True, cwd=root, env={"PATH": "/usr/bin:/bin", "CLAUDE_PROJECT_DIR": str(root)})
    assert done.returncode == 0 and not done.stderr, done.stderr
    context = json.loads(done.stdout)["hookSpecificOutput"]["additionalContext"] if done.stdout.strip() else ""
    return [line for line in context.splitlines() if "not list" in line]


@pytest.fixture
def project(tmp_path):
    lay(tmp_path, {"code/a.py": "x = 1\n", "code/b.py": "x"})
    declare(tmp_path)
    return tmp_path


def test_the_hook_warns_once_per_session_after_an_edit_of_the_script(project):
    assert edit(project, "code/a.py") == []
    (line,) = edit(project, "code/a.py", "import b\n")
    assert MESSAGE in line
    assert edit(project, "code/a.py", "import b\nx = 2\n") == []
    assert len(edit(project, "code/a.py", session="s2")) == 1


def test_the_hook_warns_after_an_edit_of_the_step_and_of_the_unlisted_file(project):
    lay(project, {"code/a.py": "import b\n"})
    assert MESSAGE in edit(project, "superRA/01-a/task.md")[0]
    assert MESSAGE in edit(project, "code/b.py", "x = 2\n", session="s2")[0]
    assert edit(project, "code/c.py", "x = 2\n", session="s3") == []


def test_the_hook_caps_its_warnings(project):
    from _task_validate import OUTPUT_CAP
    task = (project / "superRA/01-a/task.md").read_text()
    for n in range(OUTPUT_CAP + 2):
        lay(project, {f"superRA/{n + 2:02}-x/task.md": task.replace("name: make", f"name: make-{n}").replace("out.csv", f"out{n}.csv")})
    lines = edit(project, "code/a.py", "import b\n")
    assert len(lines) == OUTPUT_CAP + 1
    assert "3 more step(s)" in lines[-1] and "superra task check --category reproduction --all" in lines[-1]
