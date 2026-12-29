"""Project code that a step runs and its `deps` do not list.

Follows what a step's scripts load as far as the text of each file gives the path: Python imports, R `source`,
Stata `do`, `run` and `include`, shell `source`. A missed file costs less than a false alarm, so whatever is not plain
is passed over: a path the text does not give, a name that matches no file of the project where the language would look
for it, and an import inside a function of a file that is only loaded, which may never run. Julia's `include` stays with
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

from _repro import _call_args, _portable_roots, _strip_comment_naive, glob_match, is_glob
from _repro_evidence import HashCache
from _repro_signals import CATEGORY
from _repro_store import runner_paths
from _task_validate import OUTPUT_CAP, Finding

MAX_LENGTH = 2 << 20  # a longer file is data or generated
_VERSION = os.stat(__file__).st_mtime_ns  # what an earlier version of this file found is not reused
_CODE_SUFFIXES = {".py", ".jl", ".r", ".rmd", ".qmd", ".do", ".ado", ".sh", ".bash", ".zsh", ".m", ".ipynb", ".sql"}
# Folders that hold other people's code, whatever project they sit in; `_Scan.installed` finds virtual environments of any name.
_INSTALLED = {".venv", "venv", "renv", "packrat", "site-packages", "node_modules", ".git"}


def is_code(path: str) -> bool:
    return posixpath.splitext(path)[1].lower() in _CODE_SUFFIXES


@dataclass(frozen=True)
class Unlisted:
    """One code file a step uses and does not list, and the file that loads it; none for the command."""

    step: str
    task_path: str
    path: str
    loader: str | None

    @property
    def use(self) -> str:
        return f"{self.loader} loads" if self.loader else "its command runs"


def unlisted_code(graph, project_root: Path, task_root: Path, names=None) -> list[Unlisted]:
    """The unlisted code of the active steps, or of the steps in *names*."""
    cache = HashCache(runner_paths(project_root, task_root).loads_file)
    scan = _Scan(project_root, graph.config.variables, cache)
    found = [file for step in graph.steps if names is None or step.name in names for file in scan.step(step)]
    cache.flush()
    return found


def warn(found: list[Unlisted], cap: int = OUTPUT_CAP, rest: str = " that the next check names") -> list[Finding]:
    """One warning per step, with the lines to add for at most *cap* files; *rest* says where the others are named."""
    steps: dict[str, list[Unlisted]] = {}
    for file in found:
        steps.setdefault(file.step, []).append(file)
    return [Finding(task_path=files[0].task_path, category=CATEGORY, severity="warning", message=_message(step, files, cap, rest))
            for step, files in steps.items()]


def _message(step: str, files: list[Unlisted], cap: int, rest: str) -> str:
    first = files[0]
    if len(files) == 1:
        return (f"step {step!r}: {first.use} {first.path}, which the step does not list, so a change to it goes unnoticed. "
                f'Add "- {first.path}" to deps, or to ignored_deps if it cannot change the result')
    lines = [f'"- {file.path}" ({file.use} it)' for file in files[:cap]]
    more = len(files) - len(lines)
    return (f"step {step!r} does not list {len(files)} code files that it uses, so a change to them goes unnoticed. "
            f"Add each to deps, or to ignored_deps if it cannot change the result: {', '.join(lines)}"
            + (f", and {more} more{rest}" if more else ""))


# ---------------------------------------------------------------------------
# One step
# ---------------------------------------------------------------------------

class _Scan:
    """One pass over a graph's steps. What is on disk, and what a Python file imports, is looked up once."""

    def __init__(self, project_root: Path, variables: dict[str, str], cache: HashCache):
        self.cache = cache
        self.root = os.path.abspath(project_root)
        self.roots = _portable_roots(Path(self.root), variables)
        self.python: dict[tuple, object] = {}
        self._files: dict[str, bool] = {}
        self._names: dict[str, str | None] = {}
        self._installed: dict[str, bool] = {}
        self._modules: dict[tuple, list[str]] = {}
        self._ids: dict[str, tuple[int, int] | None] = {}
        self._globs: dict[tuple[str, str], bool] = {}
        self._declared: dict[str, str] = {}

    def is_file(self, path: str) -> bool:
        found = self._files.get(path)
        if found is None:
            found = self._files[path] = os.path.isfile(path)
        return found

    def parsed(self, path: str, parse, part: str = "loads") -> list:
        """What *parse* finds in a file's text, read again only after the file changed."""
        return self.cache.derived(Path(path), _VERSION, part, lambda text: parse(text) if len(text) <= MAX_LENGTH else []) or []

    def file_id(self, path: str) -> tuple[int, int] | None:
        if path not in self._ids:
            try:
                info = os.stat(path)
                self._ids[path] = info.st_dev, info.st_ino
            except OSError:
                self._ids[path] = None
        return self._ids[path]

    def name(self, path: str) -> str | None:
        """The path as a dep would spell it; None outside the project and its `${VAR}` folders, or in an installed package."""
        if path not in self._names:
            prefix, top = next(((p, folder) for p, folder in self.roots if path.startswith(folder + "/")), ("", None))
            self._names[path] = (prefix + path[len(top) + 1:]
                                 if top is not None and not self.installed(os.path.dirname(path), top) else None)
        return self._names[path]

    def installed(self, folder: str, top: str) -> bool:
        """Whether a folder below *top* lies in an installed package or a virtual environment."""
        if len(folder) <= len(top):
            return False
        if folder not in self._installed:
            self._installed[folder] = (os.path.basename(folder) in _INSTALLED
                                       or os.path.exists(os.path.join(folder, "pyvenv.cfg"))
                                       or self.installed(os.path.dirname(folder), top))
        return self._installed[folder]

    def declared(self, path: str) -> str:
        """A declared path in one spelling: from the project root, or absolute outside it."""
        if not path.startswith(("/", "..")):
            return path  # declarations are normalized
        found = self._declared.get(path)
        if found is None:
            full = os.path.abspath(os.path.join(self.root, path))
            found = self._declared[path] = full[len(self.root) + 1:] if full.startswith(self.root + "/") else full
        return found

    def in_glob(self, pattern: str, name: str) -> bool:
        key = pattern, name
        if key not in self._globs:
            self._globs[key] = glob_match(pattern, name)
        return self._globs[key]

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
        found: dict[str, str | None] = {}

        def use(path: str, loader: str | None) -> bool:
            """Note a file the step uses; whether to go on into it."""
            if path not in listed:
                if path in ignored:
                    return False
                found.setdefault(path, loader)
            return True

        def follow(reader: _Reader, path: str) -> None:
            if path in reader.seen or not use(path, None):
                return
            reader.seen.add(path)
            stack = [(path, reader.loads(path))]
            while stack:
                loader, loads = stack[-1]
                load = next(loads, None)
                if load is None:
                    stack.pop()
                    continue
                candidates, plain = load
                path = candidates[0]
                if len(candidates) > 1:
                    path = next((c for c in candidates if c in listed), path)
                if path in reader.seen:
                    continue
                known = path in listed
                if not (known and plain) and not reader.confirms(loader, path):
                    continue
                reader.seen.add(path)
                if known or use(path, loader):
                    stack.append((path, reader.loads(path)))

        named, python_path = self._command(step)
        starts = {path for path, _ in named}
        readers: dict[str, _Reader] = {}  # scripts that Python runs from one folder look in the same places
        for path, folder in named:
            key = folder if path.endswith(".py") else path
            if key not in readers:
                readers[key] = _Reader(self, starts, [folder, *python_path])
            follow(readers[key], path)

        # The other code that the step lists is loaded, or run in a way the command does not show.
        seen = {path for reader in readers.values() for path in reader.seen}
        search = list(dict.fromkeys(folder for path, start in named if path.endswith(".py") for folder in readers[start].search))
        for dep in step.deps:
            path = os.path.normpath(os.path.join(self.root, dep.resolved))
            if dep.glob or not is_code(path) or path in seen or not self.is_file(path) or not self.name(path):
                continue
            folder = os.path.dirname(path)
            alone = [] if self.is_file(os.path.join(folder, "__init__.py")) else [folder]
            follow(_Reader(self, starts, search or [*alone, *python_path], folder, seen), path)
        return [Unlisted(step.name, step.task_path, self.name(path), loader and self.name(loader))
                for path, loader in found.items()]

    def _command(self, step) -> tuple[list[tuple[str, str]], list[str]]:
        """The code files a step's command names, each with the folder where Python would first look, and its `PYTHONPATH`."""
        words = _words(step.cmd)
        named = [(step.script.resolved, None)] if step.script else []
        python_path, python = [], False
        for i, word in enumerate(words):
            if word == "cd":
                break  # what follows is not named from the project root
            if word.startswith("PYTHONPATH="):
                python_path += [os.path.normpath(os.path.join(self.root, folder))
                                for folder in word.partition("=")[2].split(":") if folder and "$" not in folder]
            elif step.runner is None and i and words[i - 1] == "-m" and python:
                named += [(file, self.root) for name in (word, word + ".__main__") for file in self.module(self.root, name, ())]
            elif step.runner is None and is_code(word) and not (i and words[i - 1].startswith(">")):
                named.append((word, None))
            python = posixpath.basename(word).startswith("python") or python and word.startswith("-")
        paths = {}
        for word, folder in named:
            path = os.path.normpath(os.path.join(self.root, word))
            if self.is_file(path) and self.name(path):
                paths.setdefault(path, folder or os.path.dirname(path))
        return list(paths.items()), python_path


