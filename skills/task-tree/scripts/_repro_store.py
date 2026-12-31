"""Runner paths, atomic writes, mutation locks and persisted build records."""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import tempfile
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

import _repro_layout as layout

try:  # Python 3.11+
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - 3.10 re-execs to read a legacy lock
    tomllib = None  # type: ignore[assignment]

TOML_AVAILABLE = tomllib is not None

STATE_DIRNAME = layout.ROOT_STATE_DIRNAME  # also the fixed prefix of a check stamp's lock id (`stamp_ref`)
LOCK_FILENAME = layout.ROOT_LOCK_FILENAME
LOCK_VERSION = 2  # 2: one line per step entry; 1 (indented entries) still reads
LEGACY_LOCK_FILENAME = "pytask.lock"
LEGACY_BUILDS_FILENAME = "repro-builds.json"

# Serializes every read-modify-write of a committed record (the lock, the
# acceptance ledger) across `-j` worker threads.
RECORD_LOCK = threading.RLock()


class ReproStateError(RuntimeError):
    """A runner-state operation that cannot proceed."""


class RunRefused(ReproStateError):
    """A step's command ended normally but its result cannot be kept. The text is a sentence for the reader."""

    def __init__(self, text, files=()):
        self.files = list(files)
        super().__init__(text)


def few(names):
    """The first three *names*, and how many more."""
    names = sorted(names)
    return ', '.join(names[:3]) + (f' and {len(names) - 3} more' if len(names) > 3 else '')


# ---------------------------------------------------------------------------
# State directory
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class RunnerPaths:
    """Where the runner keeps its per-machine state and its committed records."""

    project_root: Path
    state_dir: Path
    records_dir: Path | None = None  # `<task root>/.repro`; None while the records sit at the project root
    home: Path | None = None  # `<task root>/.repro` whichever layout is in use; unset on a hand-built instance

    @property
    def logs_dir(self) -> Path:
        return self.state_dir / "logs"

    @property
    def runs_dir(self) -> Path:
        return self.state_dir / layout.RUNS_DIRNAME

    @property
    def last_run_file(self) -> Path:
        return self.state_dir / "last-run.json"

    @property
    def stamps_dir(self) -> Path:
        return self.state_dir / "stamps"

    @property
    def cache_file(self) -> Path:
        return self.state_dir / "hashes.json"

    @property
    def loads_file(self) -> Path:
        """What each code file loads, for `_repro_loads`."""
        return self.state_dir / "loads.json"

    @property
    def lock_file(self) -> Path:
        if self.records_dir is not None:
            return self.records_dir / layout.TREE_LOCK_FILENAME
        return self.project_root / LOCK_FILENAME

    @property
    def acceptance_dir(self) -> Path:
        """One committed acceptance record per step."""
        if self.records_dir is not None:
            return self.records_dir / layout.TREE_ACCEPTANCE_DIRNAME
        return self.project_root / layout.ROOT_ACCEPTANCE_DIRNAME

    @property
    def tree_lock_file(self) -> Path:
        """Where the lock sits once the records are in the task root, whichever layout is in use now."""
        return (self.home or layout.repro_home(self.project_root)) / layout.TREE_LOCK_FILENAME

    def current(self) -> bool:
        """Whether the records and state still sit where these paths say; a `migrate` may have moved them."""
        if self.home is None:
            return True
        task_root = self.home.parent
        return (layout.records_dir(self.project_root, task_root) == self.records_dir
                and layout.state_dir(self.project_root, task_root) == self.state_dir)

    def migrating(self) -> None:
        """Raise while a `migrate` is moving the records, or after one was interrupted."""
        if self.home is not None and layout.staging_dir(self.project_root, self.home.parent).exists():
            raise ReproStateError("`superra repro migrate` is moving the reproduction records; run this again when it "
                                  "has finished. If none is running, one was interrupted: run `superra repro "
                                  "migrate` to finish it.")

    def settled(self) -> None:
        """Raise when a `migrate` is moving the records, or has moved them since these paths were resolved."""
        self.migrating()
        if not self.current():
            raise ReproStateError("the reproduction records moved while this command was running; run it again")

    def ref(self, path: Path) -> str:
        """*path* relative to the project root — what reports and records carry."""
        return layout.project_ref(self.project_root, path)

    @property
    def legacy_lock_file(self) -> Path:
        return self.project_root / LEGACY_LOCK_FILENAME

    @property
    def legacy_builds_file(self) -> Path:
        return self.project_root / LEGACY_BUILDS_FILENAME

    @property
    def reads_legacy_lock(self) -> bool:
        """Root-level records with no ``repro-lock.json`` yet, but a ``pytask.lock`` to convert."""
        return self.records_dir is None and not self.lock_file.is_file() and self.legacy_lock_file.is_file()

    def log_file(self, step: str) -> Path:
        return self.logs_dir / f"{step}.log"

    def log_ref(self, step: str) -> str:
        """Project-relative log path — what reports and records carry."""
        return f"{self.ref(self.state_dir)}/logs/{step}.log"

    def run_file(self, step: str) -> Path:
        return self.runs_dir / f"{step}.json"


