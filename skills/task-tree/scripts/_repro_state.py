#!/usr/bin/env python3
"""Runner state for the reproduction graph: hashes, the lock, status.

Stdlib only. ``repro build`` (in ``repro_run.py``) decides run-or-skip with
the same ``compute_status`` that ``repro status`` / ``explain``, `task read`,
and the dashboard use.

The committed lock is the record of what each step last built. Its node ids
are the logical (``${VAR}``-form) paths this module also uses, so a lock
written on one checkout reads on another. ``_repro_layout`` decides where the
lock, the acceptance records, and this machine's state sit: in the task root,
or at the project root for a project not yet migrated. A root-level project
without ``repro-lock.json`` reads a legacy ``pytask.lock`` (with
``repro-builds.json``) converted in memory.
"""

from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import shlex
import stat
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

if __package__:
    from ._repro import Graph, Node, Step, glob_base, glob_could_hold, glob_regex, is_glob
    from ._task_validate import OUTPUT_CAP
    from . import _repro_layout as layout
else:  # pragma: no cover - direct-script path
    sys.path.insert(0, str(Path(__file__).parent))
    from _repro import Graph, Node, Step, glob_base, glob_could_hold, glob_regex, is_glob
    from _task_validate import OUTPUT_CAP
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

# Step states, for counting and display. A step takes the first state its own
# evidence supports: failed, missing, stale, unverified, fresh. The cascade then
# lifts a `fresh` or `unverified` step whose producer is stale, missing, or failed.
STATUSES = ("fresh", "stale", "missing", "failed", "unverified")
BLOCKING = ("stale", "missing", "failed")

DOWNLOAD_NOTES = ("Before downloading, read references/online-only-files.md "
                  "in the superRA:reproducibility skill.")


class ReproStateError(RuntimeError):
    """A runner-state operation that cannot proceed."""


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
        return self.state_dir / "runs"

    @property
    def stamps_dir(self) -> Path:
        return self.state_dir / "stamps"

    @property
    def cache_file(self) -> Path:
        return self.state_dir / "hashes.json"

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
        plan_root = self.home.parent
        return (layout.records_dir(self.project_root, plan_root) == self.records_dir
                and layout.state_dir(self.project_root, plan_root) == self.state_dir)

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


def runner_paths(project_root: Path, plan_root: Path | None = None) -> RunnerPaths:
    """The project's records and state where `_repro_layout` finds them; *plan_root* defaults to `superRA/`."""
    root = Path(project_root)
    return RunnerPaths(project_root=root, state_dir=layout.state_dir(root, plan_root),
                       records_dir=layout.records_dir(root, plan_root), home=layout.repro_home(root, plan_root))


def adopt_root_state(project_root: Path, plan_root: Path | None = None) -> None:
    """Move a root-level state directory into the task root once the records live there.

    A checkout receives migrated records through git while its own state still
    sits at the project root; a build running from that state keeps it there.
    """
    root = Path(project_root)
    home = layout.records_dir(root, plan_root)
    legacy = root / layout.ROOT_STATE_DIRNAME
    if home is None or not legacy.is_dir() or (home / layout.LOCAL_DIRNAME).exists():
        return
    from _repro_acceptance import mutation_lock  # deferred: _repro_acceptance imports this module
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


# ---------------------------------------------------------------------------
# Content hashing
# ---------------------------------------------------------------------------

SF_DATALESS = getattr(stat, "SF_DATALESS", 0x40000000)  # File Provider: content not on disk
PLACEHOLDER_XATTR = b"com.dropbox.placeholder"  # legacy Dropbox online-only file
_LIBC = None


def file_flags(info: os.stat_result) -> int:
    return getattr(info, "st_flags", 0)


def has_placeholder_xattr(path: Path) -> bool:
    """Whether *path* carries the legacy Dropbox placeholder xattr; reads no content."""
    global _LIBC
    if sys.platform != "darwin":
        return False
    try:
        import ctypes
        if _LIBC is None:
            libc = ctypes.CDLL(None, use_errno=True)
            libc.getxattr.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_void_p,
                                      ctypes.c_size_t, ctypes.c_uint32, ctypes.c_int]
            libc.getxattr.restype = ctypes.c_ssize_t
            _LIBC = libc
        return _LIBC.getxattr(os.fsencode(path), PLACEHOLDER_XATTR, None, 0, 0, 0) >= 0
    except (OSError, AttributeError):
        return False


def is_online_only(path: Path, info: os.stat_result) -> bool:
    """Content not on disk: `SF_DATALESS`, or a zero-byte legacy Dropbox placeholder."""
    if file_flags(info) & SF_DATALESS:
        return True
    return stat.S_ISREG(info.st_mode) and info.st_size == 0 and has_placeholder_xattr(path)


def path_online_only(path: Path | str) -> bool:
    """`is_online_only` from a fresh `stat`; False when *path* cannot be stat'ed."""
    try:
        return is_online_only(Path(path), os.stat(path))
    except OSError:
        return False


@dataclass(frozen=True)
class Unread:
    """An existing file or directory this machine cannot hash without downloading it.

    *why* is ``online-only`` or ``unreadable`` (a read failed). *size* is the
    file's size, known only for an `SF_DATALESS` file; a legacy placeholder's
    zero size and a directory carry none.
    """

    why: str
    size: int | None = None


def unread(value) -> bool:
    return isinstance(value, Unread)


HASH_THREADS_ENV = "SUPERRA_HASH_THREADS"
MAX_HASH_THREADS = 8
PARALLEL_BYTES = 16 << 20  # below this much uncached content, a thread pool costs more than it saves
_MISS = object()
_PEEK = "not-read"  # a readable file a `HashCache.peeker` did not read


def hash_threads() -> int:
    """Threads for hashing uncached files: `SUPERRA_HASH_THREADS`, else up to 8, one per core."""
    try:
        return max(1, int(os.environ[HASH_THREADS_ENV]))
    except (KeyError, ValueError):
        return min(MAX_HASH_THREADS, os.cpu_count() or 1)


