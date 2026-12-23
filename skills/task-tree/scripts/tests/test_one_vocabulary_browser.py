"""One word and one mark per state, one name per thing, in every view and in the export.

uv run --script tests/run_tests.py \
  skills/task-tree/scripts/tests/test_one_vocabulary_browser.py

The fixture declares a step and a check for each state and sets their status in
the payload that both the live server and the export read.
"""
import json
import socket
import sys
import threading
import time
from pathlib import Path
from urllib.parse import quote

import pytest
import yaml

pytest.importorskip('playwright.sync_api')
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_dag_workspace_browser import browser  # noqa: E402,F401
import _dashboard_export  # noqa: E402
import _dashboard_repro  # noqa: E402
import _dashboard_state  # noqa: E402
import plan_dashboard as dashboard  # noqa: E402
import uvicorn  # noqa: E402

CHANGE = [{'kind': 'output', 'change': 'missing', 'node': 'out/missing.csv'}]
REVIEW = {'id': 'a', 'basis': 'review', 'reason': 'Label edit', 'reviews': 1}
CLOUD = [{'node': 'Data/raw.csv', 'why': 'online-only', 'size': 8, 'producers': []}]
# state: reported status, the step's own status, other fields
STATES = {
    'fresh': ('fresh', 'fresh', {}),
    'stale': ('stale', 'stale', {'changes': [{'kind': 'dependency', 'change': 'changed', 'node': 'code/stale.sh'}]}),
    'affected': ('stale', 'fresh', {'origin': 'make-stale'}),
    'failed': ('failed', 'failed', {}),
    'accepted': ('fresh', 'fresh', {'acceptance': REVIEW}),
    'missing': ('missing', 'missing', {'changes': CHANGE}),
    'never-run': ('missing', 'missing', {}),
    'unverified': ('unverified', 'unverified', {'unavailable': CLOUD}),
    'running': ('failed', 'failed', {'running': True}),
    'unknown': ('quarantined', 'quarantined', {}),
}
OWN = ('stale', 'failed', 'missing', 'unverified')
LONG = 'Estimate the cross-sectional price of risk for every characteristic-sorted portfolio and compare it with the factor model'
LONG_FILE = 'out/portfolio_sorted_cross_sectional_risk_price_estimates_by_characteristic_final.csv'
TIME = 42.4  # seconds, recorded for every step and for no check
VIEWS = [(surface, theme) for surface in ('live', 'export') for theme in ('light', 'dark')]


def word(state, check=False):
    return 'passed' if check and state == 'fresh' else state.replace('-', ' ')


def write_project(base):
    root = base / 'superRA'
    root.mkdir()
    (root / 'task.md').write_text('---\ntitle: One vocabulary\nstatus: in-progress\n---\n\n## Objective\n\nShow every state.\n')
    builds = [{'name': f'make-{s}', 'title': f'Build the {word(s)} table', 'cmd': f'sh code/{s}.sh',
               'deps': [f'code/{s}.sh', 'Data/raw.csv'] + (['out/stale.csv'] if s == 'affected' else []),
               'outs': [f'out/{s}.csv']} for s in STATES]
    checks = [{'name': f'test-{s}', 'title': f'Verify the {word(s)} table', 'kind': 'check', 'cmd': f'sh code/test.sh out/{s}.csv',
               'deps': ['code/test.sh', f'out/{s}.csv']} for s in STATES]
    long = [{'name': 'make-long', 'title': LONG, 'cmd': 'sh code/long.sh', 'deps': ['out/stale.csv'], 'outs': [LONG_FILE]}]
    for path, title, status, steps, extra in [
            ('01-build', 'Build the tables', 'approved', builds, ''), ('02-verify', 'Verify the tables', 'implemented', checks, ''),
            ('03-long', LONG, 'approved', long, ''), ('04-write', 'Write the paper', 'in-progress', [], 'depends_on: [03-long]\n')]:
        (root / path).mkdir()
        body = f'---\ntitle: "{title}"\nstatus: {status}\n{extra}---\n\n## Objective\n\n{title}.\n'
        if path == '04-write':
            body += f'\nWe start from [{LONG}](../03-long/task.md), then [{LONG}](../03-long/task.md#step-make-long), and [{LONG}](../02-verify/task.md#step-test-stale), as planned.\n'
        if steps:
            body += '\n## Reproduction\n\n```yaml\n' + yaml.safe_dump({'steps': steps}, sort_keys=False, width=1000) + '```\n'
        (root / path / 'task.md').write_text(body)
    for folder in ('code', 'Data', 'out'):
        (base / folder).mkdir()
    (base / 'code/test.sh').write_text('test -s "$1"\n')
    (base / 'code/long.sh').write_text('true\n')
    (base / 'Data/raw.csv').write_text('id,y\n1,2\n')
    (base / LONG_FILE).write_text('id,y\n1,2\n')
    for state in STATES:
        (base / f'code/{state}.sh').write_text(f'cp Data/raw.csv out/{state}.csv\n')
        if state != 'missing':
            (base / f'out/{state}.csv').write_text('id,y\n1,2\n')
    return root


