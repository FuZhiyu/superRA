"""Tests for the reproduction graph model (_repro.py).

Covers the bounded YAML subset parser, ``## Reproduction`` section extraction,
variable resolution, Julia include closures, edge inference, external-input
classification, and every validation finding the contract defines.
"""

from __future__ import annotations

import json

import pytest

from task_check import run_checks
from _repro import (
    Graph,
    PathRef,
    YamlSubsetError,
    build_graph,
    extract_repro_block,
    graph_to_dict,
    include_closure,
    parse_yaml_subset,
    resolve_variables,
)


# ---------------------------------------------------------------------------
# Fixture helpers
# ---------------------------------------------------------------------------

def _write_repro_task(
    directory, title, block, *, status="not-started", depends_on=(), objective="Obj."
):
    """Write a task.md carrying a ``## Reproduction`` section holding *block*."""
    directory.mkdir(parents=True, exist_ok=True)
    deps_yaml = (
        "\n" + "".join(f"  - {d}\n" for d in depends_on) if depends_on else " []\n"
    )
    body = f"## Objective\n\n{objective}\n"
    if block is not None:
        body += f"\n## Reproduction\n\n```yaml\n{block.strip()}\n```\n"
    text = (
        "---\n"
        f'title: "{title}"\n'
        f"status: {status}\n"
        f"depends_on:{deps_yaml}"
        "---\n\n"
        f"{body}"
    )
    (directory / "task.md").write_text(text, encoding="utf-8")


def _tree(tmp_path):
    root = tmp_path / "superRA"
    root.mkdir()
    return root


def _no_shell(command, cwd):  # pragma: no cover - guards against real subprocesses
    raise AssertionError(f"unexpected shell evaluation: {command}")


def _graph(task_root, **kwargs):
    kwargs.setdefault("env", {})
    kwargs.setdefault("shell_runner", _no_shell)
    return build_graph(task_root, **kwargs)


def _messages(graph: Graph, severity=None):
    return [
        f.message
        for f in graph.findings
        if severity is None or f.severity == severity
    ]


def _has(graph: Graph, severity, fragment):
    return any(fragment in m for m in _messages(graph, severity))


# ---------------------------------------------------------------------------
# YAML subset — accepted forms
# ---------------------------------------------------------------------------

class TestSubsetAccepts:
    def test_block_list_of_scalars_indented_and_flush(self):
        indented = parse_yaml_subset("deps:\n  - a\n  - b\n")
        flush = parse_yaml_subset("deps:\n- a\n- b\n")
        assert indented == flush == {"deps": ["a", "b"]}

    def test_quoted_scalars_and_escapes(self):
        parsed = parse_yaml_subset('a: "tab\\there"\nb: \'it\'\'s\'\n')
        assert parsed == {"a": "tab\there", "b": "it's"}

    def test_comments_are_dropped_but_hashes_in_scalars_survive(self):
        parsed = parse_yaml_subset(
            "# leading comment\n"
            "cmd: julia run.jl  # trailing comment\n"
            "tag: v1#2\n"
        )
        assert parsed == {"cmd": "julia run.jl", "tag": "v1#2"}

    def test_implicit_scalar_typing_matches_yaml(self):
        parsed = parse_yaml_subset(
            "i: 42\nf: 0.5\nt: true\nfalsey: off\nnothing: ~\ns: 1.2.3\n"
        )
        assert parsed == {
            "i": 42,
            "f": 0.5,
            "t": True,
            "falsey": False,
            "nothing": None,
            "s": "1.2.3",
        }

# ---------------------------------------------------------------------------
# YAML subset — rejected forms
# ---------------------------------------------------------------------------

class TestSubsetRejects:
    @pytest.mark.parametrize(
        "text, fragment",
        [
            ("a: &anchor 1\n", "anchors"),
            ("a: *anchor\n", "aliases"),
            ("a: !!str 1\n", "tags"),
            ("a: !custom 1\n", "tags"),
            ("a: |\n  multi\n  line\n", "literal block scalars"),
            ("a: >\n  folded\n  text\n", "folded block scalars"),
            ("a: {b: c}\n", "inline mappings"),
            ("a: [[1, 2]]\n", "nested inline lists"),
            ("a: [${OUT}/x]\n", "flow indicator"),
            ("a: 1\na: 2\n", "duplicate mapping key"),
            ("\ta: 1\n", "tabs"),
            ("just prose\n", "expected 'key: value'"),
            ('a: "unterminated\n', "unterminated"),
            ("a: 1\n    b: 2\n", "unexpected indentation"),
        ],
    )
    def test_rejected(self, text, fragment):
        with pytest.raises(YamlSubsetError) as excinfo:
            parse_yaml_subset(text)
        assert fragment in str(excinfo.value)

    def test_error_carries_a_line_number(self):
        with pytest.raises(YamlSubsetError) as excinfo:
            parse_yaml_subset("a: 1\nb: |\n  text\n")
        assert excinfo.value.line == 2


class TestPyyamlAgreement:
    """The optional dependency must read every accepted text identically."""

    FIXTURES = [
        "steps: []\n",
        (
            "steps:\n"
            "  - name: build-panel\n"
            "    cmd: julia --project=. Code/build_panel.jl\n"
            "    deps:\n"
            "      - Code/build_panel.jl\n"
            "      - ${DATA}/raw.csv\n"
            "    outs:\n"
            "      - ${OUT}/panel.parquet\n"
            "      - path: ${OUT}/big.arrow\n"
            "        sidecar: ${OUT}/big.arrow.sha256\n"
            "    params:\n"
            "      seed: 42\n"
            "      trim: 0.01\n"
            "      verbose: true\n"
            "      label: \"a, b\"\n"
            "  - name: check-panel  # drift check\n"
            "    kind: check\n"
            "    cmd: julia --project=. test/check_panel.jl\n"
            "    deps: [\"${OUT}/panel.parquet\", test/check_panel.jl]\n"
        ),
        (
            "reproduction:\n"
            "  vars:\n"
            "    DATA: data/raw\n"
            "    OUT:\n"
            "      shell: \"echo output\"\n"
            "    HOME_DIR:\n"
            "      env: HOME\n"
            "  runners:\n"
            "    julia: julia --project=. {script}\n"
            "  env_deps:\n"
            "    - Project.toml\n"
            "    - Manifest.toml\n"
            "  flow_list: [Code, test]\n"
        ),
    ]

    @pytest.mark.parametrize("text", FIXTURES)
    def test_identical_to_pyyaml(self, text):
        yaml = pytest.importorskip("yaml")
        assert json.dumps(parse_yaml_subset(text), sort_keys=True) == json.dumps(
            yaml.safe_load(text), sort_keys=True
        )


