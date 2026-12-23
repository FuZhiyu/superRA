"""A page's live stream: one load fetches once, and a reconnect catches up.

uv run --script tests/run_tests.py \
  skills/task-tree/scripts/tests/test_page_reload_browser.py
"""
import re
import shutil
import socket
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from conftest import _write_task_md  # noqa: E402

pytest.importorskip('playwright.sync_api')
from playwright.sync_api import sync_playwright  # noqa: E402
import _dashboard_live  # noqa: E402
import _dashboard_state  # noqa: E402
import plan_dashboard as dashboard  # noqa: E402
import uvicorn  # noqa: E402

STREAM = "document.querySelector('.main-content')['htmx-internal-data'].sseEventSource"


@pytest.fixture(scope='module')
def browser():
    with sync_playwright() as pw:
        chrome = Path('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome')
        try:
            browser = pw.chromium.launch(**({'executable_path': str(chrome)} if chrome.exists() else {}))
        except Exception as exc:
            pytest.skip(f'Chromium unavailable: {exc}')
        yield browser
        browser.close()


class Server:
    """The dashboard app on one fixed port, stoppable and restartable."""

    def __init__(self, root: Path):
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            self.port = sock.getsockname()[1]
        self.url = f'http://127.0.0.1:{self.port}'
        self.previous = _dashboard_state.TASK_ROOT
        _dashboard_state.TASK_ROOT = root

    def start(self):
        for registry in (_dashboard_state._worktree_cache, _dashboard_state._worktree_clients,
                         _dashboard_state._worktree_watchers, _dashboard_state._worktree_locks):
            registry.clear()
        self.server = uvicorn.Server(uvicorn.Config(
            dashboard.app, host='127.0.0.1', port=self.port, log_level='error',
            timeout_graceful_shutdown=1))
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()
        deadline = time.monotonic() + 15
        while not self.server.started:
            assert time.monotonic() < deadline, 'server did not start'
            time.sleep(.05)

    def stop(self):
        self.server.should_exit = True
        self.thread.join(10)
        assert not self.thread.is_alive(), 'server did not stop'


@pytest.fixture
def served(tmp_path, monkeypatch):
    root = tmp_path / 'project' / 'superRA'
    root.mkdir(parents=True)
    _write_task_md(root / 'task.md', 'Root', 'not-started', objective='root')
    (root / 'a').mkdir()
    _write_task_md(root / 'a' / 'task.md', 'Alpha', 'not-started', objective='a')
    # A dropped stream is noticed at the next heartbeat.
    monkeypatch.setattr(_dashboard_live, 'HEARTBEAT_INTERVAL', 0.2)
    server = Server(root)
    server.start()
    yield server, root
    server.stop()
    _dashboard_state.TASK_ROOT = server.previous


def open_page(browser, url):
    page = browser.new_page()
    paths = []
    page.on('request', lambda r: paths.append(r.url.split('?')[0].replace(url, '')))
    page.goto(url + '/#/')
    page.wait_for_selector('#nav-tree [data-path="a"]')
    page.wait_for_function(f'{STREAM} && {STREAM}.readyState === 1')
    return page, paths


def title_shown(page, title):
    page.wait_for_function(
        'title => [...document.querySelectorAll("#nav-tree [data-path=\'a\']")]'
        '.some(row => row.textContent.includes(title))', arg=title, timeout=15000)


def wait_for(condition, timeout=10):
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, 'condition not reached'
        time.sleep(.05)


def test_a_first_load_fetches_each_payload_once(browser, served):
    server, _ = served
    page, paths = open_page(browser, server.url)
    page.wait_for_timeout(1500)
    for path in ('/nav', '/api/repro/graph', '/api/repro/status'):
        assert paths.count(path) == 1, (path, paths)
    page.close()