def set_states(payload):
    for entry in payload['steps']:
        state = entry['name'].split('-', 1)[1]
        status, own, extra = STATES[state if state in STATES else 'affected']
        entry.update({'status': status, 'local_status': own, 'reason': 'why', 'local_reason': 'why', 'running': False,
                      'changes': [], 'acceptance': None, 'origin': None, 'unavailable': [],
                      'duration': TIME if entry['name'].startswith('make-') else None, **extra})
        for file in entry['files']:
            file['outcome'], file['online_only'] = 'matches', False
            if state == 'unverified' and file['node'] == 'Data/raw.csv':
                file['outcome'], file['online_only'] = 'unknown', True
    return payload


@pytest.fixture(scope='module')
def site(tmp_path_factory):
    base = tmp_path_factory.mktemp('one-vocabulary')
    root = write_project(base)
    patch, read = pytest.MonkeyPatch(), _dashboard_repro._repro_status_payload
    patch.setattr(_dashboard_repro, '_repro_status_payload', lambda *args, **kw: set_states(read(*args, **kw)))
    patch.setattr(_dashboard_repro.dashboard_jobs, '_build_state_sync', lambda state: {
        'running': True, 'job': None, 'steps': [{'name': f'{kind}-running', 'started_at': None} for kind in ('make', 'test')],
        'ran_at': 0, 'ended': None})
    previous = _dashboard_state.TASK_ROOT
    _dashboard_state.TASK_ROOT = root
    _dashboard_state.rebuild_tree()
    export = base / 'dashboard.html'
    export.write_text(_dashboard_export.render_standalone_html(root), encoding='utf-8')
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
    yield {'live': f'http://127.0.0.1:{port}/', 'export': export.as_uri()}
    server.should_exit = True
    thread.join(5)
    _dashboard_state.TASK_ROOT = previous
    patch.undo()


def open_view(browser, site, path='', surface='live', theme='light', width=1440, height=900, context=None, **nav):
    page = browser.new_page(viewport={'width': width, 'height': height}, **(context or {}))
    page.add_init_script(f"localStorage.setItem('dashboard-theme', '{theme}')")
    nav = {'layout': 'graph', 'expanded': ['01-build', '02-verify', '03-long'], **nav}
    page.goto(f'{site[surface]}#/{path}?repro=' + quote(json.dumps(nav)))
    page.wait_for_function('typeof _reproData !== "undefined" && !!_reproData')
    return page


def mark_and_word(page, scope, mark, label):
    """Every matching record as {name: [mark key, whether the mark is a check's box, words]}."""
    return page.evaluate("""([scope, mark, label]) => Object.fromEntries([...document.querySelectorAll(scope)].map(e => {
      const m = e.querySelector(mark);
      return [e.dataset.step || e.id.replace('step-', ''), [m.dataset.state, !!m.querySelector('rect'), e.querySelector(label).textContent.trim()]]; }))""",
                         [scope, mark, label])


def assert_every_state(got, kinds=('make', 'test')):
    for kind in kinds:
        for state in STATES:
            check = kind == 'test'
            mark, box, words = got[f'{kind}-{state}']
            assert mark.replace('-', ' ') == word(state, check) and words.split(' · ')[0] == word(state, check), (kind, state, words)
            assert box == check, (kind, state)
    assert got.get('make-unverified', ['', '', 'unverified · online-only'])[2].split(' · ')[1] == 'online-only'


