"""Reference chips: every step, file and task a reader names renders as one soft token with a kind marker.

uv run --script tests/run_tests.py \
  skills/task-tree/scripts/tests/test_reference_chips_browser.py

Runs on the readable-staleness fixture. With REFERENCE_CHIP_SHOTS=<dir> set,
also saves screenshots of the task, step and file readers and the hover card.
"""
import json
import os
import sys
from pathlib import Path
from urllib.parse import quote

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_dag_workspace_browser import UNLINKED_NAMES  # noqa: E402
from test_readable_staleness_browser import (  # noqa: E402,F401
    SENTENCES, at_file, at_step, browser, site)
import _dashboard_export  # noqa: E402

VIEWPORTS = {'wide': (1400, 900), 'narrow': (390, 844)}
REFERENCE_ACTIONS = ('related', 'file-open', 'file-step', 'back-to-file')

# Contrast, height and baseline of every visible chip; each probe is an empty
# inline-block, whose bottom edge sits on its line's baseline.
CHIP_AUDIT = r"""async () => {
  // The initial status response animates the neutral chip to its freshness tint.
  const selector = '#task-preview .ref, #rp-explain-card .ref';
  await Promise.allSettled([...document.querySelectorAll(selector)].flatMap(
    chip => chip.getAnimations().map(animation => animation.finished)));
  const lum = c => { const v = c.match(/[\d.]+/g).slice(0, 3).map(Number).map(x => { x /= 255; return x <= .03928 ? x / 12.92 : ((x + .055) / 1.055) ** 2.4; });
    return .2126 * v[0] + .7152 * v[1] + .0722 * v[2]; };
  const ratio = (a, b) => { const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p); return (x + .05) / (y + .05); };
  const ink = m => { const s = getComputedStyle(m); return m.classList.contains('ref-status') ? s.backgroundColor : s.color; };
  const probe = () => { const p = document.createElement('span'); p.style.cssText = 'display:inline-block;width:0;height:0'; return p; };
  const out = [];
  document.querySelectorAll(selector).forEach(chip => {
    if (!chip.getClientRects().length) return;
    const s = getComputedStyle(chip), mark = chip.querySelector('.ref-mark'), tag = chip.querySelector('.ref-tag');
    const row = { name: chip.querySelector('.ref-name').textContent, kind: chip.className, text: ratio(s.color, s.backgroundColor),
      mark: ratio(ink(mark), s.backgroundColor), tag: tag ? ratio(getComputedStyle(tag).color, getComputedStyle(tag).backgroundColor) : null };
    const parent = chip.parentElement, line = parseFloat(getComputedStyle(parent).lineHeight);
    row.height = chip.getBoundingClientRect().height; row.line = isNaN(line) ? null : line;
    // Compare against a probe in the surrounding text on the chip's own line.
    const box = chip.getBoundingClientRect(), name = chip.querySelector('.ref-name'), b = probe();
    name.insertBefore(b, name.firstChild);
    [chip.previousSibling, chip.nextSibling].forEach((text, i) => {
      if (row.baseline != null || !text || text.nodeType !== 3 || !text.textContent.trim()) return;
      const a = probe(); parent.insertBefore(a, i ? chip.nextSibling : chip);
      const y = a.getBoundingClientRect().bottom;
      if (y > box.top && y < box.bottom) row.baseline = y - b.getBoundingClientRect().bottom;
      a.remove();
    });
    b.remove();
    out.push(row);
  });
  return out;
}"""


def open_page(browser, url, path='', theme='light', viewport='wide', **nav):
    width, height = VIEWPORTS[viewport]
    page = browser.new_page(viewport={'width': width, 'height': height})
    page.add_init_script(f"localStorage.setItem('dashboard-theme', '{theme}')")
    nav = {'layout': 'tree', 'expanded': ['01-clean', '02-model', '03-archive', '04-wide', '05-cloud'], **nav}
    page.goto(f'{url}/#/{path}?repro=' + quote(json.dumps(nav)))
    return page


