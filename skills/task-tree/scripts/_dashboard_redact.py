"""Rewrite the sender's folder paths in everything an exported dashboard holds."""

from __future__ import annotations

import io
import os
import re
import zipfile
from dataclasses import replace
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import quote

from _repro import Graph
from _task_io import Task

# Top-level folders that look the same on every computer. A path below any other one
# may name a person, a disk or a project.
_SYSTEM_DIRS = {"Applications", "Library", "System", "bin", "boot", "cores", "dev", "etc", "lib", "lib64",
                "nix", "opt", "proc", "run", "sbin", "snap", "sys", "usr"}
_MACHINE_DIRS = {"Users", "Volumes", "home", "media", "mnt", "private", "root", "tmp", "var"}
_PERSONAL = re.compile(r"/(?:Users|Volumes|home)/[^/]+")
_TEMP_FILE = re.compile(r"/(?:private/)?tmp/[^/]+")

_NOT_INSIDE_A_PATH = r"(?<![\w.~})…/-])"
_NAME_ENDS = r"(?![\w-]|\.\w)"
_PATH_CHAR = r"(?:\\ |[^\s\"'`<>|,;:()\[\]{}\\])"

# The most an Office file or another zip may unpack to and still be checked.
_ZIP_LIMIT = 64 << 20


def _spellings(path: Path) -> set[str]:
    """*path* as given, through its links, without macOS's /private, from ~, and in a URL."""
    found = {str(path), str(path.resolve())}
    found |= {s.removeprefix("/private") for s in found}
    for home in {str(Path.home()), str(Path.home().resolve())}:
        found |= {"~" + s[len(home):] for s in found if s.startswith(home + "/")}
    return found | {quote(s) for s in found}


def _any_of(literals) -> str:
    """Alternatives, longest first; one that matches nothing when there are none."""
    return "|".join(re.escape(s) for s in sorted(literals, key=len, reverse=True)) or r"(?!)"