@pytest.mark.parametrize('surface,theme', VIEWS)
def test_every_view_gives_each_state_one_word_and_one_mark(browser, site, surface, theme):
    page = open_view(browser, site, '01-build', surface, theme)
    page.wait_for_selector('#repro-node-make-stale')
    assert_every_state(mark_and_word(page, '#view-reproduction .repro-node[data-step]', '.rp-mark', '.repro-node-label'))
    # Marks differ in shape, so no state depends on color.
    shapes = page.evaluate("""() => ['make', 'test'].map(kind => new Set([...document.querySelectorAll(
      '#view-reproduction .repro-node[data-step^=' + kind + ']:not([data-step=make-long]) .rp-mark')].map(m => m.innerHTML)).size)""")
    assert shapes == [len(STATES), len(STATES)]
    # A card fills when its state is its own. An affected card stays white.
    fills = page.evaluate("""() => Object.fromEntries([...document.querySelectorAll('#view-reproduction .repro-node[data-step]')]
      .map(e => [e.dataset.step, getComputedStyle(e).backgroundColor]))""")
    for kind in ('make', 'test'):
        assert all(fills[f'{kind}-{state}'] != fills[f'{kind}-affected'] for state in OWN)
    kinds = page.locator('#view-reproduction .repro-node[data-step] .rp-kind b').all_inner_texts()
    assert {k.lower() for k in kinds} == {'step', 'check'}
    assert not any('✓' in name for name in page.locator('#view-reproduction .repro-node-name').all_inner_texts())
    # The Status key is one short table with each word once.
    page.locator('.rp-legend-menu summary').hover()
    rows = page.locator('.rp-legend-menu .repro-legend-item')
    listed = [text.strip() for text in rows.locator('.repro-key-word').all_inner_texts()]
    assert len(listed) == len(set(listed)) and {word(s) for s in STATES} | {'passed'} <= set(listed)
    box = page.locator('.rp-legend-menu .rp-menu-body').bounding_box()
    assert rows.count() <= 11 and box['y'] + box['height'] <= 900
    page.close()

    page = open_view(browser, site, '01-build', surface, theme, layout='tree')
    page.wait_for_selector('#step-make-stale .repro-step-state')
    assert_every_state(mark_and_word(page, '#active-node .step-card', '.rp-mark', '.repro-step-state'), ['make'])
    counts = page.locator('#nav-tree .task-node[data-path="01-build"] .nav-repro-rollup').inner_text()
    assert counts == '1 failed, 1 stale, 1 missing, 1 never run, 1 affected, 1 running, 1 unverified, 1 unknown'
    assert '2/4 tasks approved' in page.locator('#header-count').inner_text()
    page.locator('.task-graph > summary').click()
    page.wait_for_selector('task-graph-view .repro-node[data-step=make-stale]')
    inner = mark_and_word(page, 'task-graph-view .repro-node[data-step^=make]', '.rp-mark', '.repro-node-label')
    assert_every_state(inner, ['make'])
    page.close()


@pytest.mark.parametrize('surface,theme', VIEWS)
def test_a_file_page_follows_its_step_and_lists_every_check(browser, site, surface, theme):
    page = open_view(browser, site, '01-build', surface, theme, layout='tree')
    for state in STATES:
        page.evaluate('path => inspectFile(path, false)', f'out/{state}.csv')
        page.wait_for_function("path => document.querySelector('.repro-file-detail .reader-slug')?.textContent === path", arg=f'out/{state}.csv')
        detail = page.locator('.repro-file-detail')
        shown = detail.locator('.reader-state').inner_text().split(' · ')[0].strip()
        # The page's own chips and rows agree. An output no build has made reads by its file, never fresh.
        assert (shown == word(state)) if state in ('fresh', 'stale', 'affected', 'failed', 'accepted', 'unverified', 'unknown') else shown != 'fresh', (state, shown)
        assert page.evaluate('path => reproFileState(path).state', f'out/{state}.csv') == {'never-run': 'missing'}.get(state, state)
        text = detail.locator('.repro-freshness').inner_text()
        assert 'Checks that read this file' in text and f'Verify the {word(state)} table' in text
        assert '1 check: ' + word(state, True) in ' '.join(text.split()), text
    page.close()


