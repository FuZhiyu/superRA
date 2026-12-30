"""Reader anatomy: the task, step and file readers and the hover card share one header, action row and section style.

uv run --script tests/run_tests.py \
  skills/task-tree/scripts/tests/test_reader_anatomy_browser.py

Runs on the readable-staleness fixture plus a figure. With READER_ANATOMY_SHOTS=<dir>
set, also saves screenshots of the three readers and the hover card.
"""
import json
import os
import struct
import sys
import zlib
from pathlib import Path
from urllib.parse import quote

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _dashboard_export  # noqa: E402
import repro_run  # noqa: E402
from dashboard_fixtures import browser  # noqa: E402,F401
from test_dag_workspace_browser import _tiny_pdf  # noqa: E402
from test_readable_staleness_browser import (  # noqa: E402,F401
    TASKS, at_file, at_step, build_fixture, serve)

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
    chart = (b'0.5 G 0.6 w 15 90 m 15 12 l 190 12 l S '
             b'0.10 0.44 0.49 RG 1.6 w 15 30 m 47 37 l 75 28 l 101 63 l 135 45 l 164 56 l 190 82 l S '
             b'0.72 0.34 0.19 RG 15 55 m 47 63 l 75 46 l 101 51 l 135 36 l 164 45 l 190 31 l S')
    (base / 'Data/guide.pdf').write_bytes(_tiny_pdf(chart))
    panel = Path(__file__).resolve().parents[4] / 'tests/fixtures/data-preview/panel.arrow'
    (base / 'Data/panel.arrow').write_bytes(panel.read_bytes())
    (root / '06-figure').mkdir()
    (root / '06-figure/task.md').write_text('---\ntitle: Draw the figure\nstatus: in-progress\n---\n\n## Objective\n\nDraw the [monthly returns](../../Data/panel.arrow) by month.\n\n'
                                            '## Reproduction\n\n```yaml\nsteps:\n  - name: plot\n    title: "Plot A & B"\n    description: "Show <both> series."\n    cmd: cp Data/plot.png out/plot.png\n'
                                            '    deps: [Data/plot.png, Data/guide.pdf]\n    outs: [out/plot.png]\n'
                                            '  - name: verify-plot\n    kind: check\n    cmd: test -s out/plot.png\n'
                                            '    deps: [out/plot.png, Data/guide.pdf, Data/plot.png, Data/panel.arrow]\n```\n')
    try:
        repro_run.main(['--task-root', str(root), 'build', '--only', '06-figure#plot'])
    except SystemExit as exc:
        assert not exc.code
    # This output exists even though its step has no saved run.
    (base / 'out/appendix.txt').write_text('Sample rules\n')
    yield from serve(base, root)


def open_page(browser, url, path='', theme='light', viewport='wide', touch=False, **nav):
    width, height = VIEWPORTS[viewport]
    page = browser.new_page(viewport={'width': width, 'height': height}, has_touch=touch)
    page.add_init_script(f"localStorage.setItem('dashboard-theme', '{theme}')")
    nav = {'layout': 'tree', 'expanded': EXPANDED, **nav}
    page.goto(f'{url}/#/{path}?repro=' + quote(json.dumps(nav)))
    return page


def load_preview(page):
    page.wait_for_function("""() => {
      const slot = document.querySelector('#repro-detail .repro-file-preview[data-stamp]');
      return slot && !slot.dataset.pending && !slot.querySelector('.preview-loading')
        && [...slot.querySelectorAll('img')].every(i => i.complete);
    }""")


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
    for name, path in [('table', 'Data/survey.csv'), ('table-preview', 'Data/panel.arrow'),
                       ('image', 'out/plot.png'), ('image-preview', 'Data/guide.pdf')]:
        page.evaluate('p => inspectFile(p, true)', path)
        at_file(page, path)
        load_preview(page)
        assert page.locator('#repro-detail .rp-fresh-evidence').is_hidden()
        page.wait_for_timeout(300)
        page.screenshot(path=str(out / f'file-reader-{name}-{suffix}.png'))
    # An output's Steps and checks: the writer and each reader once, with its own evidence.
    page.evaluate("inspectFile('out/clean.csv', true)")
    at_file(page, 'out/clean.csv')
    assert page.locator('#repro-detail .rp-fresh-evidence').is_hidden()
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
    if layout == 'graph' and viewport == 'narrow':
        page.wait_for_selector('.repro-canvas')
        assert page.locator('#task-preview').is_hidden()
        page.locator('#navigation-toggle').click()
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
        assert page.locator('#rp-explain-card .reader-meta .repro-step-state').inner_text().split() == ['affected', '·', 'online-only']
        page.close()


