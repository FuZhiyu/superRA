"""Project code that a step runs and its `deps` do not list.

Follows what a step's scripts load as far as the text of each file gives the path: Python imports, R `source`,
Stata `do`, `run` and `include`, shell `source`. A path the text does not give, or one that matches no file of the
project, is passed over, so an installed package or the standard library never shows. Julia's `include` stays with
`_repro.include_closure`, which lists the files itself. Runs nothing and downloads nothing. Stdlib only.
"""
from __future__ import annotations

import ast
import itertools
import os
import posixpath
import re
import shlex
import sys
import warnings
from dataclasses import dataclass
from pathlib import Path

from _online_only import is_online_only
from _repro import _call_args, _portable_roots, _strip_comment_naive
from _repro_signals import CATEGORY, _matches
from _task_validate import OUTPUT_CAP, Finding

MAX_BYTES = 2 << 20  # a longer file is data or generated
_CODE_SUFFIXES = {".py", ".jl", ".r", ".rmd", ".qmd", ".do", ".ado", ".sh", ".bash", ".zsh", ".m", ".ipynb", ".sql"}
# Folders that hold other people's code, whatever project they sit in.
_INSTALLED = {".venv", "venv", "renv", "packrat", "site-packages", "node_modules", ".git"}


def is_code(path: str) -> bool:
    return posixpath.splitext(path)[1].lower() in _CODE_SUFFIXES


@dataclass(frozen=True)
class Unlisted:
    """One code file a step uses and does not list, and the files that led to it, nearest first; none for the command."""

    step: str
    task_path: str
    path: str
    loaders: tuple[str, ...]

    @property
    def use(self) -> str:
        return f"{self.loaders[0]} loads" if self.loaders else "its command runs"


def unlisted_code(graph, project_root: Path, names=None) -> list[Unlisted]:
    """The unlisted code of the active steps, or of the steps in *names*."""
    scan = _Scan(project_root, graph.config.variables)
    return [found for step in graph.steps if names is None or step.name in names for found in scan.step(step)]


def warn(found: list[Unlisted]) -> list[Finding]:
    """One warning per step, with the lines to add."""
    steps: dict[str, list[Unlisted]] = {}
    for file in found:
        steps.setdefault(file.step, []).append(file)
    return [Finding(task_path=files[0].task_path, category=CATEGORY, severity="warning", message=_message(step, files))
            for step, files in steps.items()]


def _message(step: str, files: list[Unlisted]) -> str:
    first = files[0]
    if len(files) == 1:
        return (f"step {step!r}: {first.use} {first.path}, which the step does not list, so a change to it goes unnoticed. "
                f'Add "- {first.path}" to deps, or to ignored_deps if it cannot change the result')
    lines = [f'"- {file.path}" ({file.use} it)' for file in files[:OUTPUT_CAP]]
    more = len(files) - len(lines)
    return (f"step {step!r} does not list {len(files)} code files that it uses, so a change to them goes unnoticed. "
            f"Add each to deps, or to ignored_deps if it cannot change the result: {', '.join(lines)}"
            + (f", and {more} more that the next check names" if more else ""))


# ---------------------------------------------------------------------------
# One step
# ---------------------------------------------------------------------------