def test_a_filter_never_hides_a_files_checks(browser, site):
    page = open_view(browser, site, '01-build', layout='tree', file='out/failed.csv', filters={'status': {'neg': False, 'values': ['approved']}})
    page.wait_for_selector('.repro-file-detail')
    page.wait_for_selector('#nav-tree .task-node[data-path="02-verify"]', state='hidden')
    text = ' '.join(page.locator('.repro-file-detail .repro-freshness').inner_text().split())
    assert 'Checks that read this file 1 check: failed' in text and 'Verify the failed table' in text
    page.close()


def test_the_two_dependency_buttons_mean_the_same_everywhere(browser, site):
    page = open_view(browser, site, '01-build', layout='tree')
    for nav, needs, affects in [
            ({'path': '02-verify'}, 'make-stale', 'test-stale'), ({'step': 'make-stale'}, 'make-stale', 'test-affected'),
            ({'file': 'out/stale.csv'}, 'make-stale', 'test-affected')]:
        for name, expected in (('What this needs', needs), ('What this affects', affects)):
            page.close()
            page = open_view(browser, site, nav.get('path', '01-build'), selected=nav.get('step', ''), **({'file': nav['file']} if 'file' in nav else {}))
            page.locator('#task-preview').get_by_role('button', name=name, exact=True).click()
            page.wait_for_selector('.wf-chip.is-lineage')
            direction = page.locator('.wf-chip.is-lineage [data-wf-dir][aria-pressed=true]').inner_text()
            assert direction == name.split()[-1].capitalize(), (nav, direction)
            assert page.evaluate('name => workspaceLineage().steps.has(name)', expected), (nav, name)
    # Everything after a stale step that did not change itself is affected.
    page.close()
    page = open_view(browser, site, '01-build', selected='make-stale')
    page.locator('#repro-detail').get_by_role('button', name='What this affects', exact=True).click()
    after = page.evaluate('[...workspaceLineage().steps].sort()')
    assert after == sorted(['make-stale', 'make-affected', 'make-long', 'test-stale', 'test-affected'])
    page.close()


CONTRAST = """selector => {
  const ctx = document.createElement('canvas').getContext('2d', {willReadFrequently: true});
  const rgba = c => { ctx.clearRect(0, 0, 1, 1); ctx.fillStyle = c; ctx.fillRect(0, 0, 1, 1); return [...ctx.getImageData(0, 0, 1, 1).data]; };
  const lum = c => { const v = c.slice(0, 3).map(x => (x /= 255) <= .03928 ? x / 12.92 : ((x + .055) / 1.055) ** 2.4); return .2126 * v[0] + .7152 * v[1] + .0722 * v[2]; };
  const ratio = (a, b) => { const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p); return (x + .05) / (y + .05); };
  const behind = e => { for (; e; e = e.parentElement) { const c = rgba(getComputedStyle(e).backgroundColor); if (c[3] === 255) return c; } return [255, 255, 255, 255]; };
  const low = [];
  document.querySelectorAll(selector).forEach(card => [card, ...card.querySelectorAll('*')].forEach(e => {
    if (!e.getClientRects().length) return;
    const mark = e.matches('.rp-mark'), text = [...e.childNodes].some(n => n.nodeType === 3 && n.textContent.trim());
    if (!mark && !text) return;
    const got = ratio(rgba(getComputedStyle(e).color), behind(e));
    if (got < (mark ? 3 : 4.5)) low.push([card.dataset.step || card.className, e.className, got.toFixed(2)]);
  }));
  return low; }"""


@pytest.mark.parametrize('theme', ['light', 'dark'])
def test_text_and_marks_keep_their_contrast_on_every_fill(browser, site, theme):
    page = open_view(browser, site, '01-build', theme=theme)
    page.wait_for_selector('#repro-node-make-stale')
    page.add_style_tag(content='* { transition: none !important; animation: none !important; }')
    assert page.evaluate(CONTRAST, '#view-reproduction .repro-node, #view-reproduction .rp-task-top, .rp-legend-menu tr') == []
    assert page.evaluate(CONTRAST, '#task-preview .step-card, #task-preview .reader-head, #header-count') == []
    page.close()