def runner_paths(project_root: Path, task_root: Path | None = None) -> RunnerPaths:
    """The project's records and state where `_repro_layout` finds them; *task_root* defaults to `superRA/`."""
    root = Path(project_root)
    return RunnerPaths(project_root=root, state_dir=layout.state_dir(root, task_root),
                       records_dir=layout.records_dir(root, task_root), home=layout.repro_home(root, task_root))


def adopt_root_state(project_root: Path, task_root: Path | None = None) -> None:
    """Move a root-level state directory into the task root once the records live there.

    A checkout receives migrated records through git while its own state still
    sits at the project root; a build running from that state keeps it there.
    """
    root = Path(project_root)
    home = layout.records_dir(root, task_root)
    legacy = root / layout.ROOT_STATE_DIRNAME
    if home is None or not legacy.is_dir() or (home / layout.LOCAL_DIRNAME).exists():
        return
    try:
        with mutation_lock(RunnerPaths(project_root=root, state_dir=legacy)):  # hand-built: no layout check; no build starts in it meanwhile
            home.mkdir(parents=True, exist_ok=True)
            os.rename(legacy, home / layout.LOCAL_DIRNAME)
    except (ReproStateError, OSError):  # a running build, or a read-only checkout, keeps using it where it is
        pass


dropbox_ignore = layout.dropbox_ignore


def ensure_state_dir(paths: RunnerPaths) -> None:
    """Create the state directory, keep it out of git, and keep it on this machine."""
    for directory in (paths.state_dir, paths.logs_dir, paths.runs_dir, paths.stamps_dir):
        directory.mkdir(parents=True, exist_ok=True)
    dropbox_ignore(paths.state_dir)
    if paths.state_dir.name != STATE_DIRNAME:  # in the task root: the folder ignores itself
        layout.self_ignore(paths.state_dir)
        return
    gitignore = paths.project_root / ".gitignore"
    entry = f"{STATE_DIRNAME}/"
    try:
        existing = gitignore.read_text(encoding="utf-8") if gitignore.is_file() else ""
        if entry in existing.split() or STATE_DIRNAME in existing.split():
            return
        prefix = "" if not existing or existing.endswith("\n") else "\n"
        with gitignore.open("a", encoding="utf-8") as handle:
            handle.write(f"{prefix}{entry}\n")
    except OSError:  # a read-only checkout still builds
        pass


def stamp_ref(step_name: str) -> str:
    """Lock id of a check step's stamp — its product, so a passed check can skip.

    Fixed wherever the state directory sits, so moving it stales no check; `Step.stamp` is the file.
    """
    return f"{STATE_DIRNAME}/stamps/{step_name}.stamp"


_UMASK = os.umask(0)
os.umask(_UMASK)


def atomic_json(path, value):
    atomic_text(path, json.dumps(value, sort_keys=True, indent=2) + '\n')


def atomic_text(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix='.' + path.name)
    try:
        os.fchmod(fd, 0o666 & ~_UMASK)  # mkstemp's 0600 would outlive the rename
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


