"""One state word per result: the dashboard and `superra repro status` name the same one."""
import json
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from _repro_render import display_reason, display_state, state_counts, state_mark
from dashboard_fixtures import _extract_js_defs

NODE = shutil.which("node")
CHANGE = [{"kind": "output", "change": "missing", "node": "out.csv"}]
REVIEW = {"id": "a", "basis": "review", "reason": "Label edit", "reviews": 1}

# status, local_status, extra fields, the word for a step, the word for a check
CASES = [
    ("fresh", "fresh", {}, "fresh", "passed"),
    ("fresh", None, {}, "fresh", "passed"),
    ("fresh", "fresh", {"acceptance": REVIEW}, "accepted", "accepted"),
    ("stale", "stale", {}, "stale", "stale"),
    ("stale", "fresh", {}, "affected", "affected"),
    ("stale", "fresh", {"acceptance": REVIEW}, "affected", "affected"),
    ("stale", "unverified", {}, "affected", "affected"),
    ("unverified", "unverified", {}, "unverified", "unverified"),
    ("unverified", "unverified", {"acceptance": REVIEW}, "unverified", "unverified"),
    ("failed", "failed", {}, "failed", "failed"),
    ("missing", "missing", {"changes": CHANGE}, "missing", "missing"),
    ("missing", "missing", {}, "never run", "never run"),
    # The step's own trouble wins, whatever its producers say.
    ("stale", "failed", {}, "failed", "failed"),
    ("stale", "missing", {"changes": CHANGE}, "missing", "missing"),
    ("failed", "stale", {}, "stale", "stale"),
    ("fresh", "fresh", {"running": True}, "running", "running"),
    ("failed", "failed", {"running": True}, "running", "running"),
    # A status this version does not know never looks settled.
    ("quarantined", "quarantined", {}, "unknown", "unknown"),
    ("fresh", "quarantined", {}, "unknown", "unknown"),
    ("quarantined", "fresh", {"acceptance": REVIEW}, "unknown", "unknown"),
]


def entry(status, local, extra, kind="build", **more):
    fields = {"running": False, "changes": [], "acceptance": None, "origin": "up", "reason": "why", "local_reason": "x is online-only",
              **extra, **more}
    return SimpleNamespace(status=status, local_status=local, step=SimpleNamespace(kind=kind), unsure=False, **fields)


@pytest.mark.parametrize("status,local,extra,step,check", CASES)
def test_the_command_line_word(status, local, extra, step, check):
    assert display_state(entry(status, local, extra)) == step
    assert display_state(entry(status, local, extra, "check")) == check
    assert state_mark(entry(status, local, extra)) and state_mark(entry(status, local, extra, "check"))


def test_an_affected_step_says_when_its_own_files_cannot_be_checked():
    assert display_reason(entry("stale", "fresh", {})) == "by up"
    assert display_reason(entry("stale", "unverified", {})) == "by up; not verified here: x is online-only"


def test_counts_lead_with_what_to_fix():
    entries = [entry("stale", "fresh", {}), entry("stale", "stale", {}), entry("failed", "failed", {}, "check"),
               entry("failed", "failed", {}, "check"), entry("stale", "fresh", {}, "check")]
    assert state_counts(entries) == "2 checks failed, 1 stale, 2 affected"


@pytest.mark.skipif(not NODE, reason="Node required")
def test_the_dashboard_word_matches():
    names = ["reproDisplayState", "reproStateWord"]
    cases = [({"status": s, **({"local_status": l} if l else {}), **extra}, step, check) for s, l, extra, step, check in CASES]
    source = _extract_js_defs(names) + f"""
const assert=require('node:assert/strict');
for (const [entry, step, check] of {json.dumps(cases)}) {{
  assert.equal(reproStateWord(reproDisplayState(entry, false)), step, JSON.stringify(entry));
  assert.equal(reproStateWord(reproDisplayState(entry, true)), check, JSON.stringify(entry));
}}
assert.equal(reproDisplayState(undefined), 'unknown');"""
    result = subprocess.run([NODE, "-e", source], text=True, capture_output=True, timeout=20)
    assert result.returncode == 0, result.stderr