# Text that is cut without its full wording on hover, or that leaves its pane.
CUT = """() => {
  const names = '.record-title,.record-kind,.record-state,.repro-step-state,.reader-title,.reader-meta,.reader-kind,.task-counts,#header-count,'
    + '.nav-repro-rollup,.task-title-text,.task-slug,.rp-task-name,.rp-task-meta,.repro-node-name,.repro-node-state,.rp-kind b,.ref-name,.repro-legend-item th';
  const cut = [];
  document.querySelectorAll(names).forEach(e => {
    if (!e.getClientRects().length || !e.textContent.trim()) return;
    const s = getComputedStyle(e), clips = s.overflowX !== 'visible' && (e.scrollWidth > e.clientWidth + 1 || e.scrollHeight > e.clientHeight + 2);
    if (clips && e.closest('[title]')?.title.indexOf(e.textContent.trim()) !== 0) cut.push(['clipped', e.className || e.id, e.textContent.trim()]);
    const card = e.closest('.repro-node,.rp-task-top,.record-row,.step-card,#task-preview');
    if (!card) return;
    const range = document.createRange(); range.selectNodeContents(e);
    const box = card.getBoundingClientRect();
    if (!clips && [...range.getClientRects()].some(r => r.width && (r.right > box.right + 1 || r.left < box.left - 1 || !card.id && r.bottom > box.bottom + 1)))
      cut.push(['outside its card', e.className, e.textContent.trim()]);
    if (e.matches('.record-title') && e.getBoundingClientRect().width < Math.min(60, box.width / 4)) cut.push(['crushed', e.className, e.textContent.trim()]);
  });
  const pane = document.getElementById('task-preview');
  if (pane.clientWidth && pane.scrollWidth > pane.clientWidth + 1) cut.push(['pane scrolls sideways', pane.scrollWidth, pane.clientWidth]);
  if (document.documentElement.scrollWidth > innerWidth + 1) cut.push(['page scrolls sideways', document.documentElement.scrollWidth, innerWidth]);
  return cut; }"""
WIDTHS = (320, 390, 600, 761, 820, 900, 1000, 1200, 1440)


@pytest.mark.parametrize('font', ['', 'Verdana', 'Courier New'])
def test_nothing_is_cut_at_any_width(browser, site, font):
    context = browser.new_context()
    if font:
        context.add_init_script("""document.addEventListener('DOMContentLoaded', () => ['--font-text', '--font-mono'].forEach(
          name => document.documentElement.style.setProperty(name, '"%s"')))""" % font)
    page, found = context.new_page(), {}
    for width in WIDTHS:
        page.set_viewport_size({'width': width, 'height': 900})
        for label, path, nav in [
                ('task', '01-build', {'layout': 'tree'}), ('long task', '03-long', {'layout': 'tree'}),
                ('long step', '03-long', {'layout': 'tree', 'selected': 'make-long'}),
                ('file', '01-build', {'layout': 'tree', 'file': 'out/stale.csv'}), ('long file', '03-long', {'layout': 'tree', 'file': LONG_FILE}),
                ('graph', '03-long', {'layout': 'graph', 'expanded': ['01-build', '02-verify', '03-long']})]:
            page.goto('about:blank')
            page.goto(f'{site["live"]}#/{path}?repro=' + quote(json.dumps(nav)))
            page.wait_for_function('typeof _reproData !== "undefined" && !!_reproData')
            page.wait_for_function("document.querySelector('#task-preview .reader-title, #repro-node-make-long')")
            page.wait_for_timeout(120)
            cut = page.evaluate(CUT)
            if cut:
                found[f'{width} {label}'] = cut[:4]
    context.close()
    assert found == {}, json.dumps(found, indent=1)


