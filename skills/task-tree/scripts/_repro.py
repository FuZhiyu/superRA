#!/usr/bin/env python3
"""Reproduction graph model for the task tree.

Turns a task tree into a validated build graph: parse task declarations
and the ``reproduction:`` key of the user and project settings,
resolve variables, expand Julia ``include`` closures,
infer step-to-step and task-to-task edges, and report findings.

Stdlib only. This module never executes a build; the runner, the task CLI, the
dashboard, and the reminder hook all consume the graph it returns.

The contract this implements is ``references/task-file-contract.md``
§Reproduction Section.
"""

from __future__ import annotations

import os
import posixpath
import re
import subprocess
from bisect import bisect_left
from dataclasses import dataclass, field, replace
from functools import cached_property
from pathlib import Path
from typing import Any, Callable

from _config import CONFIG_FILENAME, YamlSubsetError, parse_yaml_subset, read_section
from _task_io import VALID_STATUSES, Task, markdown_fences, parse_body_sections, walk_tree
from _task_dependencies import Dependencies, archived_paths, compose, cycle_path, cyclic_components, within
from _task_validate import Finding
from _online_only import is_online_only, path_online_only
from _repro_normalize import config_errors, step_cleaners
from _repro_layout import project_ref, repro_home, root_leftovers, stamps_ref


REPRO_SECTION = "Reproduction"
CONFIG_KEY = "reproduction"
CATEGORY = "reproduction"

STEP_KINDS = ("build", "check")

SECTION_KEYS = ("steps",)
STEP_KEYS = ("name", "title", "description", "cmd", "runner", "script", "deps", "ignored_deps", "outs", "kind", "params")
OUT_KEYS = ("path", "sidecar", "may_skip")
RETIRED_KEYS = ("tier",)
RETIRED_KEY_WARNING = "{key!r} is retired and ignored; remove the key and name task targets instead"
CONFIG_KEYS = ("vars", "runners", "env_deps", "normalize")
RETIRED_CONFIG_KEYS = ("env_probe", "code_roots")

STEP_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
VAR_REF_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


# ---------------------------------------------------------------------------
# Glob deps
# ---------------------------------------------------------------------------
# A dep whose declared (logical) path has `*`, `?`, or `[...]` reads the files
# it matches: `*` stays inside one path segment, a whole `**` segment spans any
# number of them, and a wildcard never matches a leading dot, as in the shell.
# A literal `[` is written `[[]`. Glob-ness comes from the logical path, so a
# `[` in the project root or a `${VAR}` value never makes a path a glob.

GLOB_CHARS = frozenset("*?[")


def is_glob(path: str) -> bool:
    return not GLOB_CHARS.isdisjoint(path)


def glob_base(pattern: str) -> str:
    """The literal directory a glob starts from: its segments before the first wildcard."""
    parts = pattern.split("/")
    for i, part in enumerate(parts):
        if is_glob(part):
            return "/".join(parts[:i])
    return pattern


def _segment_regex(segment: str) -> str:
    out = ["(?!\\.)"] if segment[:1] in GLOB_CHARS else []
    i = 0
    while i < len(segment):
        char = segment[i]
        end = -1
        if char == "[":
            j = i + 1 + (segment[i + 1:i + 2] == "!")
            j += segment[j:j + 1] == "]"
            end = segment.find("]", j)
        if char == "*":
            out.append("[^/]*")
        elif char == "?":
            out.append("[^/]")
        elif end > 0:
            inner = segment[i + 1:end]
            negate = inner.startswith("!")
            body = re.sub(r"([\\\[\]])", r"\\\1", inner[negate:])
            out.append("[" + "^" * negate + body + "]")
            i = end
        else:
            out.append(re.escape(char))
        i += 1
    return "".join(out)


_GLOB_RES: dict[str, re.Pattern] = {}


def glob_regex(pattern: str) -> re.Pattern:
    compiled = _GLOB_RES.get(pattern)
    if compiled is None:
        segments = pattern.split("/")
        parts = []
        for i, segment in enumerate(segments):
            last = i == len(segments) - 1
            if segment == "**":
                parts.append("(?:(?!\\.)[^/]+/)*(?!\\.)[^/]+" if last else "(?:(?!\\.)[^/]+/)*")
            else:
                parts.append(_segment_regex(segment) + ("" if last else "/"))
        compiled = _GLOB_RES[pattern] = re.compile("".join(parts) + r"\Z")
    return compiled


def glob_match(pattern: str, path: str) -> bool:
    return glob_regex(pattern).match(path) is not None


def glob_could_hold(pattern: str, directory: str) -> bool:
    """Whether a file inside `directory` could match `pattern`."""
    tail = pattern.split("/")
    for i, segment in enumerate(directory.split("/")):
        if i >= len(tail):
            return False
        if tail[i] == "**":
            return not segment.startswith(".")
        if i == len(tail) - 1 or not glob_match(tail[i], segment):
            return False
    return True


def glob_split(path: Path) -> tuple[Path, str] | None:
    """(base directory, pattern relative to it) when *path* is a glob, else None.

    Only the part below the nearest existing directory is read as a pattern,
    so a `[` in the project root or a `${VAR}` value stays literal.
    """
    text = str(path)
    if not is_glob(text) or os.path.lexists(text):
        return None
    ancestor = path.parent
    while not ancestor.exists() and ancestor != ancestor.parent:
        ancestor = ancestor.parent
    tail = os.path.relpath(text, ancestor).replace(os.sep, "/")
    if not is_glob(tail):
        return None
    base = glob_base(tail)
    return (ancestor / base, tail[len(base) + 1:]) if base else (ancestor, tail)


def glob_filters(root: str, glob: str):
    """(enter, keep) for an `os.walk` from *root*: whether a match could lie in a
    subdirectory, and whether a file matches *glob*, a pattern relative to *root*."""
    match = glob_regex(glob).match

    def rel(parent: str, name: str) -> str:
        return os.path.relpath(os.path.join(parent, name), root).replace(os.sep, "/")

    return (lambda parent, name: glob_could_hold(glob, rel(parent, name)),
            lambda parent, name: match(rel(parent, name)) is not None)


def covers(dep: str, path: str, glob: bool | None = None) -> bool:
    """Whether a dep reads `path`: the file itself, a file inside a directory dep, or a glob match.

    *glob* is the dep's `PathRef.glob`; a bare string is judged by its own characters.
    """
    if is_glob(dep) if glob is None else glob:
        return glob_match(dep, path)
    return path == dep or path.startswith(dep + "/")


