"""The same settings file works in a user's home and a project's task tree."""
import pytest

from _config import config_paths, dashboard_mode, user_config_path
from _edit_detect import detect
from _repro import build_graph, load_project_config
from _repro_acceptance import impact, source_signature
from _repro_state import runner_paths


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    user_config_path().parent.mkdir(parents=True)
    root = tmp_path / "project" / "superRA"
    root.mkdir(parents=True)
    return root


@pytest.mark.parametrize("default, override, expected", [
    (None, None, "auto"), ("off", None, "off"), ('"off"', "auto", "auto"),
    ("auto", '"off"', "off"), (None, "off", "off"),
])
def test_dashboard_precedence(root, default, override, expected):
    user, project = config_paths(root)
    assert user.name == project.name == "config.yaml"
    for path, value in zip((user, project), (default, override)):
        if value:
            path.write_text(f"dashboard:\n  tailscale: {value}\n")
    assert dashboard_mode(root) == expected
    assert load_project_config(root) == ({}, [])


@pytest.mark.parametrize("layer", ["user", "project"])
@pytest.mark.parametrize("bad", [
    "dashboard: invalid", "dashboard:\n  tailscale: on", "dashboard:\n  tailscale: []",
    "dashboard:\n  tailscal: off", "dashboard:\n  tailscale: off\n  tailscale: auto",
])
def test_invalid_dashboard_settings(root, layer, bad):
    user, project = config_paths(root)
    (user if layer == "user" else project).write_text(bad)
    with pytest.raises(ValueError, match=layer):
        dashboard_mode(root)


def test_partial_overrides_and_first_matching_cleaner(root):
    user, project = config_paths(root)
    user.write_text("""dashboard:
  tailscale: off
reproduction:
  vars:
    X:
      shell: never
    Y: user
  runners:
    py: python {script}
    sh: sh {script}
  env_deps: [old.lock]
  normalize:
    "*": off
""")
    project.write_text("""reproduction:
  vars:
    X:
      env: LOCAL
  runners:
    py: python3 {script}
  env_deps: []
  normalize:
    "*.pdf": builtin:pdf
""")
    assert dashboard_mode(root) == "off"
    graph = build_graph(root, env={"LOCAL": "project"}, shell_runner=lambda *_: pytest.fail())
    assert graph.config.variables == {"X": "project", "Y": "user"}
    assert graph.config.runners == {"py": "python3 {script}", "sh": "sh {script}"}
    assert graph.config.env_deps == []
    assert list(graph.config.normalize) == ["*.pdf", "*"]


def test_effective_reproduction_guard_and_edit_detection(root):
    user, project = config_paths(root)
    cache = {}
    baseline = source_signature(root, cache)
    calls = []

    def poll():
        detect(root, "check", lambda: calls.append(True) or [])

    poll()
    user.write_text("dashboard:\n  tailscale: off\n")
    assert source_signature(root, cache) == baseline
    poll()
    user.write_text("reproduction:\n  env_deps: [one]\n")
    first = source_signature(root, cache)
    assert first != baseline
    poll()
    project.write_text("reproduction:\n  env_deps: [two]\n")
    second = source_signature(root, cache)
    assert first != second
    user.write_text("reproduction:\n  env_deps: [three]\n")
    assert source_signature(root, cache) == second
    poll()
    project.unlink()
    assert source_signature(root, cache) != second
    poll()
    user.unlink()
    assert source_signature(root, cache) == baseline
    poll()
    assert len(calls) == 6


def test_impact_distinguishes_sources(root):
    user, project = config_paths(root)
    user.write_text("reproduction:\n  vars:\n    X: inherited\n    Y: overridden\n")
    project.write_text("reproduction:\n  vars:\n    Y: project\n")
    (root / "task.md").write_text("""---
title: Example
status: not-started
depends_on: []
---

## Objective

Example.

## Reproduction

```yaml
steps:
  - name: one
    cmd: echo ${X}
    kind: check
  - name: two
    cmd: echo ${Y}
    kind: check
```
""")
    graph = build_graph(root)
    for file, expected in [(user, "one"), (project, "two")]:
        result = impact(graph, runner_paths(root.parent, root), [str(file)])
        assert [r["step"] for r in result["direct"]] == [expected]


def test_diagnostics_identify_the_source_of_an_inherited_variable(root):
    user, project = config_paths(root)
    user.write_text("reproduction:\n  vars:\n    X:\n      env: MISSING\n")
    project.write_text("reproduction:\n  vars:\n    Y: anything\n")
    assert any("MISSING" in f.message and "user settings" in f.message
               for f in build_graph(root, env={}).findings)
    assert dashboard_mode(root) == "auto"


def test_launch_never_quotes_invalid_content(root):
    user_config_path().write_text("malformed unrelated value\n")
    with pytest.raises(ValueError, match="user settings") as error:
        dashboard_mode(root)
    assert "unrelated" not in str(error.value)


def test_impact_selects_matching_cleaners_by_source(root):
    user, project = config_paths(root)
    user.write_text('reproduction:\n  normalize:\n    "*.pdf": builtin:pdf\n    "elsewhere/*": off\n')
    project.write_text('reproduction:\n  normalize:\n    "charts/*.pdf": off\n    "*.txt": off\n')
    (root.parent / "tables" / "nested").mkdir(parents=True)
    (root.parent / "tables" / "nested" / "report.pdf").touch()
    (root.parent / "tables" / "notes.txt").touch()
    (root / "task.md").write_text("""---
title: Example
status: not-started
depends_on: []
---

## Objective

Example.

## Reproduction

```yaml
steps:
  - name: text
    cmd: echo
    outs: [summary.txt]
  - name: pdf
    cmd: echo
    outs: [report.pdf]
  - name: chart
    cmd: echo
    outs: [charts/figure.pdf]
  - name: directory
    cmd: echo
    outs: [tables]
```
""")
    graph = build_graph(root)
    result = impact(graph, runner_paths(root.parent, root), [str(user), str(project)])
    assert {
        step["step"]: {reason["path"]: [origin["via"] for origin in reason["origins"]]
                       for reason in step["reasons"]}
        for step in result["direct"]
    } == {
        "text": {str(project): ["normalize *.txt"]},
        "pdf": {str(user): ["normalize *.pdf"]},
        "chart": {str(project): ["normalize charts/*.pdf"]},
        "directory": {str(user): ["normalize *.pdf"], str(project): ["normalize *.txt"]},
    }


@pytest.mark.parametrize("bad", ["[]", '""', "builtin:unknown"])
def test_normalization_errors_name_the_source_of_the_invalid_rule(root, bad):
    user, project = config_paths(root)
    user.write_text(f'reproduction:\n  normalize:\n    "*.pdf": {bad}\n')
    project.write_text('reproduction:\n  normalize:\n    "*.txt": off\n')
    findings = [f.message for f in build_graph(root).findings if f.severity == "error"]
    assert len(findings) == 1
    assert "*.pdf" in findings[0] and "user settings" in findings[0]