class HashCache:
    """Content hashes keyed on (size, mtime_ns), persisted as JSON.

    A hit costs one ``stat``; a miss reads the file. Inode is deliberately not
    part of the key: Dropbox does not preserve it across machines. An
    online-only file is never opened: a hit still returns its hash, a miss
    returns `Unread`.

    The file is shared: a flush merges what another process saved since this
    one loaded it, drops the entries whose file is gone, and replaces the file
    in one rename, so a reader never meets half of it.
    """

    def __init__(self, path: Path | None = None):
        self.path = path
        self.full_reads = 0
        self.bytes_read = 0
        self.tick = None  # called after each block read, for progress
        self._entries: dict[str, list] = {}
        self._online: dict[str, bool] = {}  # directory -> holds online-only content, from its last walk
        self._dirty = False
        self._fresh: set[str] = set()  # stored here since the file was last read or written
        self._saved: tuple | None = None  # the file's (size, mtime_ns) when last read or written
        self._peek = False  # a `peeker` view: answers without reading a byte
        self._peeked: dict[tuple, object] = {}  # a peeker's answers, by (path, glob)
        # superRA's own records and state, which every build rewrites, are never part of a dependency.
        # The cache sits in the state folder, which is `<task root>/.repro/local` or `<project>/.superra-repro`;
        # either way the task root's `.repro` is left out, since a branch switch can leave one beside root-level records.
        self._own = None
        if path is not None:
            state = path.parent
            in_tree = state.name == layout.LOCAL_DIRNAME and state.parent.name == layout.REPRO_DIRNAME
            self._own = os.path.realpath(state.parent if in_tree else layout.repro_home(state.parent))
        self._flush_lock = threading.Lock()
        self._read_lock = threading.Lock()  # hashing threads share the byte count and the tick
        if path is not None:
            self._entries, self._saved = self._read_file()

    def _read_file(self) -> tuple[dict[str, list], tuple | None]:
        """The saved entries and the file's (size, mtime_ns); nothing when it is absent or unreadable."""
        try:
            info = self.path.stat()
            loaded = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}, None
        if not isinstance(loaded, dict):
            return {}, None
        entries = {k: v for k, v in loaded.items() if isinstance(v, list) and len(v) == 3}
        return entries, (info.st_size, info.st_mtime_ns)

    def file_hash(self, path: Path) -> str | Unread | None:
        """sha256 of a file's content; `Unread` when it cannot be read here; None when absent."""
        try:
            info = path.stat()
        except (FileNotFoundError, NotADirectoryError):
            return None
        except OSError:
            return Unread("unreadable")
        return self._hashed(path, info)

    def _known(self, path: Path, info: os.stat_result):
        """A file's state from metadata and the cache; `_MISS` when only its content can tell."""
        if not stat.S_ISREG(info.st_mode):
            return None
        if info.st_size == 0 and has_placeholder_xattr(path):
            return Unread("online-only")  # never an empty file's hash
        cached = self._entries.get(str(path))
        if cached and cached[0] == info.st_size and cached[1] == info.st_mtime_ns:
            return cached[2]
        if file_flags(info) & SF_DATALESS:
            return Unread("online-only", info.st_size)
        return _MISS

    def _digest(self, path: Path, stop: threading.Event | None = None) -> str | Unread:
        """Read one file; safe on a worker thread, which gives up once *stop* is set."""
        digest = hashlib.sha256()
        try:
            with path.open("rb") as handle:
                for block in iter(lambda: handle.read(1 << 20), b""):
                    if stop is not None and stop.is_set():
                        return Unread("unreadable")
                    digest.update(block)
                    with self._read_lock:
                        self.bytes_read += len(block)
                        if self.tick is not None:
                            self.tick()
        except OSError:
            return Unread("unreadable")
        return digest.hexdigest()

    def _store(self, path: Path, info: os.stat_result, value: str | Unread) -> str | Unread:
        if not unread(value):
            self.full_reads += 1
            self._entries[str(path)] = [info.st_size, info.st_mtime_ns, value]
            self._fresh.add(str(path))
            self._dirty = True
        return value

    def _hashed(self, path: Path, info: os.stat_result) -> str | Unread | None:
        value = self._known(path, info)
        if value is _MISS and self._peek:
            return _PEEK if os.access(path, os.R_OK) else Unread("unreadable")
        return self._store(path, info, self._digest(path)) if value is _MISS else value

    def peeker(self) -> "HashCache":
        """A view that answers what hashing would find without reading a byte, and stores nothing.

        A file whose hash is not cached answers a placeholder when it may be read. Every other
        answer (absent, online-only, unreadable, a broken link in a folder or a glob) comes from
        the code that hashes, so it cannot disagree with a build.
        """
        view = HashCache()
        view._entries = self._entries
        view._own = self._own
        view._peek = True
        return view

    def warm(self, files: Iterable[tuple[Path, os.stat_result]]) -> None:
        """Hash the uncached files among *files* on several threads, ahead of the reads that follow.

        A batch too small to gain is left to those reads.
        """
        if self._peek:
            return
        misses = {str(path): (path, info) for path, info in files if self._known(path, info) is _MISS}
        threads = min(hash_threads(), len(misses))
        if threads < 2 or sum(info.st_size for _, info in misses.values()) < PARALLEL_BYTES:
            return
        stop = threading.Event()
        with ThreadPoolExecutor(max_workers=threads) as pool:
            try:
                digests = pool.map(lambda path: self._digest(path, stop), [path for path, _ in misses.values()])
                for (path, info), value in zip(misses.values(), digests):
                    self._store(path, info, value)
            except BaseException:  # an interrupt ends the reads in flight instead of waiting for them
                stop.set()
                pool.shutdown(cancel_futures=True)
                raise

    def warm_paths(self, paths: Iterable[Path]) -> None:
        """`warm` for paths not yet stat'ed; a directory is left to `tree_hash`."""
        files = []
        for path in paths:
            try:
                files.append((path, path.stat()))
            except OSError:
                continue
        self.warm(files)

    def tree_hash(self, path: Path, glob: str | None = None) -> str | Unread | None:
        """One hash over every file under a directory, by relative path.

        Symlinked files and subdirectories are followed, each real directory
        once. A directory's flags are checked before it is listed, since
        listing an online-only directory downloads its entries. A broken link,
        an unreadable file, or uncached online-only content makes the whole
        directory `Unread` rather than silently leaving it out. With *glob*, a
        pattern relative to *path*, only the files it matches count, and no
        match reads as absent.
        """
        key = f"{path}/{glob}" if glob else str(path)
        digest = hashlib.sha256()
        entries: list[tuple[str, str]] = []
        unreadable: list[OSError] = []
        online = False
        try:
            if file_flags(os.stat(path)) & SF_DATALESS:
                self._online[key] = True
                return Unread("online-only")
        except OSError:
            return Unread("unreadable")
        # The loop below returns at the first file it cannot hash, so the walk ends there too:
        # nothing past it is listed or read, and the first problem met wins.
        files = []
        for found in _tree_files(path, unreadable, glob, self._own):
            files.append(found)
            state = found if unread(found) else self._known(*found)
            if unread(state) or (state is _MISS and not os.access(found[0], os.R_OK)):
                break
        stopped = files.pop() if files and unread(files[-1]) else None
        self.warm(files)
        for child, child_info in files:
            online = online or is_online_only(child, child_info)
            child_hash = self._hashed(child, child_info)
            if unread(child_hash):
                self._online[key] = online or child_hash.why == "online-only"
                return Unread(child_hash.why)
            entries.append((os.path.relpath(child, path).replace(os.sep, "/"), child_hash))
        if stopped:
            if stopped.why == "online-only":
                self._online[key] = True
            return stopped
        self._online[key] = online
        if unreadable:
            return Unread("unreadable")
        if glob and not entries:
            return None  # a glob that matches nothing is absent, like a missing file
        for name, value in sorted(entries):
            digest.update(f"{name}\0{value}\n".encode())
        return f"{'glob' if glob else 'dir'}:{digest.hexdigest()}"

    def path_state(self, path: Path, glob: bool | None = None) -> str | Unread | None:
        """State of a file, directory, or glob: its content hash, `Unread`, or None if absent.

        One ``stat`` decides both the branch and, for a file, the cache key.
        *glob* is the declared path's glob-ness; None judges a missing path by
        its own characters. A `peeker` answers each path once: steps that share
        an input share its scan.
        """
        if not self._peek:
            return self._path_state(path, glob)
        key = (str(path), glob)
        if key not in self._peeked:
            self._peeked[key] = self._path_state(path, glob)
        return self._peeked[key]

    def _path_state(self, path: Path, glob: bool | None = None) -> str | Unread | None:
        split = glob_split(path) if glob is not False else None
        if split:
            return self.tree_hash(*split) if split[0].is_dir() else None
        try:
            info = path.stat()
        except (FileNotFoundError, NotADirectoryError):
            return None
        except OSError:
            return Unread("unreadable")
        if stat.S_ISDIR(info.st_mode):
            return self.tree_hash(path)
        return self._hashed(path, info)

    def probe(self, path: Path, *, walk: bool = False, glob: bool | None = None) -> tuple[bool, int | None]:
        """(online-only, size) from metadata alone; never reads content.

        A directory has no size. It is online-only when its own flag says so or
        its last hash walk found online-only content; *walk* stats everything
        under a directory that has not been walked. A legacy placeholder's size
        is unknown. *glob* as in `path_state`.
        """
        split = glob_split(path) if glob is not False else None
        if split:
            key = f"{split[0]}/{split[1]}"
            if walk and key not in self._online and split[0].is_dir():
                self._online[key] = _holds_online_only(*split, skip=self._own)
            return self._online.get(key, False), None
        try:
            info = path.stat()
        except OSError:
            return False, None
        if stat.S_ISDIR(info.st_mode):
            if file_flags(info) & SF_DATALESS:
                return True, None
            if walk and str(path) not in self._online:
                self._online[str(path)] = _holds_online_only(path, skip=self._own)
            return self._online.get(str(path), False), None
        if not stat.S_ISREG(info.st_mode):
            return False, None
        if file_flags(info) & SF_DATALESS:
            return True, info.st_size
        if info.st_size == 0 and has_placeholder_xattr(path):
            return True, None
        return False, info.st_size

    def _merge_saved(self) -> None:
        """Take in what another process saved since this one read the file.

        Its entry wins unless this process hashed the file itself since then.
        """
        try:
            info = self.path.stat()
        except OSError:
            return
        if (info.st_size, info.st_mtime_ns) == self._saved:
            return
        saved, _ = self._read_file()
        for key, entry in saved.items():
            if key not in self._fresh:
                self._entries[key] = entry

    def _sweep(self) -> int:
        """Drop each entry whose file is gone from the project; return how many went.

        Only a file that really lies inside the project is ever dropped. One
        outside it, or reached through a link that leaves it, may sit on a
        drive that is not mounted now, where a missing file and an absent drive
        look alike; its entry stays. So does one whose folder or file cannot be
        examined: online-only, unreadable, or failing with any error other than
        "not found". The project is the folder that holds the state directory.
        Folders are checked from the top down, so nothing below an online-only
        folder is looked up.
        """
        project = os.path.realpath(self.path.parent.parent) + os.sep
        folders: dict[str, bool | None] = {}  # True: there; False: gone; None: cannot tell
        inside: dict[str, bool] = {}  # folder -> its real path lies in the project

        def there(folder: str) -> bool | None:
            if folder not in folders:
                parent = os.path.dirname(folder)
                above = True if parent == folder else there(parent)
                if above is not True:
                    folders[folder] = above
                else:
                    try:
                        info = os.stat(folder)
                        dataless = file_flags(info) & SF_DATALESS
                        folders[folder] = None if dataless else stat.S_ISDIR(info.st_mode)
                    except (FileNotFoundError, NotADirectoryError):
                        folders[folder] = None if os.path.islink(folder) else False
                    except OSError:
                        folders[folder] = None
            return folders[folder]

        def gone(key: str) -> bool:
            if not os.path.isabs(key):
                return False  # a relative key names a file only for the process that wrote it
            folder = os.path.dirname(key)
            state = there(folder)
            if state is None:
                return False
            if folder not in inside:
                inside[folder] = (os.path.realpath(folder) + os.sep).startswith(project)
            if not inside[folder]:
                return False
            if state is False:
                return True
            try:
                os.lstat(key)
            except (FileNotFoundError, NotADirectoryError):
                return True
            except OSError:
                pass  # out of reach is not gone
            return False

        dropped = 0
        for key in list(self._entries):
            if gone(key) and self._entries.pop(key, None) is not None:
                dropped += 1
        return dropped

    def flush(self) -> None:
        """Persist, but never create the state directory — `ensure_state_dir` owns
        that, so a tree with no steps stays untouched."""
        if self.path is None or not self._dirty or not self.path.parent.is_dir():
            return
        from _repro_acceptance import atomic_text
        with self._flush_lock, _save_lock(self.path.with_name(self.path.name + ".lock")):  # `-j` workers share one cache
            self._merge_saved()
            self._sweep()
            fresh = set(self._fresh)  # a worker may store more while the file is written
            try:
                atomic_text(self.path, json.dumps(dict(self._entries)))
                info = self.path.stat()
            except OSError:
                return
            self._saved = (info.st_size, info.st_mtime_ns)
            self._fresh -= fresh
            self._dirty = bool(self._fresh)