class Redactor:
    """Names files as the project does, wherever a path on this computer appears.

    - In the project: relative to the project root.
    - Declared by a step but kept elsewhere: as declared, such as `${DATA}/prices.csv`.
    - Any other path: `…/name`, without its folders.
    """

    def __init__(self, task_root: Path, graph: Graph):
        roots = _spellings(task_root.absolute().parent) | _spellings(task_root.resolve().parent)
        self._declared = self._declared_outside(graph, roots)
        outside = [*self._declared, *(v for v in graph.config.variables.values() if v.startswith("/"))]
        folders = {str(Path.home()), str(Path.home().resolve()), *graph.config.variables.values()}
        for path in [*roots, *outside]:
            folders.update(map(str, PurePosixPath(path).parents))
        # "/", "/Users" and "~" name no one.
        self._folders = {f for f in folders if f.count("/") > (0 if f.startswith("~") else 1) and f[0] in "/~"} - roots

        try:
            top = {name for name in os.listdir("/") if not name.startswith(".")}
        except OSError:
            top = set()
        # Compressed bytes can spell "~/x" by chance, so a binary file is searched for longer strings.
        self._in_binary = re.compile(
            "|".join([r"/(?:Users|Volumes|home)/[\w.-]+/",
                      _any_of(s for s in [*roots, *self._folders, *self._declared] if len(s) > 5)]))
        machine = _any_of((_MACHINE_DIRS | top) - _SYSTEM_DIRS)
        known = f"(?:{_any_of(self._folders)}){_NAME_ENDS}"
        other = f"(?:(?<=file://)|(?<=\\s-[A-Za-z])|{_NOT_INSIDE_A_PATH})(?:~/(?!\\.)|/(?:{machine})/)(?={_PATH_CHAR})"
        self._rest = re.compile(f"{_PATH_CHAR}*")
        # Between quotes a path may hold spaces.
        quoted = "|".join(
            f"(?<={a})(?:{known}(?:/[^{b}\\n]*)?|{other}[^{b}\\n]*)(?={b})" for a, b in ('""', "''", "``", "<>"))
        # A one-folder root such as /app also occurs inside URLs.
        deep, shallow = {r for r in roots if r.count("/") > 1}, {r for r in roots if r.count("/") == 1}
        self._paths = re.compile(
            f"(?P<project>(?:file://|vscode://file/)?(?:{_any_of(deep)}|{_NOT_INSIDE_A_PATH}(?:{_any_of(shallow)}))"
            f"(?:/+(?P<inside>(?={_PATH_CHAR}))|{_NAME_ENDS}/?))"
            f"|(?P<declared>{_any_of(self._declared)}){_NAME_ENDS}"
            f"|(?P<other>{quoted}|{known}(?:/{_PATH_CHAR}*)?|{other}{_PATH_CHAR}*)"
        )

    @staticmethod
    def _declared_outside(graph: Graph, roots: set[str]) -> dict[str, str]:
        """Each declared path outside the project, and the name an export gives it.

        Names stay distinct, because the page matches files by path.
        """
        refs = {e.path for e in graph.external_inputs}
        for step in [*graph.steps, *graph.archived_steps]:
            refs.update(step.deps, step.declared_deps, [step.script] if step.script else [])
            for out in step.outs:
                refs.update([out.path], [out.sidecar] if out.sidecar else [])
        names: dict[str, str] = {}
        for ref in sorted(refs, key=lambda r: (r.logical.startswith("/"), r.logical)):
            path = ref.resolved
            if not path.startswith("/") or path in names or any(path == r or path.startswith(r + "/") for r in roots):
                continue
            name = ref.logical
            if name.startswith("/"):
                leaf, taken, n = PurePosixPath(path).name, set(names.values()), 1
                name = f"…/{leaf}"
                while name in taken:
                    n += 1
                    name = f"…/{n}/{leaf}"
            names[path] = name
        return names

    def text(self, text: str) -> str:
        if "/" not in text:
            return text
        parts, done = [], 0
        while match := self._paths.search(text, done):
            path, end = match[0], match.end()
            if match["project"]:
                name = "./" if match["inside"] is None else ""
            elif match["declared"]:
                name = self._declared[path]
            else:
                end = self._spaced_end(text, match.start(), end)
                name = self._shorten(text[match.start():end])
            parts += [text[done:match.start()], name]
            done = end
        return "".join([*parts, text[done:]])

    def _spaced_end(self, text: str, start: int, end: int) -> int:
        """Where a path that stopped at a space ends, when the folder it names is on this computer."""
        while end < len(text) and text[end] != "\n":
            slash = text.find("/", end + 1, start + 1024)
            if slash < 0 or "\n" in text[end:slash] or not os.path.isdir(os.path.expanduser(text[start:slash])):
                break
            end = self._rest.match(text, slash).end()
        return end

    def _shorten(self, path: str) -> str:
        bare = path.rstrip("/.")
        if _TEMP_FILE.fullmatch(bare):
            return path
        if bare in self._folders or _PERSONAL.fullmatch(bare):
            return "…" + path[len(bare):]
        return "…/" + bare.rpartition("/")[2] + path[len(bare):]

    def data(self, value: Any) -> Any:
        """*value* with every string in it rewritten, dictionary keys included."""
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, dict):
            return {self.data(k): self.data(v) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [self.data(v) for v in value]
        return value

    def tree(self, task: Task) -> Task:
        """A copy of *task*'s subtree. Rewrite before rendering, which cuts and escapes text."""
        return replace(task, title=self.text(task.title), body=self.text(task.body),
                       parse_error=self.text(task.parse_error), children=[self.tree(c) for c in task.children])

    def file(self, raw: bytes) -> bytes | None:
        """*raw* rewritten, or None when it names a folder and cannot be rewritten.

        Text and zip files, Office documents included, can be. Other formats are searched
        as they are, so a path inside compressed data goes unseen.
        """
        if raw.startswith(b"PK\x03\x04"):
            return self._zip(raw)
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = "\0"
        if "\0" not in text:
            clean = self.text(text)
            return raw if clean == text else clean.encode("utf-8")
        seen = raw.replace(b"\0", b"").decode("latin-1")  # UTF-16 pads ASCII with NULs
        return None if self._in_binary.search(seen) else raw

    def _zip(self, raw: bytes) -> bytes | None:
        out = io.BytesIO()
        changed = False
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as source, zipfile.ZipFile(out, "w") as target:
                if sum(info.file_size for info in source.infolist()) > _ZIP_LIMIT:
                    return None
                for info in source.infolist():
                    member = source.read(info)
                    clean = self.file(member)
                    if clean is None:
                        return None
                    changed |= clean != member
                    target.writestr(info, clean)
        except Exception:  # a damaged, encrypted or unsupported archive cannot be checked
            return None
        return out.getvalue() if changed else raw
