"""Rewrite the sender's folder paths in everything an exported dashboard holds."""

from __future__ import annotations

import html
import io
import os
import posixpath
import re
import unicodedata
import zipfile
from dataclasses import replace
from html.entities import codepoint2name
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import unquote

from _repro import Graph
from _task_io import Task

# Top-level folders that look the same on every computer. A path below any other one
# may name a person, a disk or a project.
_SYSTEM_DIRS = {"Applications", "Library", "System", "bin", "boot", "cores", "dev", "etc", "lib", "lib64",
                "nix", "opt", "proc", "run", "sbin", "snap", "sys", "usr"}
_MACHINE_DIRS = {"Users", "Volumes", "home", "media", "mnt", "private", "root", "tmp", "var"}
_COMMON_DIRS = {"/usr/local", "/opt/homebrew", "/opt/local", "/opt/conda", "/private/var", "/private/tmp"}
_PERSONAL = re.compile(r"/(?:Users|Volumes|home)/[^/]+")
_TEMP_FILE = re.compile(r"/(?:private/)?tmp/[^/]+")

# A slash as text files spell it: plain, or escaped for a shell, JSON, a web address or HTML.
_SLASH = r"(?:\\{0,4}/|%(?:25)*2[Ff]|\\+(?:u002|x2)[Ff]|&(?:amp;)*(?:#47|#[xX]2[Ff]|sol);)"
_ANY_SLASH = re.compile(_SLASH)
_LAST_SLASH = re.compile(f".*{_SLASH}", re.S)
_TRAILING = re.compile(f"(?:{_SLASH}|\\.)*$")

# An encoded character that ends a path: a quote, an angle bracket, a line break or a separator.
_END_ENTITY = r"&(?:amp;)*(?:quot|lt|gt|apos|nbsp|#0*(?:34|39|60|62)|#[xX]0*(?:22|27|3[cCeE]));"
_END_PERCENT = r"%(?:25)*(?:2[2367cC]|3[a-cA-CeEfF]|0[9aAdD])"
_ESCAPED = r"\\+(?:[ &()\[\]{}_,;#$%!@=+~-]|u(?!00[0-3])[0-9a-fA-F]{4})"
_NAME_ENDS = (r"(?![\w\U00000300-\U0000036f-]|\.\w|" + _ESCAPED + f"|(?!{_SLASH}|{_END_PERCENT})%[0-9a-fA-F]{{2}})")
_PATH_CHAR = (f"(?:{_SLASH}|{_ESCAPED}|(?!{_END_ENTITY}|&(?:amp;)*(?:&|\\w+=))&(?:(?:amp;)*#?\\w+;)?"
              + r"|[^\s\"'`<>|,;:?#()\[\]{}\\&])")
_REST = re.compile(f"{_PATH_CHAR}*")
_REST_ENCODED = re.compile(f"(?:(?!{_END_PERCENT})%[0-9a-fA-F]{{2}}|[\\w.~+-])*")

# Where a path can start: not in the middle of a web address or a relative path.
_STARTS = r"(?:(?<=file://)|(?<=\s-[A-Za-z])|(?<=\\[nrt])|(?<![\w.~})…/\\-]))"
_FILE_SCHEME = re.compile(r"(?:vscode://file/?|file://)$")
_LINK = re.compile(r"(?:\]\(\s*<?|^\s*\[[^\]\n]+\]:\s*<?|\b(?:href|src)\s*=\s*\\*[\"']?)$", re.M | re.I)
_SITE_ADDRESS = re.compile(r"(?:\b(?:href|src|action|poster)\s*=\s*\\*[\"']?|\burl\(\s*\\*[\"']?)$", re.I)
_OPEN_QUOTE = re.compile(r"(\\*[\"']|&quot;|&#39;|<)$")
# Signs that a quoted string goes on after its path: a line number, an option, a finished file name, a command.
_GOES_ON = re.compile(r"[:;,|=!?*]|\s[-~/.]|\s\s|\.\w{1,6}\s|/s?bin/|\\+[nrt]")
_FILE_NAME = re.compile(r"[^/\s]\.\w{1,6}$")

# The most an Office file or another zip may unpack to and still be checked.
_ZIP_LIMIT = 64 << 20


def _places(path: Path) -> set[str]:
    """*path* as given, through its links, without macOS's /private, and from ~."""
    found = {str(path), str(path.resolve())}
    found |= {s.removeprefix("/private") for s in found}
    for home in {str(Path.home()), str(Path.home().resolve())}:
        found |= {"~" + s[len(home):] for s in found if s.startswith(home + "/")}
    return found