# Every step name that Steps and checks shows, outside the writer's causes and the hash evidence.
FRESHNESS_NAMES = r"""() => [...document.querySelectorAll('#repro-detail .repro-freshness :is(.fn-step, [data-rp-action=related])')]
  .filter(e => !e.closest('.fn-causes, .rp-fresh-evidence')).map(e => e.dataset.value)"""


def test_file_page_states_each_fact_once(browser, site):
    """Header, actions, Preview, Steps and checks; the writer and every reader listed once, inside the last."""
    page = open_page(browser, site['url'], '02-model')
    page.wait_for_selector('#active-node .repro-steps')
    for path, writers, readers in [('out/clean.csv', ['clean'], ['merge', 'vendor-join']),
                                   ('Data/survey.csv', [], ['clean'] + [f'wide-{i}' for i in range(1, 9)])]:
        page.evaluate('p => inspectFile(p, true)', path)
        at_file(page, path)
        page.evaluate("document.querySelectorAll('#repro-detail details').forEach(d => d.open = true)")
        order = page.evaluate("""() => [...document.querySelector('#repro-detail article').children].map(e =>
          e.matches('header') ? 'header' : e.matches('.reader-actions') ? 'actions' : (e.querySelector('.reader-section-title') || {}).textContent)""")
        assert order[:4] == ['header', 'actions', 'Preview', 'Steps and checks'], order
        steps = page.locator('#repro-detail .fn-step').evaluate_all('els => els.map(e => e.dataset.value)')
        assert sorted(steps) == sorted(writers + readers) and len(steps) == len(set(steps)), steps
        assert page.locator('#repro-detail .fn-in .fn-step').evaluate_all('els => els.map(e => e.dataset.value)') == writers
        assert page.locator('#repro-detail .repro-freshness .fn-step').count() == len(steps)
        assert page.locator('#repro-detail .rp-fresh-readers, #repro-detail > article > .fn-in, #repro-detail > article > .fn-out').count() == 0
        named = page.evaluate(FRESHNESS_NAMES)
        assert len(named) == len(set(named)) and sorted(named) == sorted(writers + readers), named
        assert not page.locator('#repro-detail .repro-freshness > .rp-causes').count()
        notes = page.locator('#repro-detail .fn-evidence').all_text_contents()
        assert not notes
        assert page.locator('#repro-detail .repro-freshness > p').count() == (0 if writers else 1)
    page.close()


PREVIEW_REQUESTS = ('/api/file-peek', '/api/data-preview')



@pytest.mark.parametrize('viewport', list(VIEWPORTS))
def test_file_preview_suits_the_content_without_a_click(browser, site, viewport):
    page = open_page(browser, site['url'], '02-model', viewport=viewport)
    requests = []
    page.on('request', lambda r: requests.append(r.url) if any(p in r.url for p in PREVIEW_REQUESTS) else None)
    page.wait_for_selector('#active-node .repro-steps')
    slot = page.locator('#repro-detail .repro-file-preview')
    sizes = {}
    for path, kind, loaded in [('out/report.txt', 'Text', '.file-peek-text'), ('out/plot.png', 'Figure', 'img'),
                               ('Data/survey.csv', 'Data', '.data-preview-scroll tbody tr')]:
        requests.clear()
        page.evaluate('p => inspectFile(p, true)', path)
        at_file(page, path)
        load_preview(page)
        assert slot.locator(loaded).first.is_visible(), path
        assert slot.locator('.reader-preview-meta').inner_text().startswith(kind + ' · '), path
        assert slot.get_by_role('button').count() == 0
        assert sum('/api/file-peek' in u for u in requests) == 1
        assert page.evaluate("document.getElementById('task-preview').scrollTop") == 0
        assert not page.evaluate("!!document.activeElement.closest('.repro-file-preview')")
        sizes[kind] = slot.bounding_box()['height']
        if kind == 'Figure':
            assert slot.locator('img').evaluate('e => [e.clientWidth, e.clientHeight]') == [240, 150]
        if kind == 'Data':
            assert slot.locator('.data-preview-scroll').evaluate('e => e.scrollHeight === e.clientHeight')
    assert sizes['Text'] < sizes['Figure'] and sizes['Data'] < sizes['Figure']
    requests.clear()
    page.evaluate("inspectFile('Data/vendor.csv', true)")
    at_file(page, 'Data/vendor.csv')
    assert 'Online-only here (2.3 MiB)' in slot.inner_text() and slot.get_by_role('button').count() == 0
    assert slot.bounding_box()['height'] < sizes['Figure']
    assert not requests
    page.close()


