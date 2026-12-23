"""Browser and Serve lifecycle tests against a disposable HTTPS proxy."""
from __future__ import annotations

import base64
import hashlib
import http.client
import io
import json
import os
import shlex
import shutil
import socket
import ssl
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

import httpx
import pytest

import dashboard_auth
import _dashboard_launch
import plan_dashboard as pd
from conftest import _write_task_md
import dashboard_remote as remote


def _write_tiny_pdf(path: Path) -> bytes:
    """Write a valid one-page PDF with a blue center."""
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>",
               b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
               b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 100] /Contents 4 0 R >>"]
    drawing = b"0 0 1 rg 20 20 160 60 re f"
    objects.append(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(drawing), drawing))
    raw, offsets = bytearray(b"%PDF-1.4\n"), []
    for index, body in enumerate(objects, 1):
        offsets.append(len(raw))
        raw += b"%d 0 obj\n%s\nendobj\n" % (index, body)
    xref = len(raw)
    raw += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    raw += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    raw += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)
    return bytes(raw)


def _port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture
def https_dashboard(tmp_path, monkeypatch):
    if not shutil.which("openssl"):
        pytest.skip("HTTPS browser fixture requires openssl")
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", os.environ.get("PLAYWRIGHT_BROWSERS_PATH",
        str(Path.home() / ("Library/Caches/ms-playwright" if sys.platform == "darwin" else ".cache/ms-playwright"))))
    monkeypatch.setenv("HOME", str(tmp_path))

    user = tmp_path / ".config/superra/config.yaml"
    user.parent.mkdir(parents=True)
    user.write_text("reproduction:\n  vars:\n    UNUSED: unused-private-default\n")
    repo = tmp_path / "project"
    repo.mkdir()
    root = repo / "superRA"
    task = root / "01-a"
    task.mkdir(parents=True)
    (repo / "build.py").write_text("from pathlib import Path\nPath('built.txt').write_text('built through HTTPS')\n")
    _write_task_md(task / "task.md", "HTTPS task", "not-started", objective="Browser proxy fixture.",
                   results='[Estimate](attachments/preview.pdf "embed")\n\n![Chart](../../chart.svg)', reproduction=f"""steps:
  - name: browser-build
    cmd: {shlex.quote(sys.executable)} build.py
    deps: [build.py]
    outs: [built.txt]
""")
    attachments = task / "attachments"
    attachments.mkdir()
    (attachments / "download.txt").write_text("private download")
    _write_tiny_pdf(attachments / "preview.pdf")
    (attachments / "index.html").write_text("<h1>Private interactive page</h1>")
    def git(*args):
        subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)
    git("init", "-q")
    git("add", "superRA", "build.py")
    git("-c", "user.name=Dashboard Test", "-c", "user.email=test@example.invalid", "commit", "-qm", "test fixture")
    worktree = tmp_path / "other-worktree"
    git("worktree", "add", "-qb", "other", str(worktree))
    (worktree / "chart.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" width="125" height="24"/>')
    backend = _port()
    paths = []
    reject_origin = threading.Event()
    target = tmp_path / "target"
    class Proxy(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"
        def do_GET(self):
            self.forward()
        def do_POST(self):
            self.forward()
        def do_PATCH(self):
            self.forward()
        def do_DELETE(self):
            self.forward()
        def forward(self):
            paths.append(self.path)
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            connection = http.client.HTTPConnection("127.0.0.1", int(target.read_text()), timeout=30)
            try:
                headers = dict(self.headers)
                headers["Tailscale-User-Login"] = "fixture-owner"
                if self.path == "/auth/pair" and reject_origin.is_set():
                    headers = {k: v for k, v in headers.items() if k.lower() != "origin"}
                    headers["Origin"] = "null"
                connection.request(self.command, self.path, body=body, headers=headers)
                response = connection.getresponse()
                self.send_response(response.status)
                for key, value in response.getheaders():
                    if key.lower() not in ("connection", "transfer-encoding", "server", "date"):
                        self.send_header(key, value)
                self.end_headers()
                while chunk := response.read1(65536):
                    self.wfile.write(chunk)
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, TimeoutError, http.client.HTTPException):
                pass
            finally:
                connection.close()
        def log_message(self, *args):
            pass
    class Server(ThreadingHTTPServer):
        request_queue_size = 128  # a page opens more connections at once than the default 5
    server = Server(("127.0.0.1", 0), Proxy)
    certificate, key = tmp_path / "cert.pem", tmp_path / "key.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                    "-keyout", str(key), "-out", str(certificate), "-subj", "/CN=localhost"],
                   check=True, capture_output=True)
    public_key = subprocess.run(["openssl", "x509", "-in", str(certificate), "-pubkey", "-noout"],
                                check=True, capture_output=True).stdout
    der_key = subprocess.run(["openssl", "pkey", "-pubin", "-outform", "der"], input=public_key,
                             check=True, capture_output=True).stdout
    certificate_pin = base64.b64encode(hashlib.sha256(der_key).digest()).decode()
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(certificate, key)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    origin = f"https://localhost:{server.server_port}"

    # Replace only the external Serve CLI. The real launcher starts both listeners.
    program = """
import os, sys
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0, sys.argv.pop(1))
import _dashboard_launch
import plan_dashboard as pd
import dashboard_tailscale as ts
os.environ.pop("SUPERRA_DASHBOARD_LOCAL", None)
origin = sys.argv.pop(1)
target = Path(sys.argv.pop(1))
ts.discover = lambda _: SimpleNamespace(owner="fixture-owner", node_id="node", origin=origin)
def start(candidate, listener):
    target.write_text(str(listener.getsockname()[1]))
    return SimpleNamespace(healthy=lambda:True, alive=lambda:True, close=lambda:target.unlink(missing_ok=True))
ts.start = start
pd.main()
"""
    repo_id = _dashboard_launch._repo_id(str(repo / ".git"), root)
    process = subprocess.Popen([sys.executable, "-c", program, str(Path(pd.__file__).resolve().parent),
                                origin, str(target), "dashboard", "--foreground", "--root", str(root),
                                "--port", str(backend), "--keep-alive", "--no-open"], cwd=repo,
                               stdin=subprocess.DEVNULL)
    try:
        descriptor = remote.descriptor(repo_id, process.pid)
        deadline = time.monotonic() + 15
        while not descriptor.exists():
            assert process.poll() is None and time.monotonic() < deadline
            time.sleep(.1)
        record = json.loads(descriptor.read_text())
        grants = dashboard_auth.Grants(repo_id=record["scope"], **{k: record[k] for k in ("origin", "owner", "node_id", "run_id")})
        yield dict(origin=origin, backend=backend, grants=grants, paths=paths, worktree=worktree,
                   reject_origin=reject_origin,
                   certificate_pin=certificate_pin, descriptor=descriptor, target=target)
    finally:
        process.terminate()
        process.wait(timeout=15)
        server.shutdown()
        server.server_close()


