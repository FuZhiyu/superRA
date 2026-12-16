"""Small, JSON-safe previews shared by the dashboard and its reader processes."""

import csv
import errno
import io
import json
import mmap
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager, suppress
from itertools import islice
from pathlib import Path

ROWS = 50
COLUMNS = 24
CELL_CHARS = 160
CSV_BYTES = 256 * 1024
BINARY_BYTES = 64 << 20
VM_HEADROOM = 192 << 20
RESPONSE_BYTES = 1 << 20
READER_SECONDS = 45
READER_RSS_KIB = 384 * 1024
READERS = dict.fromkeys((".parquet", ".arrow", ".feather", ".arrows"), "arrow")
READERS[".dta"] = "stata"
EXTENSIONS = {".csv", *READERS}
_reader_slot = threading.Lock()


class PreviewError(Exception):
    """A preview failure safe to show in the dashboard."""


class PreviewLimit(PreviewError):
    """A read limit that can leave a usable partial preview."""


def decode_memory_limit():
    return PreviewLimit(f"This file exceeds the {VM_HEADROOM >> 20} MiB preview decode memory budget.")


def cell(value):
    if value is None:
        return None
    text = str(value)
    return text if len(text) <= CELL_CHARS else text[:CELL_CHARS - 1] + "…"


def preview(names, types, rows, *, source=None):
    result = {
        "columns": [cell(name) for name in names[:COLUMNS]],
        "types": [cell(dtype) for dtype in types[:COLUMNS]],
        "column_count": len(names),
        "rows": [],
    }
    try:
        for row in islice(rows, ROWS):
            result["rows"].append([cell(value) for value in row[:COLUMNS]])
    except Exception as exc:
        limit = source.preview_limit(exc) if source is not None else None
        if limit is None:
            raise
        result["limit_reason"] = str(limit)
    return result


def _csv_type(values):
    kinds = set()
    for value in values:
        if value == "":
            continue
        if value.lower() in ("true", "false"):
            kinds.add("boolean")
        elif re.fullmatch(r"[+-]?(?:0|[1-9][0-9]*)", value):
            kinds.add("integer")
        elif re.fullmatch(r"[+-]?(?:[0-9]+\.[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?|[+-]?[0-9]+[eE][+-]?[0-9]+", value):
            kinds.add("number")
        else:
            return "text"
    if len(kinds) < 2:
        return next(iter(kinds), "unknown")
    return "number" if kinds == {"integer", "number"} else "text"


def read_csv(source):
    with open(source, "rb") as stream:
        return _csv_preview(stream.read(CSV_BYTES + 1))


def _csv_preview(head):
    truncated = len(head) > CSV_BYTES
    if truncated:
        end = max(head.rfind(b"\n", 0, CSV_BYTES), head.rfind(b"\r", 0, CSV_BYTES)) + 1
        head = head[:end]
    csv.field_size_limit(max(csv.field_size_limit(), CSV_BYTES))
    reader = csv.reader(io.StringIO(head.decode("utf-8-sig", errors="replace"), newline=""), strict=True)
    try:
        names = next(reader, None)
    except csv.Error as exc:
        raise PreviewError("The CSV header cannot be read within the preview limit.") from exc
    if truncated and names is None:
        raise PreviewError("The CSV header exceeds the preview read limit.")
    names = names or []
    rows = []
    try:
        for row in islice(reader, ROWS):
            rows.append(row[:COLUMNS])
    except csv.Error as exc:
        if not truncated or str(exc) != "unexpected end of data":
            raise PreviewError("The CSV contains a malformed record.") from exc
    types = [_csv_type(r[i] for r in rows if i < len(r)) for i in range(min(COLUMNS, len(names)))]
    return {**preview(names, types, rows), "inferred_types": True,
            "input_limited": truncated and len(rows) < ROWS}


def packed_preview(raw, extension):
    """Preview the exact bytes in an export without reopening the project file."""
    if extension == ".csv":
        return _csv_preview(raw[:CSV_BYTES + 1])
    # Native decoders run in a separate process and require a path.
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / ("sample" + extension)
        path.write_bytes(raw)
        return read_binary(path, extension)


def read_binary(path, extension, cancelled=None):
    uv = shutil.which("uv")
    if uv is None:
        raise PreviewError("Install uv to preview this file format.")
    if not _reader_slot.acquire(blocking=False):
        raise PreviewError("Another data preview is loading. Try again in a moment.")
    try:
        script = Path(__file__).with_name(f"data_preview_{READERS[extension]}.py")
        command = [uv, "run", "--locked", "--no-build", "--script", str(script), str(path), extension]
        env = {**os.environ, "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1",
               "ARROW_DEFAULT_MEMORY_POOL": "system", "MallocNanoZone": "0"}
        with subprocess.Popen(command, cwd=script.parent, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                              env=env, start_new_session=True) as process:
            try:
                return _read_until_limit(process, cancelled)
            finally:
                if process.poll() is None:
                    with suppress(ProcessLookupError):
                        os.killpg(process.pid, signal.SIGKILL)
    finally:
        _reader_slot.release()