@pytest.mark.parametrize('layout', ['tree', 'graph'])
def test_selected_pdf_fits_the_reader_and_resizes_in_place(browser, site, layout):
    if layout == 'graph':
        page = open_page(browser, site['url'], '06-figure', layout=layout, file='Data/guide.pdf')
    else:
        page = open_page(browser, site['url'], '06-figure', layout=layout)
        link = page.locator('#step-plot [data-peek="Data/guide.pdf"]').first
        link.hover()
        page.wait_for_selector('#file-peek img[src^="data:image/png"]')
        link.click()
    at_file(page, 'Data/guide.pdf')
    load_preview(page)
    canvas = page.locator('.repro-file-preview canvas')
    assert canvas.get_attribute('aria-label') == 'First page of Data/guide.pdf'
    page.evaluate("window.firstPage = document.querySelector('.repro-file-preview canvas')")
    for width, height in [(1400, 900), (1250, 550), (1400, 900)]:
        page.set_viewport_size({'width': width, 'height': height})
        page.wait_for_function("""() => {
          const pane = document.getElementById('task-preview').getBoundingClientRect();
          const chart = firstPage.getBoundingClientRect();
          return firstPage.isConnected && chart.width > 0 && chart.bottom <= pane.bottom
            && Math.abs(chart.width - 2 * chart.height) < 2
            && Math.abs(chart.left + chart.right - pane.left - pane.right) < 5;
        }""")
        if height == 900:
            page.wait_for_function('() => firstPage.clientWidth === firstPage.parentElement.clientWidth')
            assert canvas.evaluate('e => e.width >= e.clientWidth')
    if layout == 'tree':
        assert canvas.bounding_box()['width'] > 600
        page.set_viewport_size({'width': 720, 'height': 400})
        page.wait_for_function('() => firstPage.clientWidth > 360 && firstPage.getBoundingClientRect().bottom <= innerHeight')
        page.set_viewport_size({'width': 390, 'height': 844})
        page.wait_for_function('() => firstPage.isConnected && firstPage.clientWidth < 390 && firstPage.clientWidth > 300')
    page.close()


@pytest.mark.skipif(not SHOTS, reason='READER_ANATOMY_SHOTS names no directory')
@pytest.mark.parametrize('layout,width,height', [('graph', 390, 844), ('tree', 720, 400)])
def test_compact_figure_screenshots(browser, site, layout, width, height):
    page = open_page(browser, site['url'], '06-figure', viewport='narrow', touch=True, layout=layout, file='Data/guide.pdf')
    page.set_viewport_size({'width': width, 'height': height})
    page.wait_for_selector('#repro-detail .compact-figure canvas')
    page.evaluate('document.fonts.ready')
    page.wait_for_timeout(300)
    page.screenshot(path=str(Path(SHOTS) / f'file-reader-image-preview-{layout}-light-{width}.png'))
    page.close()


def test_graph_bottom_pane_keeps_the_filename_and_figure_in_view(browser, site):
    page = open_page(browser, site['url'], '06-figure', viewport='narrow', touch=True, layout='graph', file='Data/guide.pdf')
    load_preview(page)
    chart = page.locator('.repro-file-preview canvas')
    chart.wait_for()
    divider = page.locator('#dag-preview-resizer')
    page.evaluate("window.firstPage = document.querySelector('.repro-file-preview canvas')")
    for width, height in [(320, 568), (780, 405), (390, 844)]:
        page.set_viewport_size({'width': width, 'height': height})
        page.wait_for_function("""() => {
          const panel = document.querySelector('#task-preview').getBoundingClientRect();
          const r = firstPage.getBoundingClientRect();
          return firstPage.isConnected && r.width >= 180 && r.bottom <= panel.bottom
            && r.top >= panel.top && r.right <= panel.right;
        }""")
    assert page.evaluate('_reproReaderPreference') is None
    for key in ['Home', 'End']:
        divider.press(key)
        page.wait_for_function("""() => {
          const pane = document.getElementById('task-preview');
          const title = pane.querySelector('.repro-detail-title').getBoundingClientRect();
          const r = firstPage.getBoundingClientRect();
          return firstPage.isConnected && pane.scrollTop === 0 && r.width > 0
            && title.top >= pane.getBoundingClientRect().top && title.bottom <= r.top
            && r.bottom <= pane.getBoundingClientRect().bottom && pane.scrollWidth === pane.clientWidth;
        }""")
    page.wait_for_function('() => firstPage.clientWidth > 300')
    page.close()