def test_local_and_remote_are_separate(https_dashboard):
    f = https_dashboard
    local = "http://127.0.0.1:" + str(f["backend"])
    with httpx.Client(trust_env=False, verify=False) as client:
        assert client.get(local).status_code == 200
        assert client.get(local, headers={"Tailscale-User-Login":"fixture-owner"}).status_code == 403
        assert client.get(f["origin"] + "/api/worktrees").status_code == 401
        assert client.get(f["origin"] + "/healthz").status_code == 403
        grants = f["grants"]
        headers = {"Authorization": "Bearer " + grants.redeem(grants.pair())}
        request = lambda path: client.get(f["origin"] + path, headers=headers)
        assert request("/api/worktrees").status_code == 200
        assert "config" not in request("/api/repro/graph").json()
        export = request("/export")
        assert export.status_code == 200 and "unused-private-default" not in export.text
        tree = f["worktree"]
        (tree / "superRA/config.yaml").write_text("dashboard:\n  tailscale: off\n")
        assert tree.name not in request("/api/worktrees").text
        assert request("/?wt=" + tree.name).status_code == 403
        assert request("/export?wt=" + tree.name).status_code == 403
        assert request("/").status_code == 200
        # Both config files are live. A project override can re-enable a user default.
        user = Path.home() / ".config/superra/config.yaml"
        user.write_text("dashboard:\n  tailscale: off\n")
        deadline = time.monotonic() + 8
        while f["target"].exists():
            assert time.monotonic() < deadline
            time.sleep(.1)
        root = tree.parent / "project/superRA"
        (root / "config.yaml").write_text("dashboard:\n  tailscale: auto\n")
        deadline = time.monotonic() + 8
        while not f["target"].exists():
            assert time.monotonic() < deadline
            time.sleep(.1)
        assert request("/").status_code == 200
        call = subprocess.run([sys.executable, str(Path(pd.__file__).resolve()), "dashboard",
                               "pair", "--port", str(f["backend"])], cwd=root.parent, capture_output=True)
        assert call.returncode and b"private interactive terminal" in call.stderr
        f["descriptor"].with_suffix(".local").touch()
        deadline = time.monotonic() + 8
        while f["target"].exists():
            assert time.monotonic() < deadline
            time.sleep(.1)
        assert client.get(local).status_code == 200


