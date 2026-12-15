"""Reader anatomy: the task, step and file readers and the hover card share one header, action row and section style.

uv run --script tests/run_tests.py \
  skills/task-tree/scripts/tests/test_reader_anatomy_browser.py

Runs on the readable-staleness fixture plus a figure. With READER_ANATOMY_SHOTS=<dir>
set, also saves screenshots of the three readers and the hover card.
"""
import json
import os
import re
import struct
import sys
import zlib
from pathlib import Path
from urllib.parse import quote

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import repro_run  # noqa: E402
from test_dag_workspace_browser import _tiny_pdf  # noqa: E402
from test_readable_staleness_browser import (  # noqa: E402,F401
    TASKS, at_file, at_step, browser, build_fixture, dashboard, serve)

VIEWPORTS = {'wide': (1400, 900), 'narrow': (390, 844)}
EXPANDED = list(TASKS) + ['06-figure']


def write_png(path: Path, width=240, height=150) -> None:
    """A small gradient PNG, so an image preview has a visible size."""
    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data) & 0xFFFFFFFF)
    raw = b''.join(b'\x00' + bytes(v for x in range(width) for v in (40 + x * 180 // width, 90, 200 - y)) for y in range(height))
    path.write_bytes(b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0))
                     + chunk(b'IDAT', zlib.compress(raw)) + chunk(b'IEND', b''))


@pytest.fixture(scope='module')
def site(tmp_path_factory):
    """The readable-staleness fixture plus a built figure, for the image preview."""
    base = tmp_path_factory.mktemp('reader-anatomy')
    root = build_fixture(base)
    write_png(base / 'Data/plot.png')
    (base / 'Data/guide.pdf').write_bytes(_tiny_pdf())
    (root / '06-figure').mkdir()
    (root / '06-figure/task.md').write_text('---\ntitle: Draw the figure\nstatus: in-progress\n---\n\n## Objective\n\nDraw the figure.\n\n'
                                            '## Reproduction\n\n```yaml\nsteps:\n  - name: plot\n    cmd: cp Data/plot.png out/plot.png\n'
                                            '    deps: [Data/plot.png, Data/guide.pdf]\n    outs: [out/plot.png]\n```\n')
    try:
        repro_run.main(['--plan-root', str(root), 'build', '--only', '06-figure#plot'])
    except SystemExit as exc:
        assert not exc.code
    yield from serve(base, root)


def open_page(browser, url, path='', theme='light', viewport='wide', **nav):
    width, height = VIEWPORTS[viewport]
    page = browser.new_page(viewport={'width': width, 'height': height})
    page.add_init_script(f"localStorage.setItem('dashboard-theme', '{theme}')")
    nav = {'layout': 'tree', 'expanded': EXPANDED, **nav}
    page.goto(f'{url}/#/{path}?repro=' + quote(json.dumps(nav)))
    return page


def load_preview(page):
    """Click the file page's Preview button when it has one, and wait for the slot to fill."""
    button = page.locator('#repro-detail [data-rp-action=file-preview]')
    if button.count():
        button.click()
    page.wait_for_function("() => { const s = document.querySelector('#repro-detail .repro-file-preview');"
                           " return s && !/Loading/.test(s.textContent) && ![...s.querySelectorAll('img')].some(i => !i.complete); }")


SHOTS = os.environ.get('READER_ANATOMY_SHOTS')


@pytest.mark.skipif(not SHOTS, reason='READER_ANATOMY_SHOTS names no directory')
@pytest.mark.parametrize('theme,viewport,layout', [('light', 'wide', 'tree'), ('dark', 'wide', 'tree'),
                                                   ('light', 'wide', 'graph'), ('light', 'narrow', 'tree')])
def test_screenshots(browser, site, theme, viewport, layout):
    out = Path(SHOTS)
    out.mkdir(parents=True, exist_ok=True)
    suffix = f'{layout}-{theme}-{VIEWPORTS[viewport][0]}'
    page = open_page(browser, site['url'], '02-model', theme, viewport, layout=layout)
    page.wait_for_selector('#active-node .repro-steps')
    page.wait_for_timeout(400)
    page.screenshot(path=str(out / f'task-reader-{suffix}.png'))
    page.evaluate("revealReproStep('vendor-join')")
    at_step(page, 'vendor-join')
    page.wait_for_timeout(300)
    page.screenshot(path=str(out / f'step-reader-{suffix}.png'))
    for name, path in (('table', 'Data/survey.csv'), ('image', 'out/plot.png')):
        page.evaluate('p => inspectFile(p, true)', path)
        at_file(page, path)
        page.wait_for_selector('#repro-detail .rp-fresh-evidence p:not(.repro-hint), #repro-detail .rp-fresh-evidence .rp-fresh-recorded')
        page.wait_for_timeout(300)
        page.screenshot(path=str(out / f'file-reader-{name}-{suffix}.png'))
        load_preview(page)
        page.wait_for_timeout(300)
        page.screenshot(path=str(out / f'file-reader-{name}-preview-{suffix}.png'))
    # An output's Freshness: the writer and each reader once, with its own evidence.
    page.evaluate("inspectFile('out/clean.csv', true)")
    at_file(page, 'out/clean.csv')
    page.wait_for_selector('#repro-detail .rp-fresh-evidence p:not(.repro-hint), #repro-detail .rp-fresh-evidence .rp-fresh-recorded')
    page.evaluate("document.querySelector('#repro-detail .repro-freshness').scrollIntoView({block: 'start'})")
    page.wait_for_timeout(300)
    page.screenshot(path=str(out / f'file-reader-freshness-{suffix}.png'))
    page.close()
    if layout == 'graph':
        page = open_page(browser, site['url'], '02-model', theme, viewport, layout='graph')
        node = page.locator('#repro-node-vendor-join')
        node.wait_for()
        node.hover()
        page.wait_for_selector('#rp-explain-card .rp-explain-reason .rp-causes')
        page.wait_for_timeout(300)
        page.screenshot(path=str(out / f'hover-card-{suffix}.png'))
        page.close()


# Computed styles of every anatomy part in the reader (and the explain card, when open).
STYLES = r"""() => {
  const pick = (sel, keys) => [...document.querySelectorAll(sel)].filter(e => e.getClientRects().length).map(e => {
    const s = getComputedStyle(e), r = {}; keys.forEach(k => r[k] = k === 'height' ? Math.round(e.getBoundingClientRect().height) : s[k]); return r; });
  const font = ['fontFamily', 'fontSize', 'fontWeight', 'color'];
  return { kind: pick('#task-preview .reader-kind', font.concat('textTransform')), title: pick('#task-preview .reader-title', font),
    slug: pick('#task-preview .reader-slug', font), button: pick('#task-preview .reader-btn', ['fontFamily', 'fontSize', 'fontWeight', 'height']),
    section: pick('#task-preview .reader-section-title', font),
    card: { kind: pick('#rp-explain-card .reader-kind', font.concat('textTransform')), title: pick('#rp-explain-card .reader-title', ['fontFamily', 'fontWeight', 'color']),
            slug: pick('#rp-explain-card .reader-slug', font), button: pick('#rp-explain-card .reader-btn', ['fontFamily', 'fontSize', 'fontWeight', 'height']) } };
}"""


def one(rows):
    """The single distinct value a style list holds."""
    distinct = {json.dumps(r, sort_keys=True) for r in rows}
    assert len(distinct) == 1, distinct
    return json.loads(distinct.pop())


@pytest.mark.parametrize('layout', ['tree', 'graph'])
@pytest.mark.parametrize('viewport', list(VIEWPORTS))
def test_readers_share_one_header_action_row_and_section_style(browser, site, layout, viewport):
    page = open_page(browser, site['url'], '02-model', viewport=viewport, layout=layout)
    page.wait_for_selector('#active-node .repro-steps .reader-section-title')
    page.wait_for_selector('#active-node .reader-actions .rp-build-chip')
    page.evaluate("document.getElementById('dag-task-relations').open = true")
    seen = {'task': page.evaluate(STYLES)}
    page.evaluate("revealReproStep('vendor-join')")
    at_step(page, 'vendor-join')
    seen['step'] = page.evaluate(STYLES)
    page.evaluate("inspectFile('Data/survey.csv', true)")
    at_file(page, 'Data/survey.csv')
    seen['file'] = page.evaluate(STYLES)
    for part in ('kind', 'title', 'slug', 'button', 'section'):
        assert all(seen[r][part] for r in seen), part
        one(sum((seen[r][part] for r in seen), []))
    # Every command, Back included, is a text-face button of one height.
    button = one(sum((seen[r]['button'] for r in seen), []))
    assert 'Plex Sans' in button['fontFamily'] and button['height'] == 30
    assert 'Serif' in one(seen['task']['title'])['fontFamily']
    # The header's parts come in one order in each reader, the actions directly under it.
    order = page.evaluate("""() => [...document.querySelector('#repro-detail article').children].map(e => e.className.split(' ')[0])""")
    assert order[:4] == ['reader-head', 'reader-actions', 'repro-detail-section', 'repro-detail-section']
    page.close()
    if layout == 'graph' and viewport == 'wide':
        page = open_page(browser, site['url'], '02-model', viewport=viewport, layout='graph')
        node = page.locator('#repro-node-vendor-join')
        node.wait_for()
        node.hover()
        page.wait_for_selector('#rp-explain-card .rp-explain-reason .rp-causes')
        card = page.evaluate(STYLES)['card']
        assert one(card['kind']) == one(seen['step']['kind']) and one(card['slug']) == one(seen['step']['slug'])
        assert one(card['button']) == button
        title = one(seen['step']['title'])
        assert one(card['title']) == {k: title[k] for k in ('fontFamily', 'fontWeight', 'color')}
        assert page.locator('#rp-explain-card .reader-meta .repro-step-state').inner_text().split() == ['◐', 'stale', '·', 'upstream']
        page.close()


# Every step name Freshness shows, outside the writer's causes and the hash evidence.
FRESHNESS_NAMES = r"""() => [...document.querySelectorAll('#repro-detail .repro-freshness :is(.fn-step, [data-rp-action=related])')]
  .filter(e => !e.closest('.fn-causes, .rp-fresh-evidence')).map(e => e.dataset.value)"""


def test_file_page_states_each_fact_once(browser, site):
    """Header, actions, Preview, Freshness; the writer and every reader listed once, inside Freshness."""
    evidence = {'out/clean.csv': {'merge': 'unchanged since it last ran', 'vendor-join': 'unchanged since it last ran'},
                'Data/survey.csv': {'clean': 'changed since it last ran', 'wide-8': 'changed since it last ran'}}
    page = open_page(browser, site['url'], '02-model')
    page.wait_for_selector('#active-node .repro-steps')
    for path, writers, readers in [('out/clean.csv', ['clean'], ['merge', 'vendor-join']),
                                   ('Data/survey.csv', [], ['clean'] + [f'wide-{i}' for i in range(1, 9)])]:
        page.evaluate('p => inspectFile(p, true)', path)
        at_file(page, path)
        page.evaluate("document.querySelectorAll('#repro-detail details').forEach(d => d.open = true)")
        order = page.evaluate("""() => [...document.querySelector('#repro-detail article').children].map(e =>
          e.matches('header') ? 'header' : e.matches('.reader-actions') ? 'actions' : (e.querySelector('.reader-section-title') || {}).textContent)""")
        assert order[:4] == ['header', 'actions', 'Preview', 'Freshness'], order
        steps = page.locator('#repro-detail .fn-step').evaluate_all('els => els.map(e => e.dataset.value)')
        assert sorted(steps) == sorted(writers + readers) and len(steps) == len(set(steps)), steps
        assert page.locator('#repro-detail .fn-in .fn-step').evaluate_all('els => els.map(e => e.dataset.value)') == writers
        assert page.locator('#repro-detail .repro-freshness .fn-step').count() == len(steps)
        assert page.locator('#repro-detail .rp-fresh-readers, #repro-detail > article > .fn-in, #repro-detail > article > .fn-out').count() == 0
        # Freshness names each step once: the summary counts, and each row carries its own evidence.
        named = page.evaluate(FRESHNESS_NAMES)
        assert len(named) == len(set(named)) and sorted(named) == sorted(writers + readers), named
        summary = page.locator('#repro-detail .repro-freshness > .rp-causes').inner_text()
        assert not [n for n in writers + readers if re.search(rf'\b{re.escape(n)}\b', summary)], summary
        for name, said in evidence[path].items():
            row = page.locator('#repro-detail .fn-row', has=page.locator(f'.fn-step[data-value="{name}"]'))
            assert row.locator('.fn-evidence').inner_text() == said, (path, name)
    page.close()


PREVIEW_REQUESTS = ('/api/file-peek', '/api/data-preview')
SLOT = "() => { const r = document.querySelector('#repro-detail .repro-file-preview').getBoundingClientRect(); return [Math.round(r.top), Math.round(r.height)]; }"


@pytest.mark.parametrize('viewport', list(VIEWPORTS))
def test_preview_loads_on_click_into_a_fixed_slot(browser, site, viewport):
    page = open_page(browser, site['url'], '02-model', viewport=viewport)
    requests = []
    page.on('request', lambda r: requests.append(r.url))
    page.wait_for_selector('#active-node .repro-steps')
    for path, kind, loaded in [('out/report.txt', 'Text', '.file-peek-text'), ('out/plot.png', 'Figure', 'img'),
                               ('Data/survey.csv', 'Data', '.data-preview-scroll tbody tr')]:
        page.evaluate('p => inspectFile(p, true)', path)
        at_file(page, path)
        page.wait_for_timeout(300)
        assert not [u for u in requests if any(p in u for p in PREVIEW_REQUESTS)], path
        slot = page.locator('#repro-detail .repro-file-preview')
        assert slot.locator('.reader-preview-meta').inner_text().startswith(kind + ' · '), path
        before = page.evaluate(SLOT)
        scroll = page.evaluate("document.getElementById('task-preview').scrollTop")
        slot.get_by_role('button').click()
        slot.locator(loaded).first.wait_for()
        if kind == 'Figure':
            page.wait_for_function("() => document.querySelector('#repro-detail .repro-file-preview img').complete")
        assert page.evaluate(SLOT) == before, path
        assert page.evaluate("document.getElementById('task-preview').scrollTop") == scroll
        assert any('/api/file-peek' in u for u in requests)
        # Keyboard focus moves into the slot the button filled.
        assert page.evaluate("document.activeElement.closest('#repro-detail .repro-file-preview') !== null"), path
        requests.clear()
    # An online-only file shows its note in place of the button, and reads nothing.
    page.evaluate("inspectFile('Data/vendor.csv', true)")
    at_file(page, 'Data/vendor.csv')
    slot = page.locator('#repro-detail .repro-file-preview')
    assert 'Online-only here (2.3 MiB)' in slot.inner_text() and slot.get_by_role('button').count() == 0
    page.close()
    assert not [u for u in requests if any(p in u for p in PREVIEW_REQUESTS)]


def test_closing_a_hover_does_not_cancel_the_reader_pdf(browser, site):
    page = open_page(browser, site['url'], '06-figure')
    page.wait_for_selector('#active-node .repro-steps')
    page.evaluate("inspectFile('Data/guide.pdf', true)")
    at_file(page, 'Data/guide.pdf')
    # Dismiss the tooltip while the reader is still importing PDF.js.
    def dismiss_hover(route):
        page.keyboard.press('Escape')
        route.continue_()

    page.route('**/static/pdf.min.mjs', dismiss_hover)
    slot = page.locator('#repro-detail .repro-file-preview')
    slot.get_by_role('button').click()
    slot.locator('img[src^="data:image/png"]').wait_for(timeout=5000)
    page.close()


def test_live_refresh_keeps_a_preview_until_the_file_changes(browser, site):
    page = open_page(browser, site['url'], '02-model')
    page.wait_for_selector('#active-node .repro-steps')
    page.evaluate("inspectFile('out/report.txt', true)")
    at_file(page, 'out/report.txt')
    load_preview(page)
    loaded = '#repro-detail .repro-file-preview .file-peek-text'
    page.evaluate('renderReproView(true)')
    page.wait_for_timeout(500)
    assert page.locator(loaded).count() == 1
    path = site['root'].parent / 'out/report.txt'
    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000_000))
    try:
        page.evaluate('renderReproView(true)')
        page.wait_for_selector('#repro-detail .repro-file-preview [data-rp-action=file-preview]')
        assert page.locator(loaded).count() == 0
    finally:
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    page.close()