def overlaps(dep: str, path: str, glob: bool | None = None) -> bool:
    """Whether a dep reads `path` or something inside it; *glob* as in `covers`.

    For a glob, a `path` with no extension counts as a directory, which
    overlaps when a match could lie in it.
    """
    if not (is_glob(dep) if glob is None else glob):
        return path == dep or path.startswith(dep + "/") or dep.startswith(path + "/")
    base = glob_base(dep)
    return (not path or base == path or base.startswith(path + "/") or glob_match(dep, path)
            or not posixpath.splitext(path)[1] and glob_could_hold(dep, path))


# ---------------------------------------------------------------------------
# Section extraction
# ---------------------------------------------------------------------------

def extract_repro_block(section: str) -> str:
    """The legacy section holds exactly one fenced YAML document."""
    lines = section.split("\n")
    blocks = list(markdown_fences(lines))
    if not blocks:
        raise YamlSubsetError("the section body must be one fenced yaml block")
    start, close, info = blocks[0]
    if info != "yaml":
        raise YamlSubsetError(f"the fence must be ```yaml, found {info or '(none)'!r}", start + 1)
    if close is None:
        raise YamlSubsetError("the fenced yaml block is never closed")
    if len(blocks) > 1:
        raise YamlSubsetError("a Reproduction section holds exactly one fenced yaml block", blocks[1][0] + 1)
    for i, line in enumerate(lines):
        if not start <= i <= close and line.strip():
            raise YamlSubsetError(
                "prose outside the fenced yaml block is not allowed in a Reproduction section", i + 1
            )
    return "\n".join(lines[start + 1:close])


@dataclass(frozen=True)
class ReproSource:
    text: str
    details_index: int | None = None
    closed: bool = True

    @property
    def label(self) -> str:
        if self.details_index is None:
            return f"## {REPRO_SECTION}"
        return f"## Details repro fence {self.details_index + 1}"

    def document(self) -> dict:
        """Normalize one source to a steps document before validation."""
        if self.details_index is None:
            document = parse_yaml_subset(extract_repro_block(self.text))
            if document is None:
                return {}
            if not isinstance(document, dict):
                raise YamlSubsetError("the block must be a mapping")
            return document
        if not self.closed:
            raise YamlSubsetError("the repro fence is never closed")
        step = parse_yaml_subset(self.text)
        if not isinstance(step, dict):
            raise YamlSubsetError("expected one step mapping")
        return {"steps": [step]}


def details_sources(section: str) -> list[ReproSource]:
    sources = []
    if "repro" in section:
        lines = section.split("\n")
        for start, close, info in markdown_fences(lines):
            if info == "repro" and not lines[start].startswith(" "):
                sources.append(ReproSource("\n".join(lines[start + 1:close]), len(sources), close is not None))
    return sources


def reproduction_sources(body: str) -> list[ReproSource]:
    """All declaration sources, including malformed blocks, without prose."""
    sources = []
    for heading, section in parse_body_sections(body).items():
        if heading == REPRO_SECTION:
            sources.append(ReproSource(section))
        elif heading == "Details":
            sources.extend(details_sources(section))
    return sources


# ---------------------------------------------------------------------------
# Graph data model
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class PathRef:
    """A graph node path in both forms.

    ``logical`` keeps the ``${VAR}`` spelling and is the node id, so a lock file
    written from one checkout does not embed its author or branch. ``resolved``
    is what the runner hashes.
    """

    logical: str
    resolved: str

    @property
    def glob(self) -> bool:
        return is_glob(self.logical)

    def to_dict(self) -> dict:
        return {"logical": self.logical, "resolved": self.resolved}


Node = tuple[str, str, str | None]  # lock id, path to hash, path that must exist


@dataclass(frozen=True)
class Out:
    """A declared output, with the optional sidecar the runner hashes instead."""

    path: PathRef
    sidecar: PathRef | None = None
    may_skip: bool = False  # a run may leave it as it was; outside the build signature

    @property
    def node(self) -> Node:
        return (self.path.logical, (self.sidecar or self.path).resolved,
                self.path.resolved if self.sidecar else None)

    def to_dict(self) -> dict:
        return {
            "path": self.path.to_dict(),
            "sidecar": self.sidecar.to_dict() if self.sidecar else None,
        }


@dataclass
class Step:
    """One build unit: a command, the files it reads, and the files it writes."""

    name: str
    task_path: str
    kind: str = "build"
    cmd: str = ""
    cmd_logical: str = ""
    runner: str | None = None
    script: PathRef | None = None
    declared_deps: list[PathRef] = field(default_factory=list)
    deps: list[PathRef] = field(default_factory=list)
    ignored_deps: list[PathRef] = field(default_factory=list)  # loaded code that cannot change the result; outside the build signature
    outs: list[Out] = field(default_factory=list)
    params: dict = field(default_factory=dict)
    dependency_origins: dict[str, list[dict]] = field(default_factory=dict)
    cleaners: dict[str, object] = field(default_factory=dict)  # `_repro_normalize.step_cleaners`
    title: str = ""
    description: str = ""
    stamp: str = ""  # a check step's stamp file, project-relative; set when the graph is built
    details_index: int | None = field(default=None, compare=False)

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "task": self.task_path,
            "kind": self.kind,
            "cmd": self.cmd,
            "cmd_logical": self.cmd_logical,
            "runner": self.runner,
            "script": self.script.to_dict() if self.script else None,
            "declared_deps": [d.to_dict() for d in self.declared_deps],
            "deps": [d.to_dict() for d in self.deps],
            "outs": [o.to_dict() for o in self.outs],
            "params": self.params,
            "dependency_origins": self.dependency_origins,
        }


@dataclass
class ReproConfig:
    """Effective reproduction settings for one worktree."""

    variables: dict[str, str] = field(default_factory=dict)
    runners: dict[str, str] = field(default_factory=dict)
    env_deps: list[str] = field(default_factory=list)
    normalize: dict[str, str] = field(default_factory=dict)  # as configured; `_repro_normalize` adds the defaults
    user_keys: set[tuple[str, str | None]] = field(default_factory=set, repr=False, compare=False)

    def to_dict(self) -> dict:
        return {
            "vars": dict(self.variables),
            "runners": dict(self.runners),
            "env_deps": list(self.env_deps),
            "normalize": dict(self.normalize),
        }


@dataclass
class ExternalInput:
    """A dep at the graph boundary: read by a step, produced by none."""

    path: PathRef
    consumers: list[str]
    exists: bool

    def to_dict(self) -> dict:
        return {
            **self.path.to_dict(),
            "consumers": list(self.consumers),
            "exists": self.exists,
        }