def test_closing_a_hover_does_not_cancel_the_reader_pdf(browser, site):
    page = open_page(browser, site['url'], '06-figure')
    page.wait_for_selector('#active-node .repro-steps')

    def dismiss_hover(route):
        page.keyboard.press('Escape')
        route.continue_()

    page.route('**/static/pdf.min.mjs', dismiss_hover)
    page.evaluate("inspectFile('Data/guide.pdf', true)")
    at_file(page, 'Data/guide.pdf')
    page.locator('#repro-detail .repro-file-preview canvas').wait_for(timeout=5000)
    page.close()


def test_live_refresh_keeps_a_preview_until_the_file_changes(browser, site):
    page = open_page(browser, site['url'], '02-model')
    page.wait_for_selector('#active-node .repro-steps')
    page.evaluate("inspectFile('out/report.txt', true)")
    at_file(page, 'out/report.txt')
    load_preview(page)
    loaded = '#repro-detail .repro-file-preview .file-peek-text'
    page.locator(loaded).evaluate('e => window.originalPreview = e')
    with page.expect_response('**/api/file-peek?*'):
        page.evaluate('renderReproView(true)')
    load_preview(page)
    assert page.locator(loaded).evaluate('e => e === originalPreview')
    path = site['root'].parent / 'out/report.txt'
    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000_000))
    try:
        page.evaluate('renderReproView(true)')
        page.wait_for_function('() => !originalPreview.isConnected')
        load_preview(page)
        assert page.locator(loaded).count() == 1
    finally:
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    page.close()


def test_switching_files_discards_pending_preview_and_offers_retry_on_error(browser, site):
    page = open_page(browser, site['url'], '06-figure')
    page.wait_for_selector('#active-node .repro-steps')
    page.evaluate("""() => {
      const peek = readerPeek;
      readerPeek = (path, signal) => {
        if (path === 'out/plot.png') {
          window.pending = signal;
          return new Promise(resolve => window.finishPeek = resolve);
        }
        readerPeek = peek;
        return Promise.reject(new Error('Preview unavailable.'));
      };
      inspectFile('out/plot.png', true);
    }""")
    page.locator('.repro-file-preview .preview-loading').wait_for()
    page.evaluate("inspectFile('out/report.txt', true)")
    slot = page.locator('.repro-file-preview')
    slot.get_by_role('button', name='Retry').click()
    load_preview(page)
    assert page.evaluate('pending.aborted')
    page.evaluate("finishPeek({exists:true, kind:'text', head:'Discard this'})")
    assert slot.locator('.file-peek-text').is_visible() and 'Discard this' not in slot.inner_text()
    assert not slot.get_by_role('button').count()
    page.close()


def test_standalone_export_says_no_preview_offline(browser, site, tmp_path):
    export = _dashboard_export.generate_dashboard(site['root'], tmp_path / 'dashboard.html')
    page = browser.new_page(viewport={'width': 1400, 'height': 900})
    page.goto(export.as_uri() + '#/01-clean?repro=' + quote(json.dumps({'layout': 'tree', 'file': 'Data/survey.csv'})))
    at_file(page, 'Data/survey.csv')
    slot = page.locator('#repro-detail .repro-file-preview')
    assert 'No preview is available in the offline export.' in slot.inner_text() and slot.get_by_role('button').count() == 0
    assert page.locator('#repro-build-status, .rp-build-chip').count() == 0
    assert not page.evaluate('reproActionsOn()')
    page.close()


