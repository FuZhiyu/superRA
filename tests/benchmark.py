#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = [
#     "playwright",
# ]
#
# [tool.uv]
# exclude-newer = "2026-10-10T00:00:00Z"
# ///
"""Time superRA's commands, task hook and dashboard on generated projects.

    uv run --locked --script tests/benchmark.py            # 100, 300 and 1,000 tasks
    uv run --locked --script tests/benchmark.py 300 --no-browser

Commands and the hook report CPU seconds, which other work on the machine
distorts less than elapsed time. Dashboard rows report elapsed milliseconds.
Every row is the best of several runs. Browser rows need Chromium, which
sandboxes usually block. To compare two versions, run each checkout's copy.
"""
import argparse
import json
import os
import re
import resource
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SCRIPTS = REPO / "skills/task-tree/scripts"
ENV = {**os.environ, "SUPERRA_DASHBOARD_LOCAL": "1", "CLAUDE_PLUGIN_ROOT": str(REPO)}
PROSE = "Merge monthly holdings with fund characteristics and report every dropped row. " * 6
RUNS = 5
HELPERS = 60


def write_task(directory: Path, title: str, details: str = "") -> None:
    directory.mkdir(parents=True, exist_ok=True)
    body = f"## Objective\n\n{PROSE}\n" + (f"\n## Details\n\n{details}\n\n## Results\n\n{PROSE}\n" if details else "")
    (directory / "task.md").write_text(
        f'---\ntitle: "{title}"\nstatus: approved\ndepends_on: []\n---\n\n{body}')


def make_project(project: Path, leaves: int) -> str:
    """Leaves in groups of 10, 5 groups to a stream, one chained step per leaf. Returns the first leaf.

    Every script loads the same `HELPERS` files, one through the other. One step in 10 does not list them.
    """
    tree = project / "superRA"
    write_task(tree, "Benchmark")
    for name in ("code/shared", "data"):
        (project / name).mkdir(parents=True)
    for n in range(HELPERS):
        (project / f"code/shared/h{n}.py").write_text(f"from shared import h{n + 1}\n" if n + 1 < HELPERS else "x = 1\n")
    paths = []
    for i in range(leaves):
        stream, group = f"{i // 50 + 1:02d}-stream", f"{i // 10 % 5 + 1:02d}-group"
        if i % 50 == 0:
            write_task(tree / stream, stream)
        if i % 10 == 0:
            write_task(tree / stream / group, group)
        (project / f"code/s{i}.py").write_text(f"import json\n\nfrom shared import h0\n\nprint({i})\n")
        (project / f"data/o{i}.csv").write_text(f"a,b\n{i},1\n")
        source = i - 1 if i % 10 else i - 10  # the previous leaf, or the previous group's first
        deps = [f"code/s{i}.py"] + (["code/shared/*.py"] if i % 10 else []) + ([f"data/o{source}.csv"] if source >= 0 else [])
        fence = f"```repro\nname: step-{i}\ncmd: python3 code/s{i}.py\ndeps: [{', '.join(deps)}]\nouts: [data/o{i}.csv]\n```"
        paths.append(f"{stream}/{group}/{i % 10 + 1:02d}-task")
        write_task(tree / paths[-1], f"Task {i}", fence)
    subprocess.run(["git", "init", "-q"], cwd=project, check=True)
    subprocess.run([*CLI, "repro", "accept", ".", "--reason", "benchmark"], cwd=project, env=ENV, check=True,
                   capture_output=True)
    return paths[0]


CLI = ["uv", "run", "--script", str(SCRIPTS / "cli.py")]


def cpu_seconds(command, cwd, payload=None, before=lambda run: None) -> float:
    def used():
        usage = resource.getrusage(resource.RUSAGE_CHILDREN)
        return usage.ru_utime + usage.ru_stime

    best = float("inf")
    for run in range(RUNS + 1):  # the first call warms caches and is not counted
        before(run)
        start = used()
        done = subprocess.run(command, cwd=cwd, env=ENV, input=payload, capture_output=True, text=True)
        if done.returncode and "check" not in command:  # which exits 1 for its warnings
            sys.exit(f"{' '.join(command)} exited {done.returncode}:\n{done.stderr[-2000:]}")
        if run:
            best = min(best, used() - start)
    return best