class _Scan:
    """One pass over a graph's steps. What is on disk is looked up once."""

    def __init__(self, project_root: Path, variables: dict[str, str]):
        self.root = os.path.abspath(project_root)
        self.roots = _portable_roots(Path(self.root), variables)
        self._files: dict[str, bool] = {}
        self._names: dict[str, str | None] = {}
        self._modules: dict[tuple, list[str]] = {}

    def is_file(self, path: str) -> bool:
        found = self._files.get(path)
        if found is None:
            found = self._files[path] = os.path.isfile(path)
        return found

    def name(self, path: str) -> str | None:
        """The path as a dep would spell it; None outside the project and its `${VAR}` folders, or in an installed package."""
        if path not in self._names:
            name = next((prefix + path[len(folder) + 1:] for prefix, folder in self.roots if path.startswith(folder + "/")), None)
            self._names[path] = None if name and not _INSTALLED.isdisjoint(name.split("/")) else name
        return self._names[path]

    def declared(self, path: str) -> str:
        """A declared path in one spelling: from the project root, or absolute outside it."""
        if not path.startswith(("/", "..")):
            return path  # declarations are normalized
        full = os.path.abspath(os.path.join(self.root, path))
        return full[len(self.root) + 1:] if full.startswith(self.root + "/") else full

    def module(self, folder: str, module: str, names: tuple[str, ...]) -> list[str]:
        """The files that importing *names* from *module* in *folder* runs; none when they are not there."""
        key = folder, module, names
        if key not in self._modules:
            self._modules[key] = self._module(folder, module.split(".") if module else [], names)
        return self._modules[key]

    def _module(self, folder: str, parts: list[str], names: tuple[str, ...]) -> list[str]:
        files = []
        for part in parts:
            package = os.path.join(folder, part, "__init__.py")
            if self.is_file(package):
                files += [package] if os.path.getsize(package) else []
            elif self.is_file(module := os.path.join(folder, part + ".py")):
                return [*files, module]
            folder = os.path.join(folder, part)
        for name in names:
            files += [f for f in (os.path.join(folder, name + ".py"), os.path.join(folder, name, "__init__.py"))
                      if self.is_file(f) and os.path.getsize(f)][:1]
        return files

    def step(self, step) -> list[Unlisted]:
        listed = _Paths(self, [*(d.resolved for d in step.deps), *(o.path.resolved for o in step.outs)])
        ignored = _Paths(self, [d.resolved for d in step.ignored_deps])
        found: dict[str, tuple[str, ...]] = {}
        seen: set[str] = set()

        def use(path: str, trail: tuple[str, ...]) -> bool:
            """Note a file the step uses; whether to go on into it."""
            seen.add(path)
            if path not in listed:
                if path in ignored:
                    return False
                found[path] = trail
            return True

        for path, named in self._entries(step):
            if path in seen or not (named or path in listed) or not use(path, ()):
                continue
            reader = _Reader(self, path)
            stack = [(path, reader.loads(path))]
            while stack:
                current, loads = stack[-1]
                candidates = next(loads, None)
                if candidates is None:
                    stack.pop()
                    continue
                path = next((c for c in candidates if c in listed), candidates[0])
                if path in seen or path not in listed and not reader.confirms(current, path):
                    continue
                if use(path, tuple(file for file, _ in reversed(stack))):
                    stack.append((path, reader.loads(path)))
        return [Unlisted(step.name, step.task_path, self.name(path), tuple(map(self.name, trail)))
                for path, trail in found.items()]

    def _entries(self, step):
        """The files a step starts from: its script, those its own `cmd` names (True), and every other code file it lists."""
        paths = [(step.script.resolved, False)] if step.script else []
        if step.runner is None:
            try:
                words = shlex.split(step.cmd) if any(c in step.cmd for c in "'\"\\") else step.cmd.split()
            except ValueError:
                words = []
            paths += [(word, True) for word in words]
        paths += [(dep.resolved, False) for dep in step.deps if not dep.glob]
        for path, named in paths:
            if is_code(path):
                path = os.path.normpath(os.path.join(self.root, path))
                if self.is_file(path) and self.name(path):
                    yield path, named


class _Paths:
    """Declared files, folders and globs, asked whether they hold a file."""

    def __init__(self, scan: _Scan, declared: list[str]):
        self.scan, self.paths = scan, [scan.declared(path) for path in declared]
        self.exact, self.known, self.ids = set(self.paths), {}, None

    def __contains__(self, path: str) -> bool:
        if path not in self.known:
            name = self.scan.declared(path)
            self.known[path] = name in self.exact or any(_matches(name, d) for d in self.paths) or self._same_file(path)
        return self.known[path]

    def _same_file(self, path: str) -> bool:
        """Whether one of them is this file under another name: a link, or a different case."""
        if self.ids is None:
            self.ids = {_file_id(os.path.join(self.scan.root, d)) for d in self.paths} - {None}
        return _file_id(path) in self.ids


def _file_id(path: str) -> tuple[int, int] | None:
    try:
        info = os.stat(path)
    except OSError:
        return None
    return info.st_dev, info.st_ino


# ---------------------------------------------------------------------------
# What a file loads
# ---------------------------------------------------------------------------

