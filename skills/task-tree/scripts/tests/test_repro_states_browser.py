"""Rendered reproduction states: the reported and own-state channels, online-only files, and the Build menu.

uv run --script tests/run_tests.py \
  skills/task-tree/scripts/tests/test_repro_states_browser.py

Online-only files are simulated by patching `_online_only.file_flags` to report
`SF_DATALESS` for the fixture's cloud file, as `test_repro_online.py` does.
"""
import os
import socket
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import _online_only
from _repro_store import runner_paths
import repro_run
from conftest import REF_TEXT

# One fixture holds every state: an own-stale step with two inherited-stale
# descendants, an `unverified` task, an `unverified` step behind a stale
# producer, a never-built step, a failed step, and a check step.
TASKS = {
    '01-survey-panel': ('Clean the survey panel', [
        {'name': 'clean', 'cmd': 'cp Data/survey.csv out/clean.csv', 'deps': ['Data/survey.csv'], 'outs': ['out/clean.csv']},
        {'name': 'codebook-check', 'kind': 'check', 'cmd': 'test -s Data/codebook.csv', 'deps': ['Data/codebook.csv']},
    ]),
    '02-panel-model': ('Estimate the panel model', [
        {'name': 'merge', 'cmd': 'cp out/clean.csv out/merged.csv', 'deps': ['out/clean.csv'], 'outs': ['out/merged.csv']},
        {'name': 'report', 'cmd': 'wc -l out/merged.csv > out/report.txt', 'deps': ['out/merged.csv'], 'outs': ['out/report.txt']},
        {'name': 'vendor-join', 'cmd': 'cat out/clean.csv Data/vendor.csv > out/joined.csv',
         'deps': ['out/clean.csv', 'Data/vendor.csv'], 'outs': ['out/joined.csv']},
        {'name': 'figures', 'cmd': 'cp Data/codebook.csv out/figures.txt', 'deps': ['Data/codebook.csv'], 'outs': ['out/figures.txt']},
        {'name': 'robustness', 'cmd': 'exit 1', 'deps': ['Data/codebook.csv'], 'outs': ['out/robust.txt']},
    ]),
    '03-vendor-archive': ('Summarize the vendor archive', [
        {'name': 'vendor-rows', 'cmd': 'wc -l Data/vendor.csv > out/vendor-rows.txt', 'deps': ['Data/vendor.csv'], 'outs': ['out/vendor-rows.txt']},
        {'name': 'vendor-bytes', 'cmd': 'wc -c Data/vendor.csv > out/vendor-bytes.txt', 'deps': ['Data/vendor.csv'], 'outs': ['out/vendor-bytes.txt']},
    ]),
}
CLOUD_FILE = 'Data/vendor.csv'
CLOUD_SIZE = 2_400_000