def _words(command: str) -> list[str]:
    """The words of a shell command; what separates two commands is a word of its own."""
    if _SPECIAL.isdisjoint(command):
        return command.split()
    lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
    lexer.whitespace_split, lexer.commenters = True, ""
    try:
        return list(lexer)
    except ValueError:
        return []


_SPECIAL = set("'\"\\;&|()<>")


class _Paths:
    """Declared files, folders and globs, asked whether they hold a file."""

    def __init__(self, scan: _Scan, declared: list[str]):
        self.scan, paths = scan, [scan.declared(path) for path in declared]
        self.globs = [path for path in paths if is_glob(path)]
        self.exact, self.known, self.ids = set(paths), {}, None

    def __contains__(self, path: str) -> bool:
        held = self.known.get(path)
        if held is None:
            name = self.scan.declared(path)
            held = self.known[path] = (name in self.exact or any(self.scan.in_glob(glob, name) for glob in self.globs)
                                       or self._in_folder(name) or self._same_file(path))
        return held

    def _in_folder(self, name: str) -> bool:
        while "/" in name:
            name = name.rpartition("/")[0]
            if name in self.exact:
                return True
        return False

    def _same_file(self, path: str) -> bool:
        """Whether one of them is this file under another name: a link, or a different case."""
        if self.ids is None:
            self.ids = {self.scan.file_id(os.path.join(self.scan.root, path)) for path in self.exact} - {None}
        return bool(self.ids) and self.scan.file_id(path) in self.ids