# ---------------------------------------------------------------------------
# Section extraction
# ---------------------------------------------------------------------------

class TestSectionExtraction:
    def test_extracts_the_fenced_block(self):
        assert extract_repro_block("\n```yaml\nsteps: []\n```\n") == "steps: []"

    def test_a_second_block_is_rejected(self):
        with pytest.raises(YamlSubsetError) as excinfo:
            extract_repro_block("```yaml\nsteps: []\n```\n```yaml\nsteps: []\n```\n")
        assert "exactly one fenced yaml block" in str(excinfo.value)

    def test_unclosed_fence_is_rejected(self):
        with pytest.raises(YamlSubsetError):
            extract_repro_block("```yaml\nsteps: []\n")


# ---------------------------------------------------------------------------
# Details declarations
# ---------------------------------------------------------------------------

def test_details_only_registers_top_level_repro_fences_in_document_order(tmp_path):
    root = _tree(tmp_path)
    _write_repro_task(root / "flow", "Flow", "steps:\n  - name: other\n    cmd: echo old", objective="""
```repro
name: wrong-section
```

## Details

````markdown
## Results
```repro
name: example
```
~~~
## Objective
````

> ```repro
> name: quoted
> ```

<!--
```repro
name: hidden
```
-->

    ```repro
    name: indented-code
    ```

- Nested
  ```repro
  name: list
  ```

```yaml
name: ordinary-yaml
```

~~~ repro
name: z-build
cmd: echo a > a.txt
outs: [a.txt]
~~~~

### Verify the output

````repro
name: a-check
kind: check
cmd: test -s a.txt
deps: [a.txt]
````

## Results

```repro
name: ignored
```
""")
    graph = _graph(root)
    assert not _messages(graph, "error")
    assert graph.section_tasks == ["flow"]
    assert graph.step_edges == [("z-build", "a-check", "a.txt")]
    assert all("details_index" not in s.to_dict() for s in graph.steps)
    build, check, other = graph_to_dict(graph)["steps"]
    assert [build["name"], check["name"], other["name"]] == ["z-build", "a-check", "other"]
    assert (build["details_index"], check["details_index"]) == (0, 1)
    assert "details_index" not in other


@pytest.mark.parametrize("bad", ["", "name: [broken", "- name: list", "steps: []", "name: no-command"])
def test_malformed_details_keeps_other_sources_and_their_indices(tmp_path, bad):
    root = _tree(tmp_path)
    _write_repro_task(root / "flow", "Flow", "steps:\n  - name: old\n    cmd: echo old",
                      objective=f"## Details\n\n```repro\n{bad}\n```\n\n```repro\nname: next\ncmd: echo next\n```")
    graph = _graph(root)
    assert _has(graph, "error", "## Details repro fence 1")
    assert [(s.name, s.details_index) for s in graph.steps] == [("next", 1), ("old", None)]


@pytest.mark.parametrize("end", ["", "~~~", "```", "````yaml"])
def test_unclosed_details_fence_is_never_registered(tmp_path, end):
    root = _tree(tmp_path)
    _write_repro_task(root / "flow", "Flow", None,
                      objective=f"## Details\n\n````repro\nname: build\ncmd: echo hi\n{end}")
    graph = _graph(root)
    assert _has(graph, "error", "never closed") and not graph.steps


@pytest.mark.parametrize("tag", ["pre", "style", "script", "textarea", "summary", "div", "code"])
def test_html_examples_are_inert_and_do_not_advance_the_index(tmp_path, tag):
    root = _tree(tmp_path)
    literal = tag in ("pre", "style", "script", "textarea")
    blank = "\n" if literal else ""
    example = f"<{tag} class='example'>\n{blank}```repro\nname: example\ncmd: echo wrong\n```\n</{tag}>"
    following = "\n" if literal else "\n\n"
    details = f"## Details\n\n{example}{following}```repro\nname: real\ncmd: echo ok\n```"
    _write_repro_task(root / "flow", "Flow", None, objective=details)
    assert [(s.name, s.details_index) for s in _graph(root).steps] == [("real", 0)]


@pytest.mark.parametrize("opening", [
    "### Example\n<code>", '\n<code title="x > y">', "\n<code title='x > y'>", "~~~text\n~~~\n<code>",
])
def test_html_block_after_a_boundary_hides_the_example_only(tmp_path, opening):
    root = _tree(tmp_path)
    details = f"""## Details
{opening}
~~~repro
name: example
cmd: echo hidden
~~~
</code>

~~~repro
name: real
cmd: echo real
~~~
"""
    _write_repro_task(root / "flow", "Flow", None, objective=details)
    assert [(s.name, s.details_index) for s in _graph(root).steps] == [("real", 0)]


@pytest.mark.parametrize("prefix, indent, fence", [
    ("- ", "  ", "~~~"), ("1. ", "   ", "```"), ("10) ", "    ", "~~~"),
    ("- Example\n  ", "  ", "```"),
])
@pytest.mark.parametrize("closed", [True, False])
def test_list_fence_ends_before_the_next_declaration(tmp_path, prefix, indent, fence, closed):
    root = _tree(tmp_path)
    example = f"{prefix}{fence}python\n{indent}print(1)\n"
    if closed:
        example += f"{indent}{fence}\n"
    details = f"## Details\n\n{example}{fence}repro\nname: real\ncmd: echo ok\n{fence}"
    _write_repro_task(root / "flow", "Flow", None, objective=details)
    assert [(s.name, s.details_index) for s in _graph(root).steps] == [("real", 0)]