_PARSED: dict[str, tuple[tuple, list]] = {}  # path -> (its stamp, what `_parse` found), kept while the process runs


def _parse(path: str, parse, slot: str = "") -> list:
    """*parse* of the file's text; nothing for a file that is not here, too long or unreadable."""
    try:
        info = os.stat(path)
        stamp = info.st_mtime_ns, info.st_size, info.st_ino
        kept = _PARSED.get(path + slot)
        if kept and kept[0] == stamp:
            return kept[1]
        if info.st_size > MAX_BYTES or is_online_only(path, info):
            return []
        with open(path, "rb", buffering=0) as handle:
            found = parse(handle.read().decode("utf-8", "replace").replace("\r\n", "\n"))
    except OSError:
        return []
    _PARSED[path + slot] = stamp, found
    return found


class _Reader:
    """Reads the files one entry point leads to, in the order they run, so a variable set in one is known in the next."""

    def __init__(self, scan: _Scan, entry: str):
        self.scan, self.root, self.entry_dir = scan, scan.root, os.path.dirname(entry)
        self.search = [self.entry_dir]
        self.values: dict[str, object] = {}

    def loads(self, path: str):
        """Per load, the project files its text can mean, likeliest first."""
        read = {".py": self._python, ".r": self._r, ".rmd": self._r, ".qmd": self._r, ".do": self._stata, ".ado": self._stata,
                ".sh": self._shell, ".bash": self._shell, ".zsh": self._shell}.get(posixpath.splitext(path)[1].lower())
        return read(path) if read else iter(())

    def confirms(self, loader: str, path: str) -> bool:
        """Whether the load is code: the quick reading of a Python file also sees an import inside a text."""
        return not loader.endswith(".py") or any(
            path in files for files in self._modules(loader, _parse(loader, _python_imports, "#imports")))

    def _files(self, loader: str, spelled) -> list[str]:
        """The files a path can mean: from the project root, where a step runs, else from the loader's folder or one above it."""
        if not spelled or "://" in spelled:
            return []
        folders = [self.root, os.path.dirname(loader)]
        while folders[-1].startswith(self.root + "/"):
            folders.append(os.path.dirname(folders[-1]))
        paths = (os.path.normpath(os.path.join(folder, spelled.replace("\\", "/"))) for folder in folders)
        return [p for p in dict.fromkeys(paths) if self.scan.is_file(p) and self.scan.name(p)]

    # -- Python --

    def _python(self, path: str):
        parsed = _parse(path, _python_quick)
        if not parsed:
            return
        additions, assigned, imports = parsed
        for text in additions:
            for folder in _python_paths(text, path, self.root, assigned):
                if folder not in self.search:
                    self.search.append(folder)
        yield from self._modules(path, imports)

    def _modules(self, loader: str, imports: list):
        """Each import as the project files it runs, from the first folder of the search path that has the module."""
        for level, module, names in imports:
            if level:
                folder = os.path.dirname(loader)
                for _ in range(level - 1):
                    folder = os.path.dirname(folder)
                folders = [folder]
            elif module.partition(".")[0] in sys.stdlib_module_names:
                continue
            else:  # the last two are where a project is installed from, or what PYTHONPATH usually names
                folders = [*self.search, self.root, os.path.join(self.root, "src")]
            for folder in folders:
                files = self.scan.module(folder, module, names)
                if files:
                    yield from ([file] for file in files if self.scan.name(file))
                    break

    # -- R, Stata and shell: a list of ("set", name, text) and ("load", text) --

    def _r(self, path: str):
        markdown = not path.lower().endswith(".r")
        for kind, name, text in _parse(path, lambda t: _r_events(t, markdown)):
            value = _r_value(text, self.values)
            if kind == "set":
                self.values[name] = value
            elif files := self._files(path, value):
                yield files

    def _stata(self, path: str):
        for kind, name, text in _parse(path, _stata_events):
            values = _stata_values(text, self.values)
            if kind == "set":  # an earlier value stays possible: `if` may choose between them
                self.values[name] = [*values, *self.values.get(name, [])][:8]
                continue
            for value in values:
                if files := self._files(path, value if posixpath.splitext(value)[1] else value + ".do"):
                    yield files
                    break

    def _shell(self, path: str):
        places = {"@DIR@": os.path.dirname(path), "@ENTRY@": self.entry_dir, "@ROOT@": self.root}
        for kind, name, text in _parse(path, _shell_events):
            value = _shell_value(text, self.values, places)
            if kind == "set":
                self.values[name] = value
            elif files := self._files(path, value):
                yield files