class OutputIndex:
    """One graph's declarations, including collisions needed by validation and build guards."""

    def __init__(self, steps: list[Step]):
        self.entries = [(step, out) for step in steps for out in step.outs]
        self.nodes = {out.path.resolved: out.node for _, out in self.entries}
        self._positions: dict[str, list[int]] = {}
        for i, (_, out) in enumerate(self.entries):
            self._positions.setdefault(out.path.resolved, []).append(i)
        self._paths = sorted(self._positions)

    def _covering(self, path: str) -> list[int]:
        positions = []
        while True:
            positions.extend(self._positions.get(path, ()))
            path, sep, _ = path.rpartition("/")
            if not sep:
                return positions

    def _below(self, path: str) -> list[int]:
        prefix = path + "/"
        i = bisect_left(self._paths, prefix)
        positions = []
        while i < len(self._paths) and self._paths[i].startswith(prefix):
            positions.extend(self._positions[self._paths[i]])
            i += 1
        return sorted(positions)

    def covering(self, path: str) -> list[tuple[Step, Out]]:
        """Exact declarations and enclosing directory outs, nearest first."""
        return [self.entries[i] for i in self._covering(path)]

    def below(self, path: str) -> list[tuple[Step, Out]]:
        """Strict descendants, in declaration order."""
        return [self.entries[i] for i in self._below(path)]

    def matching(self, path: str, glob: bool) -> list[tuple[Step, Out]]:
        """Outs a dep overlaps; for a glob, in declaration order."""
        if not glob:
            return self.covering(path) + self.below(path)
        base = glob_base(path)  # only an out around or below this folder can overlap
        near = sorted(self._covering(base) + self._below(base)) if base else range(len(self.entries))
        return [self.entries[i] for i in near if overlaps(path, self.entries[i][1].path.resolved, glob=True)]


@dataclass
class Graph:
    """The whole reproduction graph plus the findings its construction raised."""

    config: ReproConfig = field(default_factory=ReproConfig)
    steps: list[Step] = field(default_factory=list)
    section_tasks: list[str] = field(default_factory=list)       # tasks declaring a section
    producers: dict[str, str] = field(default_factory=dict)      # resolved out -> step
    step_edges: list[tuple[str, str, str]] = field(default_factory=list)
    task_edges: list[tuple[str, str]] = field(default_factory=list)
    external_inputs: list[ExternalInput] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    dependencies: Dependencies | None = None
    archived_steps: list[Step] = field(default_factory=list)
    # A broken block can coexist with another whose outputs we can still identify.
    unregistered: dict[str, list[PathRef]] = field(default_factory=dict)
    unparsed: dict[str, str] = field(default_factory=dict)
    step_cycles: dict[str, set[str]] = field(default_factory=dict)  # finding message -> its steps

    # Declarations are final once linking starts. Each new graph gets its own indexes.
    @cached_property
    def outputs(self) -> OutputIndex:
        return OutputIndex(self.steps)

    @cached_property
    def by_name(self) -> dict[str, Step]:
        return {s.name: s for s in self.steps}

    @cached_property
    def _by_task(self) -> dict[str, list[Step]]:
        grouped = {}
        for step in self.steps:
            grouped.setdefault(step.task_path, []).append(step)
        return grouped

    @cached_property
    def external_paths(self) -> set[str]:
        return {e.path.logical for e in self.external_inputs}

    def parents(self, names) -> dict[str, list[str]]:
        """Distinct producers in the selection, in edge order."""
        parents = {name: {} for name in names}
        for src, dst, _ in self.step_edges:
            if src in parents and dst in parents:
                parents[dst][src] = None
        return {name: list(links) for name, links in parents.items()}

    def step(self, name: str) -> Step | None:
        return self.by_name.get(name)

    def steps_for(self, task_path: str) -> list[Step]:
        return list(self._by_task.get(task_path, ()))


def graph_to_dict(graph: Graph) -> dict:
    """Serialize a graph to the JSON shape the dashboard consumes."""
    def record(step: Step) -> dict:
        # Keep display copy out of the execution receipts that use Step.to_dict().
        data = {**step.to_dict(), "title": step.title, "description": step.description}
        if step.details_index is not None:
            data["details_index"] = step.details_index
        if step.ignored_deps:
            data["ignored_deps"] = [d.to_dict() for d in step.ignored_deps]
        if may_skip := [o.path.logical for o in step.outs if o.may_skip]:
            data["may_skip"] = may_skip
        return data

    dependencies = graph.dependencies.to_dict() if graph.dependencies else None
    return {
        "config": graph.config.to_dict(),
        "tasks": [
            {
                "path": path,
                "steps": [s.name for s in graph.steps_for(path)],
            }
            for path in sorted(graph.section_tasks)
        ],
        "steps": [record(s) for s in graph.steps],
        "step_edges": [
            {"from": src, "to": dst, "via": via} for src, dst, via in graph.step_edges
        ],
        # Task nodes and `depends_on` edges only: grouped edges, boundary views,
        # and dependency findings repeat `step_edges` and `findings`.
        "dependencies": dependencies and {
            "tasks": dependencies["tasks"],
            "archived_tasks": dependencies["archived_tasks"],
            "logical": graph.dependencies.logical,
        },
        "archived_steps": [record(s) for s in graph.archived_steps],
        "external_inputs": [e.to_dict() for e in graph.external_inputs],
        "findings": [f.to_dict() for f in graph.findings],
    }


# ---------------------------------------------------------------------------
# Julia include closures
# ---------------------------------------------------------------------------

_INCLUDE_OPEN_RE = re.compile(r"\binclude\s*\(")
_JULIA_STRING_RE = re.compile(r'^"((?:[^"\\]|\\.)*)"$')
_JULIA_CALL_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_!]*)\((.*)\)$", re.DOTALL)
_JULIA_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_!]*$")


def _julia_source(text: str) -> str:
    """Strip ``#`` line comments so a commented-out include is not followed."""
    return "\n".join(_strip_comment_naive(line) for line in text.split("\n"))


def _strip_comment_naive(line: str) -> str:
    quote: str | None = None
    for i, ch in enumerate(line):
        if quote is not None:
            if ch == "\\":
                continue
            if ch == quote:
                quote = None
        elif ch in "\"'":
            quote = ch
        elif ch == "#":
            return line[:i]
    return line


