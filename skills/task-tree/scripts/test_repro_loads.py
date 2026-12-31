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
    (root / "superRA/.repro/local").mkdir(parents=True, exist_ok=True)
    unlisted = unlisted_code(graph, root, root / "superRA")
    assert unlisted_code(graph, root, root / "superRA") == unlisted  # from what the first one kept
    return {u.path: u.loader for u in unlisted}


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
    "py-semicolon": ("code/a.py", "import os; import helpers\n", {"code/helpers.py": "x"}, ["code/helpers.py"]),
    "py-not-type-checking": ("code/a.py", "from typing import TYPE_CHECKING\nif not TYPE_CHECKING:\n    import helpers\nelse:\n    import no\n",
                             {"code/helpers.py": "x", "code/no.py": "x"}, ["code/helpers.py"]),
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
    "do-cap-n": ("code/a.do", "cap n do code/helpers.do\n", {"code/helpers.do": "x"}, ["code/helpers.do"]),
    "do-after-a-comment": ("code/a.do", 'use "data/*.dta"\n/* old */ do code/helpers.do /* new */\n', {"code/helpers.do": "x"}, ["code/helpers.do"]),
    "do-global": ("code/a.do", 'global code "code"\nlocal f = "helpers"\ndo "$code/`f\'.do"\ndo ${code}/more.do\n',
                  {"code/helpers.do": "x", "code/more.do": "x"}, ["code/helpers.do", "code/more.do"]),
    "do-pwd": ("code/a.do", "global root \"`c(pwd)'\"\ndo \"$root/code/helpers.do\"\n", {"code/helpers.do": "x"}, ["code/helpers.do"]),
    "do-delimit": ("code/a.do", "#delimit ;\ndo\n  code/helpers.do ;\n#delimit cr\n", {"code/helpers.do": "x"}, ["code/helpers.do"]),
    "sh-source": ("code/a.sh", "set -e\nsource code/helpers.sh\n. code/more.sh\n", {"code/helpers.sh": "x", "code/more.sh": "x"},
                  ["code/helpers.sh", "code/more.sh"]),
    "sh-after-a-text": ("code/a.sh", "echo \"it's\"; source code/helpers.sh # don't\ncat <<'END' > note\nit's\nEND\n. code/more.sh\n",
                        {"code/helpers.sh": "x", "code/more.sh": "x"}, ["code/helpers.sh", "code/more.sh"]),
    "sh-shift": ("code/a.sh", "n=$((1 << n))\n(( m = (n+1) << k ))\nsource code/helpers.sh\n", {"code/helpers.sh": "x"}, ["code/helpers.sh"]),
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
    "py-installed-beside-project-code": ("code/a.py", "import arch\nfrom mypkg.io import read\n",
                                         {"arch/__init__.py": "x", "src/mypkg/__init__.py": "", "src/mypkg/io.py": "x"}),
    "py-environment": ("code/a.py", "import sys\nsys.path.insert(0, 'env/lib')\nimport helpers\n",
                       {"env/pyvenv.cfg": "", "env/lib/helpers.py": "x"}),
    "sh-environment": ("code/a.sh", "source env/bin/activate\n. .venv-paper/bin/activate\n",
                       {"env/pyvenv.cfg": "", "env/bin/activate": "x", ".venv-paper/pyvenv.cfg": "", ".venv-paper/bin/activate": "x"}),
    "py-standard-library": ("code/a.py", "import json, statistics\nfrom random import choice\n",
                            {"code/json.py": "x", "statistics.py": "x", "src/random.py": "x"}),
    "py-no-such-file": ("code/a.py", "import helpers\nfrom . import nothing\n", {"other/helpers.py": "x"}),
    "py-data-folder": ("code/a.py", "import pandas\n", {"pandas/readme.txt": "x"}),
    "py-in-a-text": ("code/a.py", '"""Usage\n\nimport helpers\n"""\n# import helpers\nx = "import helpers"\n', {"code/helpers.py": "x"}),
    "py-type-checking": ("code/a.py", "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    import helpers\n", {"code/helpers.py": "x"}),
    "py-empty-init": ("code/a.py", "import lib\n", {"code/lib/__init__.py": ""}),
    "r-comment": ("code/a.R", '# source("code/helpers.R")\n', {"code/helpers.R": "x"}),
    "r-in-a-text": ("code/a.R", "message(\"see source('code/helpers.R')\")\nx <- 'source(\"code/helpers.R\")'\n", {"code/helpers.R": "x"}),
    "qmd-not-run": ("code/a.qmd", '```{r, eval = FALSE}\nsource("code/helpers.R")\n```\n\n```{r}\n#| eval: false\nsource("code/helpers.R")\n```\n',
                    {"code/helpers.R": "x"}),
    "r-url": ("code/a.R", 'source("https://example.org/helpers.R")\nlibrary(helpers)\n', {"helpers.R": "x"}),
    "r-unknown": ("code/a.R", 'source(paste0(Sys.getenv("X"), "helpers.R"))\nfor (f in fs) source(f)\ndata$source("code/helpers.R")\n',
                  {"code/helpers.R": "x", "helpers.R": "x"}),
    "do-comment": ("code/a.do", "* do code/helpers.do\n// do code/helpers.do\n/* \ndo code/helpers.do\n*/\n", {"code/helpers.do": "x"}),
    "do-nested-comment": ("code/a.do", "/* old /* older */\ndo code/helpers.do\n*/\nlocal x = 1/* old\ndo code/helpers.do\n*/\n",
                          {"code/helpers.do": "x"}),
    "do-unknown": ("code/a.do", 'do "$nowhere/helpers.do"\ndo "`1\'.do"\nssc install helpers\n', {"helpers.do": "x", "code/helpers.do": "x"}),
    "sh-after-a-shift": ("code/a.sh", "n=$((1 << n))\nif (( (n+1) << k > 3 )); then . code/no.sh; fi\ncat <<n\nsource code/helpers.sh\nn\n",
                         {"code/helpers.sh": "x"}),
    "sh-in-a-text": ("code/a.sh", 'cat <<EOF > note\nsource code/helpers.sh\nEOF\necho "next; source code/helpers.sh"\necho "\n. code/helpers.sh\n"\n',
                     {"code/helpers.sh": "x"}),
    "sh-unknown": ("code/a.sh", 'source "$HOMEWARD/helpers.sh"\n. ~/.profile\n# source code/helpers.sh\necho source code/helpers.sh\n',
                   {"code/helpers.sh": "x", "helpers.sh": "x"}),
}