# Every word of the step cards’ names, reasons and file paths sits on one line,
# and nothing in the cards overflows its reader.
STEP_CARDS = r"""() => {
  const host = document.querySelector('#active-node .repro-steps'), split = [];
  host.querySelectorAll('.step-card').forEach(td => {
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
           stacked: getComputedStyle(host.querySelector('.step-io')).gridTemplateColumns.split(' ').length === 1 };
}"""


@pytest.mark.parametrize('layout,viewport', [('graph', 'wide'), ('tree', 'narrow'), ('tree', 'wide')])
def test_step_cards_fit_the_reader(browser, site, layout, viewport):
    page = open_page(browser, site['url'], '02-model', viewport=viewport, layout=layout)
    page.wait_for_selector('#active-node .repro-steps .step-card')
    got = page.evaluate(STEP_CARDS)
    assert got['overflow'] <= 0 and got['split'] == [], got
    assert all(fits for _, fits in got['chips']) and len(got['chips']) >= 4, got
    assert got['stacked'] == (got['width'] < 494), got
    if layout == 'graph':
        assert got['width'] <= 420 and page.evaluate("document.getElementById('task-preview').getBoundingClientRect().width") <= 420
    page.close()


def test_step_titles_disclosures_and_original_declaration(browser, site):
    page = open_page(browser, site['url'], '06-figure', layout='graph')
    card = page.locator('#step-plot')
    assert card.locator('.step-title').inner_text() == 'Plot A & B'
    assert card.locator('.step-description').inner_text() == 'Show <both> series.'
    assert card.locator('.step-command').is_hidden()
    assert page.locator('.repro-source').is_hidden()
    card.locator('.step-run > summary').press('Enter')
    assert card.locator('.step-command').inner_text() == 'cp Data/plot.png out/plot.png'
    assert card.locator('.step-run .ref-name').count() == 0
    card.locator('.step-run > summary').press('Space')
    assert page.locator('#repro-node-plot .repro-node-name').inner_text() == 'Plot A & B'
    for query in ['plot a & b', 'both', 'plot']:
        assert page.evaluate("q => runSearch(q).some(r => r.kind === 'Step' && r.step === 'plot')", query)
    check = page.locator('#step-verify-plot.is-check')
    assert check.locator('.step-files-label').all_inner_texts() == ['Inputs']
    assert check.locator('.file-type-label').all_inner_texts() == ['Data', 'Figure']
    assert check.locator('.step-list summary').count() == 0
    assert check.locator('.step-list .file-target:not(.ref-file)').count() == 0
    assert check.locator('.file-target:visible').evaluate_all('rows=>rows.map(r=>r.dataset.value)') == [
        'Data/panel.arrow', 'out/plot.png', 'Data/guide.pdf', 'Data/plot.png']
    assert card.locator('.file-type-label').count() == 0
    source = page.locator('.repro-source .commentable-block[data-block="0"] pre')
    assert source.count() == 1 and not source.is_visible()
    card.locator('.repro-step-name').press('Enter')
    at_step(page, 'plot')
    assert page.locator('#repro-detail .reader-title').inner_text() == 'Plot A & B'
    assert page.locator('#repro-detail .step-description').inner_text() == 'Show <both> series.'
    page.locator('#repro-detail [data-rp-action=declaration]').click()
    source.wait_for()
    assert 'name: plot' in source.inner_text()
    page.close()