def test_standalone_export_says_no_preview_offline(browser, site, tmp_path):
    export = dashboard.generate_dashboard(site['root'], tmp_path / 'dashboard.html')
    page = browser.new_page(viewport={'width': 1400, 'height': 900})
    page.goto(export.as_uri() + '#/01-clean?repro=' + quote(json.dumps({'layout': 'tree', 'file': 'Data/survey.csv'})))
    at_file(page, 'Data/survey.csv')
    slot = page.locator('#repro-detail .repro-file-preview')
    assert 'No preview is available in the offline export.' in slot.inner_text() and slot.get_by_role('button').count() == 0
    assert page.locator('#active-node .reader-actions .rp-build-chip, #repro-detail .rp-build-chip').count() == 0
    page.close()


# Every word of the step table's names, reasons and output paths sits on one line,
# and nothing in the table overflows its reader.
STEP_TABLE = r"""() => {
  const host = document.querySelector('#active-node .repro-steps'), split = [];
  host.querySelectorAll('tbody td').forEach(td => {
    const walker = document.createTreeWalker(td, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) {
      const node = walker.currentNode, re = /\S+/g; let m;
      if (!node.parentElement.getClientRects().length) continue;
      while ((m = re.exec(node.textContent))) {
        const range = document.createRange(); range.setStart(node, m.index); range.setEnd(node, m.index + m[0].length);
        const lines = new Set([...range.getClientRects()].filter(r => r.width).map(r => Math.round(r.top)));
        if (lines.size > 1) split.push(m[0]);
      }
    }
  });
  const chips = [...host.querySelectorAll('.ref')].map(c => [c.querySelector('.ref-name').textContent, c.scrollWidth <= c.clientWidth || getComputedStyle(c).textOverflow === 'ellipsis']);
  return { width: Math.round(host.getBoundingClientRect().width), overflow: host.scrollWidth - host.clientWidth, split, chips,
           stacked: getComputedStyle(host.querySelector('tr')).display === 'grid' };
}"""


@pytest.mark.parametrize('layout,viewport', [('graph', 'wide'), ('tree', 'narrow'), ('tree', 'wide')])
def test_step_table_fits_the_reader(browser, site, layout, viewport):
    page = open_page(browser, site['url'], '02-model', viewport=viewport, layout=layout)
    page.wait_for_selector('#active-node .repro-steps tbody tr')
    got = page.evaluate(STEP_TABLE)
    assert got['overflow'] <= 0 and got['split'] == [], got
    assert all(fits for _, fits in got['chips']) and len(got['chips']) >= 9, got
    assert got['stacked'] == (got['width'] <= 600), got
    if layout == 'graph':
        assert got['width'] <= 420 and page.evaluate("document.getElementById('task-preview').getBoundingClientRect().width") <= 420
    page.close()