@pytest.mark.parametrize("case", SILENT.values(), ids=SILENT)
def test_no_false_alarm(tmp_path, case):
    script, text, files = case
    lay(tmp_path, {script: text, **files})
    declare(tmp_path, script)
    assert names(tmp_path) == []


COMMANDS = {
    "semicolon": ("python3 code/a.py; echo done", {"code/a.py": "import b\n", "code/b.py": "x"}, ["code/a.py", "code/b.py"]),
    "module": ("uv run python -m lib.run --fast", {"lib/__init__.py": "x", "lib/run.py": "from lib import b\n", "lib/b.py": "x"},
               ["lib/__init__.py", "lib/b.py", "lib/run.py"]),
    "package": ("python3 -m lib", {"lib/__init__.py": "", "lib/__main__.py": "import c\n", "c.py": "x"}, ["c.py", "lib/__main__.py"]),
    "installed-module": ("python3 -m pytest -m slow", {"slow.py": "x"}, []),
    "python-path": ("PYTHONPATH=src:$X python3 code/a.py", {"code/a.py": "import b\n", "src/b.py": "x"}, ["code/a.py", "src/b.py"]),
    "other-folder": ("cd lib && python3 a.py", {"a.py": "import b\n", "b.py": "x", "lib/a.py": "x"}, []),
    "written": ("echo x > code/a.py", {"code/a.py": "import b\n", "code/b.py": "x"}, []),
    "two-scripts": ("python3 code/a.py && python3 lib/c.py", {"code/a.py": "import d\n", "lib/c.py": "x", "lib/d.py": "x"},
                    ["code/a.py", "lib/c.py"]),  # `d` is not where Python looks for the first
}


