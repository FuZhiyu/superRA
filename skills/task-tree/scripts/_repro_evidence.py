"""File hashes, node identities and comparisons shared by status and review."""
from __future__ import annotations

import errno
import hashlib
import json
import os
import stat
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import _online_only
import _repro_layout as layout
from _online_only import SF_DATALESS
from _repro import Graph, Node, Step, glob_filters, glob_split, is_glob
from _repro_layout import absolute
from _repro_store import LockEntry, ReproStateError, RunnerPaths, atomic_text, spec_node_id, stamp_ref

# Step states, for counting and display. A step takes the first state its own
# evidence supports: failed, missing, stale, unverified, fresh. The cascade then
# lifts a `fresh` or `unverified` step whose producer is stale, missing, or failed.
STATUSES = ("fresh", "stale", "missing", "failed", "unverified")
BLOCKING = ("stale", "missing", "failed")


@dataclass(frozen=True)
class Unread:
    """An existing file or directory this machine cannot hash without downloading it.

    *why* is ``online-only`` or ``unreadable`` (a read failed); `HashCache.known`
    adds ``not-read``. *size* is the file's size, known only for an
    `SF_DATALESS` file; a legacy placeholder's zero size and a directory carry none.
    """

    why: str
    size: int | None = None


def unread(value) -> bool:
    return isinstance(value, Unread)


HASH_THREADS_ENV = "SUPERRA_HASH_THREADS"
MAX_HASH_THREADS = 8
PARALLEL_BYTES = 16 << 20  # below this much uncached content, a thread pool costs more than it saves
_MISS = object()
_PEEK = "not-read"  # a readable file a view of a `HashCache` did not read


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
        self._peek: str | Unread | None = None  # a view's answer for a file it would have to read
        self._peeked: dict[tuple, object] = {}  # a view's answers, by (path, glob)
        self._held: list[str] = []  # files whose saved hash a view takes, whatever is on disk
        self.unsure = 0  # answers of a `known` view that miss a file's content
        # superRA's own records and state, which every build rewrites, are never part of a dependency.
        self._own = None if path is None else _own_records(path.parent)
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
        if info.st_size == 0 and _online_only.has_placeholder_xattr(path):
            return Unread("online-only")  # never an empty file's hash
        cached = self._entries.get(str(path))
        if cached and (cached[0] == info.st_size and cached[1] == info.st_mtime_ns
                       or any(str(path) == held or str(path).startswith(held + os.sep) for held in self._held)):
            return cached[2]
        if _online_only.file_flags(info) & SF_DATALESS:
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
            return self._peek if os.access(path, os.R_OK) else Unread("unreadable")
        return self._store(path, info, self._digest(path)) if value is _MISS else value

    def derived(self, path: Path, by: object, part: str, make):
        """What *make* finds in a file's text, kept as the entry's *part* while the file's size and time and *by* stay the same.

        *by* is the version of *make*. None for a file that is absent or cannot be read here, and when *make* gives
        None, which is not kept. An entry that is no mapping, as another version may write, counts as none.
        """
        try:
            info = path.stat()
            kept = self._known(path, info)
            if not stat.S_ISREG(info.st_mode) or unread(kept):
                return None
            if not isinstance(kept, dict) or kept.get("by") != by:
                kept = {"by": by}
            if part not in kept:
                found = make(path.read_bytes().decode("utf-8", "replace").replace("\r\n", "\n"))
                if found is None:
                    return None
                kept = self._store(path, info, {**kept, part: found})
            return kept[part]
        except OSError:
            return None

    def peeker(self) -> "HashCache":
        """A view that answers what hashing would find without reading a byte, and stores nothing.

        A file whose hash is not cached answers a placeholder when it may be read. Every other
        answer (absent, online-only, unreadable, a broken link in a folder or a glob) comes from
        the code that hashes, so it cannot disagree with a build.
        """
        return self._view(_PEEK)

    def known(self, held: Iterable[Path] = ()) -> "HashCache":
        """A view that reads no file: one whose hash nothing has saved is `Unread`, and counted in `unsure`.

        *held* files and folders, which a running step may be writing, count as they last were.
        """
        view = self._view(Unread(_PEEK))
        view._held = [str(path) for path in held]
        return view

    def _view(self, answer: str | Unread) -> "HashCache":
        view = HashCache()
        view._entries = self._entries
        view._own = self._own
        view._peek = answer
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
            if _online_only.file_flags(os.stat(path)) & SF_DATALESS:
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
            online = online or _online_only.is_online_only(child, child_info)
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
        self.unsure += self._peeked[key] == Unread(_PEEK)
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
            if _online_only.file_flags(info) & SF_DATALESS:
                return True, None
            if walk and str(path) not in self._online:
                self._online[str(path)] = _holds_online_only(path, skip=self._own)
            return self._online.get(str(path), False), None
        if not stat.S_ISREG(info.st_mode):
            return False, None
        if _online_only.file_flags(info) & SF_DATALESS:
            return True, info.st_size
        if info.st_size == 0 and _online_only.has_placeholder_xattr(path):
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
                        dataless = _online_only.file_flags(info) & SF_DATALESS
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


