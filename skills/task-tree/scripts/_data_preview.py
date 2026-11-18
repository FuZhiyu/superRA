"""Small, JSON-safe previews shared by the dashboard and its reader processes."""

import csv
import io
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from contextlib import suppress
from itertools import islice
from pathlib import Path

ROWS = 50
COLUMNS = 24
CELL_CHARS = 160
CSV_BYTES = 256 * 1024
READER_SECONDS = 45
READER_RSS_KIB = 384 * 1024
READERS = dict.fromkeys((".parquet", ".arrow", ".feather", ".arrows"), "arrow")
READERS[".dta"] = "stata"
EXTENSIONS = {".csv", *READERS}
_reader_slot = threading.Lock()


class PreviewError(Exception):
    """A preview failure safe to show in the dashboard."""


def cell(value):
    if value is None:
        return None
    if isinstance(value, bytes):
        return f"<{len(value)} bytes>"
    if isinstance(value, (dict, list, tuple)):
        return f"<{len(value)} items>"
    text = str(value)
    return text if len(text) <= CELL_CHARS else text[:CELL_CHARS - 1] + "…"


def preview(names, rows):
    return {
        "columns": [cell(name) for name in names[:COLUMNS]],
        "column_count": len(names),
        "rows": [[cell(value) for value in row[:COLUMNS]] for row in islice(rows, ROWS)],
    }


def read_csv(source):
    with open(source, "rb") as stream:
        head = stream.read(CSV_BYTES + 1)
    truncated = len(head) > CSV_BYTES
    head = head[:CSV_BYTES]
    if truncated:
        head = head[:head.rfind(b"\n") + 1]
    reader = csv.reader(io.StringIO(head.decode("utf-8-sig", errors="replace"), newline=""), strict=True)
    try:
        names = next(reader, [])
    except csv.Error as exc:
        raise PreviewError("The CSV header cannot be read within the preview limit.") from exc
    if truncated and not names:
        raise PreviewError("The CSV header exceeds the preview read limit.")
    rows = []
    try:
        for row in islice(reader, ROWS):
            rows.append(row)
    except csv.Error as exc:
        # The byte budget can cut a quoted multiline field in half.
        if not truncated or str(exc) != "unexpected end of data":
            raise PreviewError("The CSV contains a malformed or oversized record.") from exc
    return preview(names, rows)


def read_binary(path):
    uv = shutil.which("uv")
    if uv is None:
        raise PreviewError("Install uv to preview this file format.")
    if not _reader_slot.acquire(blocking=False):
        raise PreviewError("Another data preview is loading. Try again in a moment.")
    try:
        script = Path(__file__).with_name(f"data_preview_{READERS[path.suffix.lower()]}.py")
        command = [uv, "run", "--locked", "--no-build", "--script", str(script), str(path)]
        env = {**os.environ, "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1"}
        with subprocess.Popen(command, cwd=script.parent, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                              env=env, start_new_session=True) as process:
            try:
                return _read_until_limit(process)
            finally:
                if process.poll() is None:
                    with suppress(ProcessLookupError):
                        os.killpg(process.pid, signal.SIGKILL)
    finally:
        _reader_slot.release()


def _read_until_limit(process):
    deadline = time.monotonic() + READER_SECONDS
    while time.monotonic() < deadline:
        try:
            output, _ = process.communicate(timeout=0.2)
        except subprocess.TimeoutExpired:
            if _group_rss_kib(process.pid) > READER_RSS_KIB:
                raise PreviewError("This file exceeds the preview memory budget.")
        else:
            if process.returncode == 0:
                return json.loads(output)
            raise PreviewError("Could not preview this file. Check the file and the reader's dependencies.")
    raise PreviewError("The preview timed out. Try again or open the file directly.")


def _group_rss_kib(group_id):
    try:
        entries = subprocess.check_output(["ps", "-axo", "pgid=,rss="], text=True, timeout=1)
    except (OSError, subprocess.SubprocessError) as exc:
        raise PreviewError("The host could not monitor preview memory use.") from exc
    return sum(int(rss) for pgid, rss in (line.split() for line in entries.splitlines())
               if int(pgid) == group_id)


def run_reader(read):
    import resource

    resource.setrlimit(resource.RLIMIT_CPU, (4, 4))
    try:
        result = read(sys.argv[1])
    except Exception:
        raise SystemExit("Could not read a sample from this file.") from None
    print(json.dumps(result, ensure_ascii=False))