@pytest.mark.parametrize("case", COMMANDS.values(), ids=COMMANDS)
def test_the_command_says_what_runs_and_where_python_looks(tmp_path, case):
    cmd, files, expected = case
    lay(tmp_path, files)
    declare(tmp_path, cmd=cmd)
    assert names(tmp_path) == expected


PTH = "lib/python3.12/site-packages/__editable__.mypkg-0.1.pth"
OWN = {"code/a.py": "from mypkg.core import N\nimport arch\n", "src/mypkg/__init__.py": "", "src/mypkg/core.py": "N = 1\n",
       "src/arch.py": "x", "arch.py": "x"}
CORE = ["src/arch.py", "src/mypkg/core.py"]


@pytest.mark.parametrize("cmd, prefix, line, expected", [
    (".venv/bin/python code/a.py", ".venv", "{root}/src\n", CORE),
    ("env-paper/bin/python3 code/a.py", "env-paper", "# x\nimport os; os.x\n../../../../src\n", CORE),
    ("uv run python code/a.py", ".venv", "{root}/src\n", CORE),
    ("python3 code/a.py", ".venv", "{root}/src\n", CORE),
    (".venv/bin/python code/a.py", "env-paper", "{root}/src\n", []),
    ("env-paper/bin/python code/a.py", ".venv", "{root}/src\n", []),
    ("uv run --script code/a.py", ".venv", "{root}/src\n", []),
    (".venv/bin/python code/a.py", ".venv", "{root}/gone\n/usr/lib\nimport x\n", []),
])
def test_a_package_of_the_project_is_found_through_the_environment(tmp_path, cmd, prefix, line, expected):
    """As `pip install -e .` leaves it: a `.pth` file names the folder."""
    lay(tmp_path, {**OWN, f"{prefix}/pyvenv.cfg": "", f"{prefix}/{PTH}": line.format(root=tmp_path)})
    declare(tmp_path, cmd=cmd, listed=["code/a.py"])
    assert names(tmp_path) == expected


def test_an_installed_package_goes_before_one_of_the_project(tmp_path):
    lay(tmp_path, {**OWN, ".venv/pyvenv.cfg": "", f".venv/{PTH}": f"{tmp_path}/src\n",
                   ".venv/lib/python3.12/site-packages/arch/__init__.py": ""})
    declare(tmp_path)
    assert names(tmp_path) == ["src/mypkg/core.py"]


TESTS = {"tests/test_x.py": "import helpers\n", "helpers.py": "x", "src/helpers.py": "x"}
PYTEST = {
    "conftest": ("pytest tests/test_x.py", {"conftest.py": ""}, ["helpers.py"]),
    "node-id": ("uv run pytest -q tests/test_x.py::test_a", {"conftest.py": ""}, ["helpers.py"]),
    "folder": ("pytest tests", {"conftest.py": ""}, ["helpers.py"]),
    "no-argument": ("pytest && echo done", {"conftest.py": ""}, ["helpers.py"]),
    "no-sign": ("pytest tests/test_x.py", {}, []),
    "module": ("python3 -m pytest tests/test_x.py", {}, ["helpers.py"]),
    "above-the-settings": ("pytest tests/test_x.py", {"conftest.py": "", "tests/pytest.ini": ""}, []),
    "importlib": ("pytest --import-mode=importlib tests/test_x.py", {"conftest.py": ""}, []),
    "importlib-setting": ("pytest tests", {"conftest.py": "", "pytest.ini": "[pytest]\naddopts = --import-mode=importlib\n"}, []),
    "pyproject": ("pytest tests", {"pyproject.toml": '[tool.pytest.ini_options]\npythonpath = [\n  "src",  # own\n]\n[tool.x]\n'},
                  ["src/helpers.py"]),
    "ini": ("pytest tests/test_x.py", {"pytest.ini": "[pytest]\npythonpath = lib src\n"}, ["src/helpers.py"]),
    "setup-cfg": ("pytest", {"setup.cfg": "[tool:pytest]\npythonpath =\n    src\naddopts = -q\n"}, ["src/helpers.py"]),
    "other-settings": ("pytest", {"pyproject.toml": '[tool.x]\npythonpath = ["src"]\n'}, []),
    "not-pytest": ("python3 tests/test_x.py", {"conftest.py": "", "pytest.ini": "[pytest]\npythonpath = src\n"}, []),
}