@contextmanager
def mutation_lock(paths):
    """Reject concurrent builds/record changes, releasing even after interruption.

    Paths resolved before a `migrate` moved the records are refused once the
    lock is held, so no command writes a second lock where the records were.
    """
    import fcntl
    moved = 'the reproduction records moved while this command was starting; run it again'
    paths.migrating()  # an interrupted migration is finished first, or a later rerun would undo this write
    if not paths.current():  # before creating anything where the records were
        raise ReproStateError(moved)
    layout.self_ignore(paths.state_dir)  # the lock may be the first file in it
    dropbox_ignore(paths.state_dir)
    lock_path = paths.state_dir / 'mutation.lock'
    with lock_path.open('a+') as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            # The kernel holds the lock for a live process only, so naming it
            # tells the reader what to wait for or stop.
            handle.seek(0)
            pid = handle.read().strip()
            raise ReproStateError('another reproduction build or acceptance mutation is running'
                                  + (f' (process {pid})' if pid.isdigit() else '')) from None
        try:
            # Again under the lock: a migrate may have held it until now, and moved or removed this very file.
            paths.migrating()
            if not paths.current() or not _same_file(handle, lock_path):
                raise ReproStateError(moved)
            handle.truncate(0)
            handle.write(str(os.getpid()))
            handle.flush()
            yield
        finally:
            handle.truncate(0)
            handle.flush()
            fcntl.flock(handle, fcntl.LOCK_UN)


def _same_file(handle, path) -> bool:
    """Whether the open lock file is still the one at *path*; a lock on a replaced file excludes no one."""
    try:
        return os.fstat(handle.fileno()).st_ino == os.stat(path).st_ino
    except OSError:
        return False


def build_running(task_roots) -> bool:
    """Whether a build or an acceptance holds the lock of any of these task trees."""
    return any(lock_holder(runner_paths(root.resolve().parent, root)) is not None for root in task_roots)


def lock_holder(paths) -> int | None:
    """The pid holding the mutation lock — 0 when held but unrecorded — or None when
    free. Never creates state."""
    import fcntl
    try:
        handle = (paths.state_dir / 'mutation.lock').open('r')
    except OSError:
        return None
    with handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            text = handle.read().strip()
            return int(text) if text.isdigit() else 0
        fcntl.flock(handle, fcntl.LOCK_UN)
        return None


def read_json(path, default):
    if not path.exists():
        return default
    try:
        value = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        raise ReproStateError(f'{path}: invalid record: {exc}') from None
    if not isinstance(value, dict):
        raise ReproStateError(f'{path}: expected a JSON object')
    return value


def spec_node_id(step_name: str) -> str:
    return f"{step_name}::spec"


# ---------------------------------------------------------------------------
# Lock and run records
# ---------------------------------------------------------------------------

@dataclass
class LockEntry:
    """One step's record in the lock, keyed by logical node id.

    ``depends_on`` carries the step spec as its ``<step>::spec`` node. What the
    step was built on never decides freshness, so it takes no part in equality;
    nor do ``sizes``, which only let an online-only file read changed unread.
    """

    depends_on: dict[str, str] = field(default_factory=dict)
    produces: dict[str, str] = field(default_factory=dict)
    built_on: dict = field(default_factory=dict, compare=False)
    sizes: dict[str, int] = field(default_factory=dict, compare=False)


def lock_entry(name: str, raw: dict) -> LockEntry:
    """A ``repro-lock.json`` step entry as the in-memory lock entry; ``sizes`` is optional."""
    depends_on = dict(raw.get("deps") or {})
    if raw.get("spec") is not None:
        depends_on[spec_node_id(name)] = raw["spec"]
    sizes = raw.get("sizes")
    return LockEntry(depends_on=depends_on, produces=dict(raw.get("outs") or {}),
                     built_on=dict(raw.get("built_on") or {}),
                     sizes=dict(sizes) if isinstance(sizes, dict) else {})


def lock_record(name: str, entry: LockEntry) -> dict:
    """The ``repro-lock.json`` step entry for an in-memory lock entry."""
    spec_id = spec_node_id(name)
    record = {
        "spec": entry.depends_on.get(spec_id),
        "deps": {k: v for k, v in entry.depends_on.items() if k != spec_id},
        "outs": dict(entry.produces),
        "built_on": dict(entry.built_on),
    }
    if entry.sizes:
        record["sizes"] = dict(entry.sizes)
    return record


def empty_lock() -> dict:
    return {"version": LOCK_VERSION, "steps": {}}