def _launch_link(fixture, monkeypatch, *, interactive=True, new=False, route="", stdin=True, hint=False, link=False):
    # Keep disposable pairing links in memory, including on assertion failures.
    repo_id, pid = fixture["descriptor"].stem.split("-")
    target = _dashboard_launch._dashboard_url(8080, fixture["worktree"] / "superRA", route=route)
    with monkeypatch.context() as ctx:
        ctx.delenv("SUPERRA_DASHBOARD_LOCAL", raising=False)
        output = io.StringIO()
        ctx.setattr(sys, "stdout", output)
        ctx.setattr(sys, "stdin", io.StringIO())
        ctx.setattr(sys.stdin, "isatty", lambda: stdin)
        ctx.setattr(output, "isatty", lambda: interactive)
        assert remote.announce(repo_id, int(pid), target, new=new, link=link) == 0
    heading, _, destination = (lines := output.getvalue().splitlines())[0].partition(": ")
    assert heading == ("Tailscale" if link or (interactive and stdin) else "Tailscale (paired browsers only)")
    return (destination, lines[1]) if hint else destination


def test_requested_link_needs_no_terminal(https_dashboard, monkeypatch):
    fixture = https_dashboard
    grants, route = fixture["grants"], "#/01-a"
    advice = "For a one-use link, run superra dashboard --no-open --link --route '#/01-a' where the output stays private."
    plain, hint = _launch_link(fixture, monkeypatch, interactive=False, stdin=False, route=route, hint=True)
    assert "#pair=" not in plain and hint == advice
    link = _launch_link(fixture, monkeypatch, interactive=False, stdin=False, route=route, link=True)
    token = parse_qs(urlsplit(link).fragment)["pair"][0]
    assert link.startswith(fixture["origin"] + "/auth/link?wt=")
    assert token not in fixture["descriptor"].read_text()

    # The real launcher with piped output, as an agent harness runs it.
    root = fixture["worktree"].parent / "project/superRA"
    env = {key: value for key, value in os.environ.items() if key != "SUPERRA_DASHBOARD_LOCAL"}

    def launch(*extra):
        call = subprocess.run([sys.executable, str(Path(pd.__file__).resolve()), "dashboard", "--root", str(root),
                               "--port", str(fixture["backend"]), "--no-open", "--route", route, *extra],
                              cwd=root.parent, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, timeout=60)
        assert call.returncode == 0, call.stderr
        return call.stdout.splitlines()

    piped = launch()
    assert advice in piped and not any("#pair=" in line for line in piped)
    requested = [line.partition(": ")[2] for line in launch("--link") if line.startswith("Tailscale: ")]
    issued = len(requested) == 1 and parse_qs(urlsplit(requested[0]).fragment)["pair"][0]
    assert issued
    superseded = grants.redeem(token) is None
    assert superseded
    assert grants.redeem(issued) and grants.redeem(issued) is None