# ---------------------------------------------------------------------------
# What a file loads
# ---------------------------------------------------------------------------

class _Reader:
    """Reads the files one entry point leads to, in the order they run, so a variable set in one is known in the next."""

    def __init__(self, scan: _Scan, named: set[str], search: list[str], entry_dir: str | None = None, seen: set[str] | None = None):
        self.scan, self.root, self.named, self.search = scan, scan.root, named, tuple(search)
        self.entry_dir = entry_dir or search[0]
        self.seen = set() if seen is None else seen
        self.values: dict[str, object] = {}

    def loads(self, path: str):
        """Per load, the project files its text can mean, likeliest first, and whether it plainly runs."""
        if path.endswith(".py"):
            return iter(self._python(path))
        suffix = posixpath.splitext(path)[1].lower()
        read = {".r": self._r, ".rmd": self._r, ".qmd": self._r, ".do": self._stata, ".ado": self._stata,
                ".sh": self._shell, ".bash": self._shell, ".zsh": self._shell}.get(suffix)
        return ((files, True) for files in read(path)) if read else iter(())

    def confirms(self, loader: str, path: str) -> bool:
        """Whether the load is code that runs: the quick reading of a Python file also sees an import inside a text."""
        if not loader.endswith(".py"):
            return True
        key = "confirmed", loader, loader in self.named, self.search
        if key not in self.scan.python:
            self.scan.python[key] = {file for file, _ in self._modules(loader, self.scan.parsed(loader, _python_imports, "imports"))}
        return path in self.scan.python[key]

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

    def _python(self, path: str) -> list:
        key = path, path in self.named, self.search
        if key not in self.scan.python:
            additions, assigned, imports = self.scan.parsed(path, _python_quick) or ([], {}, [])
            folders = [folder for loading, text in additions if loading or path in self.named
                       for folder in _python_paths(text, path, self.root, assigned)]
            self.search = tuple(dict.fromkeys((*self.search, *folders)))
            loads: dict[str, bool] = {}
            for file, plain in self._modules(path, imports):
                loads[file] = loads.get(file, False) or plain
            self.scan.python[key] = self.search, [([file], plain) for file, plain in loads.items()]
        self.search, loads = self.scan.python[key]
        return loads

    def _modules(self, loader: str, imports: list):
        """The project files that the imports run, from the first folder of the search path that has the module.

        An import that does not run when the file is loaded counts only in a script that the command names.
        """
        for loading, plain, level, module, names in imports:
            if not loading and loader not in self.named:
                continue
            if level:
                folder = os.path.dirname(loader)
                for _ in range(level - 1):
                    folder = os.path.dirname(folder)
                folders = [folder]
            elif module.partition(".")[0] in sys.stdlib_module_names:
                continue
            else:
                folders = self.search
            for folder in folders:
                files = self.scan.module(folder, module, tuple(names))
                if files:
                    yield from ((file, plain) for file in files if self.scan.name(file))
                    break

    # -- R, Stata and shell: a list of ("set", name, text) and ("load", text) --

    def _r(self, path: str):
        markdown = not path.lower().endswith(".r")
        for kind, name, text in self.scan.parsed(path, lambda t: _r_events(t, markdown)):
            value = _r_value(text, self.values)
            if kind == "set":
                self.values[name] = value
            elif files := self._files(path, value):
                yield files

    def _stata(self, path: str):
        for kind, name, text in self.scan.parsed(path, _stata_events):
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
        for kind, name, text in self.scan.parsed(path, _shell_events):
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
    r"(?m)(^|;)[ \t]*(?:from[ \t]+(\.*)[ \t]*([\w.]*)[ \t]+import[ \t]*(\([^)]*\)|[^\n;#]+)|import[ \t]+([^\n;#]+))")