def _include_args(text: str):
    """Yield the argument text of each ``include(...)`` call, parens balanced."""
    for match in _INCLUDE_OPEN_RE.finditer(text):
        depth, index = 1, match.end()
        while index < len(text) and depth:
            depth += {"(": 1, ")": -1}.get(text[index], 0)
            index += 1
        if depth == 0:
            yield text[match.end():index - 1]


def _call_args(text: str) -> list[str]:
    """Split a call's argument list on its top-level commas."""
    args: list[str] = []
    depth = 0
    current = ""
    for char in text:
        if char in "([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
        if char == "," and depth == 0:
            args.append(current)
            current = ""
        else:
            current += char
    args.append(current)
    return [arg for arg in (a.strip() for a in args) if arg]


def _string_segments(parts: list[str]) -> list[str] | None:
    """Every argument's string literal, or None when one is not a literal."""
    segments: list[str] = []
    for part in parts:
        piece = _JULIA_STRING_RE.match(part)
        if not piece:
            return None
        segments.append(piece.group(1))
    return segments


def _include_target(arg: str) -> list[tuple[str, str]] | None:
    """Candidate ``(anchor, path)`` pairs for one ``include(...)`` argument.

    The anchor is ``"dir"`` for a path relative to the including file and
    ``"root"`` for one relative to the project root. Returns None when nothing
    static can be read out of the argument.
    """
    arg = arg.strip()
    literal = _JULIA_STRING_RE.match(arg)
    if literal:
        return [("dir", literal.group(1))]
    call = _JULIA_CALL_RE.match(arg)
    if not call:
        return None
    name, parts = call.group(1), _call_args(call.group(2))
    if name in ("projectdir", "srcdir", "scriptsdir"):
        segments = _string_segments(parts)
        if not segments:
            return None
        prefix = {"projectdir": "", "srcdir": "src", "scriptsdir": "scripts"}[name]
        joined = posixpath.join(*segments)
        return [("root", posixpath.join(prefix, joined) if prefix else joined)]
    if name != "joinpath" or not parts:
        return None
    head, rest = parts[0], parts[1:]
    if head in ("@__DIR__", "@__dir__"):
        segments = _string_segments(rest)
        return [("dir", posixpath.join(*segments))] if segments else None
    if head in ("projectdir()", "srcdir()", "scriptsdir()"):
        segments = _string_segments(rest)
        prefix = {"projectdir()": "", "srcdir()": "src", "scriptsdir()": "scripts"}[head]
        if not segments:
            return None
        joined = posixpath.join(*segments)
        return [("root", posixpath.join(prefix, joined) if prefix else joined)]
    segments = _string_segments(parts)
    if segments:
        return [("dir", posixpath.join(*segments))]
    # A variable root — `joinpath(REPO_ROOT, "Code", "x.jl")` is the common
    # research-repo idiom, and the variable is nearly always the project root or
    # the script's own directory. Offer both; the caller keeps the one on disk.
    segments = _string_segments(rest)
    if not _JULIA_NAME_RE.match(head) or not segments:
        return None
    joined = posixpath.join(*segments)
    return [("root", joined), ("dir", joined)]


def include_closure(
    entry: Path, project_root: Path, variables: dict[str, str] | None = None
) -> tuple[list[str], list[str]]:
    """Return (transitive included files, warnings) for a Julia entry point.

    Paths come back as portable ids, sorted, excluding *entry* itself: relative
    to the project root, or ``${VAR}/...`` below a variable's directory, taken
    from the path as written so a symlink never leaks its machine-specific
    target. An ``include`` whose argument is not statically resolvable, whose
    target is missing on disk, or whose target has no portable id is reported
    as a warning rather than dropped silently.
    """
    found: list[str] = []
    warnings_out: list[str] = []
    seen: set[Path] = set()
    roots = _portable_roots(project_root, variables or {})

    def label(path: Path) -> str:
        return _portable_id(path, roots) or path.as_posix()

    pending = [Path(os.path.abspath(entry))]
    while pending:
        current = pending.pop()
        try:
            resolved = current.resolve()
        except OSError:
            continue
        if resolved in seen:
            continue
        seen.add(resolved)
        try:
            if is_online_only(current, current.stat()):
                warnings_out.append(
                    f"{label(current)}: online-only here, so its "
                    f"includes were not scanned; download it to detect them"
                )
                continue
            text = current.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for arg in _include_args(_julia_source(text)):
            candidates = _include_target(arg)
            if candidates is None:
                warnings_out.append(
                    f"{label(current)}: "
                    f"include({arg.strip()}) is not a static path; declare it "
                    f"as a dep if the step reads it"
                )
                continue
            bases = {"dir": current.parent, "root": project_root}
            paths = [Path(os.path.abspath(bases[anchor] / target)) for anchor, target in candidates]
            existing = [p for p in paths if p.is_file()]
            if len(existing) > 1:
                warnings_out.append(
                    f"{label(current)}: include({arg.strip()}) "
                    f"matches both {label(existing[0])} and "
                    f"{label(existing[1])}; using the first"
                )
            child = existing[0] if existing else paths[0]
            if not child.is_file():
                warnings_out.append(
                    f"{label(current)}: include target {label(child)} "
                    f"does not exist"
                )
                continue
            portable = _portable_id(child, roots)
            if portable is None:
                warnings_out.append(
                    f"{label(current)}: include target {child.as_posix()} is outside "
                    f"the project root and every ${{VAR}} directory; declare it as a "
                    f"dep under a ${{VAR}} root if the step reads it"
                )
                continue
            if child.resolve() not in seen:
                found.append(portable)
                pending.append(child)
    return sorted(set(found)), warnings_out


def _portable_roots(project_root: Path, variables: dict[str, str]) -> list[tuple[str, str]]:
    """(prefix, absolute directory) pairs: the project root first, then variables, longest first."""
    root = os.path.abspath(project_root)
    named = []
    for name, value in variables.items():
        directory = os.path.abspath(os.path.join(root, value)) if value else root
        if directory != root:
            named.append((f"${{{name}}}/", directory))
    return [("", root), *sorted(named, key=lambda pair: len(pair[1]), reverse=True)]


def _portable_id(path: Path, roots: list[tuple[str, str]]) -> str | None:
    """The path below the first root containing it, written as a dep id."""
    text = os.path.abspath(path)
    for prefix, directory in roots:
        if text.startswith(directory.rstrip("/") + "/"):
            return prefix + Path(text[len(directory.rstrip("/")) + 1:]).as_posix()
    return None


# ---------------------------------------------------------------------------
# Variables
# ---------------------------------------------------------------------------

ShellRunner = Callable[[str, Path], str]


