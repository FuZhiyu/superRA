"""Output cleaners: make a rerun that changes nothing visible reproduce its bytes.

``reproduction.normalize`` in ``superRA/config.yaml`` maps a file glob to a
cleaner, tried in order, first match wins:

- ``builtin:pdf`` — ``normalize_pdf.py`` beside this module, run through uv;
- any other string — a shell command run from the project root, ``{path}``
  replaced by the quoted file path, else the path appended; it rewrites the file
  in place, and a nonzero exit fails the step;
- ``off`` — no cleaner.

A glob without ``/`` matches the file name, one with ``/`` the declared logical
path. The defaults (``*.pdf: builtin:pdf``) follow the configured entries, so
``"*.pdf": off`` turns PDF cleaning off and ``"*": off`` turns every cleaner off.

Steps run with ``SOURCE_DATE_EPOCH`` fixed unless the environment already sets
it. Stdlib only.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from _online_only import path_online_only
from _repro_layout import absolute

SCRIPTS_DIR = Path(__file__).resolve().parent
BUILTINS = {"builtin:pdf": SCRIPTS_DIR / "normalize_pdf.py"}
DEFAULT_RULES = {"*.pdf": "builtin:pdf"}
OFF = "off"
SOURCE_DATE_EPOCH = "315532800"  # 1980-01-01, the earliest date ZIP-based formats can store


class CleanerFailed(Exception):
    """A project cleaner command exited nonzero."""


def step_env() -> dict[str, str]:
    """The environment a step and its cleaners run in."""
    env = dict(os.environ)
    env.setdefault("SOURCE_DATE_EPOCH", SOURCE_DATE_EPOCH)
    return env


def rules(configured: dict[str, str]) -> list[tuple[str, str]]:
    return list(configured.items()) + [(g, a) for g, a in DEFAULT_RULES.items() if g not in configured]


def _first_rule(logical: str, rule_list: list[tuple[str, str]]) -> tuple[str, str] | None:
    name = logical.rsplit("/", 1)[-1]
    for pattern, action in rule_list:
        if fnmatch.fnmatchcase(logical if "/" in pattern else name, pattern):
            return pattern, action
    return None


def cleaner_for(logical: str, rule_list: list[tuple[str, str]]) -> str | None:
    rule = _first_rule(logical, rule_list)
    return rule[1] if rule and rule[1] != OFF else None


def cleaner_patterns(outs, configured: dict[str, str], project_root: Path) -> list[str]:
    """Configured rules for impact, including explicit off and possible future directory contents."""
    if not configured:
        return []
    entries = list(configured.items())
    used = set()
    for out in outs:
        logical = out.path.logical
        if absolute(project_root, out.path.resolved).is_dir():
            used.update(g for g in configured if _may_match_under(g, logical))
        elif rule := _first_rule(logical, entries):
            used.add(rule[0])
    return [g for g in configured if g in used]


def step_cleaners(outs, configured: dict[str, str], project_root: Path) -> dict[str, object]:
    """What the configured cleaners do to a step's declared outs beyond the defaults; part of its spec hash.

    A file out records its cleaner when the configuration changes it. A directory out records,
    in order, every configured entry that could match a file under it, unless all of them are defaults.
    """
    if not configured:
        return {}
    configured_rules, default_rules, result = rules(configured), rules({}), {}
    for out in outs:
        logical = out.path.logical
        if absolute(project_root, out.path.resolved).is_dir():
            entries = [[g, a] for g, a in configured.items() if _may_match_under(g, logical)]
            if any(DEFAULT_RULES.get(g) != a for g, a in entries):
                result[f"{logical}/"] = entries
        elif (cleaner := cleaner_for(logical, configured_rules)) != cleaner_for(logical, default_rules):
            result[logical] = cleaner or OFF
    return result


def _may_match_under(pattern: str, directory: str) -> bool:
    if "/" not in pattern:
        return True
    prefix = re.split(r"[*?[]", pattern, maxsplit=1)[0]
    return prefix.startswith(f"{directory}/") or f"{directory}/".startswith(prefix)


@contextmanager
def _spawn(args, **kwargs):
    with subprocess.Popen(args, **kwargs) as process:  # noqa: S603 - a configured cleaner
        yield process


def _run(spawn, args, **kwargs) -> tuple[int, str, str]:
    with spawn(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, **kwargs) as process:
        stdout, stderr = process.communicate()
    return process.returncode, stdout, stderr


def config_errors(configured: dict[str, str]) -> list[str]:
    return [f"normalize entry {glob!r}: unknown cleaner {action!r}; expected one of {sorted(BUILTINS)}"
            for glob, action in configured.items() if action.startswith("builtin:") and action not in BUILTINS]


def out_files(logical: str, path: Path) -> list[tuple[str, Path]]:
    """(logical, absolute) for a declared out at *path*: the file itself, or every file under a directory."""
    if path.is_file():
        return [(logical, path)]
    if not path.is_dir():
        return []
    return sorted((f"{logical}/{f.relative_to(path).as_posix()}", f)
                  for f in path.rglob("*") if f.is_file())


@dataclass
class Outcome:
    changed: list[str] = field(default_factory=list)  # logical paths whose bytes the cleaners rewrote
    unchanged: list[str] = field(default_factory=list)
    skipped: dict[str, list[str]] = field(default_factory=dict)  # reason -> logical paths left as written

    def skip(self, reason: str, logical: str) -> None:
        self.skipped.setdefault(reason, []).append(logical)


def clean(files: list[tuple[str, Path]], configured: dict[str, str], project_root: Path, spawn=_spawn,
          outcome: Outcome | None = None) -> Outcome:
    """Apply the matching cleaner to each file in place; raise CleanerFailed on a failing project command.

    *spawn* starts each cleaner process as a context manager, so a build can stop it. A caller-owned
    *outcome* still lists the files rewritten before a failure or an interrupt.
    """
    rule_list, env = rules(configured), step_env()
    outcome = Outcome() if outcome is None else outcome
    by_cleaner: dict[str, list[tuple[str, Path]]] = {}
    for logical, path in files:
        cleaner = cleaner_for(logical, rule_list)
        if cleaner and path_online_only(path):
            outcome.skip("online-only; download to clean", logical)
        elif cleaner:
            by_cleaner.setdefault(cleaner, []).append((logical, path))
    for cleaner, group in by_cleaner.items():
        before = {logical: _digest(path) for logical, path in group}
        try:
            if cleaner in BUILTINS:
                _run_builtin(cleaner, group, outcome, env, spawn)
            else:
                for logical, path in group:
                    command = (cleaner.replace("{path}", shlex.quote(str(path))) if "{path}" in cleaner
                               else f"{cleaner} {shlex.quote(str(path))}")
                    returncode, stdout, stderr = _run(spawn, command, shell=True, cwd=project_root, env=env)
                    if returncode:
                        tail = (stderr or stdout).strip().splitlines()[-1:] or [""]
                        raise CleanerFailed(f"cleaner {cleaner!r} exited {returncode} on {logical}: {tail[0]}")
        finally:
            skipped = {p for paths in outcome.skipped.values() for p in paths}
            for logical, path in group:
                if logical in skipped:
                    continue
                (outcome.changed if _digest(path) != before[logical] else outcome.unchanged).append(logical)
    return outcome


def _digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _run_builtin(cleaner: str, group: list[tuple[str, Path]], outcome: Outcome, env: dict[str, str], spawn) -> None:
    uv = shutil.which("uv")
    if uv is None:
        for logical, _ in group:
            outcome.skip("uv not found; install uv to clean them", logical)
        return
    returncode, stdout, stderr = _run(spawn, [uv, "run", "--quiet", "--script", str(BUILTINS[cleaner]), "--json",
                                              *(str(path) for _, path in group)], env=env)
    try:
        records = json.loads(stdout)
    except ValueError:
        tail = (stderr or stdout).strip().splitlines()[-1:] or [f"exit {returncode}"]
        for logical, _ in group:
            outcome.skip(f"{cleaner} failed: {tail[0]}", logical)
        return
    logical_of = {str(path): logical for logical, path in group}
    for record in records:
        if record["result"] == "skipped":
            outcome.skip(record["reason"], logical_of[record["path"]])