@pytest.mark.parametrize('theme,viewport', [('light', 'wide'), ('dark', 'narrow')])
def test_file_source_uses_the_same_task_and_step_rows(browser, site, theme, viewport):
    """The parent has workflow status. Only the producing step reports freshness."""
    phone = viewport == 'narrow'
    page = open_page(browser, site['url'], '06-figure', theme, viewport, touch=phone)
    step = page.locator('#step-plot .record-step')
    step.wait_for()
    page.evaluate("document.fonts.ready")
    title_style = """el => {
      const s = getComputedStyle(el.querySelector('.record-title'));
      return [s.fontSize, s.fontWeight, s.fontFamily, s.color];
    }"""
    declaration = step.evaluate(title_style)
    source_file = page.locator('#step-plot .ref-file[data-value="out/plot.png"]')
    source_file.tap() if phone else source_file.press('Enter')
    at_file(page, 'out/plot.png')
    source = page.locator('#repro-detail .fn-in .record-card')
    parent = source.locator('.record-task')
    producer = source.locator('.record-step')
    assert source.locator('.record-kind').all_inner_texts() == ['Task', 'Step']
    assert parent.locator('.record-title').inner_text() == 'Draw the figure'
    assert parent.locator('.badge').inner_text() == 'in-progress'
    assert parent.locator('.repro-step-state').count() == 0
    assert producer.locator('.record-title').inner_text() == 'Plot A & B'
    assert producer.locator('.repro-step-state').inner_text() == 'fresh'
    assert parent.get_attribute('data-value') == '06-figure'
    assert producer.get_attribute('data-value') == 'plot'
    assert page.locator('#repro-detail .rp-file-context').count() == 0
    assert producer.evaluate(title_style) == declaration
    assert source.evaluate("""el => {
      const [task, step] = el.querySelectorAll('.record-title');
      const badges = [...el.querySelectorAll('.badge,.repro-step-state')].map(e => {
        const s = getComputedStyle(e);
        return [s.font, s.padding, s.borderRadius, e.offsetHeight].join('|');
      });
      return parseFloat(getComputedStyle(task).fontSize) > parseFloat(getComputedStyle(step).fontSize)
        && badges.length === 2 && badges[0] === badges[1] && el.scrollWidth <= el.clientWidth;
    }""")
    if phone:
        assert min(b.bounding_box()['height'] for b in (parent, producer)) >= 40
        producer.tap()
    else:
        producer.press('Enter')
    at_step(page, 'plot')
    page.locator('#reader-back [data-rp-action]').first.click()
    at_file(page, 'out/plot.png')
    parent.press('Enter')
    page.wait_for_selector('.active-node-body[data-path="06-figure"]')
    page.close()


def test_prose_record_chips_preserve_authored_labels_and_follow_title_changes(browser, site):
    page = open_page(browser, site['url'], '06-figure')
    page.locator('#step-plot').wait_for()
    page.evaluate("""() => {
      const box = document.createElement('div');
      box.id = 'citations';
      box.innerHTML = renderMarkdown('[06-figure](task.md) [the *figure*](task.md) '
        + '[plot](#step-plot) [our results](#step-plot)', 'Objective', '06-figure');
      document.getElementById('active-node').append(box);
    }""")
    box = page.locator('#citations')
    assert box.locator('a.ref-task .ref-name').all_inner_texts() == ['Draw the figure', 'the figure']
    assert box.locator('a.ref-task em').inner_text() == 'figure'
    assert box.locator('a.ref-task[data-status=in-progress] .rp-task-mark').count() == 2
    assert box.locator('a.ref-step .ref-name').all_inner_texts() == ['Plot A & B', 'our results']
    page.evaluate("""() => {
      workspaceStepIndex().byName.plot.title = 'A revised figure';
      refreshProseRefs();
    }""")
    assert box.locator('a.ref-step .ref-name').all_inner_texts() == ['A revised figure', 'our results']
    assert box.locator('a.ref-step').first.get_attribute('href') == '#/06-figure?step=plot'
    box.locator('a.ref-step').last.press('Enter')
    at_step(page, 'plot')
    page.close()


def test_press_and_hold_previews_a_file_and_tap_still_opens_it(browser, site):
    page = open_page(browser, site['url'], '06-figure', 'dark', 'narrow', touch=True)
    chip = page.locator('#step-plot .ref[data-peek="Data/guide.pdf"]')
    chip.wait_for()
    page.evaluate('document.fonts.ready')
    chip.scroll_into_view_if_needed()
    box = chip.bounding_box()
    point = {'x': box['x'] + box['width'] / 2, 'y': box['y'] + box['height'] / 2}
    cdp = page.context.new_cdp_session(page)

    def finger(action, *points):
        cdp.send('Input.dispatchTouchEvent', {'type': 'touch' + action, 'touchPoints': list(points)})

    url = page.url
    finger('Start', point)
    finger('Cancel')
    page.wait_for_timeout(550)
    assert not page.locator('#file-peek').count()
    finger('Start', point)
    preview = page.locator('#file-peek')
    preview.wait_for(timeout=3000)
    finger('End')
    preview.locator('img[src^="data:image/png"]').wait_for()
    rect = preview.bounding_box()
    assert rect['y'] + rect['height'] <= box['y'] or rect['y'] >= box['y'] + box['height']
    assert 0 <= rect['x'] and rect['x'] + rect['width'] <= page.viewport_size['width']
    assert page.url == url
    preview.tap()
    assert preview.count() == 0 and page.url == url
    chip.tap()
    at_file(page, 'Data/guide.pdf')
    page.close()