def _default_shell_runner(command: str, cwd: Path) -> str:
    completed = subprocess.run(
        command, shell=True, cwd=str(cwd), capture_output=True, text=True, check=False
    )
    if completed.returncode != 0:
        raise RuntimeError(completed.stderr.strip() or f"exit {completed.returncode}")
    return completed.stdout.strip()


def resolve_variables(
    raw: Any,
    project_root: Path,
    *,
    env: dict[str, str] | None = None,
    shell_runner: ShellRunner | None = None,
) -> tuple[dict[str, str], list[str]]:
    """Evaluate the ``vars`` mapping once, returning (values, error messages).

    Each entry is a literal scalar, ``env: NAME``, or ``shell: "…"``.
    """
    env = os.environ if env is None else env
    run_shell = shell_runner or _default_shell_runner
    values: dict[str, str] = {}
    errors: list[str] = []
    if raw is None:
        return values, errors
    if not isinstance(raw, dict):
        return values, ["config 'vars' must be a mapping of names to values"]
    for name, spec in raw.items():
        if isinstance(spec, dict):
            if set(spec) == {"env"}:
                var_name = str(spec["env"])
                if var_name not in env:
                    errors.append(
                        f"variable {name!r} reads environment variable "
                        f"{var_name!r}, which is not set"
                    )
                    continue
                values[name] = env[var_name]
            elif set(spec) == {"shell"}:
                try:
                    values[name] = run_shell(str(spec["shell"]), project_root)
                except Exception as exc:  # noqa: BLE001 - reported as a finding
                    errors.append(f"variable {name!r} shell command failed: {exc}")
            else:
                errors.append(
                    f"variable {name!r} must be a literal, 'env: NAME', or "
                    f"'shell: \"…\"'"
                )
        elif spec is None:
            values[name] = ""
        else:
            values[name] = str(spec)
    return values, errors


def interpolate(text: str, variables: dict[str, str]) -> tuple[str, list[str]]:
    """Substitute ``${VAR}`` references, returning (text, unknown names)."""
    unknown: list[str] = []

    def _sub(match: re.Match) -> str:
        name = match.group(1)
        if name in variables:
            return variables[name]
        unknown.append(name)
        return match.group(0)

    return VAR_REF_RE.sub(_sub, text), unknown


# ---------------------------------------------------------------------------
# Config loading
# ---------------------------------------------------------------------------

def load_project_config(task_root: Path) -> tuple[dict, list[str]]:
    """Effective reproduction settings only, for build and acceptance guards."""
    section = read_section(task_root, CONFIG_KEY, CONFIG_KEYS, RETIRED_CONFIG_KEYS)
    return section.values, section.errors


def _string_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [str(v) for v in value if v is not None]
    return [str(value)]


# ---------------------------------------------------------------------------
# Step construction
# ---------------------------------------------------------------------------

def _norm(path: str) -> str:
    return posixpath.normpath(path.strip()) if path.strip() else path


def _path_ref(raw: str, variables: dict[str, str]) -> tuple[PathRef, list[str]]:
    resolved, unknown = interpolate(raw, variables)
    return PathRef(logical=_norm(raw), resolved=_norm(resolved)), unknown


class _StepError(ValueError):
    """A step definition that cannot be turned into a graph node."""


def _build_step(
    raw: Any,
    task_path: str,
    config: ReproConfig,
    project_root: Path,
    warn: Callable[[str], None],
    *,
    strict_vars: bool = True,
) -> Step:
    if not isinstance(raw, dict):
        raise _StepError("each entry of 'steps' must be a mapping")
    for key in RETIRED_KEYS:
        if key in raw:
            warn(f"step {raw.get('name')!r}: " + RETIRED_KEY_WARNING.format(key=key))
    unknown_keys = [k for k in raw if k not in STEP_KEYS + RETIRED_KEYS]
    if unknown_keys:
        raise _StepError(
            f"unknown step key {unknown_keys[0]!r}; expected one of {list(STEP_KEYS)}"
        )

    name = raw.get("name")
    if not isinstance(name, str) or not STEP_NAME_RE.match(name):
        raise _StepError(f"step 'name' must be a slug, found {name!r}")

    kind = raw.get("kind") or "build"
    if kind not in STEP_KINDS:
        raise _StepError(f"step {name!r} has kind {kind!r}; expected one of {list(STEP_KINDS)}")

    variables = config.variables
    unknown_vars: list[str] = []
    for key in ("title", "description"):
        if key in raw and (not isinstance(raw[key], str) or not raw[key].strip()):
            raise _StepError(f"step {name!r} '{key}' must be a nonempty string")
    step = Step(name=name, task_path=task_path, kind=kind,
                title=raw.get("title", "").strip(), description=raw.get("description", "").strip())

    has_cmd = raw.get("cmd") is not None
    has_runner = raw.get("runner") is not None
    if has_cmd == has_runner:
        raise _StepError(
            f"step {name!r} must declare either 'cmd' or 'runner' + 'script'"
        )

    if has_cmd:
        step.cmd_logical = str(raw["cmd"])
    else:
        runner = str(raw["runner"])
        script = raw.get("script")
        if not isinstance(script, str) or not script.strip():
            raise _StepError(f"step {name!r} declares 'runner' without a 'script'")
        template = config.runners.get(runner)
        if template is None:
            raise _StepError(
                f"step {name!r} names runner {runner!r}, which config.yaml does not define"
            )
        if "{script}" not in template:
            raise _StepError(
                f"runner template {runner!r} must contain '{{script}}'"
            )
        step.runner = runner
        script_ref, unknown = _path_ref(script, variables)
        unknown_vars += unknown
        step.script = script_ref
        step.cmd_logical = template.replace("{script}", script_ref.logical)

    step.cmd, unknown = interpolate(step.cmd_logical, variables)
    unknown_vars += unknown

    params = raw.get("params")
    if params is not None:
        if not isinstance(params, dict) or any(
            isinstance(v, (dict, list)) for v in params.values()
        ):
            raise _StepError(f"step {name!r} 'params' must be a flat mapping")
        step.params = params

    for key, refs in (("deps", step.declared_deps), ("ignored_deps", step.ignored_deps)):
        for entry in _step_path_entries(raw.get(key), name, key):
            if not isinstance(entry, str):
                raise _StepError(f"step {name!r} '{key}' entries must be paths")
            ref, unknown = _path_ref(entry, variables)
            unknown_vars += unknown
            refs.append(ref)

    outs_raw = _step_path_entries(raw.get("outs"), name, "outs")
    if kind == "check" and outs_raw:
        raise _StepError(
            f"check step {name!r} declares outs; a check step records a stamp, "
            f"not a product"
        )
    for entry in outs_raw:
        if isinstance(entry, str):
            ref, unknown = _path_ref(entry, variables)
            unknown_vars += unknown
            step.outs.append(Out(path=ref))
            continue
        if not isinstance(entry, dict) or set(entry) - set(OUT_KEYS) or "path" not in entry:
            raise _StepError(
                f"step {name!r} 'outs' entries are a path, or 'path:' with an "
                f"optional 'sidecar:' or 'may_skip:'"
            )
        if not isinstance(entry.get("may_skip", False), bool):
            raise _StepError(f"step {name!r} 'may_skip' of {entry['path']} must be true or false")
        ref, unknown = _path_ref(str(entry["path"]), variables)
        unknown_vars += unknown
        sidecar = None
        if entry.get("sidecar") is not None:
            sidecar, unknown = _path_ref(str(entry["sidecar"]), variables)
            unknown_vars += unknown
        step.outs.append(Out(path=ref, sidecar=sidecar, may_skip=entry.get("may_skip", False)))
    for ref in [step.script] + [r for out in step.outs for r in (out.path, out.sidecar)]:
        if ref is not None and ("*" in ref.logical or "?" in ref.logical):
            raise _StepError(f"step {name!r} names {ref.logical}; only 'deps' entries take a glob")

    if unknown_vars and strict_vars:
        missing = ", ".join(f"${{{v}}}" for v in sorted(set(unknown_vars)))
        raise _StepError(
            f"step {name!r} references unknown variable {missing}; "
            f"define it under reproduction.vars in {CONFIG_FILENAME}"
        )
    # strict_vars=False (`resolve_vars=False` in build_graph): unresolved
    # `${VAR}` references are left as literal placeholder text by `interpolate`
    # rather than raised here — such a field simply matches no real file.

    step.deps = _expand_deps(step, config, project_root, warn)
    return step