def open_details(page):
    page.evaluate("document.querySelectorAll('#task-preview details').forEach(d => d.open = true)")


def audit(page, names=True):
    rows = page.evaluate(CHIP_AUDIT)
    for row in rows:
        assert row['text'] >= 4.5, row
        assert row['mark'] >= 3, row
        assert row['tag'] is None or row['tag'] >= 4.5, row
        assert row['line'] is None or row['height'] <= row['line'] + .5, row
        assert row.get('baseline') is None or abs(row['baseline']) <= 1, row
    # Every reader reference must be an inline chip or a shared card row.
    for kind, actions in [('task', ['task']), ('step', ['related', 'file-step'])]:
        for action in actions:
            buttons = page.locator(f'#task-preview [data-rp-action="{action}"]:not(#reader-back *,task-graph-view *)')
            assert buttons.evaluate_all("""(nodes, kind) => nodes.every(b =>
              b.matches('.ref.ref-' + kind + ',.record-row.record-' + kind)
              && b.querySelector('.ref-mark') && b.querySelector('.ref-name,.record-title'))""", kind), action
    assert page.evaluate("[...document.querySelectorAll('#task-preview .rp-causes li')].filter(li => li.getClientRects().length && li.innerText.trim().includes('\\n')).length") == 0
    reference_buttons = ','.join(f'#task-preview .hc-btn[data-rp-action="{a}"]' for a in REFERENCE_ACTIONS)
    assert page.locator(reference_buttons).count() == 0
    assert page.locator('#task-preview .hc-btn[data-rp-action=task]:not(#reader-back *)').count() == 0
    assert page.evaluate("""() => [...document.querySelectorAll('#task-preview button.ref')].filter(b =>
      !['related', 'file-open', 'task', 'back-to-file'].includes(b.dataset.rpAction)
      || b.classList.contains('ref-step') && b.dataset.rpAction === 'related'
         && (workspaceStepIndex().byName[b.dataset.value].title || b.dataset.value) !== b.querySelector('.ref-name').textContent).length""") == 0
    assert not names or page.evaluate(UNLINKED_NAMES) == []
    return rows


@pytest.mark.parametrize('viewport', list(VIEWPORTS))
@pytest.mark.parametrize('theme', ['light', 'dark'])
def test_reference_chips_read_in_every_reader(browser, site, theme, viewport):
    """Task, step and file readers: every reference is a chip that passes contrast and sits on the baseline."""
    page = open_page(browser, site['url'], '02-model', theme, viewport)
    page.wait_for_selector('#active-node .repro-steps')
    open_details(page)
    page.wait_for_selector('#task-preview .rp-dep-task .ref-task')
    rows = audit(page, names=False)  # the fixture's objective restates its own title
    assert page.locator('#active-node a.ref-file .ref-name').all_inner_texts() == ['clean sample', 'vendor data', 'report']
    assert page.locator('a.ref-file[data-ref-file="Data/vendor.csv"] .repro-cloud').count() == 1
    for name in SENTENCES:
        page.evaluate('n => revealReproStep(n)', name)
        at_step(page, name)
        open_details(page)
        rows += audit(page)
    for path in ('Data/survey.csv', 'Data/vendor.csv', 'Data/gone.csv', 'out/clean.csv',
                 'out/merged.csv', 'out/joined.csv', 'out/tables.txt'):
        page.evaluate('p => inspectFile(p, true)', path)
        at_file(page, path)
        open_details(page)
        rows += audit(page)
    assert {row['kind'].split()[1] for row in rows} == {'ref-step', 'ref-file', 'ref-task'}
    assert sum(row.get('baseline') is not None for row in rows) >= 20
    page.close()