_PY_PATH = r"\bsys\.path\.(?:insert|append|extend)\("
_PY_ASSIGN = r"(?m)^(\w+)[ \t]*(?::[^=\n]+)?=[ \t]*([^=\n].*)$"


def _python_quick(text: str) -> list:
    """What it adds to `sys.path`, its one-line assignments, and its imports, read line by line.

    An import is (runs on loading, stands at the start of a line, level, module, names).
    """
    text = text.replace("\\\n", " ")
    imports = []
    for match in re.finditer(_PY_IMPORT, text):
        first, dots, module, names, modules = match.groups()
        plain = not first and text[match.start()] not in " \t"
        when = plain or _on_loading(text, match.start()), plain
        if modules:
            imports += [(*when, 0, words[0], ()) for words in map(str.split, modules.split(",")) if words]
        elif dots or module:
            names = re.sub(r"#[^\n]*", "", names).strip("() \t\n")
            imports.append((*when, len(dots), module, tuple(words[0] for words in map(str.split, names.split(",")) if words)))
    additions = [(_on_loading(text, match.start()), _balanced(text, match.end())) for match in re.finditer(_PY_PATH, text)
                 if "#" not in text[text.rfind("\n", 0, match.start()) + 1:match.start()]]
    return [additions, dict(re.findall(_PY_ASSIGN, text)) if additions else {}, imports]


def _on_loading(text: str, at: int) -> bool:
    """Whether the line at *at* runs when the file is loaded, going by the lines above it that are indented less."""
    start, width = text.rfind("\n", 0, at) + 1, sys.maxsize
    while True:
        end = text.find("\n", start)
        line = text[start:end if end >= 0 else None]
        body = line.lstrip()
        if body and body[0] not in "#)]}" and len(line) - len(body) < width:
            if body.startswith(("def ", "async def ", "if __name__")):
                return False
            width = len(line) - len(body)
        if not width or not start:
            return True
        start = text.rfind("\n", 0, start - 1) + 1