def test_touch_targets_and_the_running_cue_hold_still(browser, site):
    context = {'has_touch': True, 'is_mobile': True, 'reduced_motion': 'reduce'}
    for nav in ({'layout': 'tree'}, {'layout': 'tree', 'selected': 'make-running'}, {'layout': 'tree', 'file': 'out/stale.csv'}):
        page = open_view(browser, site, '01-build', width=390, height=844, context=context, **nav)
        page.wait_for_selector('#task-preview .reader-actions')
        page.wait_for_timeout(300)
        small = page.evaluate("""() => [...document.querySelectorAll('#task-preview :is(button,.reader-actions a,.record-row,summary)')]
          .filter(e => e.checkVisibility() && !e.closest('task-graph-view,.comment-gutter-btn') && e.getBoundingClientRect().height < 40).map(e => [e.className, e.innerText])""")
        assert small == [], (nav, small)
        page.close()
    page = open_view(browser, site, '01-build', context={'reduced_motion': 'reduce'})
    node = page.locator('#repro-node-make-running')
    assert node.locator('.rp-mark[data-state=running] path').count() == 1 and node.locator('.repro-node-label').inner_text().startswith('running')
    assert node.evaluate("""e => [e, ...e.querySelectorAll('*')].flatMap(x => ['', '::before', '::after'].map(p => getComputedStyle(x, p)))
      .every(s => s.animationName === 'none' || parseFloat(s.animationDuration) < .01)""")
    page.close()


def test_a_dashed_line_is_only_a_link_between_tasks(browser, site):
    page = open_view(browser, site, '01-build', expanded=['01-build', '02-verify', '03-long'])
    page.wait_for_selector('#repro-node-make-long')
    dashed = page.evaluate("""() => [...document.querySelectorAll('#view-reproduction *')].filter(e => { const s = getComputedStyle(e);
      return e.checkVisibility() && !e.closest('.repro-legend') && (s.strokeDasharray !== 'none' && s.stroke !== 'none' && e.matches('path,line')
        || ['Top', 'Right', 'Bottom', 'Left'].some(side => s['border' + side + 'Style'] === 'dashed' && parseFloat(s['border' + side + 'Width']))); })
      .map(e => e.getAttribute('class'))""")
    assert dashed and set(dashed) == {'rp-wire is-logical'}, dashed
    folder, tree = page.evaluate("""() => { const d = html => { const e = document.createElement('i'); e.innerHTML = html; return e.querySelector('path').getAttribute('d'); };
      return [d(reproTaskMark()), d(reproFileTypeTag('folder', 'none', ''))]; }""")
    assert folder != tree
    page.close()


@pytest.mark.parametrize('width,layout', [(1440, 'graph'), (390, 'graph'), (1440, 'tree'), (390, 'tree'), (320, 'tree')])
def test_a_card_shows_its_last_run_time_after_the_state(browser, site, width, layout):
    page = open_view(browser, site, '01-build', width=width, layout=layout)
    card, label = ('#view-reproduction .repro-node[data-step]', '.repro-node-label') if layout == 'graph' else ('#active-node .step-card', '.repro-step-state')
    page.wait_for_selector(card, state='attached')
    if layout == 'graph':  # below 55% zoom a card keeps its color and drops its small text
        page.evaluate('_reproViewport.zoom = 1; drawReproView(document.getElementById("view-reproduction"), _reproData)')
    got = page.evaluate("""([card, label]) => [...document.querySelectorAll(card)].map(e => {
      const text = e.querySelector(label), time = text.querySelector('.repro-node-time'), box = e.getBoundingClientRect(), range = document.createRange();
      range.selectNode(text.firstChild); const word = range.getBoundingClientRect(), t = time?.getBoundingClientRect();
      return {name: e.dataset.step || e.id.replace('step-', ''), text: text.textContent.trim(), color: time && getComputedStyle(time).color, ink: getComputedStyle(text).color,
        inside: [word, t].every(r => !r || r.left >= box.left && r.right <= box.right + 1 && r.top >= box.top && r.bottom <= box.bottom + 1),
        after: !t || t.top >= word.bottom - 2 || t.left >= word.right - 1}; })""", [card, label])
    steps = {row['name'].split('-', 1)[1]: row for row in got if row['name'].startswith('make-')}
    assert set(STATES) <= set(steps)
    for state in STATES:
        row = steps[state]
        assert row['inside'] and row['after'], row
        assert row['text'].endswith(' · 42.4 s') == (state != 'running') and row['text'].startswith(word(state)), row
        assert state == 'running' or row['color'] != row['ink'], row
    assert not any(row['color'] for row in got if row['name'].startswith('test-'))
    page.close()