STEP_KINDS = """() => {
  const saved = _reproData, out = {};
  ['fresh', 'stale', 'missing', 'failed', 'unverified'].forEach(state => {
    const data = JSON.parse(JSON.stringify(saved)), entry = data.status.steps.find(e => e.name === 'merge');
    entry.status = entry.local_status = state; _reproData = data;
    const box = document.createElement('div'); box.innerHTML = reproStepLink('merge');
    const chip = box.firstChild; out[state] = [chip.dataset.state, chip.querySelector('.ref-glyph').dataset.state, chip.title];
  });
  _reproData = saved;
  return out;
}"""
FILE_KINDS = r"""paths => paths.map(p => { const box = document.createElement('div'); box.innerHTML = reproFileLink(p); const c = box.firstChild;
  return [p, c.dataset.state, c.querySelector('.rp-ft').className.match(/rp-ft-(\w+)/)[1], c.querySelector('.ref-name').textContent,
          (c.querySelector('.ref-tag') || {}).textContent || '', !!c.querySelector('.repro-cloud'), c.title, c.getAttribute('aria-label')]; })"""


def test_each_kind_shows_its_marker_and_state(browser, site):
    page = open_page(browser, site['url'], '02-model')
    page.wait_for_selector('#active-node .repro-steps')
    assert page.evaluate(STEP_KINDS) == {status: [state, state, f'merge · {word}'] for status, state, word in [
        ('fresh', 'fresh', 'fresh'), ('stale', 'stale', 'stale'), ('missing', 'never-run', 'never run'),
        ('failed', 'failed', 'failed'), ('unverified', 'unverified', 'unverified')]}
    files = page.evaluate(FILE_KINDS, ['out/archive-rows.txt', 'out/clean.csv', 'out/tables.txt', 'out/appendix.txt',
                                       'Data/survey.csv', 'Data/notes.csv', 'Data/gone.csv', 'Data/vendor.csv'])
    assert [f[1:6] for f in files] == [
        ['fresh', 'text', 'archive-rows.txt', '', False],       # output of a fresh writer
        ['stale', 'data', 'clean.csv', '', False],              # output of a stale writer
        ['missing', 'text', 'tables.txt', 'missing', False],    # a missing output
        ['missing', 'text', 'appendix.txt', 'missing', False],  # an output never built
        ['stale', 'data', 'survey.csv', 'changed', False],      # a changed external input
        ['none', 'data', 'notes.csv', '', False],               # an unchanged external input stays neutral
        ['missing', 'data', 'gone.csv', 'missing', False],      # a deleted external input
        ['none', 'data', 'vendor.csv', '', True],               # online-only keeps its cloud
    ]
    assert all(f[6] == f[0] and f[7] == 'Show ' + f[0] for f in files)
    open_details(page)
    task = page.locator('#task-preview .rp-dep-task .ref-task').first
    task.wait_for()
    assert task.get_attribute('data-status') == 'in-progress' and task.locator('.ref-status[data-status=in-progress]').count() == 1
    # A step citation in task prose renders as a step chip that keeps its link.
    prose = page.evaluate("""() => { const box = document.createElement('div');
      box.innerHTML = renderMarkdown('See [the merge](#step-merge).', 'Objective', '02-model'); const a = box.querySelector('a');
      return [a.className, a.getAttribute('href'), a.dataset.state, a.querySelector('.ref-glyph').dataset.state, a.querySelector('.ref-name').textContent]; }""")
    assert prose == ['task-link ref ref-step', '#/02-model?step=merge', 'affected', 'affected', 'the merge']
    page.close()


FILE_REDO = r"""() => {
  const saved = _reproData, path = 'out/archive-rows.txt', writer = reproFiles()[path].producers[0], out = {};
  const run = (state, row, own) => {
    const data = JSON.parse(JSON.stringify(saved)), entry = data.status.steps.find(e => e.name === writer);
    entry.status = state; entry.local_status = own || state;
    if (row) entry.files = (entry.files || []).filter(r => r.node !== path).concat([Object.assign({ node: path, role: 'output' }, row)]);
    _reproData = data; const s = reproFileState(path); return [s.state, !!s.cloud];
  };
  out.unverifiedWriter = run('unverified', { outcome: 'matches', online_only: false });
  out.unreadOutput = run('unverified', { outcome: 'unknown', online_only: true, size: 10 });
  out.staleWriter = run('stale', { outcome: 'matches', online_only: false });
  out.affectedWriter = run('stale', { outcome: 'matches', online_only: false }, 'fresh');
  out.failedWriter = run('failed');
  _reproData = saved;
  return out;
}"""