def test_cross_format_duplicate_is_active_only(tmp_path):
    root = _tree(tmp_path)
    details = "## Details\n\n```repro\nname: shared\ncmd: echo hi\n```"
    legacy = "steps:\n  - name: shared\n    cmd: echo old"
    _write_repro_task(root / "flow", "Flow", legacy, objective=details)
    assert _has(_graph(root), "error", "already used")
    _write_repro_task(root / "flow", "Flow", legacy)
    _write_repro_task(root / "retired", "Retired", None, objective=details, status="archived")
    graph = _graph(root)
    assert not _messages(graph, "error")
    assert graph.step("shared").cmd == "echo old"
    assert graph_to_dict(graph)["archived_steps"][0]["details_index"] == 0


# ---------------------------------------------------------------------------
# Variables
# ---------------------------------------------------------------------------

class TestVariables:
    def test_literal_env_and_shell_sources(self, tmp_path):
        values, errors = resolve_variables(
            {
                "DATA": "data/raw",
                "HOME_DIR": {"env": "FAKE_HOME"},
                "OUT": {"shell": "echo output/sandbox"},
            },
            tmp_path,
            env={"FAKE_HOME": "/home/researcher"},
            shell_runner=lambda cmd, cwd: "output/sandbox",
        )
        assert errors == []
        assert values == {
            "DATA": "data/raw",
            "HOME_DIR": "/home/researcher",
            "OUT": "output/sandbox",
        }

    def test_missing_env_var_is_an_error(self, tmp_path):
        _, errors = resolve_variables(
            {"HOME_DIR": {"env": "ABSENT"}}, tmp_path, env={}, shell_runner=_no_shell
        )
        assert "is not set" in errors[0]

    def test_failing_shell_is_an_error(self, tmp_path):
        def boom(cmd, cwd):
            raise RuntimeError("exit 1")

        _, errors = resolve_variables(
            {"OUT": {"shell": "false"}}, tmp_path, env={}, shell_runner=boom
        )
        assert "shell command failed" in errors[0]

# ---------------------------------------------------------------------------
# Julia include closures
# ---------------------------------------------------------------------------