def test_paired_phone_switches_worktrees(https_dashboard, monkeypatch):
    from playwright.sync_api import sync_playwright
    fixture = https_dashboard
    link = _launch_link(fixture, monkeypatch, new=True)
    with sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch(
                args=["--ignore-certificate-errors-spki-list=" + fixture["certificate_pin"]])
        except Exception as exc:
            if "Executable doesn't exist" in str(exc):
                pytest.skip("Playwright browser unavailable")
            raise
        page = browser.new_context(ignore_https_errors=True, viewport={"width": 390, "height": 844},
                                   has_touch=True, is_mobile=True).new_page()
        page.set_default_timeout(10000)
        page.goto(link)
        page.locator("#logout").wait_for(state="attached")  # the pairing page is gone
        shown, select = page.locator("#header-worktree"), page.locator("#worktree-select")
        page.wait_for_function("document.getElementById('header-worktree')?.textContent.includes('other')")
        assert shown.is_visible() and select.is_hidden()
        box = shown.bounding_box()  # the menu button lies over the name
        page.touchscreen.tap(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        select.select_option("")
        page.wait_for_function("!document.getElementById('header-worktree').textContent.includes('other')")
        assert "wt=" not in page.url and select.is_hidden()
        page.locator('#nav-tree .task-node[data-path="01-a"]').wait_for(state="attached")
        browser.close()


def test_browser_https_full_access_reconnect_and_revocation(https_dashboard, monkeypatch):
    from playwright.sync_api import sync_playwright
    fixture = https_dashboard
    origin = fixture["origin"]
    first = _launch_link(fixture, monkeypatch, new=True)
    route = "#/01-a?attachment=attachments%2Fdownload.txt"
    link = _launch_link(fixture, monkeypatch, route=route)
    token = parse_qs(urlsplit(link).fragment)["pair"][0]
    assert fixture["grants"].redeem(first.split("#pair=")[1]) is None
    wt = fixture["worktree"].name
    query = "?wt=" + quote(wt, safe="")
    assert _launch_link(fixture, monkeypatch, interactive=False) == origin + "/" + query
    assert _launch_link(fixture, monkeypatch, stdin=False, route=route, hint=True) == (origin + "/" + query + route, f"For a one-use link, run superra dashboard --no-open --link --route '{route}' where the output stays private.")
    assert token not in fixture["descriptor"].read_text()
    with sync_playwright() as playwright:
        kind = os.environ.get("SUPERRA_HTTPS_BROWSER", "chromium")
        options = {"headless": True}
        if kind == "chromium":
            options["args"] = ["--ignore-certificate-errors-spki-list=" + fixture["certificate_pin"]]
        if executable := os.environ.get("SUPERRA_BROWSER_EXECUTABLE"):
            options["executable_path"] = executable
        try:
            browser = getattr(playwright, kind).launch(**options)
        except Exception as exc:
            if "Executable doesn't exist" in str(exc) and not os.environ.get("SUPERRA_HTTPS_BROWSER"):
                pytest.skip("Playwright browser unavailable")
            raise
        context = browser.new_context(ignore_https_errors=True, viewport={"width": 390, "height": 844})
        page = context.new_page()
        page.set_default_timeout(10000)
        try:
            for path in ("/api/worktrees", "/files/build.py", "/events", "/export"):
                assert context.request.get(origin + path).status == 401
            # A rejected Origin must leave the same link usable and explain the refusal.
            fixture["reject_origin"].set()
            page.goto(link)
            page.get_by_text("could not verify the request", exact=False).wait_for()
            assert not fixture["grants"].browsers()
            fixture["reject_origin"].clear()
            if kind == "chromium":
                # Model WebKit's null Origin for non-CORS writes under no-referrer.
                context.service_workers[0].evaluate("""() => {
                    const forward = self.fetch.bind(self);
                    self.fetch = (req, init) => {
                        const request = new Request(req, init);
                        if (!['GET', 'HEAD'].includes(request.method) && request.mode !== 'cors')
                            return Promise.resolve(new Response(null, {status:403}));
                        return forward(request);
                    };
                }""")
            page.goto(link)
            page.locator("#logout").wait_for(state="attached")
            assert "#pair=" not in page.url and "/auth/link" not in page.url
            assert fixture["grants"].redeem(token) is None
            page.locator("#active-node .attachment-active-body pre").wait_for()
            assert page.url == origin + "/" + query + route
            assert "private download" in page.inner_text("#active-node")
            before = fixture["grants"].browsers()
            again = _launch_link(fixture, monkeypatch, route="#/01-a")
            page.goto(again)
            page.locator("#logout").wait_for(state="attached")
            assert fixture["grants"].browsers() == before
            assert fixture["grants"].redeem(parse_qs(urlsplit(again).fragment)["pair"][0]) is None
            page.locator('#active-node .active-node-body[data-path="01-a"]').wait_for()
            assert page.url == origin + "/" + query + "#/01-a"
            assert not context.cookies()
            page.reload()
            page.locator("#logout").wait_for(state="attached")
            # The router initializes after the authenticated sidebar request.
            page.locator('#nav-tree .task-node[data-path="01-a"]').wait_for(state="attached")
            assert "wt=" + wt in page.url
            assert page.evaluate("fetch('/api/worktrees').then(r=>r.status)") == 200
            with page.expect_download() as download:
                page.evaluate("""url => {const a=document.createElement('a');a.href=url;document.body.append(a);a.click();a.remove();}""",
                    origin + "/api/artifact" + query + "&task=01-a&path=attachments/download.txt&download=true")
            assert Path(download.value.path()).read_text() == "private download"
            page.evaluate("setActive('01-a')")
            inline = page.locator("#active-node inline-pdf canvas")
            inline.wait_for()
            assert inline.evaluate("""c => Array.from(c.getContext('2d').getImageData(
                c.width / 2, c.height / 2, 1, 1).data)""") == [0, 0, 255, 255]
            assert page.locator("inline-pdf .pdf-pages").count() == 0
            # The paired browser uses its authenticated stream for file updates.
            chart = "document.querySelector('#active-node img[alt=Chart]')"
            page.wait_for_function(f"{chart}?.naturalWidth === 125 && {chart}._embedVersion")
            canvas_before = inline.element_handle()
            figure = fixture["worktree"] / "chart.svg"
            figure.write_text(figure.read_text().replace('125', '180'))
            page.wait_for_function(f"{chart}.naturalWidth === 180")
            assert canvas_before.evaluate("canvas => canvas.isConnected")
            # A successful PDF response can still leave a broken native frame.
            with page.expect_response(lambda response: "/api/artifact" in response.url
                                      and "preview.pdf" in response.url) as preview:
                page.evaluate("setActive('01-a', 'attachments/preview.pdf')")
                canvas = page.locator(".artifact-pdf-preview canvas")
                canvas.wait_for()
            assert preview.value.status == 200
            assert preview.value.headers["content-type"] == "application/pdf"
            assert preview.value.headers["x-frame-options"] == "SAMEORIGIN"
            assert canvas.evaluate("""c => Array.from(c.getContext('2d').getImageData(
                c.width / 2, c.height / 2, 1, 1).data)""") == [0, 0, 255, 255]
            assert page.locator(".artifact-pdf-preview iframe, .pdf-pages").count() == 0

            html = page.evaluate("""query=>fetch('/api/artifact-frame'+query+'&task=01-a&path=attachments/index.html')
                .then(async r=>[r.status,r.headers.get('content-security-policy'),await r.text()])""",query)
            assert html[0] == 200 and "sandbox" in html[1] and "allow-same-origin" not in html[1]
            assert "Private interactive page" in html[2]
            page.evaluate("setActive('01-a', 'attachments/index.html')")
            page.frame_locator("iframe.artifact-html-frame").get_by_text("Private interactive page").wait_for()
            assert page.evaluate("""query => fetch('/api/task/01-a/comment'+query,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({body:'HTTPS browser comment'})}).then(r=>r.status)""", query) == 200
            assert "HTTPS browser comment" in page.evaluate("q=>fetch('/api/task/01-a/comments'+q).then(r=>r.text())", query)
            assert page.evaluate("""async q => {
                const url = '/api/task/01-a/comment';
                const [item] = await (await fetch(url+'s'+q)).json();
                const update = await fetch(url+'/'+item.id+q, {method:'PATCH',
                    headers:{'Content-Type':'application/json'},body:JSON.stringify({body:'edited'})});
                return (await update.json()).body;
            }""", query) == "edited"
            # A watcher event crosses the TLS proxy and reaches EventSource.
            page.evaluate("""query => { window.testEventSeen=false; window.testEvents=new EventSource('/events'+query);['task:01-a','summary-updated','repro-updated','full-reload'].forEach(name=>window.testEvents.addEventListener(name,()=>window.testEventSeen=true)); }""", query)
            page.wait_for_function("window.testEvents.readyState===1")
            time.sleep(.5)  # allow the native filesystem watcher to finish attaching
            taskfile = fixture["worktree"] / "superRA/01-a/task.md"
            taskfile.write_text(taskfile.read_text().replace("Browser proxy fixture.", "Live change through HTTPS."))
            page.wait_for_function("window.testEventSeen", timeout=15000)
            # A full build starts on this worktree and writes its real output.
            assert page.evaluate("""query => fetch('/api/repro/build'+query,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({target:'01-a'})}).then(r=>r.status)""", query) == 200
            deadline = time.monotonic() + 15
            output = fixture["worktree"] / "built.txt"
            while not output.exists() and time.monotonic() < deadline:
                time.sleep(.1)
            assert output.exists(), "authenticated build did not produce its output"
            assert output.read_text() == "built through HTTPS"
            page.wait_for_function("async q => !(await (await fetch('/api/repro/build'+q)).json()).running", arg=query)
            (output.parent / "build.py").write_text("import time\ntime.sleep(12)\n")
            assert page.evaluate("""async q => {
                const post = (path, body) => fetch('/api/repro/build'+path+q,{method:'POST',
                    headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
                const start = await post('', {target:'01-a', force:true});
                return start.ok && (await post('/stop', {})).ok;
            }""", query)
            page.wait_for_function("async q => !(await (await fetch('/api/repro/build'+q)).json()).running", arg=query)

            page.close()
            page = context.new_page()
            page.goto(origin + "/" + query)
            # A returning browser can briefly show the login shell during worker startup.
            page.locator('#nav-tree .task-node[data-path="01-a"]').wait_for(state="attached")
            page.get_by_role("button", name="Project details").click()
            page.locator("#logout").click(timeout=8000)
            page.locator("#login").wait_for(timeout=8000)
            assert not fixture["grants"].browsers()
            assert all(token not in path for path in fixture["paths"])
            page.goto(link)
            page.get_by_text("Link or token invalid", exact=False).wait_for()
            assert "#pair=" not in page.url and not fixture["grants"].browsers()
            page.locator("#token").fill(fixture["grants"].pair())
            page.locator("#login button").click()
            page.locator("#logout").wait_for(state="attached")
        finally:
            context.close()
            browser.close()


def test_running_server_rejects_replaced_checkouts(https_dashboard):
    fixture = https_dashboard
    grants = fixture["grants"]
    headers = {"Authorization": "Bearer " + grants.redeem(grants.pair())}
    linked = fixture["worktree"]
    with httpx.Client(base_url=fixture["origin"], headers=headers, trust_env=False,
                      verify=False, timeout=5) as client:
        for tree, query in [(linked, "?wt=" + linked.name), (linked.parent / "project", "")]:
            assert client.get("/" + query).status_code == 200
            with client.stream("GET", "/events" + query) as stream:
                lines = stream.iter_lines()
                assert next(lines) == ": heartbeat"
                tree.rename(tree.with_name(tree.name + "-old"))
                subprocess.run(["git", "init", "-q", str(tree)], check=True)
                (tree / "superRA").mkdir()
                deadline = time.monotonic() + 5
                for line in lines:
                    assert time.monotonic() < deadline, "stale stream still open"
            assert client.get("/" + query).status_code == 403
            assert client.get("/export" + query).status_code == 403
            assert tree.name not in {item["wt_id"] for item in client.get("/api/worktrees").json()["worktrees"]}


def test_replacement_checkout_does_not_inherit_access(tmp_path):
    root = tmp_path / "superRA"
    root.mkdir()
    original = remote.grant_scope(root, None)
    assert original == remote.grant_scope(root, None)
    root.rename(tmp_path / "old")
    root.mkdir()
    assert original != remote.grant_scope(root, None)


def test_revoke_all_covers_previous_origins(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    repo_id = "a" * 16
    for i in range(2):
        listener = remote.Remote(None, tmp_path, repo_id, False, False, "")
        listener.report(origin=f"https://node{i}.example", owner=f"owner{i}", node_id=str(i),
                        scope=repo_id, run_id="run")
        grants = dashboard_auth.Grants(origin=f"https://node{i}.example", owner=f"owner{i}",
                                      node_id=str(i), repo_id=repo_id, run_id="run")
        assert grants.redeem(grants.pair())
        if not i:
            old = grants
    remote.manage(repo_id, 0, "revoke", "all", False)
    assert not old.browsers() and not grants.browsers()