def _step_path_entries(value: Any, name: str, key: str) -> list:
    if value is None:
        return []
    if not isinstance(value, list):
        raise _StepError(f"step {name!r} '{key}' must be a list")
    return value


def _expand_deps(
    step: Step,
    config: ReproConfig,
    project_root: Path,
    warn: Callable[[str], None],
) -> list[PathRef]:
    """Declared deps + the script + Julia include closures + config env deps."""
    ordered: list[PathRef] = []
    seen: set[str] = set()

    def _add(ref: PathRef, kind: str, via: str | None = None) -> None:
        origin = {"kind": kind}
        if via is not None:
            origin["via"] = via
        origins = step.dependency_origins.setdefault(ref.logical, [])
        if origin not in origins:
            origins.append(origin)
        if ref.logical not in seen:
            seen.add(ref.logical)
            ordered.append(ref)

    if step.script is not None:
        _add(step.script, "script")
    for ref in step.declared_deps:
        _add(ref, "declared")

    for ref in list(ordered):
        if not ref.resolved.endswith(".jl"):
            continue
        entry = project_root / ref.resolved
        if not entry.is_file():
            continue
        included, include_warnings = include_closure(entry, project_root, config.variables)
        for message in include_warnings:
            warn(f"step {step.name!r}: {message}")
        for rel in included:
            _add(_path_ref(rel, config.variables)[0], "include", ref.logical)

    for raw in config.env_deps:
        # Unknown ${VAR}s here are reported once against config.yaml, not per step.
        ref, _unknown = _path_ref(raw, config.variables)
        _add(ref, "environment")
    return ordered


# ---------------------------------------------------------------------------
# Graph assembly
# ---------------------------------------------------------------------------