def _figure(root, width, name='chart.svg'):
    path = root.parent / name
    path.write_text(f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="32"/>')
    return path


def test_embed_saved_before_subscription_is_reconciled(browser, served):
    server, root = served
    _figure(root, 110)
    _write_task_md(root / 'a/task.md', 'Survey', 'approved', objective='![Chart](../../chart.svg)')
    page = browser.new_page()
    page.add_init_script('window.SharedWorker = undefined')
    pending = []
    page.route('**/api/embeds*', lambda route: pending.append(route))
    try:
        page.goto(server.url + '/#/a', wait_until='domcontentloaded')
        image = 'document.querySelector("img[alt=Chart]")'
        page.wait_for_function(f'{image}?.naturalWidth === 110', timeout=5000)
        _figure(root, 210)
        assert len(pending) == 1
        pending.pop().continue_()
        page.wait_for_function(f'{image}.naturalWidth === 210', timeout=5000)
        _figure(root, 310)
        page.wait_for_function(f'{image}.naturalWidth === 310', timeout=5000)
    finally:
        page.close()


def test_embed_follows_a_replaced_symlink(browser, served):
    server, root = served
    link = root.parent / 'chart.svg'
    link.symlink_to(_figure(root, 110, 'first.svg'))
    _write_task_md(root / 'a/task.md', 'Survey', 'approved', objective='![Chart](../../chart.svg)')
    page = browser.new_page()
    try:
        page.goto(server.url + '/#/a', wait_until='domcontentloaded')
        image = 'document.querySelector("img[alt=Chart]")'
        page.wait_for_function(f'{image}?.naturalWidth === 110 && {image}._embedVersion', timeout=5000)
        new = link.with_name('next.svg')
        new.symlink_to(_figure(root, 215, 'second.svg'))
        new.replace(link)
        page.wait_for_function(f'{image}.naturalWidth === 215', timeout=5000)
        _figure(root, 320, 'second.svg')
        page.wait_for_function(f'{image}.naturalWidth === 320', timeout=5000)
    finally:
        page.close()


def test_eight_tabs_share_updates_and_release_the_stream(browser, served):
    server, root = served
    _figure(root, 110)
    _write_task_md(root / 'a/task.md', 'Survey', 'approved', objective='![Chart](../../chart.svg)')
    image = 'document.querySelector("img[alt=Chart]")'
    context = browser.new_context()
    try:
        pages = []
        for _ in range(8):
            page = context.new_page()
            pages.append(page)
            page.goto(server.url + '/#/a', wait_until='domcontentloaded', timeout=8000)
            page.wait_for_selector('.active-node-body[data-path="a"] p', timeout=8000)
            page.wait_for_function(f'{STREAM} && {STREAM}.readyState === 1', timeout=8000)
            page.wait_for_function(f'{image}?.naturalWidth === 110 && {image}._embedVersion', timeout=8000)
        wait_for(lambda: _dashboard_live._open_connection_count() == 1)
        pages.pop(0).close()
        _figure(root, 210)
        for page in pages:
            page.wait_for_function(f'{image}.naturalWidth === 210', timeout=5000)
        _write_task_md(root / 'a/task.md', 'Shared update', 'approved', objective='Shared content')
        for page in pages:
            page.wait_for_selector('#active-node p:text("Shared content")', timeout=8000)
            page.wait_for_selector('#active-node .active-node-head .badge-approved', timeout=8000)
            assert page.locator('#stat-approved, .task-progress').count() == 0
    finally:
        context.close()
    wait_for(lambda: not _dashboard_state._worktree_clients and not _dashboard_live._embed_channels)


def test_live_results_keep_subtasks_after_the_findings(browser, served):
    server, root = served
    page, _ = open_page(browser, server.url)
    page.wait_for_selector('.active-node-body > [data-section="Objective"] + #task-subtasks[open]')
    task = root / 'task.md'
    task.write_text(task.read_text().replace('title: "Root"', 'title: "Survey"') +
                    '\n## Results\n\nThe sample is balanced.\n\n## Details\n\nSee the appendix.\n')
    page.wait_for_selector('.active-node-body > [data-section="Results"] + #task-subtasks[open] + [data-section="Details"]',
                           timeout=8000)
    page.wait_for_function("document.querySelector('#header-title').textContent === 'Survey'", timeout=8000)
    assert page.locator('#task-subtasks').count() == 1
    assert page.locator('#summary-bar, .task-progress').count() == 0
    page.close()


def test_one_structural_reload_updates_links_and_fetches_one_graph(browser, served):
    server, root = served
    page, paths = open_page(browser, server.url)
    page.wait_for_function("!!window._reproData")
    assert '/api/artifacts' not in paths
    assert page.evaluate("resolveInternalTaskPath('b/task.md', '')") is None
    paths.clear()
    (root / 'b').mkdir()
    _write_task_md(root / 'b/task.md', 'Beta', 'not-started')
    page.wait_for_function("window._reproData?.graph.dependencies.tasks.some(t => t.path === 'b')", timeout=10000)
    assert page.evaluate("resolveInternalTaskPath('b/task.md', '')") == 'b'
    page.wait_for_selector('#nav-tree [data-path="b"]')
    page.wait_for_selector('#nav-tree [data-path="a"]')
    assert page.locator('#stat-tasks, #stat-approved, .task-progress').count() == 0
    for path in ('/nav', '/api/repro/graph', '/api/repro/status'):
        assert paths.count(path) == 1, (path, paths)
    page.close()


def test_live_edits_preserve_reading_position_and_wait_for_comment_drafts(browser, served):
    server, root = served
    page, paths = open_page(browser, server.url)
    task = root / 'a/task.md'
    results = 'Paragraph.\n\n' * 100
    _write_task_md(task, 'Alpha', 'not-started', objective='First', results=results)
    page.evaluate("setActive('a')")
    page.wait_for_selector('#active-node [data-section="Results"] .rendered-md p')
    page.locator('.active-node-body > [data-section="Objective"] .section-toggle').click()
    page.wait_for_selector('#active-node [data-section="Objective"] .section-content', state='hidden')
    assert page.locator('#task-preview').evaluate('el => (el.scrollTop = 420, el.scrollTop)') == 420
    paths.clear()
    replacement = task.with_suffix('.tmp')
    _write_task_md(replacement, 'Updated', 'not-started', objective='Second', results=results + 'New result')
    replacement.replace(task)
    page.wait_for_selector('#active-node p:text("New result")')
    assert page.locator('.active-node-title').inner_text() == 'Updated'
    assert not page.locator('#active-node [data-section="Objective"] .section-content').is_visible()
    assert page.locator('#task-preview').evaluate('el => el.scrollTop') == 420
    page.locator('#active-node [data-section="Results"] .comment-gutter-btn').first.evaluate('b => b.click()')
    draft = page.locator('.comment-form textarea')
    draft.fill('Unsent')
    _write_task_md(task, 'Third', 'not-started', objective='Third', results='Last edit')
    title_shown(page, 'Third')
    assert draft.input_value() == 'Unsent'
    draft.press('Escape')
    page.wait_for_selector('#active-node p:text("Last edit")')
    page.click('#btn-find')
    page.fill('#search-palette-input', 'Last edit')
    page.wait_for_selector('#search-palette-results :text("Third")')
    assert '/' not in paths and '/nav' not in paths
    page.close()


def test_refresh_keeps_a_draft_below_a_collapsed_lazy_branch(browser, served):
    server, root = served
    for path in ('a/b', 'a/b/c', 'a/b/c/d'):
        (root / path).mkdir()
        _write_task_md(root / path / 'task.md', path, 'not-started', objective='Original')
    page, _ = open_page(browser, server.url)
    page.evaluate("setActive('a/b/c/d')")
    page.wait_for_selector('#task-a-b-c-d .nav-active')
    page.click('#task-a-b-c > .task-row > .task-toggle')
    page.locator('.active-node-body[data-path="a/b/c/d"] .comment-gutter-btn').evaluate('b => b.click()')
    draft = page.locator('.comment-form textarea')
    draft.fill('Unsent')
    (root / 'other').mkdir()
    _write_task_md(root / 'other/task.md', 'Other', 'not-started')
    page.wait_for_function("window._reproData?.graph.dependencies.tasks.some(t => t.path === 'other')")
    assert page.evaluate('activePath') == 'a/b/c/d'
    assert draft.input_value() == 'Unsent'
    assert not page.locator('#task-a-b-c-d').is_visible()
    draft.press('Escape')
    _write_task_md(root / 'a/b/c/d/task.md', 'Edited', 'not-started', objective='Still live')
    page.wait_for_selector('#active-node p:text("Still live")')
    page.close()


# Each block has words in capitals of its own, all in the part that the agent sees.
BLOCKS = r"""A plain PARAGRAPH.

**Bold FORMULA** with $x_t = \frac{a}{b}$, *slanted* words and `code`.

- Item with $\beta_1$ in a LIST.
  - A nested item with $\gamma$.
- **Second** item.

1. NUMBERED with $$z^2$$ inside.
2. Next.

* INDENTED code
  ```
  x = 1
  ```

+ A LOOSE item.

  More of it with $y$.

| Name | $\beta$ |
| --- | --- |
| a | FIRST |

| Name | $\beta$ |
| --- | --- |
| a | SECOND |

```python
first = 1
```

```python
y = "CODE"
```

A [LINK](https://example.org/a_b) to a page, and [the build](#step-make-it) of a step.

> Quoted **QUOTE** with $q$.

### A heading with $h$ and *HEADING*

<table><tr><td>RAW</td></tr></table>

<div>

Inside a layout.

</div>

The LAST & "quoted" <b>one</b>.
"""


def test_a_comment_from_the_page_reaches_the_agent_with_its_block(browser, served):
    from _comments import anchored_block, load_comments
    from _task_io import parse_task
    server, root = served
    _write_task_md(root / 'a/task.md', 'A', 'not-started', objective='First', results=BLOCKS)
    page, _ = open_page(browser, server.url)
    page.evaluate("setActive('a')")
    section = page.locator('#active-node [data-section="Results"] .rendered-md')
    section.locator('.katex').first.wait_for(state='attached')
    assert 'data-source-' not in section.evaluate('e => e.innerHTML')
    blocks = section.locator('.commentable-block')
    words = [re.findall(r'\b[A-Z]{3,}\b', text) for text in blocks.evaluate_all(
        "all => all.map(b => { const c = b.cloneNode(true); c.querySelectorAll('.katex').forEach(k => k.remove()); return c.textContent; })")]
    assert sorted(sum(words, [])) == sorted(re.findall(r'\b[A-Z]{3,}\b', BLOCKS))
    for index in range(blocks.count()):
        blocks.nth(index).locator('.comment-gutter-btn').evaluate('b => b.click()')
        page.locator('.comment-form textarea').fill(f'on {index}')
        page.get_by_role('button', name='Comment', exact=True).click()
        page.wait_for_selector(f'.comment-body:text-is("on {index}")')
    body = parse_task(root / 'a/task.md').body
    found = {c.body: anchored_block(c, body) for c in load_comments(root / 'a')}
    for index, expected in enumerate(words):
        block = found[f'on {index}']
        assert block and all(word in block for word in expected), (index, expected, block)
    page.close()


def test_a_comment_stays_beside_its_paragraph(browser, served):
    server, root = served
    def write(*blocks):
        _write_task_md(root / 'a/task.md', 'A', 'not-started', objective='First', results='\n\n'.join(blocks))
    target, other = 'The premium is $\\alpha = 2$ here.', 'Another paragraph.'
    write(target, other)
    page, _ = open_page(browser, server.url)
    page.evaluate("setActive('a')")
    block = page.locator('#active-node [data-section="Results"] .commentable-block')
    block.first.locator('.comment-gutter-btn').evaluate('b => b.click()')
    page.locator('.comment-form textarea').fill('of the premium')
    page.get_by_role('button', name='Comment', exact=True).click()
    beside = page.locator('.commentable-block:has(.comment-body:text-is("of the premium"))')
    beside.wait_for()
    dashboard.add_comment(task_dir=root / 'a', section='Results', block_index=0, text_preview='The premium is',
                          body='an older comment', author='Reviewer')  # these saved the start of the shown text
    for blocks in ([target, other], ['Added above.', target, other], [other, 'Added too.', 'And this.', target]):
        write(*blocks)
        page.reload()
        page.wait_for_function('n => document.querySelectorAll(\'#active-node [data-section="Results"] .commentable-block\').length === n', arg=len(blocks))
        beside.wait_for()
        assert 'The premium is' in beside.inner_text() and 'an older comment' in beside.inner_text(), blocks
    write(other, 'Added too.')
    page.reload()
    page.wait_for_selector('.comment-orphan-warning')
    assert beside.count() == 0
    page.close()


def test_comment_autosave_stays_in_its_original_worktree(browser, served):
    server, root = served
    other = root.parent.parent / 'other/superRA'
    shutil.copytree(root, other)
    for tree, body in [(root, 'Source'), (other, 'Destination')]:
        dashboard.add_comment(task_dir=tree / 'a', section='Objective', block_index=0,
                              text_preview='a', body=body, author='Reviewer')
    _dashboard_state._worktree_cache['other'] = _dashboard_state._build_worktree_state('other', other)
    page, _ = open_page(browser, server.url)
    page.evaluate("setActive('a')")
    page.wait_for_selector('.comment-body:text("Source")')
    page.get_by_text('Edit', exact=True).click()
    page.locator('.comment-edit-textarea').fill('Edited source')
    with page.expect_response(lambda r: r.request.method == 'PATCH') as saved:
        page.evaluate("switchWorktree('other')")
    assert saved.value.ok
    page.wait_for_selector('.comment-body:text("Destination")')
    page.get_by_text('Edit', exact=True).click()
    assert page.locator('.comment-edit-textarea').input_value() == 'Destination'
    assert dashboard.load_comments(root / 'a')[0].body == 'Edited source'
    assert dashboard.load_comments(other / 'a')[0].body == 'Destination'
    page.close()


def test_structural_refresh_keeps_the_open_drawer_and_reader(browser, served):
    server, root = served
    page, paths = open_page(browser, server.url)
    page.set_viewport_size({'width': 390, 'height': 800})
    page.evaluate("setActive('a')")
    page.wait_for_selector('.active-node-body[data-path="a"] p')
    page.evaluate("window.original = document.querySelector('.active-node-body')")
    page.click('#nav-hamburger')
    paths.clear()
    (root / 'b').mkdir()
    _write_task_md(root / 'b/task.md', 'Beta', 'not-started')
    page.wait_for_function("window._reproData?.graph.dependencies.tasks.some(t => t.path === 'b')")
    assert page.locator('#nav-hamburger').get_attribute('aria-expanded') == 'true'
    assert page.evaluate('original.isConnected')
    (root / 'b/task.md').unlink()
    page.wait_for_function("window._reproData && !_reproData.graph.dependencies.tasks.some(t => t.path === 'b')")
    assert page.locator('#nav-hamburger').get_attribute('aria-expanded') == 'true'
    assert page.evaluate('original.isConnected && location.hash === "#/a"')
    assert '/' not in paths
    page.close()


def test_a_page_open_across_a_server_restart_shows_the_edit_made_while_down(browser, served):
    server, root = served
    page, _ = open_page(browser, server.url)
    server.stop()
    _write_task_md(root / 'a' / 'task.md', 'Alpha edited', 'not-started', objective='a')
    server.start()  # seeds its cache from disk, so it matches the edit
    title_shown(page, 'Alpha edited')
    page.close()


def test_a_reconnect_after_another_clients_watcher_came_and_went_shows_the_edit(browser, served):
    server, root = served
    page, _ = open_page(browser, server.url)
    page.evaluate(f'() => {{ window.__stream = {STREAM}; window.__stream.close(); }}')
    wait_for(lambda: not _dashboard_state._worktree_clients)
    _write_task_md(root / 'a' / 'task.md', 'Alpha edited', 'not-started', objective='a')
    other, _ = open_page(browser, server.url)  # its watcher start rebuilds the cache
    title_shown(other, 'Alpha edited')
    other.close()
    wait_for(lambda: not _dashboard_state._worktree_watchers)
    # The extension's own reconnect path, as after a dropped connection.
    page.evaluate('() => window.__stream.onerror(new Event("error"))')
    title_shown(page, 'Alpha edited')
    page.close()