def _balanced(text: str, start: int) -> str:
    """The text up to the parenthesis that closes the one before *start*."""
    depth, end = 1, start
    while end < len(text) and depth:
        depth += {"(": 1, ")": -1}.get(text[end], 0)
        end += 1
    return text[start:end - 1] if not depth else ""


# The patterns are plain strings, so those of a language are compiled when its first file is read.
_PY_IMPORT = (
    r"(?m)^[ \t]*(?:from[ \t]+(\.*)[ \t]*([\w.]*)[ \t]+import[ \t]*(\([^)]*\)|[^\n;#]+)|import[ \t]+([^\n;#]+))")
_PY_PATH = r"\bsys\.path\.(?:insert|append|extend)\("
_PY_ASSIGN = r"(?m)^(\w+)[ \t]*(?::[^=\n]+)?=[ \t]*([^=\n].*)$"


def _python_quick(text: str) -> list:
    """What it adds to `sys.path`, its one-line assignments, and its imports, read line by line."""
    text = text.replace("\\\n", " ")
    imports = []
    for dots, module, names, modules in re.findall(_PY_IMPORT, text):
        if modules:
            imports += [(0, words[0], ()) for words in map(str.split, modules.split(",")) if words]
        elif dots or module:
            names = re.sub(r"#[^\n]*", "", names).strip("() \t\n")
            imports.append((len(dots), module, tuple(words[0] for words in map(str.split, names.split(",")) if words)))
    additions = [_balanced(text, match.end()) for match in re.finditer(_PY_PATH, text)]
    return [additions, dict(re.findall(_PY_ASSIGN, text)) if additions else {}, imports]