def build_graph(
    task_root: Path,
    *,
    project_root: Path | None = None,
    root: Task | None = None,
    env: dict[str, str] | None = None,
    shell_runner: ShellRunner | None = None,
    resolve_vars: bool = True,
) -> Graph:
    """Parse the tree into a validated reproduction graph.

    Every problem becomes a ``Finding`` on the returned graph; the walk never
    raises, so a partially broken tree still yields the steps that do parse.

    ``resolve_vars=False`` skips ``reproduction.vars`` resolution entirely —
    no ``env:``/``shell:`` evaluation, so no subprocess and no environment
    lookups — for callers that only need literal (non-``${VAR}``) dep/script
    paths, such as the reminder hook's relevance check. In that mode a dep,
    out, cmd, or script that still references an unresolved ``${VAR}`` keeps
    the placeholder text (so it matches no real file) instead of raising the
    usual unknown-variable finding.
    """
    task_root = Path(task_root)
    project_root = Path(project_root) if project_root else task_root.resolve().parent
    tree = root if root is not None else walk_tree(task_root)
    archived = archived_paths(tree)

    graph = Graph()
    findings = graph.findings

    def _finding(task_path: str, severity: str, message: str) -> None:
        if task_path in archived and severity == "error":
            severity = "warning"
        findings.append(
            Finding(
                task_path=task_path, category=CATEGORY, severity=severity, message=message
            )
        )

    leftovers = root_leftovers(project_root, task_root)
    if leftovers:
        _finding("", "warning", f"{', '.join(leftovers)} at the project root: not read, since the reproduction records "
                 f"live in {project_ref(project_root, repro_home(project_root, task_root))}/. Run `superra repro "
                 "migrate` to move what it can, then remove the rest.")
    section = read_section(task_root, CONFIG_KEY, CONFIG_KEYS, RETIRED_CONFIG_KEYS)
    raw_config = section.values
    for message in section.errors:
        _finding("", "error", message)
    for key in RETIRED_CONFIG_KEYS:
        if key in raw_config:
            _finding("", "warning", section.error(key, f"'{CONFIG_KEY}' key {key!r} is retired and ignored; delete it"))
    variables = {}
    if resolve_vars:
        specs = raw_config.get("vars")
        if specs is not None and not isinstance(specs, dict):
            _finding("", "error", section.error("vars", "config 'vars' must be a mapping of names to values"))
        elif specs:
            for name, spec in specs.items():
                values, errors = resolve_variables({name: spec}, project_root, env=env, shell_runner=shell_runner)
                variables.update(values)
                for message in errors:
                    _finding("", "error", section.error("vars", message, name))
    runners = raw_config.get("runners") or {}
    if not isinstance(runners, dict):
        _finding("", "error", section.error("runners", "'runners' must be a mapping"))
        runners = {}
    normalize = {}
    raw_rules = raw_config.get("normalize")
    if raw_rules is not None and not isinstance(raw_rules, dict):
        _finding("", "error", section.error("normalize", "'normalize' must be a mapping"))
    elif raw_rules:
        for glob, action in raw_rules.items():
            if action is False:  # The YAML parser reads a bare off as false.
                action = "off"
            if not isinstance(action, str) or not action.strip():
                message = f"normalize entry {glob!r} must be builtin:pdf, a command, or off"
                _finding("", "error", section.error("normalize", message, glob))
                continue
            normalize[glob] = action.strip()
            for message in config_errors({glob: normalize[glob]}):
                _finding("", "error", section.error("normalize", message, glob))
    graph.config = ReproConfig(
        variables=variables,
        user_keys=section.user_keys,
        runners={str(k): str(v) for k, v in runners.items()},
        env_deps=[_norm(p) for p in _string_list(raw_config.get("env_deps"))],
        normalize=normalize,
    )
    if resolve_vars:
        for raw in graph.config.env_deps:
            _, unknown = interpolate(raw, variables)
            if unknown:
                missing = ", ".join(f"${{{v}}}" for v in sorted(set(unknown)))
                _finding(
                    "",
                    "error",
                    section.error("env_deps", f"env_deps entry {raw!r} references unknown variable {missing}"),
                )

    tasks = _iter_tasks(tree)
    for task in tasks:
        if not task.title.strip():
            _finding(task.path, "error", "task frontmatter is missing a title or could not be parsed")
        if task.status not in VALID_STATUSES:
            _finding(task.path, "error", f"invalid task status {task.status!r}")
    step_names: dict[str, str] = {}

    def declarations(task):
        registered = False
        for source in reproduction_sources(task.body):
            try:
                document = source.document()
                raw_steps = document.get("steps") or []
                if not isinstance(raw_steps, list):
                    raise YamlSubsetError("'steps' must be a list")
            except YamlSubsetError as exc:
                _finding(task.path, "error", f"{source.label}: {exc}")
                graph.unparsed.setdefault(task.path, source.label)
                graph.unregistered.setdefault(task.path, [])
                continue
            for key in document:
                if key in RETIRED_KEYS:
                    _finding(task.path, "warning", f"{source.label}: " + RETIRED_KEY_WARNING.format(key=key))
                elif key not in SECTION_KEYS:
                    _finding(task.path, "error", f"{source.label}: unknown key {key!r}; "
                             f"expected one of {list(SECTION_KEYS)}")
            if not registered:
                graph.section_tasks.append(task.path)
                registered = True
            for raw_step in raw_steps:
                yield source, raw_step

    for task in tasks:
        for source, raw_step in declarations(task):
            try:
                step = _build_step(
                    raw_step,
                    task.path,
                    graph.config,
                    project_root,
                    lambda message, path=task.path: _finding(path, "warning", message),
                    strict_vars=resolve_vars,
                )
            except _StepError as exc:
                _finding(task.path, "error", f"{source.label}: {exc}")
                _unregister(graph, task.path, _raw_outs(raw_step, graph.config.variables))
                continue
            if task.path not in archived:
                owner = step_names.get(step.name)
                if owner is not None:
                    _finding(task.path, "error", f"step name {step.name!r} is already used by task "
                             f"{owner or '(root)'}; active step names are unique across the tree")
                    _unregister(graph, task.path, [o.path for o in step.outs])
                    continue
                step_names[step.name] = task.path
            step.details_index = source.details_index
            step.cleaners = step_cleaners(step.outs, graph.config.normalize, project_root)
            if step.kind == "check":
                step.stamp = f"{stamps_ref(project_root, task_root)}/{step.name}.stamp"
            graph.steps.append(step)

    graph.unregistered = {p: outs for p, outs in graph.unregistered.items() if p not in archived}
    graph.archived_steps = [s for s in graph.steps if s.task_path in archived]
    graph.steps = [s for s in graph.steps if s.task_path not in archived]
    # Diagnostic identities keep archived name collisions out of active lookup.
    # Active producers win any output collision with an archived declaration.
    labels = {f"@archived:{i}:{s.name}": s.name for i, s in enumerate(graph.archived_steps)}
    archived_declarations = [replace(s, name=alias)
                             for alias, s in zip(labels, graph.archived_steps)]
    declared = graph
    if archived_declarations:
        declared = Graph(steps=[*graph.steps, *archived_declarations])
        _link(declared, project_root)
        for step in graph.archived_steps:
            if step.name in step_names:
                _finding(step.task_path, "warning", f"archived step name {step.name!r} also belongs to active task {step_names[step.name]!r}")
        for finding in declared.findings:
            if finding.severity == "error" and finding.task_path in archived:
                _finding(finding.task_path, "warning", finding.message)
    graph.section_tasks = [p for p in graph.section_tasks if p not in archived]
    _link(graph, project_root)
    for component in cyclic_components((a, b) for a, b, _ in graph.step_edges):
        inner = [(a, b) for a, b, _ in graph.step_edges if a in component and b in component]
        cycle = cycle_path(inner)
        pairs = set(zip(cycle, cycle[1:]))
        witness = [f"{a} -> {b} via {via}" for a, b, via in graph.step_edges
                   if (a, b) in pairs]
        message = "step cycle: " + " -> ".join(cycle) + "; " + "; ".join(witness)
        _finding("", "error", message)
        graph.step_cycles[message] = component
    graph.dependencies = compose(tree, declared.steps, declared.step_edges, step_labels=labels)
    graph.findings.extend(Finding(**f) for f in graph.dependencies.findings)
    graph.task_edges = [(e["from"], e["to"]) for e in graph.dependencies.edges]
    return graph


def _unregister(graph: Graph, task_path: str, outs: list[PathRef]) -> None:
    graph.unregistered.setdefault(task_path, []).extend(outs)


def _raw_outs(raw: Any, variables: dict[str, str]) -> list[PathRef]:
    """Outs a step that failed to build still names, read leniently."""
    entries = raw.get("outs") if isinstance(raw, dict) else None
    refs = []
    for entry in entries if isinstance(entries, list) else [entries] if entries else []:
        path = entry.get("path") if isinstance(entry, dict) else entry
        if isinstance(path, str) and path.strip():
            refs.append(_path_ref(path, variables)[0])
    return refs