def test_prose_and_card_open_the_same_file(browser, site, tmp_path):
    page = open_page(browser, site['url'], '02-model')
    link = page.locator('#active-node a.ref-file[data-ref-file="out/clean.csv"][data-state=stale]')
    assert link.locator('.ref-name').inner_text() == 'clean sample'
    assert link.get_attribute('data-peek') == 'out/clean.csv'
    page.evaluate('document.fonts.ready')
    # The initial status response animates the chip from neutral to stale.
    def settled_tint(chip):
        return chip.evaluate("""async el => {
            await Promise.all(el.getAnimations().map(animation => animation.finished))
            return getComputedStyle(el).backgroundColor
        }""")

    tint = settled_tint(link)
    assert tint != settled_tint(page.locator('a.ref-file[data-ref-file="Data/vendor.csv"]'))
    link.hover()
    page.wait_for_selector('#file-peek tbody td', timeout=5000)
    assert page.locator('#file-peek .reader-state').inner_text().strip() == 'stale'
    assert settled_tint(link) == tint
    page.keyboard.press('Escape')
    link.click()
    at_file(page, 'out/clean.csv')
    page.locator('#reader-back [data-rp-action=file-close]').click()
    page.locator('#step-merge .file-target[data-value="out/clean.csv"]').click()
    at_file(page, 'out/clean.csv')
    page.close()
    export = _dashboard_export.generate_dashboard(site['root'], tmp_path / 'task.html', root='02-model')
    page = browser.new_page()
    page.goto(export.as_uri())
    link = page.locator('#active-node a.ref-file[data-ref-file="out/clean.csv"]')
    assert link.get_attribute('data-peek') is None
    link.click()
    at_file(page, 'out/clean.csv')
    page.close()