class TestIncludeClosure:
    def test_transitive_nested_includes(self, tmp_path):
        code = tmp_path / "Code"
        (code / "helpers").mkdir(parents=True)
        (code / "run.jl").write_text(
            'include("setup.jl")\n'
            'include(joinpath(@__DIR__, "helpers", "io.jl"))\n',
            encoding="utf-8",
        )
        (code / "setup.jl").write_text('include("helpers/stats.jl")\n', encoding="utf-8")
        (code / "helpers" / "io.jl").write_text("# leaf\n", encoding="utf-8")
        (code / "helpers" / "stats.jl").write_text("# leaf\n", encoding="utf-8")

        found, warnings_out = include_closure(code / "run.jl", tmp_path)
        assert found == [
            "Code/helpers/io.jl",
            "Code/helpers/stats.jl",
            "Code/setup.jl",
        ]
        assert warnings_out == []

    def test_cycles_terminate(self, tmp_path):
        code = tmp_path / "Code"
        code.mkdir()
        (code / "a.jl").write_text('include("b.jl")\n', encoding="utf-8")
        (code / "b.jl").write_text('include("a.jl")\n', encoding="utf-8")
        found, _ = include_closure(code / "a.jl", tmp_path)
        assert found == ["Code/b.jl"]

    def test_commented_include_is_ignored(self, tmp_path):
        code = tmp_path / "Code"
        code.mkdir()
        (code / "a.jl").write_text('# include("gone.jl")\n', encoding="utf-8")
        found, warnings_out = include_closure(code / "a.jl", tmp_path)
        assert found == []
        assert warnings_out == []

    def test_project_root_anchored_includes_resolve(self, tmp_path):
        """DrWatson's `projectdir` and a variable repo root are the dominant idioms."""
        code = tmp_path / "Code"
        (code / "Sub").mkdir(parents=True)
        (code / "Sub" / "run.jl").write_text(
            'include(projectdir("Code", "helpers.jl"))\n'
            'include(projectdir("Code/paths.jl"))\n'
            'include(joinpath(projectdir(), "Code", "io.jl"))\n'
            'include(joinpath(REPO_ROOT, "Code", "stats.jl"))\n',
            encoding="utf-8",
        )
        for name in ("helpers.jl", "paths.jl", "io.jl", "stats.jl"):
            (code / name).write_text("# leaf\n", encoding="utf-8")

        found, warnings_out = include_closure(code / "Sub" / "run.jl", tmp_path)
        assert found == [
            "Code/helpers.jl",
            "Code/io.jl",
            "Code/paths.jl",
            "Code/stats.jl",
        ]
        assert warnings_out == []

    def test_variable_root_falls_back_to_the_including_directory(self, tmp_path):
        code = tmp_path / "Code"
        code.mkdir()
        (code / "run.jl").write_text(
            'include(joinpath(HERE, "helper.jl"))\n', encoding="utf-8"
        )
        (code / "helper.jl").write_text("# leaf\n", encoding="utf-8")
        found, warnings_out = include_closure(code / "run.jl", tmp_path)
        assert found == ["Code/helper.jl"]
        assert warnings_out == []

    def test_srcdir_and_scriptsdir_resolve_as_direct_include_arguments(self, tmp_path):
        """DrWatson's `srcdir`/`scriptsdir` resolve as direct calls, not only inside `joinpath`."""
        code = tmp_path / "Code"
        code.mkdir()
        (tmp_path / "src").mkdir()
        (tmp_path / "scripts").mkdir()
        (code / "run.jl").write_text(
            'include(srcdir("model.jl"))\n'
            'include(scriptsdir("run_estimates.jl"))\n',
            encoding="utf-8",
        )
        (tmp_path / "src" / "model.jl").write_text("# leaf\n", encoding="utf-8")
        (tmp_path / "scripts" / "run_estimates.jl").write_text("# leaf\n", encoding="utf-8")

        found, warnings_out = include_closure(code / "run.jl", tmp_path)
        assert found == ["scripts/run_estimates.jl", "src/model.jl"]
        assert warnings_out == []

    def test_an_include_through_a_symlinked_directory_keeps_its_written_path(self, tmp_path):
        project, shared = tmp_path / "proj", tmp_path / "shared"
        (project / "Code").mkdir(parents=True)
        shared.mkdir()
        (shared / "io.jl").write_text("# leaf\n", encoding="utf-8")
        (project / "Code" / "lib").symlink_to(shared)
        (project / "Code" / "run.jl").write_text('include("lib/io.jl")\n', encoding="utf-8")
        found, warnings_out = include_closure(project / "Code" / "run.jl", project)
        assert found == ["Code/lib/io.jl"]
        assert warnings_out == []

    def test_an_include_outside_the_root_takes_a_variable_root_or_warns(self, tmp_path):
        project, shared = tmp_path / "proj", tmp_path / "shared"
        (project / "Code").mkdir(parents=True)
        shared.mkdir()
        (shared / "io.jl").write_text("# leaf\n", encoding="utf-8")
        (project / "Code" / "run.jl").write_text('include("../../shared/io.jl")\n', encoding="utf-8")
        found, warnings_out = include_closure(
            project / "Code" / "run.jl", project, {"SHARED": str(shared), "OUT": "output"}
        )
        assert found == ["${SHARED}/io.jl"]
        assert warnings_out == []

        found, warnings_out = include_closure(project / "Code" / "run.jl", project)
        assert found == []
        assert "outside the project root" in warnings_out[0]

    def test_a_variable_rooted_include_is_a_portable_dep(self, tmp_path):
        shared = tmp_path / "shared"
        shared.mkdir()
        (shared / "io.jl").write_text("# leaf\n", encoding="utf-8")
        (tmp_path / "proj").mkdir()
        tree = _tree(tmp_path / "proj")
        (tree / "config.yaml").write_text(
            f"reproduction:\n  vars:\n    SHARED: {shared}\n", encoding="utf-8"
        )
        code = tmp_path / "proj" / "Code"
        code.mkdir()
        (code / "run.jl").write_text('include("../../shared/io.jl")\n', encoding="utf-8")
        _write_repro_task(
            tree / "01-run", "Run",
            "steps:\n  - name: run\n    cmd: julia Code/run.jl\n    deps: [Code/run.jl]\n",
        )
        step = build_graph(tree, project_root=tmp_path / "proj").step("run")
        assert [(d.logical, d.resolved) for d in step.deps] == [
            ("Code/run.jl", "Code/run.jl"),
            ("${SHARED}/io.jl", (shared / "io.jl").as_posix()),
        ]

    def test_dynamic_include_warns(self, tmp_path):
        code = tmp_path / "Code"
        code.mkdir()
        (code / "a.jl").write_text("include(script_name)\n", encoding="utf-8")
        found, warnings_out = include_closure(code / "a.jl", tmp_path)
        assert found == []
        assert "not a static path" in warnings_out[0]

    def test_missing_include_target_warns(self, tmp_path):
        code = tmp_path / "Code"
        code.mkdir()
        (code / "a.jl").write_text('include("gone.jl")\n', encoding="utf-8")
        found, warnings_out = include_closure(code / "a.jl", tmp_path)
        assert found == []
        assert "does not exist" in warnings_out[0]


# ---------------------------------------------------------------------------
# Graph construction
# ---------------------------------------------------------------------------

class TestGraphConstruction:
    def test_unregistered_tasks_produce_an_empty_clean_graph(self, tmp_path):
        tree = _tree(tmp_path)
        _write_repro_task(tree / "01-load", "Load", None)
        graph = _graph(tree)
        assert graph.steps == []
        assert graph.section_tasks == []
        assert graph.findings == []

    def test_section_presence_registers_the_task(self, tmp_path):
        tree = _tree(tmp_path)
        (tmp_path / "run.sh").write_text("echo hi\n", encoding="utf-8")
        _write_repro_task(
            tree / "01-load",
            "Load",
            "steps:\n  - name: load\n    cmd: sh run.sh\n    deps: [run.sh]\n    outs: [out/raw.csv]\n",
        )
        graph = _graph(tree)
        assert graph.section_tasks == ["01-load"]
        step = graph.step("load")
        assert step.kind == "build"
        assert step.task_path == "01-load"

    def test_variables_resolve_in_cmd_deps_and_outs(self, tmp_path):
        tree = _tree(tmp_path)
        (tree / "config.yaml").write_text(
            "reproduction:\n"
            "  vars:\n"
            "    DATA: data/raw\n"
            "    OUT:\n"
            "      shell: \"echo output/sandbox\"\n",
            encoding="utf-8",
        )
        _write_repro_task(
            tree / "01-load",
            "Load",
            "steps:\n"
            "  - name: load\n"
            "    cmd: sh build.sh ${DATA} ${OUT}\n"
            "    deps:\n"
            "      - ${DATA}/raw.csv\n"
            "    outs:\n"
            "      - ${OUT}/panel.parquet\n",
        )
        graph = build_graph(
            tree, env={}, shell_runner=lambda cmd, cwd: "output/sandbox"
        )
        step = graph.step("load")
        assert step.cmd == "sh build.sh data/raw output/sandbox"
        assert step.cmd_logical == "sh build.sh ${DATA} ${OUT}"
        assert step.declared_deps == [
            PathRef(logical="${DATA}/raw.csv", resolved="data/raw/raw.csv")
        ]
        assert step.outs[0].path == PathRef(
            logical="${OUT}/panel.parquet", resolved="output/sandbox/panel.parquet"
        )

    def test_runner_template_expands_and_the_script_becomes_a_dep(self, tmp_path):
        tree = _tree(tmp_path)
        (tree / "config.yaml").write_text(
            "reproduction:\n  runners:\n    julia: julia --project=. {script}\n",
            encoding="utf-8",
        )
        _write_repro_task(
            tree / "01-load",
            "Load",
            "steps:\n"
            "  - name: figures\n"
            "    runner: julia\n"
            "    script: Code/figures.jl\n"
            "    outs: [output/fig.pdf]\n",
        )
        step = _graph(tree).step("figures")
        assert step.cmd == "julia --project=. Code/figures.jl"
        assert step.deps[0].logical == "Code/figures.jl"

    def test_env_deps_join_every_step(self, tmp_path):
        tree = _tree(tmp_path)
        (tree / "config.yaml").write_text(
            "reproduction:\n  env_deps:\n    - Project.toml\n    - Manifest.toml\n",
            encoding="utf-8",
        )
        _write_repro_task(
            tree / "01-load", "Load", "steps:\n  - name: load\n    cmd: true\n"
        )
        assert [d.logical for d in _graph(tree).step("load").deps] == [
            "Project.toml",
            "Manifest.toml",
        ]

    def test_julia_deps_pull_in_their_include_closure(self, tmp_path):
        tree = _tree(tmp_path)
        code = tmp_path / "Code"
        code.mkdir()
        (code / "run.jl").write_text('include("helper.jl")\n', encoding="utf-8")
        (code / "helper.jl").write_text("# leaf\n", encoding="utf-8")
        _write_repro_task(
            tree / "01-load",
            "Load",
            "steps:\n"
            "  - name: load\n"
            "    cmd: julia Code/run.jl\n"
            "    deps: [Code/run.jl]\n"
            "    outs: [out/raw.csv]\n",
        )
        assert [d.logical for d in _graph(tree).step("load").deps] == [
            "Code/run.jl",
            "Code/helper.jl",
        ]