def _python_imports(text: str) -> list:
    """The same imports from the syntax tree, bar those only a type checker runs."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            stack: list = [ast.parse(text)]
    except (SyntaxError, ValueError, RecursionError):
        return []
    imports = []
    while stack:
        node = stack.pop()
        if isinstance(node, ast.Import):
            imports += [(0, alias.name, ()) for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            imports.append((node.level, node.module or "", tuple(alias.name for alias in node.names)))
        elif isinstance(node, ast.If) and ast.unparse(node.test).endswith("TYPE_CHECKING"):
            stack += node.orelse
        else:
            stack += ast.iter_child_nodes(node)
    return imports


def _python_paths(text: str, file: str, root: str, assigned: dict[str, str]) -> list[str]:
    """The folders one `sys.path` call adds."""
    call = _python_expression(f"f({text})")
    if not isinstance(call, ast.Call) or not call.args:
        return []
    last = call.args[-1]
    values = [_python_value(node, file, assigned) for node in (last.elts if isinstance(last, (ast.List, ast.Tuple)) else [last])]
    return [os.path.normpath(os.path.join(root, value)) for value in values if value is not None]


def _python_expression(text: str):
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            return ast.parse(text.strip(), mode="eval").body
    except (SyntaxError, ValueError):
        return None


def _python_value(node, file: str, assigned: dict[str, str], depth: int = 0) -> str | None:
    """The path an expression of literals, `__file__`, `Path` and `os.path` gives; None for any other."""
    if depth > 20:
        return None
    value = lambda inner: _python_value(inner, file, assigned, depth + 1)
    if isinstance(node, ast.Constant):
        return node.value if isinstance(node.value, str) else None
    if isinstance(node, ast.Name):
        return file if node.id == "__file__" else value(_python_expression(assigned.get(node.id, "None")))
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Div, ast.Add)):
        parts = [value(node.left), value(node.right)]
        return None if None in parts else os.path.join(*parts) if isinstance(node.op, ast.Div) else "".join(parts)
    if isinstance(node, ast.Attribute) and node.attr == "parent":
        inner = value(node.value)
        return inner and (os.path.dirname(inner) or ".")
    if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Attribute) and node.value.attr == "parents":
        inner, up = value(node.value.value), getattr(node.slice, "value", None)
        if inner and isinstance(up, int) and up >= 0:
            for _ in range(up + 1):
                inner = os.path.dirname(inner)
            return inner
        return None
    if not isinstance(node, ast.Call):
        return None
    name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
    if name in ("cwd", "getcwd"):
        return "."
    if name in ("resolve", "absolute", "as_posix", "expanduser") and isinstance(node.func, ast.Attribute):
        return value(node.func.value)
    parts = [value(arg) for arg in node.args]
    if name == "joinpath":
        parts.insert(0, value(node.func.value))
    if not parts or None in parts:
        return None
    if name == "dirname":
        return os.path.dirname(parts[0]) or "."
    if name in ("Path", "PurePath", "join", "joinpath", "str", "fspath", "abspath", "realpath", "normpath"):
        return os.path.join(*parts)
    return None


_R_CALL = r"(?m)^[ \t]*([\w.]+)[ \t]*(?:<-|=(?!=))[ \t]*(?=(\S.*))|(?<![\w.$@:])(?:base::)?(?:sys\.)?source[ \t]*\("


def _r_events(text: str, markdown: bool) -> list:
    lines, code = [], not markdown
    for line in text.split("\n"):
        if markdown and line.lstrip().startswith("```"):
            code = line.lstrip().startswith("```{r")
        elif code:
            lines.append(_strip_comment_naive(line))
    text = "\n".join(lines)
    return [("set", match[1], match[2].strip().rstrip(";")) if match[1] else ("load", "", _balanced(text, match.end()))
            for match in re.finditer(_R_CALL, text)]


def _r_value(text: str, values: dict) -> str | None:
    """The text a literal, a variable, `here`, `file.path` or `paste0` gives; for a load, of its file argument."""
    text = text.strip()
    literal = re.fullmatch(r"\"([^\"]*)\"|'([^']*)'", text)
    if literal:
        return (literal[1] or literal[2] or "").replace("\\\\", "/")
    if re.fullmatch(r"[\w.]+", text):
        return values.get(text)
    call = re.fullmatch(r"(?:\w+::)?([\w.]+)\((.*)\)", text, re.S)
    args = _call_args(call[2] if call else text)
    named = [re.match(r"([\w.]+)\s*=(?!=)\s*(.*)", arg, re.S) for arg in args]
    args = [arg[2] if arg else plain for arg, plain in zip(named, args) if not arg or arg[1] in ("file", "path", "x")]
    if not call:  # the arguments of `source`
        return _r_value(args[0], values) if args and args[0] != text else None
    parts = [_r_value(arg, values) for arg in args]
    if call[1] == "getwd" or call[1] == "here" and not parts:
        return "."
    if not parts or None in parts:
        return None
    if call[1] in ("here", "file.path", "path"):
        return posixpath.join(*parts)
    if call[1] == "paste0":
        return "".join(parts)
    return parts[0] if call[1] in ("normalizePath", "path.expand") else None


_STATA_PREFIX = r"^\s*(?:(?:if\b.*?\s|else\s+|qui\w*:?\s+|cap\w*:?\s+|noi\w*:?\s+|version\s+[\d.]+\s*:\s*))*"
_STATA_SET = _STATA_PREFIX + r"(gl(?:o(?:b(?:al?)?)?)?|loc(?:al?)?)\s+(\w+)\s*(:|=)?\s*(.*)$"
_STATA_LOAD = _STATA_PREFIX + r"(?:do|run?|inc(?:l(?:u(?:de?)?)?)?)\s+(`?\"[^\"]+\"'?|[^\s,\"]+)"
_STATA_MACRO = r"`(\w+)'|\$(\w+)|\$\{(\w+)\}"


def _stata_events(text: str) -> list:
    text = re.sub(r"(?:^|(?<=\s))/\*.*?\*/", " ", text, flags=re.S)
    text = re.sub(r"(?:^|(?<=\s))///[^\n]*\n", " ", text)
    text = re.sub(r"#d(?:elimit)?\s*;(.*?)(?:#d(?:elimit)?\s*cr|\Z)",
                  lambda match: match[1].replace("\n", " ").replace(";", "\n"), text, flags=re.S)
    events = []
    for line in text.split("\n"):
        line = re.sub(r"(?:^|(?<=\s))//.*", "", line)
        if match := re.match(_STATA_LOAD, line):
            events.append(("load", "", _stata_unquoted(match[1])))
        elif match := re.match(_STATA_SET, line):
            value = "." if match[3] == ":" and match[4].strip() == "pwd" else "" if match[3] == ":" else match[4].strip()
            events.append(("set", ("$" if match[1].startswith("g") else "`") + match[2],
                           _stata_unquoted(value)))
    return events


def _stata_unquoted(text: str) -> str:
    quoted = re.match(r"`\"(.*?)\"'|\"(.*?)\"", text)
    return (quoted[1] or quoted[2] or "") if quoted else text


def _stata_values(text: str, values: dict) -> list[str]:
    """What the text can say once its macros are filled in; nothing when one of them is not known."""
    text = text.replace("`c(pwd)'", ".")
    known = []
    for match in re.finditer(_STATA_MACRO, text):
        known.append(values.get("`" + match[1] if match[1] else "$" + (match[2] or match[3])) or [])
    if not text or "`" in re.sub(_STATA_MACRO, "", text):
        return []
    return ["".join(itertools.chain.from_iterable(itertools.zip_longest(re.split(_STATA_MACRO, text)[::4], chosen, fillvalue="")))
            for chosen in itertools.islice(itertools.product(*known), 8)]


_SHELL_SELF = r"\$(?:\{BASH_SOURCE(?:\[0\])?(?::-\$0)?\}|BASH_SOURCE)"
_SHELL_PLACES = (
    (rf'\$\(\s*dirname\s+(?:--\s+)?"?{_SHELL_SELF}"?\s*\)|\$\{{BASH_SOURCE(?:\[0\])?%/\*\}}', "@DIR@"),
    (r'\$\(\s*dirname\s+(?:--\s+)?"?\$(?:0|\{0\})"?\s*\)|\$\{0%/\*\}', "@ENTRY@"),
    (r"\$\(\s*pwd\s*\)|\$PWD\b|\$\{PWD\}|\$\(\s*git rev-parse --show-toplevel\s*\)", "@ROOT@"),
    (r'\$\(\s*cd\s+(?:--\s+)?"?([^"()$]*?)"?\s*(?:>\s*/dev/null\s*)?(?:2>&1\s*)?(?:&&|;)\s*pwd(?:\s+-P)?\s*\)', r"\1"),
)
_SHELL_WORD = (
    r"(?m)(?:^|[;&|(){}!]|\b(?:then|do|else|if|elif|while|until)\b)[ \t]*(?:(?:export|readonly|local|declare(?:[ \t]+-\w+)*)[ \t]+)?"
    r"(?:(\w+)=|(?:source|\.)[ \t]+)((?:\"[^\"\n]*\"|'[^'\n]*'|[^\s;&|()<>\"'])+)")


def _shell_events(text: str) -> list:
    for pattern, place in _SHELL_PLACES:
        text = re.sub(pattern, place, text)
    text = "\n".join(re.sub(r"(?:^|(?<=\s))#.*", "", line) for line in text.split("\n"))
    return [("set" if match[1] else "load", match[1] or "", match[2]) for match in re.finditer(_SHELL_WORD, text)]


def _shell_value(text: str, values: dict, places: dict[str, str]) -> str | None:
    """A shell word with its quotes, variables and the folder of the script filled in; None when a part is not known."""
    parts = []
    for part in re.findall(r"'[^']*'|\"[^\"]*\"|[^'\"]+", text):
        if part.startswith("'"):
            parts.append(part[1:-1])
            continue
        unknown = False

        def fill(match):
            nonlocal unknown
            value = values.get(match[1] or match[2]) or match[3]
            unknown = unknown or value is None
            return value or ""

        part = re.sub(r"\$(\w+)|\$\{(\w+)(?::?-([^}]*))?\}", fill, part.strip('"'))
        if unknown or "$" in part or "`" in part:
            return None
        parts.append(part)
    value = "".join(parts)
    for place, folder in places.items():
        value = value.replace(place, folder)
    return None if value.startswith("~") else value