@pytest.mark.parametrize('width', [320, 390, 1000])
def test_a_wrapped_reference_reads_as_one(browser, site, width):
    page = open_view(browser, site, '04-write', width=width, layout='tree')
    page.wait_for_selector('#task-preview a.ref.is-check')
    got = page.evaluate(r"""() => { const pane = document.getElementById('task-preview').getBoundingClientRect();
      return [...document.querySelectorAll('#task-preview [data-section=Objective] a.ref')].map(a => {
        const parts = [...a.getClientRects()], s = getComputedStyle(a), r = document.createRange(); r.setStart(a.nextSibling, 0); r.setEnd(a.nextSibling, 1);
        const comma = r.getBoundingClientRect(), last = parts.at(-1);
        return {text: a.innerText.replace(/\s+/g, ' ').trim(), parts: parts.length, edges: s.boxDecorationBreak || s.webkitBoxDecorationBreak,
          inside: parts.every(p => p.left >= pane.left && p.right <= pane.right), joined: comma.left >= last.right - 2 && comma.top < last.bottom && comma.bottom > last.top}; }); }""")
    assert [row['text'].split(': ')[0] for row in got] == ['Task', 'Step', 'Check']
    for row in got:
        assert row['text'].endswith(LONG) and row['parts'] > 1 and row['edges'] == 'slice' and row['inside'] and row['joined'], row
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    page.close()


def test_a_reference_leaves_out_the_kind_it_cannot_know(browser, site):
    page = browser.new_page(viewport={'width': 1000, 'height': 900})
    page.route('**/api/repro/**', lambda route: route.fulfill(status=500, body='{}', content_type='application/json'))
    page.goto(f"{site['live']}#/04-write?repro=" + quote(json.dumps({'layout': 'tree'})))
    page.wait_for_selector('#task-preview a.ref-step')
    page.wait_for_timeout(400)
    rows = page.evaluate("[...document.querySelectorAll('#task-preview a.ref-step')].map(a => [a.innerText.trim(), a.title, a.querySelector('.ref-mark').dataset.state])")
    assert rows == [[LONG, 'make-long', 'unknown'], [LONG, 'test-stale', 'unknown']]
    page.close()


@pytest.mark.parametrize('surface', ['live', 'export'])
@pytest.mark.parametrize('width', [320, 390, 600, 761, 1000, 1199])
def test_the_header_counts_stay_clear_of_the_details_arrow(browser, site, width, surface):
    page = open_view(browser, site, '01-build', surface=surface, width=width, layout='tree')
    page.wait_for_function("document.querySelector('#header-count').textContent.includes('unknown')")
    left, texts = page.evaluate("""() => { const right = document.getElementById('project-toggle').getBoundingClientRect().right;
      const range = document.createRange(); range.selectNodeContents(document.getElementById('header-count'));
      return [right - 16, [...range.getClientRects(), document.querySelector('.header-title').getBoundingClientRect()].filter(r => r.width).map(r => r.right)]; }""")
    assert texts and max(texts) <= left, (left, texts)
    page.close()


@pytest.mark.parametrize('nav', [{'selected': 'make-stale'}, {'selected': 'make-affected'}, {'selected': 'test-stale'}, {}])
def test_a_tall_touch_chip_centers_its_text(browser, site, nav):
    page = open_view(browser, site, '01-build', width=390, height=844, context={'has_touch': True, 'is_mobile': True}, layout='tree', **nav)
    page.wait_for_selector('#repro-detail .rp-port-row, .step-card .file-target', state='attached')
    got = page.evaluate("""() => { document.querySelectorAll('#task-preview details').forEach(d => { d.open = true; });
      return [...document.querySelectorAll('#task-preview :is(.rp-port-meta > .ref,.file-target.ref-file)')].filter(e => e.checkVisibility()).map(e => {
        const r = document.createRange(); r.selectNodeContents(e);
        const text = r.getBoundingClientRect(), box = e.getBoundingClientRect();
        return [e.className, box.height, Math.abs((text.top + text.bottom) / 2 - (box.top + box.bottom) / 2)]; }); }""")
    assert got and all(height >= 40 and off <= 3 for _, height, off in got), got
    if nav == {'selected': 'make-stale'}:
        assert any('ref-step' in cls for cls, *_ in got)
    page.close()