# How long a cache save waits for another process's save before saving anyway.
SAVE_LOCK_WAIT = 2.0


@contextmanager
def _save_lock(path: Path):
    """Hold an exclusive lock on *path* while one process saves the cache.

    Waits up to `SAVE_LOCK_WAIT`, then goes on unlocked, as an older
    plugin's save always does. Without `fcntl` there is no lock.
    """
    try:
        import fcntl
        handle = path.open("a")
    except (ImportError, OSError):
        yield
        return
    with handle:
        deadline = time.monotonic() + SAVE_LOCK_WAIT
        held = False
        while not held:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                held = True
            except OSError as exc:
                if exc.errno not in (errno.EWOULDBLOCK, errno.EAGAIN) or time.monotonic() >= deadline:
                    break  # a filesystem without locks saves at once
                time.sleep(0.01)
        try:
            yield
        finally:
            if held:
                fcntl.flock(handle, fcntl.LOCK_UN)


def _tree_files(path: Path, unreadable: list[OSError], glob: str | None = None, skip: str | None = None):
    """Each regular file under a directory with its `stat`, in hashing order.

    A walk that cannot continue ends with the `Unread` saying why: an
    online-only subdirectory, which is never listed, or a broken link. With
    *glob* (a pattern relative to *path*), only matching files are yielded and
    only directories a match could lie in are entered. *skip* is the real path
    of the one directory never entered: the project's own `.repro`.
    """
    visited: set[tuple[int, int]] = set()
    enter, keep = glob_filters(str(path), glob) if glob else (None, None)
    for parent, dirnames, filenames in os.walk(path, onerror=unreadable.append, followlinks=True):
        info = os.stat(parent)
        if (info.st_dev, info.st_ino) in visited:
            dirnames[:] = []
            continue
        visited.add((info.st_dev, info.st_ino))
        if skip:  # the project's `.repro`, and the staging folder a migration keeps beside it
            dirnames[:] = [d for d in dirnames if not d.startswith(layout.REPRO_DIRNAME)
                           or os.path.realpath(os.path.join(parent, d)) not in (skip, skip + ".migrating")]
        if glob:
            dirnames[:] = [d for d in dirnames if enter(parent, d)]
            filenames = [f for f in filenames if keep(parent, f)]
        dirnames.sort()
        for dirname in dirnames:
            try:
                if file_flags(os.stat(os.path.join(parent, dirname))) & SF_DATALESS:
                    yield Unread("online-only")
                    return
            except OSError:
                yield Unread("unreadable")  # a broken link
                return
        for filename in sorted(filenames):
            child = Path(parent) / filename
            try:
                child_info = child.stat()
            except OSError:
                yield Unread("unreadable")  # a broken link
                return
            if stat.S_ISREG(child_info.st_mode):
                yield child, child_info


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


def _holds_online_only(path: Path, glob: str | None = None, skip: str | None = None) -> bool:
    """Whether a directory or anything under it is online-only, from `stat` alone.

    Each directory's flag is checked before it is listed. With *glob*, only
    the files it matches and the directories they could lie in count.
    """
    try:
        if file_flags(os.stat(path)) & SF_DATALESS:
            return True
    except OSError:
        return False
    visited: set[tuple[int, int]] = set()
    enter, keep = glob_filters(str(path), glob) if glob else (None, None)
    for parent, dirnames, filenames in os.walk(path, followlinks=True):
        info = os.stat(parent)
        if (info.st_dev, info.st_ino) in visited:
            dirnames[:] = []
            continue
        visited.add((info.st_dev, info.st_ino))
        if skip:
            dirnames[:] = [d for d in dirnames if not d.startswith(layout.REPRO_DIRNAME)
                           or os.path.realpath(os.path.join(parent, d)) not in (skip, skip + ".migrating")]
        if glob:
            dirnames[:] = [d for d in dirnames if enter(parent, d)]
            filenames = [f for f in filenames if keep(parent, f)]
        for name in filenames:
            child = Path(parent) / name
            try:
                if is_online_only(child, child.stat()):
                    return True
            except OSError:
                continue
        for name in dirnames:
            try:
                if file_flags(os.stat(os.path.join(parent, name))) & SF_DATALESS:
                    return True
            except OSError:
                continue
    return False


