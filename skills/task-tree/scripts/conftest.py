"""Shared test helpers and fixtures for the task-tree script test suite.

All loose test_*.py files in this directory pick up module-level helpers and
fixtures defined here automatically via pytest's conftest discovery.

Convention: new tests go into a loose scripts/test_*.py file (not the
scripts/tests/ subpackage); the subpackage exists for historical reasons and
is collected too, but the canonical home for new tests is the scripts/ level.
"""

from __future__ import annotations

import os
import struct
import sys
import zlib
from pathlib import Path

import pytest

# Test fixtures must never publish a project on the developer's real tailnet.
os.environ["SUPERRA_DASHBOARD_LOCAL"] = "1"
SCRIPTS_DIR = Path(__file__).parent

# An element's text as a reader reads it: each reference chip as its name,
# without its marker or change tag, and whitespace collapsed.
REF_TEXT = r"""el => { const c = el.cloneNode(true); c.querySelectorAll('.ref').forEach(r => r.replaceWith(r.querySelector('.ref-name').textContent));
  return c.textContent.replace(/\s+/g, ' ').trim(); }"""
sys.path.insert(0, str(SCRIPTS_DIR))


# ---------------------------------------------------------------------------
# Hash-cache fixtures
# ---------------------------------------------------------------------------


class _Reads(list):
    """Paths in the order their content was read; `workers` holds those read off the calling thread."""

    def __init__(self):
        super().__init__()
        self.workers = []

    def clear(self):
        super().clear()
        self.workers.clear()


@pytest.fixture
def reads(monkeypatch):
    """Every file whose content any `HashCache` reads."""
    import threading

    from _repro_evidence import HashCache

    seen, digest, caller = _Reads(), HashCache._digest, threading.current_thread()

    def recording(self, path, *stop):
        seen.append(str(path))
        if threading.current_thread() is not caller:
            seen.workers.append(str(path))
        return digest(self, path, *stop)

    monkeypatch.setattr(HashCache, '_digest', recording)
    return seen


@pytest.fixture
def threaded(monkeypatch):
    """Hash every batch of two or more uncached files on threads, whatever its size."""
    import _repro_evidence

    monkeypatch.setattr(_repro_evidence, 'PARALLEL_BYTES', 0)
    monkeypatch.setenv(_repro_evidence.HASH_THREADS_ENV, '4')


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------


def _write_task_md(path: Path, title: str, status: str, **kwargs):
    """Write a task.md file (unified status format).

    kwargs: depends_on, objective, results, reproduction (a ``## Reproduction``
    YAML block body, fenced automatically).
    For legacy test scenarios, review_status and integration_status can be
    passed to produce old-format files.
    """
    depends_on = kwargs.get("depends_on", [])
    objective = kwargs.get("objective", "")
    results = kwargs.get("results", "")
    reproduction = kwargs.get("reproduction", "")

    if depends_on:
        deps_yaml = "\n" + "".join(f"  - {d}\n" for d in depends_on)
    else:
        deps_yaml = " []"

    body = f"## Objective\n\n{objective}\n"
    if results:
        body += f"\n## Results\n\n{results}\n"
    if reproduction:
        body += f"\n## Reproduction\n\n```yaml\n{reproduction.strip()}\n```\n"

    # Build frontmatter — include legacy fields only if explicitly passed
    fm_lines = [f'title: "{title}"', f"status: {status}"]
    if "review_status" in kwargs:
        fm_lines.append(f"review_status: {kwargs['review_status']}")
    if "integration_status" in kwargs:
        fm_lines.append(f"integration_status: {kwargs['integration_status']}")
    fm_lines.append(f"depends_on:{deps_yaml}")

    content = "---\n" + "\n".join(fm_lines) + "\n---\n\n" + body
    path.write_text(content, encoding="utf-8")


def _write_tiny_png(path: Path) -> bytes:
    """Write a minimal valid 2x2 PNG (no PIL dependency) and return its bytes."""

    def _chunk(typ: bytes, data: bytes) -> bytes:
        body = typ + data
        return (
            struct.pack(">I", len(data))
            + body
            + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)
        )

    ihdr = struct.pack(">IIBBBBB", 2, 2, 8, 2, 0, 0, 0)
    raw = (b"\x00" + b"\xff\x00\x00" * 2) * 2
    png = (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", zlib.compress(raw))
        + _chunk(b"IEND", b"")
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(png)
    return png


def _serve_tree(tmp_path: Path) -> Path:
    """Build a minimal task tree under tmp_path/superRA and return its task root."""
    task_root = tmp_path / "superRA"
    task_root.mkdir()
    a = task_root / "01-a"
    a.mkdir()
    _write_task_md(a / "task.md", "A", "not-started", objective="A obj.")
    return task_root


def _launch_state():
    """The dashboard's state for the worktree it was launched in."""
    import _dashboard_state

    return _dashboard_state._worktree_cache[_dashboard_state._launch_wt_id]


# ---------------------------------------------------------------------------
# Shared fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def tree_with_branches(tmp_path):
    """Create a task tree with branch tasks (non-leaf) and leaf tasks."""
    root = tmp_path / "superRA"
    root.mkdir()

    _write_task_md(root / "task.md", "Branch Project", "not-started",
                   objective="Branch project overview.")

    parent = root / "01-data-prep"
    parent.mkdir()
    _write_task_md(parent / "task.md", "Data Preparation", "not-started",
                   objective="Prepare all datasets.")

    child1 = parent / "01-load"
    child1.mkdir()
    _write_task_md(child1 / "task.md", "Load Data", "approved",
                   objective="Read parquet files.")

    child2 = parent / "02-merge"
    child2.mkdir()
    _write_task_md(child2 / "task.md", "Merge Data", "not-started",
                   depends_on=["01-load"],
                   objective="Left join datasets.")

    est = root / "02-estimation"
    est.mkdir()
    _write_task_md(est / "task.md", "Estimation", "not-started",
                   depends_on=["01-data-prep"],
                   objective="Run model.")

    return root


@pytest.fixture
def forest_root(tmp_path):
    """A rootless forest: a superRA/ dir with no umbrella task.md, holding two
    independent top-level trees, each with descendants."""
    root = tmp_path / "superRA"
    root.mkdir()

    # Tree A: 01-alpha with a child and grandchild.
    a = root / "01-alpha"
    a.mkdir()
    _write_task_md(a / "task.md", "Alpha", "in-progress", objective="Alpha root.")
    a1 = a / "01-model"
    a1.mkdir()
    _write_task_md(a1 / "task.md", "Alpha Model", "not-started", objective="Model.")
    a1a = a1 / "01-derive"
    a1a.mkdir()
    _write_task_md(a1a / "task.md", "Derive", "not-started", objective="Derive it.")

    # Tree B: 02-beta with a child.
    b = root / "02-beta"
    b.mkdir()
    _write_task_md(b / "task.md", "Beta", "not-started", objective="Beta root.")
    b1 = b / "01-data"
    b1.mkdir()
    _write_task_md(b1 / "task.md", "Beta Data", "not-started", objective="Data.")

    return root