# ---------------------------------------------------------------------------
# Edges, external inputs, serialization
# ---------------------------------------------------------------------------

def _two_task_pipeline(tmp_path, *, second_outs="outs: [output/table.tex]"):
    tree = _tree(tmp_path)
    (tmp_path / "input.csv").write_text("x\n", encoding="utf-8")
    _write_repro_task(
        tree / "01-build",
        "Build",
        "steps:\n"
        "  - name: build\n"
        "    cmd: sh build.sh\n"
        "    deps: [input.csv]\n"
        "    outs: [output/panel.parquet]\n",
    )
    _write_repro_task(
        tree / "02-estimate",
        "Estimate",
        "steps:\n"
        "  - name: estimate\n"
        "    cmd: sh estimate.sh\n"
        "    deps: [output/panel.parquet]\n"
        f"    {second_outs}\n",
        depends_on=["01-build"],
    )
    return tree


class TestEdges:
    def test_output_index_preserves_all_owners_and_path_boundaries(self, tmp_path):
        from _repro import overlaps

        tree = _tree(tmp_path)
        _write_repro_task(tree / "01-a", "A",
                          "steps:\n  - name: gen\n    cmd: true\n    outs: [out/x, out/xy, out/sub/a.csv]\n"
                          "  - name: dup\n    cmd: true\n    outs: [out/x, out/sub/b.csv]\n"
                          "  - name: read\n    cmd: true\n    deps: [out/x/data]\n")
        graph = _graph(tree)
        # The linker keeps the first owner, the build guard must see both.
        assert graph.step_edges == [("gen", "read", "out/x/data")]
        for path in ("out", "out/x", "out/x/data", "out/sub", "out/sub/a.csv", "other",
                     "out/**/*.csv", "out/x/data/*.csv", "out/x*", "*/sub/*", "**/*.csv", "other/*"):
            expected = [(s.name, o.path.resolved) for s in graph.steps for o in s.outs
                        if overlaps(path, o.path.resolved)]
            matches = [(s.name, o.path.resolved) for s, o in graph.outputs.matching(path, glob="*" in path)]
            if "*" in path:  # declaration order; a plain path lists the nearest cover first
                assert matches == expected, path
            else:
                assert sorted(matches) == sorted(expected), path

    def test_a_glob_is_compared_only_with_outs_near_its_folder(self, tmp_path, monkeypatch):
        import _repro

        tasks, compared, overlaps = 30, [], _repro.overlaps
        tree = _tree(tmp_path)
        for i in range(tasks):
            _write_repro_task(tree / f"{i:02d}-task", f"Task {i}",
                              f"steps:\n  - name: s{i}\n    cmd: true\n"
                              f"    deps: ['code/*.py', 'data/t{i - 1}/*.csv']\n    outs: [data/t{i}/o.csv]\n")
        monkeypatch.setattr(_repro, "overlaps", lambda *args, **kwargs: compared.append(args) or overlaps(*args, **kwargs))
        graph = _graph(tree)
        assert len(graph.step_edges) == tasks - 1
        assert len(compared) <= tasks

    def test_step_and_task_edges_follow_the_files(self, tmp_path):
        graph = _graph(_two_task_pipeline(tmp_path))
        assert graph.step_edges == [("build", "estimate", "output/panel.parquet")]
        assert graph.task_edges == [("01-build", "02-estimate")]

    def test_a_directory_out_produces_every_file_below_it(self, tmp_path):
        tree = _tree(tmp_path)
        _write_repro_task(
            tree / "01-build",
            "Build",
            "steps:\n  - name: build\n    cmd: sh build.sh\n    outs: [output/figures]\n",
        )
        _write_repro_task(
            tree / "02-paper",
            "Paper",
            "steps:\n"
            "  - name: paper\n"
            "    cmd: latexmk paper.tex\n"
            "    deps: [output/figures/fig1.pdf]\n"
            "    outs: [output/paper.pdf]\n",
            depends_on=["01-build"],
        )
        graph = _graph(tree)
        assert graph.step_edges == [("build", "paper", "output/figures/fig1.pdf")]
        assert graph.external_inputs == []

    def test_a_directory_dep_is_read_from_every_out_inside_it(self, tmp_path):
        tree = _tree(tmp_path)
        _write_repro_task(
            tree / "01-build",
            "Build",
            "steps:\n"
            "  - name: fig\n    cmd: sh fig.sh\n    outs: [output/figures/fig1.pdf]\n"
            "  - name: tab\n    cmd: sh tab.sh\n    outs: [output/figures/tab1.tex]\n",
        )
        _write_repro_task(
            tree / "02-paper",
            "Paper",
            "steps:\n"
            "  - name: paper\n"
            "    cmd: latexmk paper.tex\n"
            "    deps: [output/figures]\n"
            "    outs: [output/paper.pdf]\n",
        )
        graph = _graph(tree)
        assert graph.step_edges == [
            ("fig", "paper", "output/figures"),
            ("tab", "paper", "output/figures"),
        ]
        assert graph.external_inputs == []

    def test_an_out_inside_another_steps_out_is_an_error(self, tmp_path):
        tree = _tree(tmp_path)
        _write_repro_task(
            tree / "01-build",
            "Build",
            "steps:\n"
            "  - name: all\n    cmd: sh all.sh\n    outs: [output/figures]\n"
            "  - name: one\n    cmd: sh one.sh\n    outs: [output/figures/fig1.pdf]\n",
        )
        assert _has(_graph(tree), "error", "lies inside an out of step 'all'")

    def test_a_dep_no_step_produces_is_an_external_input(self, tmp_path):
        graph = _graph(_two_task_pipeline(tmp_path))
        assert [e.path.logical for e in graph.external_inputs] == ["input.csv"]
        assert graph.external_inputs[0].consumers == ["build"]
        assert graph.external_inputs[0].exists is True

    def test_a_step_reading_its_own_out_is_a_cycle(self, tmp_path):
        tree = _tree(tmp_path)
        _write_repro_task(
            tree / "01-build",
            "Build",
            "steps:\n"
            "  - name: build\n"
            "    cmd: sh build.sh\n"
            "    deps: [output/panel.parquet]\n"
            "    outs: [output/panel.parquet]\n",
        )
        graph = _graph(tree)
        assert graph.step_edges == [("build", "build", "output/panel.parquet")]
        assert _has(graph, "error", "step cycle")
        assert graph.external_inputs == []

    def test_json_serialization_round_trips(self, tmp_path):
        payload = graph_to_dict(_graph(_two_task_pipeline(tmp_path)))
        assert json.loads(json.dumps(payload)) == payload
        assert [t["path"] for t in payload["tasks"]] == ["01-build", "02-estimate"]
        assert payload["step_edges"] == [
            {"from": "build", "to": "estimate", "via": "output/panel.parquet"}
        ]
        # Each fact once: depends_on edges beside the step edges, findings only at the top.
        assert "task_edges" not in payload
        assert set(payload["dependencies"]) == {"tasks", "archived_tasks", "logical"}
        assert [(e["from"], e["to"], e["kind"]) for e in payload["dependencies"]["logical"]] == [
            ("01-build", "02-estimate", "logical")
        ]
        assert payload["steps"][0]["outs"][0]["sidecar"] is None