@pytest.mark.parametrize("case", PYTEST.values(), ids=PYTEST)
def test_pytest_looks_beside_a_conftest_and_in_its_python_path(tmp_path, case):
    cmd, files, expected = case
    lay(tmp_path, {**TESTS, **files})
    declare(tmp_path, cmd=cmd, listed=["tests/test_x.py"])
    assert names(tmp_path) == expected


def test_pytest_looks_above_a_package_of_tests(tmp_path):
    lay(tmp_path, {"tests/__init__.py": "", "tests/test_x.py": "from tests.tools import x\nimport arch\n", "tests/tools.py": "x",
                   "tests/arch.py": "x"})
    declare(tmp_path, cmd="pytest tests/test_x.py", listed=["tests/test_x.py"])
    assert names(tmp_path) == ["tests/tools.py"]


@pytest.mark.parametrize("entry", ["text", None, 3, ["a", "b"], {"loads": 1}, {}])
def test_an_entry_of_another_shape_counts_as_none(tmp_path, entry):
    lay(tmp_path, {"code/a.py": "import b\n", "code/b.py": "x"})
    declare(tmp_path)
    assert names(tmp_path) == ["code/b.py"]
    kept = tmp_path / "superRA/.repro/local/loads.json"
    kept.write_text(json.dumps({path: [size, mtime, entry] for path, (size, mtime, _) in json.loads(kept.read_text()).items()}))
    assert names(tmp_path) == ["code/b.py"]


def test_a_file_that_this_python_cannot_parse_is_not_kept_as_loading_nothing(tmp_path, monkeypatch):
    import ast
    lay(tmp_path, {"code/a.py": "import b\n", "code/b.py": "x"})
    declare(tmp_path)

    def older(*args, **kwargs):
        raise SyntaxError
    with monkeypatch.context() as patch:
        patch.setattr(ast, "parse", older)
        assert names(tmp_path) == []
    assert names(tmp_path) == ["code/b.py"]


def test_a_file_is_read_again_only_after_it_changed(tmp_path, monkeypatch):
    lay(tmp_path, {"code/a.py": "import b\n", "code/b.py": "def f(): pass\nif f:\n    import c\n", "code/c.py": "x", "code/d.py": "x"})
    declare(tmp_path)
    assert names(tmp_path) == ["code/b.py", "code/c.py"]
    with monkeypatch.context() as patch:
        patch.setattr("_repro_loads._python_quick", None)
        patch.setattr("_repro_loads._python_imports", None)
        assert names(tmp_path) == ["code/b.py", "code/c.py"]
    lay(tmp_path, {"code/b.py": "import d\n"})
    assert names(tmp_path) == ["code/b.py", "code/d.py"]
    monkeypatch.setattr("_repro_loads._VERSION", 0)  # another version of superRA reads for itself
    monkeypatch.setattr("_repro_loads._python_quick", lambda text: [[], {}, []])
    assert names(tmp_path) == []


IN_BLOCKS = """\
class K:
    import d
try:
    import e
except ImportError:
    pass
def f():
    text = '''
unindented
'''
    import never1
async def g(
    x,
):
    if x:
        import never2; import never3
if __name__ == "__main__":
    import never4
"""