def _own_records(state: Path) -> str:
    """The real path of the project's `.repro`, from its state folder: `<task root>/.repro/local` or
    `<project>/.superra-repro`. A branch switch can leave a `.repro` beside root-level records.
    """
    in_tree = state.name == layout.LOCAL_DIRNAME and state.parent.name == layout.REPRO_DIRNAME
    return os.path.realpath(state.parent if in_tree else layout.repro_home(state.parent))


def declared_paths(graph: Graph) -> set[tuple[str, bool]]:
    """Every declared input, script and output, with whether it is a glob; an output's sidecar too."""
    return {(ref.resolved, ref.glob) for step in graph.steps
            for ref in (*step.deps, *(ref for out in step.outs for ref in (out.path, out.sidecar) if ref))}


def stamps(declared: Iterable[tuple[str, bool]], paths: "RunnerPaths") -> dict[tuple[str, bool], object]:
    """Size and modification time of each path, or of every file in a folder or a glob; None when absent.

    Opens no file and never lists an online-only folder, so it downloads nothing.
    """
    skip = _own_records(paths.state_dir)

    def stamp(name: str, glob: bool):
        path = absolute(paths.project_root, name)
        try:
            base, pattern = glob and glob_split(path) or (path, None)
            info = os.stat(base)
            if not stat.S_ISDIR(info.st_mode):
                return info.st_size, info.st_mtime_ns
            if _online_only.file_flags(info) & SF_DATALESS:
                return "online-only"
            return hash(tuple(found.why if unread(found) else (str(found[0]), found[1].st_size, found[1].st_mtime_ns)
                              for found in _tree_files(base, [], pattern, skip)))
        except OSError:
            return None
    return {key: stamp(*key) for key in declared}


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
                if _online_only.file_flags(os.stat(os.path.join(parent, dirname))) & SF_DATALESS:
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


def _holds_online_only(path: Path, glob: str | None = None, skip: str | None = None) -> bool:
    """Whether a directory or anything under it is online-only, from `stat` alone.

    Each directory's flag is checked before it is listed. With *glob*, only
    the files it matches and the directories they could lie in count.
    """
    try:
        if _online_only.file_flags(os.stat(path)) & SF_DATALESS:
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
                if _online_only.is_online_only(child, child.stat()):
                    return True
            except OSError:
                continue
        for name in dirnames:
            try:
                if _online_only.file_flags(os.stat(os.path.join(parent, name))) & SF_DATALESS:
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


def node_sizes(cache: HashCache, project_root: Path, nodes: Iterable[Node]) -> dict[str, int]:
    """Each file node's size, of the out itself for a sidecar; a directory records none."""
    sizes = {}
    for node in nodes:
        size = read_size(cache, project_root, node)
        if size is not None:
            sizes[node[0]] = size
    return sizes


@dataclass
class Change:
    """One node whose recorded state no longer matches what is on disk."""

    node: str
    kind: str      # dependency | output | spec
    change: str    # changed | missing

    def to_dict(self) -> dict:
        return {"node": self.node, "kind": self.kind, "change": self.change}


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