def step_nodes(step: Step, outputs: dict[str, Node]) -> tuple[list[Node], list[Node]]:
    """(deps, products) with producer identities and sidecar existence checks."""
    deps = [outputs.get(d.resolved, (d.logical, d.resolved, None)) for d in step.deps]
    if step.kind == "check":
        stamp = stamp_ref(step.name)
        return deps, [(stamp, step.stamp or stamp, None)]
    return deps, [outputs[o.path.resolved] for o in step.outs]


def unreadable_inputs(graph: Graph, step: Step, paths: "RunnerPaths",
                      cache: "HashCache") -> list[tuple[str, str, int | None]]:
    """(node, why, size) per input the step cannot read here without a download.

    Not on disk, online-only even if cached, or unreadable; an absent file a step produces reads `missing`.
    Given a cache's `peeker`, nothing is read: it answers from metadata through the same code, cheap
    enough for every step of a status payload.
    """
    root = paths.project_root
    deps, _ = state_nodes(graph, step)
    externals = graph.external_paths
    rows = []
    for node in deps:
        path = absolute(root, node[2] or node[1])
        online, size = cache.probe(path, walk=True, glob=node_glob(node))
        value = Unread("online-only") if online else dependency_state(cache, root, node)
        if value is None:
            rows.append((node[0], "missing" if node[0] not in externals else unread_phrase(value), size))
        elif unread(value):
            rows.append((node[0], unread_phrase(value), size))
    return rows


def input_writers(graph: Graph, step: Step):
    """node -> the steps that write that input of *step*, by the graph's own edges; empty when no step does.

    A glob or a folder is written by every step the graph links it to, and a file
    under a directory out by that out's step, however either side spells the path.
    """
    outputs = graph.outputs.nodes
    dep_of = {outputs.get(dep.resolved, (dep.logical,))[0]: dep.logical for dep in step.deps}
    owner = {out.path.logical: producer.name for producer in graph.steps for out in producer.outs}
    by_dep: dict[str, set[str]] = {}
    for source, consumer, via in graph.step_edges:
        if consumer == step.name:
            by_dep.setdefault(via, set()).add(source)

    def writers(node: str) -> set[str]:
        return by_dep.get(dep_of.get(node), set()) | ({owner[node]} if node in owner else set())
    return writers


def _unavailable(graph: Graph, step: Step, paths: "RunnerPaths", peek: "HashCache") -> list[dict]:
    """Per input of *step* not on this machine: why, and the steps that write it. The dashboard's Build estimate reads it."""
    rows = unreadable_inputs(graph, step, paths, peek)
    if not rows:
        return []
    writers = input_writers(graph, step)
    return [{"node": node, "why": why, "size": size, "producers": sorted(writers(node))} for node, why, size in rows]


def state_nodes(graph: Graph, step: Step) -> tuple[list[Node], list[Node]]:
    """Lock nodes including other steps' outs read through directories or globs."""
    deps, products = step_nodes(step, graph.outputs.nodes)
    declared = {d.logical for d in step.deps}
    for dep in step.deps:
        if dep.glob:
            matches = graph.outputs.matching(dep.resolved, glob=True)
        else:
            matches = graph.outputs.below(dep.resolved)
            # Exact declarations already use the producer's portable node.
            for owner, out in graph.outputs.covering(dep.resolved):
                if owner.name != step.name and out.path.resolved != dep.resolved:
                    if out.path.logical not in declared:
                        declared.add(out.path.logical)
                        deps.append(out.node)
                    break
        for owner, out in sorted(matches, key=lambda pair: len(pair[1].path.resolved), reverse=True):
            if owner.name != step.name and out.path.logical not in declared:
                declared.add(out.path.logical)
                deps.append(out.node)
    return deps, products


def node_state(
    cache: HashCache, project_root: Path, node: Node
) -> str | Unread | None:
    """State of a node: absent when its required path is gone, else its hash or `Unread`.

    A sidecar-tracked out's `Unread` sidecar carries the out's own size.
    """
    _, hashed, must_exist = node
    if must_exist is not None and not absolute(project_root, must_exist).exists():
        return None
    value = path_state(cache, project_root, hashed, glob=node_glob(node))
    if unread(value) and value.size is not None and must_exist is not None:
        value = Unread(value.why, read_size(cache, project_root, node))
    return value


def read_size(cache: HashCache, project_root: Path, node: Node) -> int | None:
    """Size of the file a node's readers read: the out itself, never its sidecar."""
    return cache.probe(absolute(project_root, node[2] or node[1]), glob=node_glob(node))[1]


def dependency_state(cache: HashCache, project_root: Path, node: Node, recorded: str | None = None) -> str | Unread | None:
    """A saved artifact remains usable when its producer's sidecar is absent."""
    value = None if recorded and recorded.startswith('saved-input:') else node_state(cache, project_root, node)
    if value is None and node[2] is not None:
        digest = cache.path_state(absolute(project_root, node[2]), glob=False)
        if unread(digest):
            return digest
        if digest is not None:
            return f"saved-input:{digest}"
    return value


def path_state(cache: HashCache, project_root: Path, resolved: str, glob: bool | None = None) -> str | Unread | None:
    return cache.path_state(absolute(project_root, resolved), glob=glob)


def node_glob(node: Node) -> bool:
    """Whether the path a node's readers read is a glob: never a sidecar-tracked out."""
    return node[2] is None and is_glob(node[0])


def outcome(current, recorded: str | None, recorded_size: int | None = None, *, produced: bool = True) -> str:
    """One file's check: ``matches``, ``changed``, ``absent``, or ``unknown``; never a download.

    An absent file no step produces is unknown. An online-only file whose size
    differs from the recorded one is changed; any other `Unread` is unknown.
    """
    if current is None:
        return "absent" if produced else "unknown"
    if unread(current):
        if current.size is not None and recorded_size is not None and current.size != recorded_size:
            return "changed"
        return "unknown"
    return "matches" if current == recorded else "changed"


def absolute(project_root: Path, resolved: str) -> Path:
    path = Path(resolved)
    return path if path.is_absolute() else project_root / path


# ---------------------------------------------------------------------------
# Step spec — the per-step state that gives the shared task state granularity
# ---------------------------------------------------------------------------

def spec_node_id(step_name: str) -> str:
    return f"{step_name}::spec"


def spec_hashes(step: Step) -> tuple[str, str]:
    """The two halves of a step's state: what was declared, and what it resolved to.

    A `${VAR}` that only ever reaches `cmd` — a mode flag, a seed, a switched
    `${OUT}` root — moves the second half alone, so `status` can name the
    resolution rather than accusing the author of editing the declaration.
    Node *ids* stay logical; states have always tracked what the invocation
    resolved to.
    """
    declared = {
        "cmd": step.cmd_logical,
        "kind": step.kind,
        "params": {str(k): step.params[k] for k in sorted(step.params)},
        "deps": sorted(d.logical for d in step.deps),
        "outs": sorted(o.path.logical for o in step.outs),
        "sidecars": sorted(
            o.sidecar.logical for o in step.outs if o.sidecar is not None
        ),
    }
    return _payload_hash(declared), _payload_hash({"cmd_resolved": step.cmd})


def spec_hash(step: Step) -> str:
    """Both halves as one node state, declared half first, then the output cleaners when they differ from the defaults."""
    cleaners = [_payload_hash({"cleaners": step.cleaners})] if step.cleaners else []
    return ":".join([*spec_hashes(step), *cleaners])


def _payload_hash(payload: dict) -> str:
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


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


def node_sizes(cache: HashCache, project_root: Path, nodes: Iterable[Node]) -> dict[str, int]:
    """Each file node's size, of the out itself for a sidecar; a directory records none."""
    sizes = {}
    for node in nodes:
        size = read_size(cache, project_root, node)
        if size is not None:
            sizes[node[0]] = size
    return sizes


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
    from _repro_acceptance import atomic_text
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
    from _repro_acceptance import atomic_json
    atomic_json(paths.run_file(step), record)