def step_errors(graph: Graph, names, tasks=()) -> tuple[list[Finding], list[str]]:
    """Errors that touch these steps, and notes on inputs the graph cannot vouch for.

    An error touches a step when it sits on the step's owning task (the root
    task included), is a step cycle through it, is project-wide configuration
    (not one variable: a step using a broken variable fails on its own task),
    or leaves unregistered a step producing a file it reads. *tasks* adds
    target task subtrees, so a target whose steps failed still refuses.
    `depends_on` errors never touch builds.
    """
    names = set(names)
    steps = [graph.by_name[n] for n in names if n in graph.by_name]
    owners = {s.task_path for s in steps} | set(tasks)
    errors = []
    for f in graph.findings:
        if f.severity != "error" or f.category != CATEGORY:
            continue
        if f.message in graph.step_cycles:
            touches = bool(names & graph.step_cycles[f.message])
        elif not f.task_path and f.message.startswith(f"{CONFIG_FILENAME}"):
            touches = not f.message.startswith(f"{CONFIG_FILENAME}: variable ")
        else:
            touches = f.task_path in owners or any(within(f.task_path, t) for t in tasks)
        if touches:
            errors.append(f)
    notes = []
    for task_path, outs in sorted(graph.unregistered.items()):
        if task_path in graph.unparsed and any(names & set(e.consumers) for e in graph.external_inputs):
            notes.append(f"task {task_path or '(root)'}: {graph.unparsed[task_path]} did not parse; "
                         "an external input of this selection may be one of its outputs")
        for step in steps:
            for dep in step.deps:
                if any(dep.logical == o.logical or (overlaps(dep.resolved, o.resolved, glob=True) if dep.glob
                       else covers(o.resolved, dep.resolved, glob=False)) for o in outs):
                    errors.append(Finding(task_path=step.task_path, category=CATEGORY, severity="error",
                        message=f"step {step.name!r} reads {dep.logical}, which task {task_path or '(root)'} "
                                "declares in a step that failed to register"))
                    errors += [f for f in graph.findings if f.severity == "error" and f.category == CATEGORY
                               and f.task_path == task_path and f not in errors]  # why it failed
    return errors, notes


def _iter_tasks(task: Task) -> list[Task]:
    collected = [task]
    for child in task.children:
        collected.extend(_iter_tasks(child))
    return collected


def _link(graph: Graph, project_root: Path) -> None:
    """Infer step edges from out/dep matching and classify boundary inputs."""
    findings = graph.findings

    for step in graph.steps:
        for out in step.outs:
            owner = graph.producers.get(out.path.resolved)
            if owner is not None:
                findings.append(
                    Finding(
                        task_path=step.task_path,
                        category=CATEGORY,
                        severity="error",
                        message=(
                            f"out {out.path.logical} is declared by both step "
                            f"{owner!r} and step {step.name!r}; one step owns each out"
                        ),
                    )
                )
                continue
            graph.producers[out.path.resolved] = step.name

    externals: dict[str, ExternalInput] = {}
    edges: set[tuple[str, str, str]] = set()

    for step in graph.steps:
        for out in step.outs:
            parent = out.path.resolved.rpartition("/")[0]
            while parent and graph.producers.get(parent) in (None, step.name):
                parent = parent.rpartition("/")[0]
            if parent:
                findings.append(
                    Finding(
                        task_path=step.task_path,
                        category=CATEGORY,
                        severity="error",
                        message=(
                            f"out {out.path.logical} of step {step.name!r} lies inside "
                            f"an out of step {graph.producers[parent]!r} ({parent}); "
                            "one step owns each out"
                        ),
                    )
                )

    for step in graph.steps:
        for dep in step.deps:
            glob = dep.glob
            on_disk = project_root / (glob_base(dep.resolved) if glob else dep.resolved)
            if glob:
                inside = {graph.producers[out.path.resolved] for _, out in graph.outputs.matching(dep.resolved, glob=True)}
            else:
                covering = graph.outputs.covering(dep.resolved)
                inside = {graph.producers[out.path.resolved] for _, out in graph.outputs.below(dep.resolved)}
                if covering:
                    inside.add(covering[0][0].name)
                elif ({"kind": "declared"} in step.dependency_origins.get(dep.logical, [])
                        and on_disk.is_dir()):
                    findings.append(Finding(task_path=step.task_path, category=CATEGORY, severity="warning",
                        message=(f"step {step.name!r} depends on folder {dep.logical}, so every file in it is "
                                 f"hashed, .DS_Store and build leftovers included; name the files it reads "
                                 f"or a glob such as {dep.logical}/*.csv")))
            if inside:
                edges.update((source, step.name, dep.logical) for source in inside)
                continue
            exists = on_disk.is_dir() if glob else on_disk.exists()
            entry = externals.get(dep.logical)
            if entry is None:
                externals[dep.logical] = ExternalInput(
                    path=dep, consumers=[step.name], exists=exists
                )
            elif step.name not in entry.consumers:
                entry.consumers.append(step.name)
            if not exists:
                findings.append(
                    Finding(
                        task_path=step.task_path,
                        category=CATEGORY,
                        severity="warning",
                        message=(
                            f"step {step.name!r} depends on {dep.logical}, which no "
                            f"step produces and which is not on disk"
                        ),
                    )
                )

    graph.step_edges = sorted(edges)
    graph.external_inputs = [externals[key] for key in sorted(externals)]

    owner = {s.name: s.task_path for s in graph.steps}
    graph.task_edges = sorted(
        {
            (owner[src], owner[dst])
            for src, dst, _ in graph.step_edges
            if owner[src] != owner[dst]
        }
    )


# ---------------------------------------------------------------------------
# task check entry point
# ---------------------------------------------------------------------------

def check_external_globs(graph: Graph, project_root: Path) -> list[Finding]:
    """Walk external globs only during explicit validation, never in the hook."""
    findings = []
    for entry in graph.external_inputs:
        if entry.path.glob and entry.exists and not _glob_has_match(project_root / entry.path.resolved):
            findings.append(Finding(task_path=graph.step(entry.consumers[0]).task_path, category=CATEGORY,
                severity="warning", message=f"{entry.path.logical} matches no file on disk"))
    return findings


def _glob_has_match(path: Path) -> bool:
    """Whether a glob matches a file; True when an online-only folder would have to be listed to tell."""
    split = glob_split(path)
    if split is None or not split[0].is_dir():
        return path.exists()
    if path_online_only(str(split[0])):
        return True
    enter, keep = glob_filters(str(split[0]), split[1])
    for parent, dirnames, filenames in os.walk(split[0]):
        if any(keep(parent, name) for name in filenames):
            return True
        dirnames[:] = [d for d in dirnames if enter(parent, d)]
        if any(path_online_only(os.path.join(parent, d)) for d in dirnames):
            return True
    return False