def _character(char: str) -> str:
    """A pattern for *char* plain, or escaped for a shell, LaTeX, JSON, a web address or HTML."""
    if char == "/":
        return f"{_SLASH}+"
    if char.isascii() and char.isalnum():
        return char
    if char == "&":
        return r"(?:\\{0,4}&(?:amp;)*|%(?:25)*26|\\+u0026|&(?:amp;)*#(?:38|x26);)"
    forms = []
    for form in sorted({unicodedata.normalize(n, char) for n in ("NFC", "NFD")}):
        spelled = ""
        for c in form:
            raw, units = c.encode("utf-8"), c.encode("utf-16-be")
            name = codepoint2name.get(ord(c))
            ways = [(r"\\{0,4}" if c.isascii() else "") + re.escape(c),
                    "".join(f"%(?:25)*{b:02x}" for b in raw),
                    "".join(rf"\\+u{units[i:i + 2].hex()}" for i in range(0, len(units), 2)),
                    f"&(?:amp;)*(?:#0*{ord(c)}|#x0*{ord(c):x}{'|' + name if name else ''});",
                    "".join(rf"\\+x{b:02x}" for b in raw), "".join(rf"\\+{b:03o}" for b in raw)]
            if c == " ":
                ways += [r"\+", "&(?:amp;)*nbsp;"]
            spelled += f"(?:{'|'.join(ways)})"
        forms.append(spelled)
    return f"(?:{'|'.join(forms)})"


def _any_of(paths, any_case: bool = True) -> str:
    """A pattern for any of *paths*, longest first, however each character is spelled.
    Shared beginnings are merged, so that a miss is found early."""
    def after(words: list[str], at: int) -> str:
        pattern = ""
        while True:
            nexts: dict[str, list[str]] = {}
            for word in words:
                if len(word) > at:
                    nexts.setdefault(word[at], []).append(word)
            if not nexts:
                return pattern
            # The first slash is a single one, or the match would start in the "//" of "file://".
            branches = [(_SLASH if at == 0 and c == "/" else _character(c), group) for c, group in nexts.items()]
            ends = any(len(word) == at for word in words)
            if len(branches) > 1 or ends:
                tails = "|".join(first + after(group, at + 1) for first, group in branches)
                return f"{pattern}(?:{tails}){'?' if ends else ''}"
            pattern, words, at = pattern + branches[0][0], branches[0][1], at + 1

    words = sorted({unicodedata.normalize("NFC", p) for p in paths})
    return f"(?{'i' if any_case else ''}:{after(words, 0)})" if words else r"(?!)"