def test_file_state_says_whether_a_build_would_redo_it(browser, site):
    """An output reads its writer's state only when a build rewrites it; otherwise its own check."""
    page = open_page(browser, site['url'], '02-model')
    page.wait_for_selector('#active-node .repro-steps')
    assert page.evaluate(FILE_REDO) == {
        'unverifiedWriter': ['fresh', False],    # checked here, and a build leaves it as it is
        'unreadOutput': ['unverified', True],    # the output itself is online-only
        'staleWriter': ['stale', False],         # matches its record, but a build rewrites it
        'affectedWriter': ['affected', False],   # unchanged itself, and never called fresh
        'failedWriter': ['failed', False],
    }
    page.close()


def test_long_names_truncate_inside_a_narrow_reader(browser, site):
    page = open_page(browser, site['url'], '02-model', viewport='narrow')
    page.wait_for_selector('#active-node .repro-steps')
    got = page.evaluate("""() => { const host = document.createElement('p'); host.style.width = '160px';
      workspaceTaskIndex().byPath['sample'] = {status:'in-progress',title:'A task title long enough to need an ellipsis in a narrow reader'};
      host.innerHTML = 'See ' + reproTaskLink('sample');
      document.getElementById('task-preview').appendChild(host); const chip = host.querySelector('.ref');
      const r = [chip.getBoundingClientRect().width <= 160, chip.scrollWidth > chip.clientWidth, getComputedStyle(chip).textOverflow, chip.title];
      host.remove(); return r; }""")
    assert got == [True, True, 'ellipsis', 'A task title long enough to need an ellipsis in a narrow reader · in-progress']
    page.close()


def test_hover_card_and_exports_render_chips(browser, site, tmp_path):
    page = open_page(browser, site['url'], '02-model', layout='graph')
    node = page.locator('#repro-node-vendor-join')
    node.wait_for()
    node.hover()
    page.wait_for_selector('#rp-explain-card .rp-explain-reason .rp-causes')
    card = page.locator('#rp-explain-card')
    assert card.locator('.ref-step[data-value=clean]').count() == 1
    assert card.locator('.ref-file[data-value="Data/vendor.csv"] .repro-cloud').count() == 1
    assert card.locator('.hc-btn[data-rp-action=related], .hc-btn[data-rp-action=file-open]').count() == 0
    page.close()
    for doc_mode in (False, True):
        export = _dashboard_export.generate_dashboard(site['root'], tmp_path / f'dashboard-{doc_mode}.html', doc_mode=doc_mode)
        page = browser.new_page(viewport={'width': 1400, 'height': 900})
        page.goto(export.as_uri() + '#/01-clean?repro=' + quote(json.dumps({'layout': 'tree', 'file': 'Data/survey.csv'})))
        at_file(page, 'Data/survey.csv')
        fresh = page.locator('#repro-detail .repro-freshness')
        assert fresh.locator('.record-group > .record-task + .fn-group').count() == 2, doc_mode
        assert fresh.locator('.hc-btn[data-rp-action=related]').count() == 0, doc_mode
        page.close()


SHOTS = os.environ.get('REFERENCE_CHIP_SHOTS')