def _read_until_limit(process, cancelled=None):
    deadline = time.monotonic() + READER_SECONDS
    while time.monotonic() < deadline:
        if cancelled is not None and cancelled.is_set():
            raise PreviewError("Preview cancelled.")
        try:
            output, _ = process.communicate(timeout=0.1 if cancelled is not None else 0.2)
        except subprocess.TimeoutExpired:
            if _group_rss_kib(process.pid) > READER_RSS_KIB:
                raise PreviewError("This file exceeds the preview memory budget.")
        else:
            if process.returncode == 0:
                result = json.loads(output)
                if "error" in result:
                    raise PreviewError(result["error"])
                return result
            if process.returncode in (-signal.SIGXCPU, 128 + signal.SIGXCPU):
                raise PreviewError("This file exceeds the four-second preview CPU budget.")
            raise PreviewError("Could not preview this file. Check the file and the reader's dependencies.")
    raise PreviewError("The preview timed out. Try again or open the file directly.")


def _group_rss_kib(group_id):
    try:
        entries = subprocess.check_output(["ps", "-axo", "pgid=,rss="], text=True, timeout=1)
    except (OSError, subprocess.SubprocessError) as exc:
        raise PreviewError("The host could not monitor preview memory use.") from exc
    return sum(int(rss) for pgid, rss in (line.split() for line in entries.splitlines())
               if int(pgid) == group_id)


def limit_decode_memory():
    """Cap new virtual mappings and verify enforcement before native parsing."""
    import resource

    unavailable = "This host could not enforce the preview memory budget."
    try:
        soft, hard = resource.getrlimit(resource.RLIMIT_AS)
        if sys.platform == "darwin":
            # XNU rejects any limit below the existing map, which includes the shared cache.
            low, high = 0, (1 << 52) if soft == resource.RLIM_INFINITY else soft
            while high - low > 1 << 16:
                middle = (low + high) // 2
                try:
                    resource.setrlimit(resource.RLIMIT_AS, (middle, hard))
                except (OSError, ValueError):
                    low = middle
                else:
                    high = middle
            baseline = high
        elif sys.platform.startswith("linux"):
            pages = int(Path("/proc/self/statm").read_text().split()[0])
            baseline = pages * os.sysconf("SC_PAGE_SIZE")
        else:
            raise PreviewError(unavailable)
        limit = baseline + VM_HEADROOM
        if soft != resource.RLIM_INFINITY:
            limit = min(limit, soft)
        resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
        try:
            probe = mmap.mmap(-1, VM_HEADROOM + (1 << 20), flags=mmap.MAP_PRIVATE | mmap.MAP_ANONYMOUS, prot=0)
        except OSError as exc:
            if exc.errno == errno.ENOMEM:
                return
            raise
        probe.close()
    except (OSError, ValueError) as exc:
        raise PreviewError(unavailable) from exc
    raise PreviewError(unavailable)


class LimitedInput:
    """Seekable decoder input with a cumulative byte budget, including repeated reads."""

    def __init__(self, stream):
        self.stream = stream
        self.remaining = BINARY_BYTES
        self.exhausted = False

    @property
    def closed(self):
        return self.stream.closed

    def readable(self):
        return True

    def seek(self, *args):
        return self.stream.seek(*args)

    def tell(self):
        return self.stream.tell()

    def input_limit(self):
        return PreviewLimit(f"This file exceeds the {BINARY_BYTES >> 20} MiB preview input budget.")

    def preview_limit(self, exc):
        if isinstance(exc, PreviewLimit):
            return exc
        # Native readers can translate an input-budget exception into a format error.
        if self.exhausted:
            return self.input_limit()
        if isinstance(exc, MemoryError):
            return decode_memory_limit()
        return None

    def read(self, size=-1):
        if size < 0:
            size = max(0, os.fstat(self.stream.fileno()).st_size - self.tell())
        if size > self.remaining:
            self.exhausted = True
            raise self.input_limit()
        chunk = self.stream.read(size)
        self.remaining -= len(chunk)
        return chunk


@contextmanager
def decoder_input(path):
    with open(path, "rb") as stream:
        source = LimitedInput(stream)
        try:
            yield source
        except Exception as exc:
            limit = source.preview_limit(exc)
            if limit is not None and limit is not exc:
                raise limit from exc
            raise


def preview_json(result):
    output = json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(output) > RESPONSE_BYTES:
        raise PreviewError("This table exceeds the 1 MiB preview response budget.")
    return output


def run_reader(read):
    import resource

    resource.setrlimit(resource.RLIMIT_CPU, (4, 5))
    try:
        result = read(sys.argv[1], sys.argv[2])
        output = preview_json(result)
    except MemoryError:
        output = preview_json({"error": str(decode_memory_limit())})
    except PreviewError as exc:
        output = preview_json({"error": str(exc)})
    except Exception:
        raise SystemExit("Could not read a sample from this file.") from None
    sys.stdout.buffer.write(output)