class Redactor:
    """Names files as the project does, wherever a path on this computer appears.

    - In the project: relative to the project root, or to the document for a link in it.
    - Declared by a step but kept elsewhere: as declared, such as `${DATA}/prices.csv`.
    - Any other file: `…/name`, without its folders. A folder on this computer: `…`.

    Where the end of a path is unclear, only the part that is surely a path is shortened.
    """

    def __init__(self, task_root: Path, graph: Graph, doc_mode: bool = False):
        self._project = task_root.resolve().parent
        self._doc_mode = doc_mode
        roots = _places(task_root.absolute().parent) | _places(self._project)
        self._declared = self._declared_outside(graph, roots)
        homes = {str(Path.home()), str(Path.home().resolve())}
        folders = {*homes, *(str(p) for r in roots for p in PurePosixPath(r).parents)}
        variables = {v.rstrip("/") for v in graph.config.variables.values()}
        for path in [*self._declared, *variables]:
            # What sits beside an input in a system folder is the same on every computer.
            if path.startswith("~/") or (path.startswith("/") and path.split("/")[1] not in _SYSTEM_DIRS - {"opt"}):
                folders.update(map(str, PurePosixPath(path).parents))
                folders.update({path} & variables)
        # "/", "/Users" and "~" name no one.
        folders = {f for f in folders if f.count("/") > (0 if f.startswith("~") else 1)} - roots - _COMMON_DIRS

        def unslashed(paths) -> set[str]:
            """*paths* as zip and tar store them, without the first slash, when they still cannot be an
            ordinary relative path: the project's, and those below a folder such as /Users."""
            return {p[1:] for p in paths if p.count("/") > 1 and (p in roots or p.split("/")[1] in _MACHINE_DIRS)}

        def spelled(paths) -> str:
            """A pattern for *paths*, with or without the first slash. Three folder names in a row are found
            anywhere. Two also occur in web addresses, such as github.com/users/name, and so do other paths."""
            bare = unslashed(paths)
            sure = bare | {"/" + p for p in bare}
            long = {p for p in sure if p.strip("/").count("/") > 1}
            home = sure & (homes | unslashed(homes))
            return (f"(?:{_any_of(long)}|{_any_of(home, any_case=False)}"
                    f"|{_STARTS}(?:{_any_of(set(paths) - long)}|{_any_of(bare - long, any_case=False)}))")

        try:
            top = {name for name in os.listdir("/") if not name.startswith(".")}
        except OSError:
            top = set()
        machine = "|".join(map(re.escape, sorted((_MACHINE_DIRS | top) - _SYSTEM_DIRS)))
        self._paths = re.compile(
            f"(?P<project>{spelled(roots)})(?:{_SLASH}+(?P<inside>(?={_PATH_CHAR}))|{_NAME_ENDS}{_SLASH}?)"
            f"|(?P<declared>{spelled(self._declared)}){_NAME_ENDS}"
            f"|(?P<known>{spelled(folders)})(?:(?={_SLASH})|{_NAME_ENDS})"
            f"|{_STARTS}(?P<other>(?:~|%7[Ee]){_SLASH}(?!\\.)|{_SLASH}(?:{machine}){_SLASH})(?={_PATH_CHAR})"
        )
        private = {*roots, *folders, *self._declared}
        heads = "|".join(sorted({re.escape(p.split("/")[0]) for p in unslashed(private)})) or r"(?!)"
        self._candidate = re.compile(f"~|%(?:25)*7[Ee]|{_SLASH}|(?i:{heads})(?={_SLASH})")
        self._declared_names = [(re.compile(_any_of([path, path[1:]])), name) for path, name in self._declared.items()]
        self._folders_here: dict[str, bool] = {}
        # The folders between home and the project name it wherever a path ends in one.
        own = {part for r in roots if r.startswith("~") for part in r.split("/")[1:]} | {self._project.name}
        self._own_name = re.compile(_any_of(own))
        # A folder beside the project often starts with its name, as worktree folders do.
        parents = _any_of(str(PurePosixPath(r).parent) for r in roots)
        self._beside = re.compile(f"{parents}{_SLASH}+{_any_of([self._project.name])}(?!.*{_SLASH})", re.S)
        # Compressed bytes can spell "~/x" by chance, so a binary file is searched for longer strings.
        self._in_binary = re.compile(
            r"/(?:Users|Volumes|home)/[\w.-]+/|" + _any_of(p for p in private if len(p) > 5)
            + "|" + _any_of(unslashed(private), any_case=False))

    @staticmethod
    def _declared_outside(graph: Graph, roots: set[str]) -> dict[str, str]:
        """Each declared path outside the project, and the name an export gives it.

        Names stay distinct, because the page matches files by path.
        """
        refs = {e.path for e in graph.external_inputs}
        for step in [*graph.steps, *graph.archived_steps]:
            refs.update(step.deps, step.declared_deps, step.ignored_deps, [step.script] if step.script else [])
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

    def text(self, text: str, base: str = "") -> str:
        """*text* rewritten. *base* is the folder, from the project root, that its links start from."""
        parts, done, at = [], 0, 0
        while candidate := self._candidate.search(text, at):
            start = candidate.start()
            match = self._paths.match(text, start)
            if not match:
                at = start + 1
                continue
            end = match.end()
            before = text[max(done, start - 200):start]
            if match["project"] is not None:
                if scheme := _FILE_SCHEME.search(before):
                    start -= len(scheme[0])
                    before = before[:scheme.start()]
                name = "./" if match["inside"] is None else ""
                if base and _LINK.search(before):
                    name = posixpath.relpath(".", base) + "/"
            elif match["declared"] is not None:
                name = next(name for path, name in self._declared_names if path.fullmatch(match["declared"]))
            else:
                end = self._path_end(text, start, end)
                if (match["other"] is not None and _SITE_ADDRESS.search(before)
                        and not re.match(_PERSONAL.pattern + "/", text[start:end])):
                    at = end
                    continue
                # A path stored without its first slash gets it back.
                slash = "" if text[start] == "~" or _ANY_SLASH.match(text, start) else "/"
                name = self._shorten(slash + text[start:end], len(slash + (match["known"] or "")))
            parts += [text[done:start], name]
            done = at = end
        return "".join([*parts, text[done:]])

    def _path_end(self, text: str, start: int, end: int) -> int:
        """Where the path that starts at *start*, and is known up to *end*, ends."""
        rest = _REST_ENCODED if text[start] == "%" else _REST
        end = rest.match(text, end).end()
        # It goes on past a space or a bracket when that completes a folder on this computer.
        while end < len(text) and text[end] != "\n":
            slash = _ANY_SLASH.search(text, end + 1, start + 1024)
            if not slash or "\n" in text[end:slash.start()] or not self._is_folder(text[start:slash.start()]):
                break
            end = rest.match(text, slash.start()).end()
        # Quotes around nothing but a file path mark its end.
        if quoted := _OPEN_QUOTE.search(text[max(0, start - 6):start]):
            close = text.find({"<": ">"}.get(quoted[1], quoted[1]), end, start + 1024)
            whole = html.unescape(text[start:close]) if close > end else ""
            if "\n" not in whole and _FILE_NAME.search(whole) and not _GOES_ON.search(whole):
                return close
        return end

    def _shorten(self, path: str, known: int) -> str:
        """*path* without its folders. Its first *known* characters are a private folder."""
        tail = _TRAILING.search(path)[0]
        bare = path[:len(path) - len(tail)]
        if _TEMP_FILE.fullmatch(bare):
            return path
        if beside := self._beside.match(bare):
            return "…" + bare[beside.end():] + tail
        name = bare[_LAST_SLASH.match(bare).end():]
        if (len(bare) <= known or _PERSONAL.fullmatch(_ANY_SLASH.sub("/", bare)) or self._own_name.fullmatch(name)
                or self._is_folder(bare)):
            return "…" + tail
        return f"…/{name}{tail}"

    def _is_folder(self, path: str) -> bool:
        """Whether *path*, read plainly or unescaped, is a folder on this computer."""
        text = html.unescape(path)
        readings = {path, text, unquote(text), re.sub(r"\\+(?!u)(.)", r"\1", text)}
        return any(self._is_here(os.path.expanduser(r if r[0] in "/~" else "/" + r)) for r in readings)

    def _is_here(self, path: str) -> bool:
        """Whether the folder *path* exists. Asks from the top, once per folder, and stops at the first that is
        missing: macOS takes long to answer for each path below /home."""
        if len(path) > 4096:
            return False
        for folder in [*reversed(PurePosixPath(path).parents), PurePosixPath(path)]:
            name = str(folder)
            if name not in self._folders_here:
                self._folders_here[name] = os.path.isdir(name)
            if not self._folders_here[name]:
                return False
        return True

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
        base = "" if self._doc_mode else self.folder(task)  # a documentation page links from the project root
        return replace(task, title=self.text(task.title), body=self.text(task.body, base),
                       parse_error=self.text(task.parse_error), children=[self.tree(c) for c in task.children])

    def folder(self, task: Task) -> str:
        """*task*'s folder, from the project root."""
        return Path(os.path.relpath(task.dir_path.resolve(), self._project)).as_posix()

    def file(self, raw: bytes, base: str = "") -> bytes | None:
        """*raw* rewritten, or None when it names a folder and cannot be rewritten.
        Its links start from *base*.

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
            clean = self.text(text, base)
            return raw if clean == text else clean.encode("utf-8")
        return None if self._names_a_folder(raw) else raw

    def _names_a_folder(self, raw: bytes) -> bool:
        seen = raw.replace(b"\0", b"")  # UTF-16 pads ASCII with NULs
        return bool(self._in_binary.search(seen.decode("utf-8", "replace")))

    def _zip(self, raw: bytes) -> bytes | None:
        out = io.BytesIO()
        changed = False
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as source, zipfile.ZipFile(out, "w") as target:
                if sum(info.file_size for info in source.infolist()) > _ZIP_LIMIT:
                    return None
                if self._names_a_folder(source.comment):
                    return None
                target.comment = source.comment
                for info in source.infolist():
                    # Python reads an unflagged name as cp437. An absolute name was stored without its first slash.
                    name = info.filename.encode("utf-8" if info.flag_bits & 0x800 else "cp437")
                    if self._names_a_folder(b"/" + name) or self._names_a_folder(info.comment + b"\n" + info.extra):
                        return None
                    member = source.read(info)
                    clean = self.file(member)
                    if clean is None:
                        return None
                    changed |= clean != member
                    target.writestr(info, clean)
        except Exception:  # a damaged, encrypted or unsupported archive cannot be checked
            return None
        return out.getvalue() if changed else raw