def _python_imports(text: str) -> list:
    """The same imports from the syntax tree, bar those only a type checker runs."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            stack: list = [(ast.parse(text), True)]
    except (SyntaxError, ValueError, RecursionError):
        return []
    imports = []
    while stack:
        node, loading = stack.pop()
        if isinstance(node, ast.Import):
            imports += [(loading, True, 0, alias.name, ()) for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            imports.append((loading, True, node.level, node.module or "", tuple(alias.name for alias in node.names)))
        else:
            body, other = getattr(node, "body", []), getattr(node, "orelse", [])
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                loading = False
            guard = ast.unparse(node.test) if isinstance(node, ast.If) and not isinstance(node.test, (ast.Call, ast.BoolOp)) else ""
            if guard.startswith("not ") and guard.endswith("TYPE_CHECKING"):
                other = []
            elif guard.endswith("TYPE_CHECKING"):
                body = []
            stack += [(child, loading and not guard.startswith("__name__ ==")) for child in body]
            stack += [(child, loading) for child in (*other, *getattr(node, "finalbody", ()))]
            for part in (*getattr(node, "handlers", ()), *getattr(node, "cases", ())):
                stack += [(child, loading) for child in part.body]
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


_R_TOKEN = (
    r"(?m)\"(?:\\[\s\S]|[^\"\\])*\"|'(?:\\[\s\S]|[^'\\])*'|"
    r"^[ \t]*([\w.]+)[ \t]*(?:<-|=(?!=))[ \t]*(?=(\S.*))|(?<![\w.$@:])(?:base::)?(?:sys\.)?(source)[ \t]*\(")
_R_CHUNK_OFF = r"eval\s*=\s*F(?:ALSE)?\b"


def _r_events(text: str, markdown: bool) -> list:
    lines, code = [], not markdown
    for line in text.split("\n"):
        start = line.lstrip()
        if markdown and start.startswith("```"):
            code = start.startswith("```{r") and not re.search(_R_CHUNK_OFF, start)
        elif markdown and re.match(r"#\|\s*eval:\s*(?:false|no)\b", start):
            code = False
        elif code:
            lines.append(_strip_comment_naive(line))
    text = "\n".join(lines)
    return [("set", match[1], match[2].strip().rstrip(";")) if match[1] else ("load", "", _balanced(text, match.end()))
            for match in re.finditer(_R_TOKEN, text) if match[1] or match[3]]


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


_STATA_PREFIX = r"^\s*(?:(?:if\b.*?\s|else\s+|qui\w*:?\s+|cap\w*:?\s+|n(?:o(?:i\w*)?)?:?\s+|version\s+[\d.]+\s*:\s*))*"
_STATA_SET = _STATA_PREFIX + r"(gl(?:o(?:b(?:al?)?)?)?|loc(?:al?)?)\s+(\w+)\s*(:|=)?\s*(.*)$"
_STATA_LOAD = _STATA_PREFIX + r"(?:do|run?|inc(?:l(?:u(?:de?)?)?)?)\s+(`?\"[^\"]+\"'?|[^\s,\"]+)"
_STATA_MACRO = r"`(\w+)'|\$(\w+)|\$\{(\w+)\}"


def _stata_code(text: str) -> str:
    """The text without its `/* */` comments, which can hold one another and stand anywhere outside quotes."""
    if "/*" not in text:
        return text
    parts, at, depth = [], 0, 0
    while match := re.compile(r"/\*|\*/" if depth else r"\"[^\"\n]*\"|(?<!\S)//[^\n]*|/\*").search(text, at):
        if not depth:
            parts.append(text[at:match.start() if match[0] == "/*" else match.end()])
        depth += {"/*": 1, "*/": -1}.get(match[0], 0)
        if match[0] == "*/" and not depth:
            parts.append(" ")
        at = match.end()
    return "".join(parts) + ("" if depth else text[at:])


def _stata_events(text: str) -> list:
    text = _stata_code(text)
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
_SHELL_HEREDOC = r"(?ms)(?<!<)<<-?[ \t]*(['\"]?)([A-Za-z_]\w*)\1([^\n]*)\n.*?(?:^[ \t]*\2[ \t]*$|\Z)"
_SHELL_TOKEN = (
    r"(?m)\\.|'[^']*'|\"(?:\\[\s\S]|[^\"\\])*\"|(?<!\S)#[^\n]*|"
    r"(?:^|[;&|(){}!]|\b(?:then|do|else|if|elif|while|until)\b)[ \t]*(?:(?:export|readonly|local|declare(?:[ \t]+-\w+)*)[ \t]+)?"
    r"(?:(\w+)=|(?:source|\.)[ \t]+)((?:\"[^\"\n]*\"|'[^'\n]*'|[^\s;&|()<>\"'])+)")


def _shell_events(text: str) -> list:
    for pattern, place in _SHELL_PLACES:
        text = re.sub(pattern, place, text)
    text = re.sub(_SHELL_HEREDOC, r"\3", text)
    return [("set" if match[1] else "load", match[1] or "", match[2]) for match in re.finditer(_SHELL_TOKEN, text) if match[2]]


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