def read_run_record(paths: RunnerPaths, step: str) -> dict:
    try:
        loaded = json.loads(paths.run_file(step).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return loaded if isinstance(loaded, dict) else {}


# ---------------------------------------------------------------------------
# Status
# ---------------------------------------------------------------------------

@dataclass
class Change:
    """One node whose recorded state no longer matches what is on disk."""

    node: str
    kind: str      # dependency | output | spec
    change: str    # changed | missing

    def to_dict(self) -> dict:
        return {"node": self.node, "kind": self.kind, "change": self.change}


@dataclass
class StepStatus:
    step: Step
    status: str = "fresh"
    reason: str = "up to date"
    changes: list[Change] = field(default_factory=list)
    duration: float | None = None
    last_run: float | None = None
    log: str | None = None
    acceptance: dict | None = None
    local_status: str | None = None
    local_reason: str | None = None
    boundary_inputs: list[dict] = field(default_factory=list)
    external_consumers: list[str] = field(default_factory=list)
    acceptance_invalid: str | None = None
    boundary_verified: list[dict] = field(default_factory=list)  # sidecar saved inputs whose bytes checked out
    running: bool = False  # a live build is executing this step now
    started_at: float | None = None
    files: list[dict] = field(default_factory=list)  # per dep and out: node, role, outcome, online_only, size
    origin: str | None = None  # a lifted step: the furthest-upstream producer whose own state is blocking
    unavailable: list[dict] = field(default_factory=list)  # per input not on this machine: node, why, producers

    def to_dict(self) -> dict:
        return {
            "name": self.step.name,
            "task": self.step.task_path,
            "kind": self.step.kind,
            "cmd": self.step.cmd_logical,
            "status": self.status,
            "reason": self.reason,
            "local_status": self.local_status or self.status,
            "local_reason": self.local_reason or self.reason,
            "origin": self.origin,
            "files": self.files,
            "unavailable": self.unavailable,
            "boundary_inputs": self.boundary_inputs,
            "external_consumers": self.external_consumers,
            "changes": [c.to_dict() for c in self.changes],
            "duration": self.duration,
            "last_run": self.last_run,
            "running": self.running,
            "started_at": self.started_at,
            "log": self.log,
            "acceptance": (
                {key: self.acceptance[key] for key in
                 ("id", "basis", "reason", "reviews")
                 if key in self.acceptance}
                if self.acceptance else None
            ),
            "deps": [d.to_dict() for d in self.step.deps],
            "outs": [o.to_dict() for o in self.step.outs],
        }


@dataclass
class StatusReport:
    project_root: Path
    graph: Graph
    entries: list[StepStatus] = field(default_factory=list)
    targets: list[str] = field(default_factory=list)
    selected: set[str] | None = None
    upstream: bool = False
    boundary_inputs: list[dict] = field(default_factory=list)

    @property
    def reported(self) -> list[StepStatus]:
        if self.selected is not None:
            return [e for e in self.entries if e.step.name in self.selected]
        return self.entries

    @property
    def external_inputs(self) -> list:
        """External inputs the assessed steps read, so the selection scopes both lists."""
        names = {e.step.name for e in self.entries}
        return [
            e
            for e in self.graph.external_inputs
            if names.intersection(e.consumers)
        ]

    @property
    def producers(self) -> list[StepStatus]:
        """Assessed steps the targets do not select themselves: their producer chain."""
        if self.selected is None:
            return []
        return [e for e in self.entries if e.step.name not in self.selected]

    def _errors(self) -> bool:
        from _repro import step_errors
        return bool(step_errors(self.graph, {e.step.name for e in self.entries})[0])

    @property
    def ok(self) -> bool:
        """Every assessed step is fresh or unverified, and no graph error touches one."""
        return not self._errors() and all(e.status in ("fresh", "unverified") for e in self.entries)

    @property
    def exit_code(self) -> int:
        """1 when a selected step's own state blocks (or a graph error); 3 when only a producer's does."""
        if self._errors() or any((e.local_status or e.status) in BLOCKING for e in self.reported):
            return 1
        return 3 if any(e.status in BLOCKING for e in self.producers) else 0

    def entry(self, name: str) -> StepStatus | None:
        for candidate in self.entries:
            if candidate.step.name == name:
                return candidate
        return None

    def to_dict(self) -> dict:
        reported, producers = self.reported, self.producers

        def counts(entries):
            summary = {name: 0 for name in STATUSES}
            for entry in entries:
                summary[entry.status] += 1
            summary["total"] = len(entries)
            return summary

        return {
            "root": str(self.project_root),
            "targets": self.targets,
            "upstream": self.upstream,
            "boundary_inputs": self.boundary_inputs,
            "ok": self.ok,
            "summary": dict(counts(reported), producers=counts(producers)),
            "steps": [e.to_dict() for e in reported],
            "producers": [e.to_dict() for e in producers],
            "external_inputs": [e.to_dict() for e in self.external_inputs],
            "findings": [f.to_dict() for f in self.graph.findings],
        }


def compute_status(
    graph: Graph,
    paths: RunnerPaths,
    *,
    targets: Iterable[str] = (),
    cache: HashCache | None = None,
    completed_locks: dict[str, LockEntry] | None = None,
    upstream: bool = False,
    scope: Iterable[str] | None = None,
    live_build: int | None = None,
) -> StatusReport:
    """Classify a selection against saved inputs, optionally including producers.

    *scope* widens what counts as in scope for saved inputs beyond the selection:
    a build checks one step at a time, but a producer anywhere in its build
    selection is never a saved input.

    *live_build* is the pid holding the mutation lock (`lock_holder`); a step
    whose in-flight run record that process wrote is executing, not interrupted.
    """
    targets = list(targets)
    names, unknown = select_steps(graph, targets, include_ancestors=upstream)
    if unknown:
        raise ReproStateError(f"no step or task matches {', '.join(unknown)}")
    needed = set(names)
    selected = set(select_steps(graph, targets)[0]) if upstream else needed
    paths.settled()  # a status read across a migration would mix two layouts
    cache = HashCache(paths.cache_file) if cache is None else cache
    lock = read_lock(paths.lock_file)
    lock.update(completed_locks or {})
    outputs = graph.outputs.nodes
    from _repro_acceptance import read_ledger
    from _repro_scope import boundary_inputs
    # A build rechecks one step at a time. Read its current review again without
    # reopening every other step's record after the initial status pass.
    ledger = read_ledger(paths) if completed_locks is None else read_ledger(paths, only=needed)
    memo: dict = {}
    report = StatusReport(
        project_root=paths.project_root, graph=graph,
        targets=targets, selected=selected, upstream=upstream,
    )

    steps = [graph.by_name[name] for name in names]
    cache.warm_paths(path for step in steps
                     for path in _compared_paths(step, lock.get(step.name), paths, outputs))
    report.boundary_inputs = boundary_inputs(graph, needed | set(scope or ()), paths, cache, lock, consumers=steps)
    by_consumer = {}
    for row in report.boundary_inputs:
        for name in row['consumers']:
            by_consumer.setdefault(name, []).append(row)
    readers = _external_consumers(graph, needed)
    # A build decides one step at a time and makes this check itself as each starts; a status payload
    # carries it for every step, from one peeker so that steps sharing an input share its scan.
    peek = cache.peeker() if completed_locks is None else None
    for step in steps:
        entry = local_status(graph, step, paths, cache, lock.get(step.name), ledger,
                             by_consumer.get(step.name, []), memo=memo, live_build=live_build)
        entry.external_consumers = sorted(readers.get(step.name, ()))
        if peek is not None:
            entry.unavailable = _unavailable(graph, step, paths, peek)
        report.entries.append(entry)
    _cascade(report)
    cache.flush()
    paths.settled()  # again: one may have started while this hashed
    return report


def _external_consumers(graph: Graph, names: set[str]) -> dict[str, set[str]]:
    """For each selected step, the steps in other tasks that read its outs."""
    readers = {}
    for src, dst, _ in graph.step_edges:
        if src in names:
            consumer = graph.by_name[dst]
            if consumer.task_path != graph.by_name[src].task_path:
                readers.setdefault(src, set()).add(f"{consumer.task_path or '.'}#{dst}")
    return readers


def local_status(graph, step, paths, cache, lock_entry, ledger, boundary, *,
                 state=None, memo=None, live_build=None) -> StepStatus:
    """One step against its saved inputs and reviewed evidence, before the upstream cascade."""
    from _repro_acceptance import apply_acceptance
    from _repro_scope import check_boundary_receipt

    entry = _classify(step, lock_entry, paths, cache, graph.outputs.nodes, graph.external_paths,
                      {} if memo is None else memo, live_build)
    check_boundary_receipt(entry, graph, paths, cache, lock_entry, boundary, ledger)
    entry.boundary_inputs = boundary or entry.boundary_inputs
    record = ledger['steps'].get(step.name)
    if record:
        apply_acceptance(entry, graph, paths, cache, lock_entry, record, state)
    entry.local_status, entry.local_reason = entry.status, entry.reason
    return entry


def _cascade(report: StatusReport) -> None:
    """Propagate the furthest upstream blocking step along each selected path."""
    by_name = {entry.step.name: entry for entry in report.entries}
    parents = report.graph.parents(by_name)
    origins = {}
    for name in _topological(by_name, parents):
        entry = by_name[name]
        blocked = next((p for p in parents[name] if by_name[p].status in BLOCKING), None)
        if blocked and entry.status in ('fresh', 'unverified'):
            entry.origin = origins.get(blocked, blocked)
            origin = by_name[entry.origin]
            entry.status, entry.reason = 'stale', f'upstream step {entry.origin!r} is {origin.local_status}'
        if entry.status in BLOCKING:
            origins[name] = origins.get(blocked, blocked) if blocked else name


def _classify(
    step: Step,
    entry: LockEntry | None,
    paths: RunnerPaths,
    cache: HashCache,
    outputs: dict[str, Node],
    externals: set[str],
    memo: dict,
    live_build: int | None = None,
) -> StepStatus:
    """The step's own state: failed, missing, stale, unverified, fresh — the first its evidence supports."""
    result = StepStatus(step=step)
    record = read_run_record(paths, step.name)
    result.duration = record.get("duration")
    result.last_run = record.get("ended_at")
    if record.get("log"):
        result.log = paths.log_ref(step.name)  # where the log is now; the record may predate a move

    outcomes: dict[str, str] = {}
    elsewhere = False
    if entry is None:
        result.status = "missing"
        result.reason = "never built"
    else:
        elsewhere = _compare(result, step, entry, paths, cache, outputs, externals, memo, outcomes)

    if record.get("outcome") in ("running", "pending"):
        if live_build and record.get("pid") == live_build:
            result.running = True
            result.started_at = record.get("started_at")
            result.reason = "building now"
        else:
            result.status = "failed"
            result.reason = "previous execution was interrupted; rerun required"

    # Restoring inputs can clear an ordinary failure. A forced failure must be
    # retried even with unchanged bytes: it invalidates the cached success. A
    # check that failed here outweighs its pass on another machine.
    if record.get("outcome") == "failed" and (
        result.status != "fresh" or record.get("forced", False) or elsewhere
    ):
        if result.status == "fresh":
            result.reason = "forced rerun required" if record.get("forced", False) else "rerun required"
        result.status = "failed"
        # Keep whatever moved since that run — a dep edited after the failure is
        # the trigger a rerun answers to, and the log is where the last one died.
        log_ref = result.log or paths.log_ref(step.name)
        result.reason = f"{result.reason}; last run failed, see {log_ref}"
    result.files = _file_rows(step, paths, cache, outputs, externals, outcomes)
    return result


def _compare(
    result: StepStatus,
    step: Step,
    entry: LockEntry,
    paths: RunnerPaths,
    cache: HashCache,
    outputs: dict[str, Node],
    externals: set[str],
    memo: dict,
    outcomes: dict[str, str],
) -> bool:
    """Set *result* from the lock entry against what is on disk now.

    Returns whether the step is a check that passed at these inputs only elsewhere.
    """
    deps, products = step_nodes(step, outputs)
    absent = [
        node[0]
        for node in products
        if node_state(cache, paths.project_root, node) is None
    ]
    unknown: list[tuple[str, str, str]] = []
    if absent:
        if step.kind == "check" and not _changed_nodes(
                step, entry, paths, cache, deps, [], externals, unknown, outcomes):
            # The stamp is machine-local; the committed lock says it passed at these inputs.
            if unknown:
                _unverified(result, unknown)
            else:
                from _repro_provenance import check_elsewhere_reason
                result.reason = check_elsewhere_reason(paths, memo, step.name, entry)
            return True
        outcomes.update(dict.fromkeys(absent, "absent"))
        result.status = "missing"
        result.reason = _plural(f"output {absent[0]} is missing", len(absent) - 1)
        result.changes = [
            Change(node=p, kind="output", change="missing") for p in absent
        ]
        return False

    changes = _changed_nodes(step, entry, paths, cache, deps, products, externals, unknown, outcomes)
    if not changes:
        if unknown:
            _unverified(result, unknown)
        return False
    result.status = "stale"
    result.changes = changes
    first = changes[0]
    if first.kind == "spec":
        head = {
            "resolved": "the resolved command changed",
            "cleaners": "the output cleaners changed",
        }.get(first.change, "the step definition changed")
    else:
        head = f"{first.kind} {first.node} {first.change}"
    result.reason = _plural(head, len(changes) - 1)
    return False


def _compared_paths(step: Step, entry: LockEntry | None, paths: RunnerPaths, outputs: dict[str, Node]) -> list[Path]:
    """The files `_compare` hashes: none for a step never built, the outs alone when one is missing."""
    if entry is None:
        return []
    deps, products = step_nodes(step, outputs)
    nodes = list(products)
    if step.kind == "check" or all(
            absolute(paths.project_root, path).exists() for node in products for path in node[1:] if path):
        nodes += [node for node in deps if node[0] in entry.depends_on]
    return [absolute(paths.project_root, node[1]) for node in nodes]


def _unverified(result: StepStatus, unknown: list[tuple[str, str, str]]) -> None:
    kind, node, why = unknown[0]
    result.status = "unverified"
    result.reason = _plural(f"{kind} {node} is {why}", len(unknown) - 1)


def unread_phrase(current) -> str:
    """Why a file is unknown: online-only, unreadable, or absent with no producer."""
    if current is None:
        return "not on disk, and no step produces it"
    return "online-only here" if current.why == "online-only" else "unreadable here"


def _changed_nodes(
    step: Step,
    entry: LockEntry,
    paths: RunnerPaths,
    cache: HashCache,
    deps: list[Node],
    products: list[Node],
    externals: set[str] = frozenset(),
    unknown: list | None = None,
    outcomes: dict | None = None,
) -> list[Change]:
    """Recorded node states that no longer match disk, in reporting order.

    Each compared file's outcome lands in *outcomes*; each unknown one, as
    (kind, node, why), in *unknown*. An absent out is the caller's to judge.
    """
    changes: list[Change] = []
    unknown = [] if unknown is None else unknown
    outcomes = {} if outcomes is None else outcomes
    spec_id = spec_node_id(step.name)
    recorded_spec = entry.depends_on.get(spec_id)
    current_spec = spec_hash(step)
    if recorded_spec != current_spec:
        # Same declared half, different resolved half: a `${VAR}` moved, not the
        # section. A lock written before the split has no declared half to match.
        declared, resolved, *_ = current_spec.split(":")
        recorded_halves = (recorded_spec or "").split(":")
        changes.append(
            Change(
                node=spec_id,
                kind="spec",
                change="cleaners" if recorded_halves[:2] == [declared, resolved]
                else "resolved" if recorded_spec is not None and recorded_halves[0] == declared
                else "changed",
            )
        )

    for node in deps:
        recorded = entry.depends_on.get(node[0])
        if recorded is None:
            if recorded_spec == current_spec:
                # A runner identity correction can change the key without a
                # declaration edit. Require the engine to record the new key.
                changes.append(Change(node=node[0], kind="dependency", change="added"))
            continue  # a newly declared dep already moved the spec hash
        current = dependency_state(cache, paths.project_root, node, recorded)
        result = outcomes[node[0]] = outcome(
            current, recorded, entry.sizes.get(node[0]), produced=node[0] not in externals)
        if result == "absent":
            changes.append(Change(node=node[0], kind="dependency", change="missing"))
        elif result == "changed":
            changes.append(Change(node=node[0], kind="dependency", change="changed"))
        elif result == "unknown":
            unknown.append(("dependency", node[0], unread_phrase(current)))

    for node in products:
        recorded = entry.produces.get(node[0])
        if recorded is None:
            continue
        current = node_state(cache, paths.project_root, node)
        result = outcomes[node[0]] = outcome(current, recorded, entry.sizes.get(node[0]))
        if result == "changed":
            changes.append(Change(node=node[0], kind="output", change="changed"))
        elif result == "unknown":
            unknown.append(("output", node[0], unread_phrase(current)))
    return changes


def _file_rows(
    step: Step,
    paths: RunnerPaths,
    cache: HashCache,
    outputs: dict[str, Node],
    externals: set[str],
    outcomes: dict[str, str],
) -> list[dict]:
    """Per dep and out: its outcome, whether it is online-only here, and its size.

    A file the classification did not compare (a never-built step's) gets its
    outcome from metadata alone: absent, unknown, or null when it is on disk.
    """
    deps, products = step_nodes(step, outputs)
    rows = []
    for role, nodes in (("dependency", deps), ("output", products)):
        for node in nodes:
            path = absolute(paths.project_root, node[2] or node[1])
            online, size = cache.probe(path, glob=node_glob(node))
            if node[2] is not None:  # a sidecar-tracked out: never walk the out itself
                online = online or cache.probe(absolute(paths.project_root, node[1]), glob=False)[0]
            result = outcomes.get(node[0])
            if result is None:
                if online:
                    result = "unknown"
                elif not os.path.lexists(path):
                    result = "unknown" if node[0] in externals else "absent"
            rows.append({"node": node[0], "role": role, "outcome": result,
                         "online_only": online, "size": size})
    return rows


def _topological(by_name: dict, upstream: dict[str, list[str]]) -> list[str]:
    """Steps in dependency order; a cycle falls back to name order."""
    ordered: list[str] = []
    seen: set[str] = set()
    visiting: set[str] = set()

    def _visit(name: str) -> None:
        if name in seen or name in visiting:
            return
        visiting.add(name)
        for parent in upstream.get(name, []):
            _visit(parent)
        visiting.discard(name)
        seen.add(name)
        ordered.append(name)

    for name in sorted(by_name):
        _visit(name)
    return ordered


def _plural(head: str, extra: int) -> str:
    if extra <= 0:
        return head
    return f"{head} (and {extra} more)"


# ---------------------------------------------------------------------------
# Target selection
# ---------------------------------------------------------------------------

def bare_step(graph: Graph, name: str) -> Step | None:
    """The active step a bare name selects; archived steps never compete for it."""
    matches = [s for s in graph.steps if s.name == name]
    if len(matches) > 1:
        forms = ", ".join(f"'{s.task_path or '.'}#{s.name}'" for s in matches)
        raise ReproStateError(f"step name {name!r} is ambiguous; select one of {forms}")
    return graph.step(name) if matches else None


def select_steps(
    graph: Graph, targets: Iterable[str], *, include_ancestors: bool = False
) -> tuple[list[str], list[str]]:
    """Resolve build targets to step names, returning (selected, unknown targets).

    A target is a task path (that task and its descendants), a qualified
    ``task#step``, or a bare step name that is unique. Ancestors are opt-in. No targets selects every active step; the CLI
    requires explicit targets.
    """
    targets = [t for t in targets if t]
    unknown: list[str] = []
    selected: set[str] = set()
    if targets:
        for target in targets:
            task_path, sep, step_name = target.partition('#')
            task_path = task_path.removeprefix('./').rstrip('/')
            if task_path == '.':
                task_path = ''
            if sep:
                step = graph.step(step_name)
                if step is not None and step.task_path == task_path:
                    selected.add(step.name)
                else:
                    unknown.append(target)
                continue
            owned = [
                s.name
                for s in graph.steps
                if not task_path or s.task_path == task_path or s.task_path.startswith(f"{task_path}/")
            ]
            task_exists = bool(owned) or not task_path or bool(
                graph.dependencies and task_path in graph.dependencies.tasks
                and task_path not in graph.dependencies.archived
            )
            if owned:
                selected.update(owned)
            elif task_exists:
                raise ReproStateError(f"task {target!r} selects no steps; no result verified")
            else:
                step = bare_step(graph, target)
                if step is not None:
                    selected.add(step.name)
                else:
                    unknown.append(target)
    else:
        selected = {s.name for s in graph.steps}

    if not include_ancestors:
        return [s.name for s in graph.steps if s.name in selected], unknown

    upstream: dict[str, list[str]] = {s.name: [] for s in graph.steps}
    for src, dst, _ in graph.step_edges:
        if dst in upstream:
            upstream[dst].append(src)
    queue = list(selected)
    while queue:
        name = queue.pop()
        for parent in upstream.get(name, []):
            if parent not in selected:
                selected.add(parent)
                queue.append(parent)
    order = {s.name: i for i, s in enumerate(graph.steps)}
    return sorted(selected, key=lambda n: order.get(n, 0)), unknown


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------

_MARKS = {
    "fresh": "✓",
    "stale": "~",
    "missing": "?",
    "failed": "✗",
    "unverified": "○",
}


def format_size(size: int | None) -> str:
    if size is None:
        return "size unknown"
    if size < 1000:
        return f"{size} B"
    value = float(size)
    for unit in ("KB", "MB", "GB", "TB"):
        value /= 1000
        if value < 1000 or unit == "TB":
            break
    return f"{value:.1f} {unit}"


def capped(lines: list[str], what: str, command: str, indent: str = "  ") -> list[str]:
    """At most `OUTPUT_CAP` lines, then one line counting the rest and naming the command that lists them."""
    shown = [indent + line for line in lines[:OUTPUT_CAP]]
    if len(lines) > OUTPUT_CAP:
        shown.append(f"{indent}… and {len(lines) - OUTPUT_CAP} more {what}; `{command}` lists them")
    return shown


def capped_join(items: list[str], command: str) -> str:
    """At most `OUTPUT_CAP` items on one line, then how many more and the command that lists them."""
    extra = len(items) - OUTPUT_CAP
    return ", ".join(items[:OUTPUT_CAP]) + (f" and {extra} more (`{command}` lists them)" if extra > 0 else "")


def unread_file_lines(rows: list[tuple], command: str, then: Iterable[str] = ()) -> list[str]:
    """Files this machine cannot read without a download, as (node, why, size[, readers]).

    Capped, each with its size; then *then*, and the download pointer once when any is online-only.
    """
    width = max((len(row[0]) for row in rows[:OUTPUT_CAP]), default=0)
    lines = []
    for node, why, size, *readers in rows:
        size_text = format_size(size) if size is not None or "online-only" in why else "-"
        lines.append(f"{node:<{width}}  {size_text:>12}  {why}"
                     + (f"  (read by {', '.join(readers[0])})" if readers and readers[0] else ""))
    out = capped(lines, "file(s)", command) + list(then)
    if any("online-only" in row[1] for row in rows):
        out.append(DOWNLOAD_NOTES)
    return out


STALE_RULE = ("decide build, accept, or leave-and-report by the stale rule "
              "(superRA:reproducibility references/rerun-or-accept.md)")


def repro_command(verb: str, targets: Iterable[str], *flags: str) -> str:
    """A `superra repro` command line for *targets*, as a capped list's count line names it."""
    return " ".join(["superra repro", verb, *(shlex.quote(t) for t in (list(targets) or ["."])), *flags])


def unverified_boundary(report: StatusReport) -> list[str]:
    """The first `unverified` producer on each path back from the selection."""
    by_name = {e.step.name: e for e in report.entries}
    parents: dict[str, list[str]] = {name: [] for name in by_name}
    for src, dst, _ in report.graph.step_edges:
        if src in by_name and dst in parents and src not in parents[dst]:
            parents[dst].append(src)
    selected = report.selected or set()
    seen: set[str] = set()
    found: list[str] = []
    stack = [name for name in by_name if name in selected]
    while stack:
        for parent in parents[stack.pop()]:
            if parent in seen:
                continue
            seen.add(parent)
            if parent not in selected and by_name[parent].status == "unverified":
                found.append(parent)
            else:
                stack.append(parent)
    order = {e.step.name: i for i, e in enumerate(report.entries)}
    return sorted(found, key=order.get)


def _status_line(entry: StepStatus, width: int, readers: bool = True) -> str:
    duration = f"  {entry.duration:.1f}s" if entry.duration else ""
    count = f"outside readers: {len(entry.external_consumers)}"
    middle = f"{count:<19}  " if readers else ""
    return f"{_MARKS[entry.status]} {entry.step.name:<{width}}  {entry.status:<10}  {middle}{entry.reason}{duration}"


def _counts(entries: list[StepStatus]) -> str:
    return ", ".join(
        f"{sum(1 for e in entries if e.status == name)} {name}"
        for name in STATUSES
        if any(e.status == name for e in entries)
    )


def format_status(report: StatusReport) -> str:
    entries = report.reported
    if not entries:
        return "No steps registered; no result verified."
    command = repro_command("status", report.targets, *([] if report.upstream else ["--only"]), "--json")
    width = max(len(e.step.name) for e in entries)
    lines = [_status_line(entry, width) for entry in sorted(entries, key=lambda e: e.step.name)]
    lines.append("")
    if {s.name for s in report.graph.steps} <= {e.step.name for e in entries}:
        scope = "for every registered step"
    else:
        scope = f"for {', '.join(report.targets)}" + ("" if report.upstream else " (--only)")
    lines.append(f"{len(entries)} step(s) {scope}: {_counts(entries)}")

    producers = report.producers
    if producers:
        lines.append(f"{len(producers)} producer(s) behind them: {_counts(producers)}")
        # Where staleness starts first, then the steps it lifts.
        blocking = sorted((e for e in producers if e.status in BLOCKING),
                          key=lambda e: (e.local_status or e.status) not in BLOCKING)
        if blocking:
            pwidth = max(len(e.step.name) for e in blocking[:OUTPUT_CAP])
            lines.extend(capped([_status_line(e, pwidth, readers=False) for e in blocking],
                                "producer(s) not fresh", command))
        unverified = [e for e in producers if e.status == "unverified"]
        if unverified:
            sizes = {row["node"]: row["size"] for e in unverified for row in e.files if row["online_only"]}
            known = [size for size in sizes.values() if size is not None]
            unsized = len(sizes) - len(known)
            if not known:
                size = f"{unsized} online-only file(s) of unknown size here"
            else:
                size = f"{format_size(sum(known))} online-only here" + (
                    f" plus {unsized} file(s) of unknown size" if unsized else "")
            lines.append(f"{_MARKS['unverified']} {len(unverified)} producer(s) unverified, {size}; "
                         f"tracing stops at {capped_join(unverified_boundary(report), command)}")

    files: dict[str, tuple] = {}
    for entry in report.entries:
        if entry.status != "unverified":
            continue
        for row in entry.files:
            if row["outcome"] == "unknown" and (row["online_only"] or row["size"] is not None):
                files.setdefault(row["node"], (row["node"], "online-only here" if row["online_only"]
                                               else "unreadable here", row["size"]))
    if files:
        lines.append(f"Files this machine cannot check ({len(files)}):")
        lines.extend(unread_file_lines(list(files.values()), command))
    if report.boundary_inputs:
        lines.append(f"Saved inputs from outside the selection ({len(report.boundary_inputs)}), "
                     "used as they sit on disk:")
        lines.extend(capped([f"{item['logical']} — {item['producer']}: {item['provenance']}"
                             for item in report.boundary_inputs], "saved input(s)", command))
    missing = [e for e in report.external_inputs if not e.exists]
    if missing:
        lines.append("")
        lines.append("Missing external inputs:")
        lines.extend(capped([e.path.logical for e in missing], "missing input(s)", command))
    errors = [f for f in report.graph.findings if f.severity == "error"]
    if errors:
        lines.append("")
        lines.append(f"{len(errors)} graph error(s); run `superra task check`.")
    stale = {e.step.name for e in entries if e.status != "fresh"}
    pointed = [t for t in (report.targets or ["."]) if stale & set(select_steps(report.graph, [t])[0])]
    if pointed:
        lines.append(f"Not fresh — before building, {STALE_RULE}:")
        lines.append(f"  cost `{repro_command('build', pointed[:OUTPUT_CAP], '--dry-run')}`; cause "
                     + capped_join([f"`superra repro explain {shlex.quote(t)}`" for t in pointed], command))
    return "\n".join(lines)


def _stamp(value: float | None) -> str:
    if not value:
        return "unknown time"
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(value))