def parse_lock(text: str | None) -> dict:
    """A ``repro-lock.json`` document, normalized; raises ValueError when malformed."""
    document = json.loads(text) if text else empty_lock()
    if not isinstance(document, dict) or not isinstance(document.get("steps", {}), dict):
        raise ValueError("expected an object with a 'steps' object")
    if document.get("version", LOCK_VERSION) not in (1, LOCK_VERSION):
        raise ValueError(f"unsupported lock version {document.get('version')!r}")
    return {
        "version": LOCK_VERSION,
        "steps": {name: raw for name, raw in document.get("steps", {}).items() if isinstance(raw, dict)},
    }


def legacy_lock_id(depends_on: dict, produces: dict) -> str:
    """How ``repro-builds.json`` linked a record to its ``pytask.lock`` entry."""
    blob = json.dumps({"depends_on": depends_on, "produces": produces}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def convert_legacy(lock_text: str | None, builds_text: str | None = None) -> dict:
    """``pytask.lock`` plus ``repro-builds.json`` as a ``repro-lock.json`` document.

    pytask's ``state`` field is dropped; a build record joins its entry only
    when its ``lock_id`` still names that entry.
    """
    if tomllib is None:
        raise ReproStateError(
            "reading pytask.lock needs Python 3.11+ (tomllib); run `superra repro` "
            "through uv so the runner picks a newer interpreter"
        )
    raw_lock = tomllib.loads(lock_text) if lock_text else {}
    try:
        builds = json.loads(builds_text) if builds_text else {}
    except ValueError:
        builds = {}
    builds = builds if isinstance(builds, dict) else {}
    document = empty_lock()
    for raw in raw_lock.get("task", []) or []:
        if not isinstance(raw, dict) or not isinstance(raw.get("id"), str):
            continue
        name = raw["id"]
        entry = LockEntry(depends_on=dict(raw.get("depends_on") or {}), produces=dict(raw.get("produces") or {}))
        record = builds.get(name)
        if isinstance(record, dict) and record.get("lock_id") == legacy_lock_id(entry.depends_on, entry.produces):
            entry.built_on = {"platform": record.get("platform")}
        document["steps"][name] = lock_record(name, entry)
    return document


def has_conflict_markers(text: str) -> bool:
    return any(line.startswith("<<<<<<<") for line in text.splitlines())


def _conflict_sides(text: str) -> tuple[str, str]:
    """The two sides of a file holding merge-conflict markers (either conflict style)."""
    sides: tuple[list[str], list[str]] = ([], [])
    region = None  # None outside a conflict; "ours", "base", or "theirs" inside one
    for line in text.splitlines(keepends=True):
        if line.startswith("<<<<<<<") and region is None:
            region = "ours"
        elif line.startswith("|||||||") and region == "ours":
            region = "base"
        elif line.startswith("=======") and region in ("ours", "base"):
            region = "theirs"
        elif line.startswith(">>>>>>>") and region == "theirs":
            region = None
        else:
            if region in (None, "ours"):
                sides[0].append(line)
            if region in (None, "theirs"):
                sides[1].append(line)
    if region is not None:
        raise ValueError("unterminated merge-conflict region")
    return "".join(sides[0]), "".join(sides[1])


def _parse_lock_side(text: str) -> dict:
    """One side of a conflicted lock; repairs the commas a hunk boundary can leave."""
    try:
        return parse_lock(text)
    except ValueError:
        text = re.sub(r",(\s*[}\]])", r"\1", text)
        return parse_lock(re.sub(r'(?<=[}\]"0-9el])(\s*\n\s*)(?=")', r",\1", text))


_WARNED_CONFLICTS: set[tuple[str, str]] = set()


def resolve_conflicted_lock(text: str, source: Path | None = None) -> dict:
    """A lock holding merge-conflict markers: every entry on one side or identical on both.

    An entry the two sides disagree on is dropped, so its step reads ``missing``.
    """
    ours, theirs = (_parse_lock_side(side)["steps"] for side in _conflict_sides(text))
    steps, dropped = {}, []
    for name in sorted(ours.keys() | theirs.keys()):
        if name in ours and name in theirs and ours[name] != theirs[name]:
            dropped.append(name)
        else:
            steps[name] = ours.get(name, theirs.get(name))
    key = (str(source), text)
    if key not in _WARNED_CONFLICTS:
        _WARNED_CONFLICTS.add(key)
        note = (f"; dropped {len(dropped)} {'entry' if len(dropped) == 1 else 'entries'} the two sides disagree on: "
                f"{', '.join(dropped)} (their steps read missing)") if dropped else ""
        print(f"Warning: {source.name if source else LOCK_FILENAME} holds merge-conflict markers; kept "
              f"{len(steps)} entries on one side or identical on both{note}. The next `superra repro build` "
              "rewrites it without markers; commit it.", file=sys.stderr)
    return {"version": LOCK_VERSION, "steps": steps}


_LEGACY_DOCUMENTS: dict[tuple, dict] = {}


def read_lock_document(path: Path) -> dict:
    """The lock at *path* (``repro-lock.json``), or the legacy pair beside it, as one document."""
    legacy = path.parent / LEGACY_LOCK_FILENAME
    try:
        if path.is_file():
            text = path.read_text(encoding="utf-8")
            return resolve_conflicted_lock(text, path) if has_conflict_markers(text) else parse_lock(text)
        if legacy.is_file():
            builds = path.parent / LEGACY_BUILDS_FILENAME
            key = (legacy.read_text(encoding="utf-8"),
                   builds.read_text(encoding="utf-8") if builds.is_file() else None)
            if key not in _LEGACY_DOCUMENTS:  # one TOML parse per process, not one per reader
                _LEGACY_DOCUMENTS.clear()
                _LEGACY_DOCUMENTS[key] = convert_legacy(*key)
            document = _LEGACY_DOCUMENTS[key]
            return dict(document, steps=dict(document["steps"]))
    except (OSError, ValueError) as exc:
        source = path if path.is_file() else legacy
        raise ReproStateError(f"{source} could not be read: {exc}") from None
    return empty_lock()


def read_lock(path: Path) -> dict[str, LockEntry]:
    """Step name -> recorded node states, from ``repro-lock.json`` or a legacy ``pytask.lock``."""
    document = read_lock_document(path)
    return {name: lock_entry(name, raw) for name, raw in document["steps"].items()}


def lock_text(document: dict) -> str:
    """The committed layout: one line per step entry, blank-line separated, in step order.

    Git merges whole lines, so a step entry changed on both branches always
    conflicts instead of line-merging into a mix no build produced; the blank
    lines let changes to neighbouring entries merge cleanly.
    """
    steps = document["steps"]
    entries = ",\n\n".join(
        f"    {json.dumps(name)}: {json.dumps(steps[name], sort_keys=True)}" for name in sorted(steps))
    return ('{\n  "steps": {\n' + (entries + "\n" if entries else "")
            + f'  }},\n  "version": {LOCK_VERSION}\n}}\n')


def _write_lock_document(paths: RunnerPaths, document: dict) -> None:
    atomic_text(paths.lock_file, lock_text(document))


def write_lock_entry(paths: RunnerPaths, name: str, entry: LockEntry) -> None:
    """Record one step's successful build; the file is rewritten only when the entry changes."""
    with RECORD_LOCK:
        document = read_lock_document(paths.lock_file)
        record = lock_record(name, entry)
        if document["steps"].get(name) == record and paths.lock_file.is_file():
            return
        document["steps"][name] = record
        _write_lock_document(paths, document)


def prune_lock(paths: RunnerPaths, keep: set[str]) -> None:
    """Drop entries of steps no longer in the tree; rewrite a legacy, older-layout, or conflicted lock."""
    with RECORD_LOCK:
        if not paths.lock_file.is_file() and not paths.legacy_lock_file.is_file():
            return
        document = read_lock_document(paths.lock_file)
        document["steps"] = {name: raw for name, raw in document["steps"].items() if name in keep}
        if paths.lock_file.is_file() and paths.lock_file.read_text(encoding="utf-8") == lock_text(document):
            return
        _write_lock_document(paths, document)


def write_run_record(paths: RunnerPaths, step: str, record: dict) -> None:
    """Record one step's outcome; one file per step keeps parallel runs race-free."""
    paths.runs_dir.mkdir(parents=True, exist_ok=True)
    atomic_json(paths.run_file(step), record)


def read_run_record(paths: RunnerPaths, step: str) -> dict:
    try:
        loaded = json.loads(paths.run_file(step).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return loaded if isinstance(loaded, dict) else {}