def build_state_fixture(base: Path) -> Path:
    """Write, build, and age the fixture under *base*; returns its plan root.

    Evicting `Data/vendor.csv` is left to `simulate_online_only`, which must run
    in the process that serves the dashboard.
    """
    import yaml
    root = base / 'superRA'
    root.mkdir(parents=True)
    (root / 'task.md').write_text('---\ntitle: Reproduction states\nstatus: in-progress\n---\n\n## Objective\n\nShow every state.\n')
    for path, (title, steps) in TASKS.items():
        (root / path).mkdir()
        (root / path / 'task.md').write_text(f'---\ntitle: {title}\nstatus: in-progress\n---\n\n## Objective\n\n{title}.\n\n'
                                             '## Reproduction\n\n```yaml\n' + yaml.safe_dump({'steps': steps}, sort_keys=False) + '```\n')
    (base / 'Data').mkdir()
    (base / 'out').mkdir()
    (base / 'Data/survey.csv').write_text('id,y\n1,2\n')
    (base / 'Data/codebook.csv').write_text('var,label\ny,outcome\n')
    (base / CLOUD_FILE).write_bytes(b'v\n' * (CLOUD_SIZE // 2))
    built = [f'{task}#{s["name"]}' for task, (_, steps) in TASKS.items() for s in steps if s['name'] != 'figures']
    try:
        repro_run.main(['--plan-root', str(root), 'build', '--only', *built])
    except SystemExit:
        pass  # `robustness` fails by design
    (base / 'Data/survey.csv').write_text('id,y\n1,3\n')  # `clean` turns stale
    runner_paths(base).cache_file.unlink(missing_ok=True)
    return root


def simulate_online_only(base: Path, patch=None) -> None:
    """Make `Data/vendor.csv` read as `SF_DATALESS` in this process."""
    info = os.stat(base / CLOUD_FILE)
    dataless = {(info.st_dev, info.st_ino)}
    flags = lambda stat: _online_only.SF_DATALESS if (stat.st_dev, stat.st_ino) in dataless else 0  # noqa: E731
    if patch is None:
        _online_only.file_flags = flags
    else:
        patch.setattr(_online_only, 'file_flags', flags)


# ---------------------------------------------------------------------------
# Browser tests
# ---------------------------------------------------------------------------

import json  # noqa: E402
from urllib.parse import quote  # noqa: E402

pytest.importorskip('playwright.sync_api')
from playwright.sync_api import expect, sync_playwright  # noqa: E402
import _dashboard_state  # noqa: E402
import plan_dashboard as dashboard  # noqa: E402
import uvicorn  # noqa: E402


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


@pytest.fixture(scope='module')
def states(tmp_path_factory):
    base = tmp_path_factory.mktemp('repro-states')
    root = build_state_fixture(base)
    patch = pytest.MonkeyPatch()
    simulate_online_only(base, patch)
    previous = _dashboard_state.PLAN_ROOT
    _dashboard_state.PLAN_ROOT = root
    _dashboard_state.rebuild_tree()
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(dashboard.app, host='127.0.0.1', port=port, log_level='error'))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 15
    while not server.started:
        assert time.monotonic() < deadline, 'Fixture server did not start'
        time.sleep(.05)
    yield f'http://127.0.0.1:{port}'
    server.should_exit = True
    thread.join(5)
    _dashboard_state.PLAN_ROOT = previous
    patch.undo()


def open_view(browser, url, path='', layout='graph', selected=''):
    page = browser.new_page(viewport={'width': 1440, 'height': 900})
    nav = {'layout': layout, 'expanded': list(TASKS), 'selected': selected}
    page.goto(f'{url}/#/{path}?repro=' + quote(json.dumps(nav)))
    return page


def classes(page, selector):
    return set(page.locator(selector).get_attribute('class').split())


def test_graph_cards_carry_the_reported_state_on_the_border_and_their_own_on_the_fill(browser, states):
    page = open_view(browser, states)
    page.wait_for_selector('#repro-node-vendor-rows')
    assert {'rp-stale'} <= classes(page, '#repro-node-clean') and 'rp-inherited' not in classes(page, '#repro-node-clean')
    for name in ('merge', 'report'):
        assert {'rp-stale', 'rp-inherited'} <= classes(page, f'#repro-node-{name}')
        assert 'stale · upstream' in page.locator(f'#repro-node-{name}').inner_text()
    assert {'rp-stale', 'rp-hatched'} <= classes(page, '#repro-node-vendor-join')
    assert 'online-only' in page.locator('#repro-node-vendor-join .repro-cloud-tag').inner_text()
    assert {'rp-unverified', 'rp-hatched'} <= classes(page, '#repro-node-vendor-rows')
    assert 'unverified · online-only' in page.locator('#repro-node-vendor-rows').inner_text()
    assert {'rp-fresh', 'is-check'} <= classes(page, '#repro-node-codebook-check')
    assert 'rp-hatched' in classes(page, '.rp-task[data-task="03-vendor-archive"]')
    assert 'rp-hatched' not in classes(page, '.rp-task[data-task="02-panel-model"]')
    legend = page.locator('[data-rp-menu=legend] .rp-menu-body').text_content()
    assert 'unverified' in legend and 'external' not in legend
    for line in ("tinted the step's own state", 'empty inherited from upstream', 'hatched online-only here'):
        assert line in ' '.join(legend.split())
    page.close()


def test_tree_rows_count_states_beside_the_status_badge(browser, states):
    page = open_view(browser, states, '02-panel-model', layout='tree')
    rollup = page.locator('#nav-tree .task-node[data-path="02-panel-model"] > .task-row > .nav-repro-rollup')
    rollup.wait_for()
    assert rollup.text_content().split() == ['◐3', '○1', '✕1']
    assert 'rp-hatched' in classes(page, '#nav-tree .task-node[data-path="03-vendor-archive"] > .task-row > .nav-repro-rollup')
    # The rollup leads the row's trailing badges and shares their line; steps stay out of the tree.
    assert page.evaluate('''() => Array.from(document.querySelectorAll('#nav-tree .nav-repro-rollup')).every(badge => {
      const status = badge.nextElementSibling, a = badge.getBoundingClientRect(), b = status.getBoundingClientRect();
      return status.classList.contains('badge') && Math.abs((a.top + a.bottom) - (b.top + b.bottom)) < 2; })''')
    assert page.locator('#nav-tree [data-tree-step]').count() == 0
    page.close()


def test_panel_names_the_own_evidence_the_origin_and_each_online_only_file(browser, states):
    page = open_view(browser, states, '02-panel-model', layout='tree', selected='vendor-join')
    page.wait_for_selector('#repro-detail[data-step="vendor-join"] .repro-status-line')
    assert page.locator('#repro-detail .repro-own-line').count() == 0
    causes = page.locator('#repro-detail .repro-status-line .rp-causes li').evaluate_all(f'els => els.map({REF_TEXT})')
    assert causes == ['survey.csv differs from the version used by clean.', 'vendor.csv is online-only here (2.3 MiB).']
    assert page.locator('#repro-detail .repro-status-line [data-rp-action=related] .ref-name').inner_text() == 'clean'
    summary = page.locator('#repro-detail .repro-online-summary').inner_text()
    assert '1 file online-only here (2.3 MiB).' in summary
    assert 'online-only-files.md' not in page.locator('#repro-detail').inner_text()
    assert 'online-only-files.md' in page.locator('[data-detail-section=evidence]').text_content()
    online = page.locator('#repro-detail .rp-port-row.is-online-only')
    assert online.count() == 1
    assert '2.3 MiB' in page.locator('#repro-detail .rp-port-note .repro-cloud-tag').inner_text()
    # Settle before hovering: the worktree selector's reveal shifts the panel
    # under a still pointer, and the scroll that brings the link into view
    # closes the peek when its event fires after the hover.
    page.evaluate('fetchWorktrees()')
    page.evaluate('document.fonts.ready')
    online.locator('.rp-port').scroll_into_view_if_needed()
    page.evaluate('new Promise(requestAnimationFrame)')
    online.locator('.rp-port').hover()
    page.wait_for_selector('#file-peek :text("Online-only here (2.3 MiB)")')
    page.mouse.move(2, 2)
    page.evaluate("revealReproStep('merge')")
    page.wait_for_selector('#repro-detail[data-step="merge"] .repro-own-line')
    assert page.locator('#repro-detail .repro-own-line').inner_text() == "This step still matches its saved run."
    assert page.locator('#repro-detail .repro-online-summary').count() == 0
    page.close()


def test_file_view_of_an_online_only_file_shows_its_size_and_never_loads_it(browser, states):
    page = browser.new_page(viewport={'width': 1440, 'height': 900})
    loaded = []
    page.on('request', lambda request: loaded.append(request.url) if '/files/Data/vendor.csv' in request.url else None)
    page.goto(f'{states}/#/02-panel-model?file=Data%2Fvendor.csv')
    page.wait_for_selector('#active-node :text("Online-only here (2.3 MiB)")')
    assert page.locator('#active-node .artifact-action').count() == 0  # no Download link
    page.wait_for_timeout(300)
    assert loaded == []
    page.close()


def test_late_estimate_cannot_repaint_another_worktree(browser, states):
    page = open_view(browser, states)
    page.wait_for_selector('.rp-task[data-task="02-panel-model"] .rp-build-chip')
    result = page.evaluate("""async () => {
      const chip = document.querySelector('.rp-task[data-task="02-panel-model"] .rp-build-chip');
      const saved = window.fetch, wt = ACTIVE_WT;
      const menu = document.createElement('div');
      menu.innerHTML = '<button data-mode="only"><span class="rp-build-est">newer</span></button>';
      document.body.appendChild(menu);
      let finish;
      window.fetch = () => new Promise(resolve => { finish = resolve; });
      const loading = reproLoadEstimates(menu, chip, null);
      ACTIVE_WT = 'other';
      finish({ok:true, json: async () => ({only:{run:0}})});
      await loading;
      window.fetch = saved;
      ACTIVE_WT = wt;
      return menu.textContent;
    }""")
    assert result == 'newer'
    page.close()


def test_build_menu_sends_only_and_shows_a_gated_builds_files(browser, states):
    page = open_view(browser, states)
    page.wait_for_selector('.rp-task[data-task="02-panel-model"] .rp-build-chip')
    sent = []

    def build(route):
        if route.request.method != 'POST':
            return route.continue_()
        sent.append(json.loads(route.request.post_data))
        route.fulfill(status=409, content_type='application/json', body=json.dumps({'detail': 'refused in test'}))
    page.route('**/api/repro/build?*', build)
    page.route('**/api/repro/build', build)
    page.evaluate("""reproOpenBuildMenu(document.querySelector('.rp-task[data-task="02-panel-model"] .rp-build-chip'))""")
    menu = page.locator('#rp-build-menu')
    assert menu.locator('[data-mode=only] code').inner_text() == 'superra repro build 02-panel-model --only'
    assert menu.locator('[data-mode=""] code').inner_text() == 'superra repro build 02-panel-model'
    expect(menu.locator('[data-mode=force] .rp-build-est')).to_contain_text(
        '1 blocked: 1 file not on this machine (2.3 MiB): Data/vendor.csv')
    menu.locator('[data-mode=only]').click()
    expect(page.locator('#repro-build-status')).to_contain_text('Build not started. refused in test')
    assert sent == [{'target': '02-panel-model', 'only': True, 'force': False}]
    detail = page.evaluate("""() => { _reproBuild.error = ''; _reproBuild.wt = ACTIVE_WT;
      _reproBuild.job = {ended_at: Date.now() / 1000, returncode: 1, summary: '2 step(s): 1 unchanged, 1 blocked',
        detail: ['⊘ 1 step(s) cannot run here: 1 file(s) they read are not on this machine.', '  Data/vendor.csv  2.3 MB  online-only here  (read by vendor-join)'], log_tail: ''};
      reproPaintBuild(); return document.querySelector('.rp-build-detail').textContent; }""")
    assert 'Data/vendor.csv' in detail and 'online-only here' in detail
    page.close()


JOB = {'id': 'trial', 'target': '02-panel-model#merge', 'started_at': 50,
       'command': 'superra repro build 02-panel-model#merge --force'}


def build_page(browser, states, layout='tree', width=1440):
    """Hold build responses so a test can deliver them out of order."""
    page = browser.new_page(viewport={'width': width, 'height': 900}, has_touch=width < 600)
    page.set_default_timeout(6000)
    page.route('**/api/repro/build**', lambda route: route.abort())
    page.add_init_script("""{
      const original = window.fetch;
      window.sent = [];
      window.replies = [];
      window.fetch = (url, options = {}) => {
        const u = new URL(url, location.href);
        if (!u.pathname.startsWith('/api/repro/build')) return original(url, options);
        sent.push([options.method || 'GET', u.pathname, u.searchParams.get('wt'), JSON.parse(options.body || 'null')]);
        return new Promise((resolve, reject) => {
          replies.push(data => data === null ? reject(new Error('offline')) : resolve(Response.json(data)));
        });
      };
    }""")
    nav = {'layout': layout, 'expanded': list(TASKS), 'selected': 'merge'}
    page.goto(f'{states}/#/02-panel-model?repro=' + quote(json.dumps(nav)))
    reply(page, 0, {'running': False, 'job': None})
    page.wait_for_selector('#repro-detail[data-step="merge"] .rp-build-chip')
    expect(page.locator('#repro-build-status')).to_be_hidden()
    return page


def reply(page, index, payload):
    page.wait_for_function('i => replies.length > i', arg=index)
    page.evaluate('([i, data]) => replies[i](data)', [index, payload])


@pytest.mark.parametrize('layout,width', [('tree', 1440), ('graph', 1440), ('tree', 390)])
def test_build_feedback_tracks_one_job_through_lost_status_and_stop(browser, states, layout, width):
    page = build_page(browser, states, layout, width)
    host = page.locator('#repro-build-status')
    page.evaluate('REPRO_BUILD_POLL_MS = 40')
    page.locator('#repro-detail .rp-build-chip').click()
    menu = page.locator('#rp-build-menu')
    before = page.evaluate('[_reproViewport, _workspaceFilters, _reproSelected, location.hash]')
    menu.locator('[data-mode=force]').click()
    expect(host).to_contain_text('Starting build')
    page.evaluate("reproStartBuild('02-panel-model#merge', 'force')")
    reply(page, 1, JOB)
    assert page.evaluate('sent[1][3]') == {'target': JOB['target'], 'only': False, 'force': True}
    reply(page, 2, None)
    expect(host).to_contain_text('Build status unavailable')
    expect(host.get_by_role('button')).to_have_count(0)
    reply(page, 3, {'running': False, 'job': dict(JOB, id='old', started_at=10, returncode=0, summary='earlier')})
    page.wait_for_function('replies.length === 5')
    expect(host).to_contain_text('Checking again')
    assert 'earlier' not in host.inner_text()
    running = {'running': True, 'job': dict(JOB, alive=True, log_tail='working'), 'steps': [{'name': 'merge'}]}
    reply(page, 4, running)
    expect(host).to_contain_text('Building · Merge')
    assert 'superra repro build' not in host.inner_text()
    assert page.evaluate('[_reproViewport, _workspaceFilters, _reproSelected, location.hash]') == before
    sizes = host.locator('button, summary').evaluate_all("""els => els.map(e =>
        [e.offsetHeight, e.getBoundingClientRect().top, getComputedStyle(e).font])""")
    assert sizes[0] == sizes[1] and sizes[0][0] == (40 if width == 390 else 30)
    if width == 390:
        host.locator('summary').tap()
    else:
        host.locator('summary').press('Enter')
    expect(host.locator('code')).to_have_text(JOB['command'])
    expect(host.locator('pre')).to_have_text('working')
    reply(page, 5, dict(running, job=dict(JOB, alive=True, log_tail='writing')))
    expect(host.locator('pre')).to_have_text('writing')
    expect(host.locator('pre')).to_be_visible()
    page.keyboard.press('Escape')
    expect(host.locator('pre')).to_be_hidden()
    page.locator('#btn-' + ('workspace' if layout == 'graph' else 'reproduction')).click()
    # A poll may already be pending when Stop is pressed.
    host.get_by_role('button', name='Stop').click()
    expect(host).to_contain_text('Stopping build')
    stop = page.evaluate("sent.findIndex(s => s[1].endsWith('/stop'))")
    assert page.evaluate("i => sent[i][3]", stop) == {'id': JOB['id']}
    if stop > 6:
        reply(page, 6, running)
        expect(host).to_contain_text('Stopping build')
    reply(page, stop, {'status': 'stopping'})
    reply(page, stop + 1, {'running': False, 'job': dict(JOB, interrupted=True, returncode=1, summary='cancelled')})
    expect(host).to_contain_text('Build stopped')
    expect(host.get_by_role('button')).to_have_count(0)
    assert page.evaluate("sent.filter(s => s[0] === 'POST').map(s => s[1])") == ['/api/repro/build', '/api/repro/build/stop']
    page.close()


def test_external_run_never_offers_stop_or_claims_a_previous_result(browser, states):
    page = build_page(browser, states)
    host = page.locator('#repro-build-status')
    previous = dict(JOB, alive=False, returncode=0, summary='yesterday')
    page.evaluate('REPRO_BUILD_POLL_MS = 50; onReproUpdated()')
    reply(page, 1, {'running': True, 'job': previous})
    expect(host).to_contain_text('outside the dashboard')
    expect(host.get_by_role('button')).to_have_count(0)
    page.locator('#repro-detail .rp-build-chip').click()
    menu = page.locator('#rp-build-menu')
    expect(menu.locator('[data-mode=only]')).to_be_disabled()
    reply(page, 2, {'running': False, 'job': previous})
    expect(host).to_be_hidden()
    page.wait_for_function('!!_reproData')
    page.evaluate('onReproUpdated()')
    reply(page, 3, {'running': False, 'job': previous})
    expect(host).to_be_hidden()
    assert page.evaluate("sent.every(s => s[0] === 'GET')")
    page.close()


def test_delayed_start_cannot_replace_the_new_worktrees_result(browser, states):
    page = build_page(browser, states)
    host = page.locator('#repro-build-status')
    page.locator('#repro-detail .rp-build-chip').click()
    page.locator('#rp-build-menu [data-mode=only]').click()
    expect(host).to_contain_text('Starting build')
    # Freeze unrelated navigation at the first async boundary. Visit A, B, then A again.
    page.evaluate("""() => {
      reconnectSse = refreshSearchIndex = fetchWorktrees = () => {};
      loadNavTree = () => new Promise(() => {});
      applyWorktree('other', '');
    }""")
    reply(page, 2, {'running': False, 'job': dict(JOB, id='other', returncode=0, summary='accepted')})
    expect(host).to_contain_text('Build complete')
    assert page.evaluate('sent[2][2]') == 'other'
    reply(page, 1, JOB)
    expect(host.locator('.rp-build-done')).to_have_text('Build complete · accepted')
    page.evaluate("() => { applyWorktree('', ''); }")
    reply(page, 3, {'running': False, 'job': dict(JOB, id='latest', started_at=60, returncode=1, summary='failed check')})
    expect(host.locator('.rp-build-done')).to_have_text('Build failed · failed check')
    assert page.evaluate('sent.length') == 4
    page.close()


def test_pending_start_survives_return_to_the_same_worktree(browser, states):
    page = build_page(browser, states)
    host = page.locator('#repro-build-status')
    chip = page.locator('#repro-detail .rp-build-chip')
    chip.click()
    page.locator('#rp-build-menu [data-mode=only]').click()
    page.evaluate("() => { reconnectSse = () => {}; switchWorktree('other'); switchWorktree(''); }")
    reply(page, 2, {'running': False, 'job': None})
    expect(host).to_contain_text('Starting build')
    chip.click()
    expect(page.locator('#rp-build-menu [data-mode=only]')).to_be_disabled()
    # An idle refresh cannot clear a launch before its POST replies.
    page.evaluate("() => { reproPollBuild(); reproStartBuild('02-panel-model#merge', 'only'); }")
    assert page.evaluate("sent.map(s => s[0])") == ['GET', 'POST', 'GET']
    reply(page, 1, JOB)
    reply(page, 3, {'running': True, 'job': dict(JOB, alive=True)})
    expect(host).to_contain_text('Building · Merge')
    assert page.evaluate("sent.filter(s => s[0] === 'POST').length") == 1
    page.close()


def test_return_keeps_the_tracked_job_and_retires_an_earlier_poll(browser, states):
    page = build_page(browser, states)
    host = page.locator('#repro-build-status')
    page.locator('#repro-detail .rp-build-chip').click()
    page.locator('#rp-build-menu [data-mode=only]').click()
    reply(page, 1, JOB)
    page.wait_for_function("sent.length === 3")
    page.evaluate("() => { reconnectSse = () => {}; switchWorktree('other'); switchWorktree(''); }")
    reply(page, 3, {'running': False, 'job': None})
    reply(page, 2, {'running': False, 'job': dict(JOB, returncode=0, summary='retired poll')})
    reply(page, 4, {'running': False, 'job': dict(JOB, id='old', started_at=10, returncode=0, summary='old result')})
    expect(host).to_contain_text('Checking again')
    expect(host.locator('button')).to_have_count(0)
    assert 'Build complete' not in host.inner_text()
    reply(page, 5, {'running': False, 'job': dict(JOB, returncode=0, summary='current result')})
    expect(host).to_contain_text('Build complete · current result')
    page.close()


def test_refusal_hides_previous_success_until_a_new_build(browser, states):
    page = build_page(browser, states)
    host = page.locator('#repro-build-status')
    page.evaluate("""() => {
      const read = window.fetch;
      window.fetch = (url, options) => options?.method === 'POST'
        ? Promise.resolve(Response.json({detail:'refused'}, {status:409})) : read(url, options);
    }""")
    page.locator('#repro-detail .rp-build-chip').click()
    page.locator('#rp-build-menu [data-mode=only]').click()
    expect(host).to_have_text('Build not started. refused')
    for index in (1, 2):
        page.evaluate("() => { onReproUpdated(); }")
        reply(page, index, {'running': False, 'job': dict(JOB, id='old', returncode=0, summary='old result')})
        expect(host).to_have_text('Build not started. refused')
    page.evaluate("() => { onReproUpdated(); }")
    reply(page, 3, {'running': True, 'job': dict(JOB, alive=True)})
    expect(host).to_contain_text('Building · Merge')
    expect(host).not_to_contain_text('refused')
    page.close()


def test_stop_waits_for_the_exit_before_reporting_interruption(browser, states):
    page = build_page(browser, states)
    host = page.locator('#repro-build-status')
    page.evaluate('REPRO_BUILD_POLL_MS = 250')
    page.locator('#repro-detail .rp-build-chip').click()
    page.locator('#rp-build-menu [data-mode=only]').click()
    reply(page, 1, JOB)
    reply(page, 2, {'running': True, 'job': dict(JOB, alive=True)})
    host.get_by_role('button', name='Stop').click()
    stop = page.evaluate("sent.findIndex(s => s[1].endsWith('/stop'))")
    reply(page, stop, {'status': 'stopping'})
    reply(page, stop + 1, {'running': False, 'job': dict(JOB, alive=False, summary='Build result unavailable.')})
    expect(host).to_contain_text('Stopping build')
    reply(page, stop + 2, {'running': False, 'job': dict(
        JOB, alive=False, interrupted=True, returncode=-15, summary='Stopped before a result was recorded.')})
    expect(host).to_contain_text('Build stopped')
    expect(host).not_to_contain_text('Build failed')
    page.close()


def test_unconfirmed_start_retries_only_the_status_read(browser, states):
    page = build_page(browser, states)
    host = page.locator('#repro-build-status')
    old = dict(JOB, id='yesterday', alive=False, returncode=0, summary='yesterday')
    page.evaluate("() => { onReproUpdated(); }")
    reply(page, 1, {'running': False, 'job': old})
    page.wait_for_function("_reproBuild.job?.id === 'yesterday'")
    page.locator('#repro-detail .rp-build-chip').click()
    page.locator('#rp-build-menu [data-mode=only]').click()
    reply(page, 2, None)
    expect(host).to_contain_text('Checking again')
    page.evaluate("reproStartBuild('02-panel-model#merge', 'only')")
    reply(page, 3, {'running': False, 'job': old})
    expect(host).to_have_text('The start request could not be confirmed. No build is running.')
    assert page.evaluate('sent.map(s => s[0])') == ['GET', 'GET', 'POST', 'GET']
    # A lost reply to a build that ends before the first status read still shows its result.
    page.evaluate("() => { reproStartBuild('02-panel-model#merge', 'only'); }")
    reply(page, 4, None)
    reply(page, 5, {'running': False, 'job': dict(JOB, alive=False, returncode=0, summary='fast result')})
    expect(host).to_contain_text('Build complete · fast result')
    page.close()