_MERMAID_ID_RE = re.compile(r"[^a-zA-Z0-9_-]")


def render_dag(graph: Graph, *, mermaid: bool = False) -> str:
    steps = graph.steps
    edges = graph.step_edges
    if not mermaid:
        if not steps:
            return "No steps registered."
        lines = [
            f"{s.name}  ({s.task_path or '(root)'})"
            for s in sorted(steps, key=lambda s: s.name)
        ]
        lines.append("")
        if edges:
            lines.extend(f"{src} --> {dst}   [{via}]" for src, dst, via in edges)
        else:
            lines.append("(no step edges)")
        return "\n".join(lines)

    if not steps:
        return "graph LR\n    %% no steps"
    lines = ["graph LR"]
    for step in steps:
        node = _MERMAID_ID_RE.sub("_", step.name)
        style = ":::check" if step.kind == "check" else ""
        lines.append(f'    {node}["{step.name}"]{style}')
    for src, dst, via in edges:
        label = via.rsplit("/", 1)[-1]
        lines.append(f"    {_MERMAID_ID_RE.sub('_', src)} -->|{label}| {_MERMAID_ID_RE.sub('_', dst)}")
    lines.append("")
    lines.append("    classDef check fill:#bbdefb,stroke:#1976d2,color:#0d47a1")
    return "\n".join(lines)


__all__ = [
    "BLOCKING",
    "Change",
    "HashCache",
    "LOCK_FILENAME",
    "LockEntry",
    "ReproStateError",
    "RunnerPaths",
    "STATE_DIRNAME",
    "STATUSES",
    "absolute",
    "adopt_root_state",
    "StatusReport",
    "StepStatus",
    "TOML_AVAILABLE",
    "Unread",
    "compute_status",
    "state_nodes",
    "ensure_state_dir",
    "local_status",
    "capped",
    "capped_join",
    "format_size",
    "format_status",
    "is_online_only",
    "path_online_only",
    "node_sizes",
    "node_state",
    "outcome",
    "glob_filters",
    "glob_split",
    "node_glob",
    "path_state",
    "lock_entry",
    "prune_lock",
    "read_lock",
    "read_lock_document",
    "write_lock_entry",
    "read_run_record",
    "render_dag",
    "runner_paths",
    "select_steps",
    "spec_hash",
    "spec_node_id",
    "step_nodes",
    "stamp_ref",
    "unread",
    "unreadable_inputs",
    "input_writers",
    "unread_phrase",
    "write_run_record",
]