@pytest.mark.parametrize("listed", [(), ("code/b.py",), ('"code/[bn]*.py"',)])
def test_an_import_inside_a_function_counts_only_in_a_script_of_the_command(tmp_path, listed):
    """In a file that is only loaded, the function may never be called."""
    lay(tmp_path, {"code/a.py": "def main():\n    import b\nmain()\n", "code/b.py": IN_BLOCKS,
                   **{f"code/{name}.py": "import z\n" for name in ("never1", "never2", "never3", "never4")},
                   "code/d.py": "x", "code/e.py": "x", "code/z.py": "x"})
    declare(tmp_path, listed=listed)
    assert names(tmp_path) == ["code/b.py"][len(listed):] + ["code/d.py", "code/e.py"]


def test_listed_python_code_is_read_where_the_command_looks(tmp_path):
    lay(tmp_path, {"code/a.py": "x = 1\n", "lib/u.py": "import v\n", "lib/v.py": "x"})
    declare(tmp_path, listed=["lib/u.py"])
    assert names(tmp_path) == []  # `v` may be an installed package
    lay(tmp_path, {"code/a.py": "import sys\n# sys.path.append('no')\nsys.path.append('lib')\n"})
    assert found(tmp_path) == {"lib/v.py": "lib/u.py"}
    lay(tmp_path, {"run.sh": "python3 lib/u.py\n"})
    declare(tmp_path, "run.sh", listed=["lib/u.py"])
    assert found(tmp_path) == {"lib/v.py": "lib/u.py"}  # the command names no script, so this may be one
    lay(tmp_path, {"lib/__init__.py": ""})
    assert names(tmp_path) == []


def test_a_file_that_a_loaded_file_loads_is_followed_to_its_loader(tmp_path):
    lay(tmp_path, {"code/a.R": 'source("code/b.R")\n', "code/b.R": 'source("code/c.R")\nsource("code/a.R")\n', "code/c.R": "x"})
    declare(tmp_path, "code/a.R")
    assert found(tmp_path) == {"code/b.R": "code/a.R", "code/c.R": "code/b.R"}
    declare(tmp_path, "code/a.R", listed=["code/b.R"])
    assert found(tmp_path) == {"code/c.R": "code/b.R"}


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
    assert found(tmp_path) == {"code/a.sh": None, "code/b.sh": "code/a.sh"}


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
    return [line for line in context.splitlines() if "not list" in line or "shows every step" in line]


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


def test_the_hook_stays_short_however_many_steps_one_edit_touches(project):
    from task_hook import REPRO_REMINDER_CAP, UNLISTED_FILE_CAP
    task = (project / "superRA/01-a/task.md").read_text()
    lay(project, {f"code/a_rather_long_module_name_{n}.py": "x" for n in range(12)})
    imports = "".join(f"import a_rather_long_module_name_{n}\n" for n in range(12))
    sizes = []
    for steps in (12, 40):
        for n in range(steps):
            lay(project, {f"superRA/{n + 2:02}-x/task.md": task.replace("name: make", f"name: make-{n}").replace("out.csv", f"out{n}.csv")})
        lines = edit(project, "code/a.py", imports, session=f"s{steps}")
        assert len(lines) == REPRO_REMINDER_CAP + 1
        assert all(line.count('"- ') == UNLISTED_FILE_CAP and line.endswith(", and 9 more.") for line in lines[:-1])
        assert f"{steps + 1 - REPRO_REMINDER_CAP} more step(s)" in lines[-1]
        assert "superra task check --category reproduction --all" in lines[-1]
        sizes.append(sum(map(len, lines)))
    assert max(sizes) < 3000


def test_the_hook_names_the_command_for_the_files_it_leaves_out(project):
    lay(project, {f"code/m{n}.py": "x" for n in range(5)})
    line, rest = edit(project, "code/a.py", "".join(f"import m{n}\n" for n in range(5)))
    assert line.endswith(", and 2 more.") and rest.endswith("`superra task check --category reproduction --all` shows every step.")