def test_arrow_link_aligns_and_caches_a_small_hover_sample(browser, site):
    page = open_page(browser, site['url'], '06-figure')
    link = page.locator('#active-node a.ref-file[data-ref-file="Data/panel.arrow"]')
    link.wait_for()
    page.evaluate('document.fonts.ready')
    # Measure actual text, without inserting a probe that can change the line box.
    delta = link.evaluate("""link => {
        const pen = document.createElement('canvas').getContext('2d');
        const baseline = node => {
            const range = document.createRange();
            range.selectNodeContents(node);
            pen.font = getComputedStyle(node.nodeType === 3 ? node.parentElement : node).font;
            return range.getBoundingClientRect().top + pen.measureText('x').fontBoundingBoxAscent;
        };
        return baseline(link.previousSibling) - baseline(link.querySelector('.ref-name'));
    }""")
    assert abs(delta) <= 1
    requests = []
    page.on('request', lambda req: requests.append(req.url) if '/api/data-preview' in req.url else None)
    link.hover()
    page.mouse.move(2, 2)
    page.wait_for_timeout(400)
    assert not requests and not page.locator('#file-peek').count()
    link.hover()
    sample = page.locator('#file-peek tbody tr')
    sample.first.wait_for(timeout=10000)
    assert sample.count() == 5 and len(requests) == 1
    assert page.locator('#file-peek .reader-state').inner_text().strip() == 'external input'
    assert 'Arrow ·' in page.locator('#file-peek').inner_text()
    page.mouse.move(2, 2)
    link.hover()
    sample.first.wait_for()
    assert len(requests) == 1
    panel = site['root'].parent / 'Data/panel.arrow'
    stat = panel.stat()
    try:
        page.mouse.move(2, 2)
        os.utime(panel, ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000_000))
        link.hover()
        sample.first.wait_for()
        assert len(requests) == 2
    finally:
        os.utime(panel, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    link.click()
    at_file(page, 'Data/panel.arrow')
    load_preview(page)
    table = page.locator('#repro-detail .data-preview-scroll')
    table.wait_for(timeout=10000)
    assert len(requests) == 3 and table.locator('tbody tr').count() == 50
    assert table.locator('thead tr').first.inner_text().split() == ['id', 'label', 'items']
    table.focus()
    table.evaluate("el => el.addEventListener('scrollend', () => window.sampleTop = el.scrollTop, {once:true})")
    table.press('PageDown')
    page.wait_for_function('() => window.sampleTop > 0')
    with page.expect_response('**/api/file-peek?*'):
        page.evaluate('renderReproView(true)')
    load_preview(page)
    assert table.evaluate('el => el === document.activeElement && el.scrollTop === window.sampleTop')
    assert len(requests) == 3
    page.close()


def test_graph_unavailable_keeps_the_yaml_visible(browser, site):
    page = browser.new_page()
    page.route('**/api/repro/graph*', lambda route: route.abort())
    page.goto(site['url'] + '/#/02-model')
    source = page.locator('#active-node [data-section="Reproduction"] pre')
    assert 'name: merge' in source.inner_text()
    assert source.is_visible() and page.locator('.repro-steps').count() == 0
    page.close()


def test_leaving_slow_hover_releases_reader_and_discards_result(browser, site, monkeypatch):
    import threading
    import _data_preview

    started, released = threading.Event(), threading.Event()
    original = _data_preview._read_until_limit

    def slow(process, cancelled=None):
        started.set()
        if cancelled is not None and cancelled.wait(5):
            released.set()
        return original(process, cancelled)

    monkeypatch.setattr(_data_preview, '_read_until_limit', slow)
    page = open_page(browser, site['url'], '06-figure')
    link = page.locator('#active-node a.ref-file')
    link.hover()
    page.locator('#file-peek .preview-loading:has-text("Loading rows")').wait_for()
    assert started.wait(2)
    page.mouse.move(2, 2)
    page.wait_for_selector('#file-peek', state='detached')
    assert released.wait(2)
    assert _data_preview._reader_slot.acquire(timeout=2)
    _data_preview._reader_slot.release()
    assert page.evaluate('_peekTables.size') == 0
    page.close()


def test_online_only_file_shows_a_cloud_without_decoding(browser, site):
    page = open_page(browser, site['url'], '02-model')
    requests = []
    page.on('request', lambda req: requests.append(req.url))
    link = page.locator('a.ref-file[data-ref-file="Data/vendor.csv"]')
    for el in [link, page.locator('#step-vendor-join .file-target[data-value="Data/vendor.csv"]')]:
        assert el.locator('.repro-cloud').count() == 1
        assert el.locator('.rp-ft path').first.evaluate('e => getComputedStyle(e).strokeDasharray') == 'none'
    assert not page.locator('a.ref-file[data-ref-file="out/clean.csv"] [data-online-only]').count()
    link.hover()
    page.locator('#file-peek .repro-hint:has-text("Online-only here")').wait_for()
    assert not page.locator('#file-peek .preview-loading').count()
    assert not any('/api/data-preview' in url or '/files/' in url for url in requests)
    page.close()


def test_hover_cache_evicts_by_recency_and_size(browser, site):
    page = open_page(browser, site['url'], '02-model')
    assert page.evaluate("""async () => {
      const signal = new AbortController().signal;
      const peek = {exists:true, size:10, mtime_ns:100};
      for (let i=0; i<20; i++) rememberPeek(peekKey(i), readerPeekStamp(peek), {rows:[[i]]});
      await peekTable(0, peek, signal);
      rememberPeek(peekKey(20), readerPeekStamp(peek), {rows:[[20]]});
      const result = [_peekTables.size, _peekTables.has(peekKey(0)), _peekTables.has(peekKey(1))];
      for (let i=0; i<8; i++) rememberPeek(peekKey(i), '', {rows:[['a'.repeat(800000)]]});
      return result.concat([_peekTables.size, _peekBytes <= 5*1024*1024]);
    }""") == [20, True, False, 6, True]
    page.close()


def test_file_badge_distinguishes_an_absent_file_from_an_unsaved_run(browser, site):
    page = open_page(browser, site['url'], '03-archive', selected='tables')
    at_step(page, 'tables')
    for name, label in [('out/tables.txt', 'missing'), ('out/appendix.txt', 'no saved run')]:
        page.evaluate("p => inspectFile(p, true)", name)
        at_file(page, name)
        badge = page.locator('#repro-detail .reader-head .reader-state')
        assert badge.inner_text().strip() == label
        assert 'rp-missing' in badge.get_attribute('class')
    page.close()