# ---------------------------------------------------------------------------
# Validation findings
# ---------------------------------------------------------------------------

class TestFindings:
    def test_never_built_outs_are_not_findings(self, tmp_path):
        tree = _two_task_pipeline(tmp_path)
        assert not (tmp_path / "output").exists()
        assert _graph(tree).findings == []

    def test_duplicate_step_names_across_the_tree(self, tmp_path):
        tree = _tree(tmp_path)
        for slug in ("01-a", "02-b"):
            _write_repro_task(
                tree / slug, slug, "steps:\n  - name: load\n    cmd: true\n"
            )
        graph = _graph(tree)
        assert _has(graph, "error", "step name 'load' is already used by task 01-a")
        assert len(graph.steps) == 1

    def test_two_steps_declaring_the_same_out(self, tmp_path):
        tree = _tree(tmp_path)
        for slug, name in (("01-a", "first"), ("02-b", "second")):
            _write_repro_task(
                tree / slug,
                slug,
                f"steps:\n  - name: {name}\n    cmd: true\n    outs: [output/panel.parquet]\n",
            )
        assert _has(_graph(tree), "error", "is declared by both step 'first'")

    def test_check_step_with_outs(self, tmp_path):
        tree = _tree(tmp_path)
        _write_repro_task(
            tree / "01-a",
            "A",
            "steps:\n  - name: drift\n    kind: check\n    cmd: true\n    outs: [out/x]\n",
        )
        assert _has(_graph(tree), "error", "check step 'drift' declares outs")

    def test_prose_outside_the_fence(self, tmp_path):
        tree = _tree(tmp_path)
        (tree / "01-a").mkdir()
        (tree / "01-a" / "task.md").write_text(
            '---\ntitle: "A"\nstatus: not-started\ndepends_on: []\n---\n\n'
            "## Objective\n\nObj.\n\n"
            "## Reproduction\n\nThese steps rebuild the panel.\n\n"
            "```yaml\nsteps: []\n```\n",
            encoding="utf-8",
        )
        assert _has(_graph(tree), "error", "prose outside the fenced yaml block")

    def test_yaml_outside_the_subset_in_a_section(self, tmp_path):
        tree = _tree(tmp_path)
        _write_repro_task(
            tree / "01-a", "A", "steps:\n  - name: load\n    cmd: |\n      echo hi\n"
        )
        assert _has(_graph(tree), "error", "literal block scalars")

    def test_unknown_config_key(self, tmp_path):
        tree = _tree(tmp_path)
        (tree / "config.yaml").write_text(
            "reproduction:\n  variables:\n    DATA: data\n", encoding="utf-8"
        )
        assert _has(_graph(tree), "error", "unknown 'reproduction' key 'variables'")

    def test_retired_config_keys_warn_and_keep_the_steps(self, tmp_path):
        tree = _tree(tmp_path)
        (tree / "config.yaml").write_text(
            "reproduction:\n  env_probe: python3 --version\n  code_roots:\n    - Code\n", encoding="utf-8"
        )
        _write_repro_task(tree / "01-a", "A", "steps:\n  - name: load\n    cmd: true\n")
        graph = _graph(tree)
        assert _has(graph, "warning", "'reproduction' key 'env_probe' is retired and ignored")
        assert _has(graph, "warning", "'reproduction' key 'code_roots' is retired and ignored")
        assert _messages(graph, "error") == []
        assert [s.name for s in graph.steps] == ["load"]

    def test_unknown_variable(self, tmp_path):
        tree = _tree(tmp_path)
        _write_repro_task(
            tree / "01-a",
            "A",
            "steps:\n  - name: load\n    cmd: true\n    outs:\n      - ${MISSING}/x.csv\n",
        )
        graph = _graph(tree)
        assert _has(graph, "error", "references unknown variable ${MISSING}")
        assert graph.steps == []

    def test_retired_tier_keys_warn_and_keep_the_steps(self, tmp_path):
        tree = _tree(tmp_path)
        _write_repro_task(
            tree / "01-a", "A", "tier: canon\nsteps:\n  - name: load\n    tier: canon\n    cmd: true\n"
        )
        graph = _graph(tree)
        assert _has(graph, "warning", "## Reproduction: 'tier' is retired and ignored")
        assert _has(graph, "warning", "step 'load': 'tier' is retired and ignored")
        assert _messages(graph, "error") == []
        assert [s.name for s in graph.steps] == ["load"]

    @pytest.mark.parametrize("key,value", [("title", "[]"), ("description", "'  '")])
    def test_step_display_text_requires_a_string(self, tmp_path, key, value):
        tree = _tree(tmp_path)
        _write_repro_task(tree / "01-a", "A", f"steps:\n  - name: load\n    cmd: true\n    {key}: {value}\n")
        assert _has(_graph(tree), "error", f"'{key}' must be a nonempty string")

    def test_unknown_step_key(self, tmp_path):
        tree = _tree(tmp_path)
        _write_repro_task(
            tree / "01-a", "A", "steps:\n  - name: load\n    cmd: true\n    output: x\n"
        )
        assert _has(_graph(tree), "error", "unknown step key 'output'")

    def test_step_needs_exactly_one_of_cmd_or_runner(self, tmp_path):
        tree = _tree(tmp_path)
        _write_repro_task(tree / "01-a", "A", "steps:\n  - name: load\n")
        assert _has(_graph(tree), "error", "must declare either 'cmd' or 'runner'")

    def test_undefined_runner(self, tmp_path):
        tree = _tree(tmp_path)
        _write_repro_task(
            tree / "01-a",
            "A",
            "steps:\n  - name: load\n    runner: julia\n    script: Code/run.jl\n",
        )
        assert _has(_graph(tree), "error", "which config.yaml does not define")

    @pytest.mark.parametrize(
        "block, fragment",
        [
            ("steps:\n  - cmd: true\n", "step 'name' must be a slug, found None"),
            (
                "steps:\n  - name: load panel\n    cmd: true\n",
                "step 'name' must be a slug, found 'load panel'",
            ),
            (
                "steps:\n  - name: load\n    kind: verify\n    cmd: true\n",
                "has kind 'verify'",
            ),
            (
                "steps:\n  - name: load\n    cmd: true\n    deps: Code/load.jl\n",
                "'deps' must be a list",
            ),
            (
                "steps:\n  - name: load\n    cmd: true\n    outs: out/panel.parquet\n",
                "'outs' must be a list",
            ),
            (
                "steps:\n  - name: load\n    cmd: true\n"
                "    outs:\n      - checksum: out/panel.sha256\n",
                "'outs' entries are a path, or 'path:' with an optional 'sidecar:'",
            ),
            (
                "steps:\n  - name: load\n    cmd: true\n"
                "    params:\n      window: [1, 2]\n",
                "'params' must be a flat mapping",
            ),
        ],
    )
    def test_structural_step_errors(self, tmp_path, block, fragment):
        tree = _tree(tmp_path)
        _write_repro_task(tree / "01-a", "A", block)
        graph = _graph(tree)
        assert _has(graph, "error", fragment)
        assert graph.steps == []

    def test_dep_that_is_neither_produced_nor_on_disk(self, tmp_path):
        tree = _tree(tmp_path)
        _write_repro_task(
            tree / "01-a",
            "A",
            "steps:\n  - name: load\n    cmd: true\n    deps: [data/absent.csv]\n",
        )
        graph = _graph(tree)
        assert _has(graph, "warning", "which no step produces and which is not on disk")
        assert graph.external_inputs[0].exists is False

    def test_a_declared_folder_dep_points_to_a_glob(self, tmp_path):
        tree = _tree(tmp_path)
        (tmp_path / "data" / "raw").mkdir(parents=True)
        block = "steps:\n  - name: load\n    cmd: true\n    deps: [{dep}]\n"
        _write_repro_task(tree / "01-a", "A", block.format(dep="data/raw"))
        assert _has(_graph(tree), "warning", "name the files it reads or a glob such as data/raw/*.csv")
        _write_repro_task(tree / "01-a", "A", block.format(dep='"data/raw/*.csv"'))
        graph = _graph(tree)
        assert _messages(graph, "warning") == []
        assert graph.external_inputs[0].exists is True

    @pytest.mark.parametrize("dep", ["out/parts", "out/parts/sub"])
    def test_a_folder_inside_another_steps_out_draws_no_glob_warning(self, tmp_path, dep):
        tree = _tree(tmp_path)
        (tmp_path / "out" / "parts" / "sub").mkdir(parents=True)
        _write_repro_task(tree / "01-a", "A", "steps:\n  - name: gen\n    cmd: true\n    outs: [out/parts]\n"
                          f"  - name: use\n    cmd: true\n    deps: [{dep}]\n")
        assert _messages(_graph(tree), "warning") == []

    @pytest.mark.parametrize("category", [None, "reproduction"])
    def test_a_glob_that_matches_nothing_warns_in_task_check(self, tmp_path, category):
        tree = _tree(tmp_path)
        (tmp_path / "data").mkdir()
        (tmp_path / "data" / "a.csv").write_text("x", encoding="utf-8")
        block = 'steps:\n  - name: load\n    cmd: true\n    deps: ["{dep}"]\n'
        _write_repro_task(tree / "01-a", "A", block.format(dep="data/*.CSV"))
        assert any("data/*.CSV matches no file on disk" in f.message for f in run_checks(tree, category))
        _write_repro_task(tree / "01-a", "A", block.format(dep="data/*.csv"))
        assert [f for f in run_checks(tree, category) if f.severity == "warning"] == []

    def test_a_bracket_in_an_out_stays_literal(self, tmp_path):
        tree = _tree(tmp_path)
        _write_repro_task(tree / "01-a", "A", "steps:\n  - name: fig\n    cmd: true\n    outs: ['fig[2a].pdf']\n"
                          "  - name: use\n    cmd: true\n    deps: ['fig[[]2a].pdf']\n")
        graph = _graph(tree)
        assert _messages(graph, "error") == []
        assert [(src, dst) for src, dst, _ in graph.step_edges] == [("fig", "use")]

    @pytest.mark.parametrize("field", ['outs: ["out/*.csv"]', 'runner: sh\n    script: "Code/*.sh"',
                                       'outs:\n      - path: out/a.parquet\n        sidecar: "out/*.sha"'])
    def test_only_deps_take_a_glob(self, tmp_path, field):
        tree = _tree(tmp_path)
        (tree / "config.yaml").write_text("reproduction:\n  runners:\n    sh: sh {script}\n", encoding="utf-8")
        cmd = "" if "runner" in field else "    cmd: true\n"
        _write_repro_task(tree / "01-a", "A", f"steps:\n  - name: gen\n{cmd}    {field}\n")
        assert _has(_graph(tree), "error", "only 'deps' entries take a glob")

    def test_a_glob_dep_links_the_outs_it_matches(self, tmp_path):
        tree = _tree(tmp_path)
        _write_repro_task(
            tree / "01-a", "A",
            "steps:\n"
            "  - name: csv\n    cmd: true\n    outs: [out/t/a.csv]\n"
            "  - name: log\n    cmd: true\n    outs: [out/t/a.log]\n"
            "  - name: deep\n    cmd: true\n    outs: [out/t/sub]\n"
            "  - name: whole\n    cmd: true\n    outs: [res]\n"
            '  - name: flat\n    cmd: true\n    deps: ["out/t/*.csv"]\n'
            '  - name: tree\n    cmd: true\n    deps: ["out/**/*.csv"]\n'
            '  - name: inside\n    cmd: true\n    deps: ["res/*.csv"]\n',
        )
        edges = {(src, dst) for src, dst, _ in _graph(tree).step_edges}
        assert edges == {("csv", "flat"), ("csv", "tree"), ("deep", "tree"), ("whole", "inside")}

    def test_include_warnings_are_attributed_to_the_owning_task(self, tmp_path):
        tree = _tree(tmp_path)
        code = tmp_path / "Code"
        code.mkdir()
        (code / "run.jl").write_text('include("gone.jl")\n', encoding="utf-8")
        _write_repro_task(
            tree / "01-a",
            "A",
            "steps:\n"
            "  - name: load\n"
            "    cmd: julia Code/run.jl\n"
            "    deps: [Code/run.jl]\n"
            "    outs: [out/x.csv]\n",
        )
        graph = _graph(tree)
        warning = next(f for f in graph.findings if f.severity == "warning")
        assert warning.task_path == "01-a"
        assert warning.category == "reproduction"
        assert "does not exist" in warning.message

    def test_findings_use_the_task_check_finding_shape(self, tmp_path):
        tree = _tree(tmp_path)
        _write_repro_task(tree / "01-a", "A", "level: high\nsteps: []\n")
        finding = run_checks(tree, "reproduction")[0]
        assert finding.to_dict().keys() == {
            "task_path",
            "category",
            "severity",
            "message",
        }
        assert finding.to_text().startswith("[ERROR] [reproduction] 01-a:")

    def test_one_broken_task_does_not_hide_the_rest(self, tmp_path):
        tree = _tree(tmp_path)
        _write_repro_task(tree / "01-broken", "Broken", "steps:\n  - name: a\n    cmd: |\n      x\n")
        _write_repro_task(tree / "02-good", "Good", "steps:\n  - name: b\n    cmd: true\n")
        graph = _graph(tree)
        assert [s.name for s in graph.steps] == ["b"]
        assert _has(graph, "error", "literal block scalars")


# ---------------------------------------------------------------------------
# Glob matching
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("pattern, path, hit", [
    ("data/*.csv", "data/a.csv", True),
    ("data/*.csv", "data/.a.csv", False),
    ("data/*.csv", "data/sub/a.csv", False),
    ("data/**/*.csv", "data/a.csv", True),
    ("data/**/*.csv", "data/x/y/a.csv", True),
    ("data/**/*.csv", "data/.git/a.csv", False),
    ("**/*.csv", "a/b.csv", True),
    ("data/**", "data/x/y", True),
    ("data/**", "data/x/.DS_Store", False),
    ("data/**", "data", False),
    ("data/[!a].csv", "data/b.csv", True),
    ("data/[[]1].csv", "data/[1].csv", True),
])
def test_glob_match(pattern, path, hit):
    from _repro import glob_match
    assert glob_match(pattern, path) is hit


def test_an_unresolved_variable_glob_covers_only_its_matches():
    from _repro_signals import _matches
    assert _matches("output/fig/a.png", "${OUT}/fig/*.png")
    assert not _matches("output/tables/a.csv", "${OUT}/fig/*.png")