def command_rows(project: Path, leaf: str) -> dict[str, str]:
    rows = {f"{' '.join(args)} (CPU s)": f"{cpu_seconds([*CLI, *args], project):.2f}" for args in (
        ["task", "tree"], ["task", "read", leaf], ["task", "frontier"], ["task", "check"], ["repro", "status", "."])}
    task = project / "superRA" / leaf / "task.md"
    original = task.read_text()

    def event(tool, **tool_input):
        return json.dumps({"hook_event_name": "PostToolUse", "session_id": "benchmark", "cwd": str(project),
                           "tool_name": tool, "tool_input": tool_input, "tool_response": {}})

    hook = ["sh", str(REPO / "hooks/run-hook.cmd"), "task-hook"]
    message = json.dumps({"hook_event_name": "UserPromptSubmit", "session_id": "benchmark", "cwd": str(project)})
    rows["hook, user message (CPU s)"] = f"{cpu_seconds(hook, project, message):.2f}"
    rows["hook, shell command (CPU s)"] = f"{cpu_seconds(hook, project, event('Bash', command='ls')):.2f}"
    rows["hook, task.md edit (CPU s)"] = "{:.2f}".format(cpu_seconds(
        hook, project, event("Edit", file_path=str(task)), lambda run: task.write_text(f"{original}\nEdit {run}\n")))
    task.write_text(original)
    helper = project / f"code/shared/h{HELPERS // 2}.py"
    code = helper.read_text()
    rows["hook, helper edit (CPU s)"] = "{:.2f}".format(cpu_seconds(
        hook, project, event("Edit", file_path=str(helper)), lambda run: helper.write_text(f"{code}y = {run}\n")))
    helper.write_text(code)
    return rows


def fetch_ms(url: str) -> float:
    start = time.perf_counter()
    urllib.request.urlopen(url, timeout=60).read()
    return (time.perf_counter() - start) * 1000


def dashboard_rows(project: Path, leaf: str, browser: bool) -> dict[str, str]:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    base, log = f"http://127.0.0.1:{port}", project / "server.log"
    with log.open("w") as out:
        server = subprocess.Popen(
            ["uv", "run", "--locked", "--script", str(SCRIPTS / "plan_dashboard.py"), "serve", "--root",
             str(project / "superRA"), "--foreground", "--local", "--no-open", "--port", str(port)],
            cwd=project, env=ENV, stdout=out, stderr=out)
    try:
        deadline = time.monotonic() + 60
        while True:
            try:
                fetch_ms(base + "/healthz")
                break
            except OSError:
                if server.poll() is not None or time.monotonic() > deadline:
                    sys.exit(f"The dashboard did not start:\n{log.read_text()[-2000:]}")
                time.sleep(.05)
        rows = {f"GET {route} (ms)": f"{min(fetch_ms(base + route) for _ in range(RUNS)):.0f}"
                for route in ("/", "/api/repro/graph", "/api/repro/status")}
        return {**rows, **(browser_rows(base, project, leaf) if browser else {})}
    finally:
        server.terminate()
        server.wait(15)


def browser_rows(base: str, project: Path, leaf: str) -> dict[str, str]:
    from playwright.sync_api import sync_playwright

    ready = "() => document.querySelector('#nav-tree .task-row') && document.querySelector('#active-node [data-section]')"
    task = project / "superRA" / leaf / "task.md"
    original = task.read_text()
    with sync_playwright() as pw:
        chromium = pw.chromium.launch()
        loads = []
        for _ in range(RUNS):
            page = chromium.new_context().new_page()
            page.route(re.compile("fonts.googleapis.com"), lambda route: route.abort())
            page.goto(f"{base}/#/{leaf}", wait_until="commit")
            page.wait_for_function(ready)
            loads.append(page.evaluate("performance.now()"))
        page.wait_for_timeout(1000)
        start = time.perf_counter()
        page.click("#btn-reproduction")
        page.wait_for_selector("#view-reproduction [data-node-id]")
        graph = (time.perf_counter() - start) * 1000
        page.click("#btn-workspace")
        page.wait_for_timeout(1000)
        saves = []
        for run in range(RUNS):
            start = time.perf_counter()
            task.write_text(original.replace("## Results\n", f"## Results\n\nsaved-{run}\n"))
            page.wait_for_function(
                f"() => document.querySelector('#active-node').textContent.includes('saved-{run}')", polling=10)
            saves.append((time.perf_counter() - start) * 1000)
            page.wait_for_timeout(700)
        chromium.close()
    task.write_text(original)
    return {"page load to readable task (ms)": f"{min(loads):.0f}", "open the graph (ms)": f"{graph:.0f}",
            "file save to page update (ms)": f"{min(saves):.0f}"}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("tasks", nargs="*", type=int, default=[100, 300, 1000], help="leaf tasks per project")
    parser.add_argument("--no-browser", action="store_true", help="skip the rows that need Chromium")
    args = parser.parse_args()
    columns = []
    for count in args.tasks:
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory).resolve() / "project"
            leaf = make_project(project, count)
            columns.append({**command_rows(project, leaf), **dashboard_rows(project, leaf, not args.no_browser)})
    print(f"Load average {os.getloadavg()[0]:.0f} on {os.cpu_count()} cores\n")
    print("| Measure | " + " | ".join(f"{count:,} tasks" for count in args.tasks) + " |")
    print("|---|" + "---:|" * len(columns))
    for name in columns[0]:
        print(f"| {name} | " + " | ".join(column[name] for column in columns) + " |")


if __name__ == "__main__":
    main()