@pytest.mark.skipif(not SHOTS, reason='REFERENCE_CHIP_SHOTS names no directory')
@pytest.mark.parametrize('theme,viewport', [('light', 'wide'), ('dark', 'wide'), ('light', 'narrow')])
def test_screenshots(browser, site, theme, viewport):
    out = Path(SHOTS)
    out.mkdir(parents=True, exist_ok=True)
    suffix = f'{theme}-{VIEWPORTS[viewport][0]}'
    page = open_page(browser, site['url'], '02-model', theme, viewport)
    page.wait_for_selector('#active-node .repro-steps')
    open_details(page)
    page.wait_for_selector('#task-preview .rp-dep-task .ref-task')
    page.wait_for_timeout(300)
    page.screenshot(path=str(out / f'task-reader-{suffix}.png'))
    page.evaluate("revealReproStep('vendor-join')")
    at_step(page, 'vendor-join')
    page.wait_for_timeout(300)
    page.screenshot(path=str(out / f'step-reader-{suffix}.png'))
    page.evaluate("inspectFile('Data/survey.csv', true)")
    at_file(page, 'Data/survey.csv')
    assert page.locator('#repro-detail .rp-fresh-evidence').is_hidden()
    page.wait_for_timeout(300)
    page.screenshot(path=str(out / f'file-reader-{suffix}.png'))
    page.close()
    if viewport == 'wide':
        page = open_page(browser, site['url'], '02-model', theme, viewport, layout='graph')
        node = page.locator('#repro-node-vendor-join')
        node.wait_for()
        node.hover()
        page.wait_for_selector('#rp-explain-card .rp-explain-reason .rp-causes')
        page.wait_for_timeout(300)
        page.screenshot(path=str(out / f'hover-card-{suffix}.png'))
        page.close()


# Stand-alone rows keep a 40 px touch target; chips inside sentences keep the line height.
TOUCH_ROWS = '.file-target, .repro-step-name, .rp-dep-task > .ref, .rp-dep-file, .fn-step, .fn-task, .repro-related > .ref, .rp-subtask'


def test_touch_rows_keep_a_40px_target(browser, site):
    context = browser.new_context(viewport={'width': 390, 'height': 844}, has_touch=True, is_mobile=True)
    page = context.new_page()
    page.goto(site['url'] + '/#/02-model?repro=' + quote(json.dumps({'layout': 'tree', 'expanded': ['02-model']})))
    page.wait_for_selector('#active-node .repro-steps')
    assert page.evaluate("matchMedia('(pointer: coarse)').matches")
    open_details(page)
    page.wait_for_selector('#task-preview .rp-dep-task .ref-task')
    heights = lambda: page.evaluate(f"[...document.querySelectorAll('#task-preview :is({TOUCH_ROWS})')].filter(e => e.getClientRects().length).map(e => [e.className, e.getBoundingClientRect().height])")
    rows = heights()
    page.evaluate("inspectFile('Data/survey.csv', true)")
    at_file(page, 'Data/survey.csv')
    open_details(page)
    rows += heights()
    classes = ' '.join(cls for cls, _ in rows).split()
    assert {'fn-step', 'fn-task', 'rp-dep-file', 'ref-task'} <= set(classes), classes
    assert all(h >= 40 for _, h in rows), rows
    inline = page.evaluate("[...document.querySelectorAll('#task-preview .rp-causes .ref')].map(e => e.getBoundingClientRect().height)")
    assert inline and all(h < 24 for h in inline)
    context.close()


@pytest.mark.parametrize('theme', ['light', 'dark'])
def test_six_file_icons_share_the_same_geometry_across_surfaces(browser, site, theme):
    page = open_page(browser, site['url'], '02-model', theme)
    page.wait_for_selector('#active-node .repro-steps')
    icons = page.evaluate("""() => REPRO_FILE_TYPES.map(t => {
      const box = document.createElement('div');
      box.innerHTML = reproFileTypeTag(t.key);
      document.body.appendChild(box);
      const mark = box.firstChild, svg = mark.querySelector('svg');
      const result = [mark.title, svg.querySelector('path').getAttribute('d'), svg.getBoundingClientRect().width];
      box.remove();
      return result;
    })""")
    assert [i[0] for i in icons] == ['Data', 'Figure', 'Text', 'Code', 'Folder', 'Other']
    assert len({i[1] for i in icons}) == 6 and all(i[2] >= 14 for i in icons)
    for selector in ('a.ref-file', '.step-card .file-target'):
        mark = page.locator(f'{selector} .rp-ft-data').first
        assert mark.locator('path').first.get_attribute('d') == icons[0][1]
        assert mark.get_attribute('data-state') == 'stale'
    page.close()
