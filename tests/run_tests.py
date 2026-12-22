#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = [
#     "pytest",
#     "pyyaml",
#     "fastapi",
#     "jinja2",
#     "uvicorn[standard]",
#     "watchfiles",
#     "httpx",
#     "playwright",
# ]
#
# [tool.uv]
# exclude-newer = "2026-10-10T00:00:00Z"
# ///
"""Run pytest with the locked development dependencies.

    uv run --script tests/run_tests.py skills/task-tree/scripts

Arguments pass through to pytest. Browser tests skip unless the locked
playwright's Chromium is installed and can start, which agent sandboxes
usually prevent. Every run ends with the reasons tests skipped;
``--strict-skips`` fails the run on any skip that is not opt-in by design.
"""

import os
import sys
from collections import Counter

import pytest

# Screenshot captures run only when an environment variable names their directory.
OPT_IN_SKIPS = ("names no directory",)


class SkipReport:
    """Say what did not run, so a run without a browser never looks complete."""

    def __init__(self):
        self.reasons = Counter()

    def pytest_addoption(self, parser):
        parser.addoption("--strict-skips", action="store_true", help="fail if a test skips unexpectedly")

    def _record(self, report):
        if report.skipped and not hasattr(report, "wasxfail"):
            reason = report.longrepr[2] if isinstance(report.longrepr, tuple) else str(report.longrepr)
            if not any(known in reason for known in OPT_IN_SKIPS):
                self.reasons[reason.removeprefix("Skipped: ").splitlines()[0][:160]] += 1

    pytest_runtest_logreport = pytest_collectreport = _record

    def pytest_sessionfinish(self, session):
        if self.reasons and session.config.getoption("strict_skips") and not session.exitstatus:
            session.exitstatus = pytest.ExitCode.TESTS_FAILED

    def pytest_terminal_summary(self, terminalreporter):
        if self.reasons:
            terminalreporter.section(f"{sum(self.reasons.values())} tests did not run")
            for reason, count in self.reasons.most_common():
                terminalreporter.line(f"{count:>5}  {reason}")


if __name__ == "__main__":
    sys.path.insert(0, os.getcwd())
    raise SystemExit(pytest.main(sys.argv[1:], plugins=[SkipReport()]))
