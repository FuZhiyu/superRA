"""Readable staleness: every cause as a linked sentence, changed files marked, and a file's Freshness section.

uv run --script tests/run_tests.py \
  skills/task-tree/scripts/tests/test_readable_staleness_browser.py

The fixture holds a changed input, a stale upstream chain, a missing output, an
online-only input, and an accepted step. Online-only files are simulated as in
test_repro_states_browser.py.
"""
import json
import os
import socket
import sys
import threading
import time
from pathlib import Path
from urllib.parse import quote

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _repro_state
import repro_run
from test_dag_workspace_browser import UNLINKED_NAMES

pytest.importorskip('playwright.sync_api')
from playwright.sync_api import sync_playwright  # noqa: E402
import plan_dashboard as dashboard  # noqa: E402
import uvicorn  # noqa: E402

TASKS = {
    '01-clean': ('Clean the survey', [
        {'name': 'clean', 'cmd': 'cp Data/survey.csv out/clean.csv', 'deps': ['Data/survey.csv'], 'outs': ['out/clean.csv']},
    ]),
    '02-model': ('Estimate the model', [
        {'name': 'merge', 'cmd': 'cp out/clean.csv out/merged.csv', 'deps': ['out/clean.csv'], 'outs': ['out/merged.csv']},
        {'name': 'report', 'cmd': 'wc -l out/merged.csv > out/report.txt', 'deps': ['out/merged.csv'], 'outs': ['out/report.txt']},
        {'name': 'vendor-join', 'cmd': 'cat out/clean.csv Data/vendor.csv > out/joined.csv',
         'deps': ['out/clean.csv', 'Data/vendor.csv'], 'outs': ['out/joined.csv']},
    ]),
    '03-archive': ('Archive the tables', [
        {'name': 'tables', 'cmd': 'cp Data/notes.csv out/tables.txt', 'deps': ['Data/notes.csv'], 'outs': ['out/tables.txt']},
        {'name': 'summary', 'cmd': 'wc -l Data/codebook.csv > out/summary.txt', 'deps': ['Data/codebook.csv'], 'outs': ['out/summary.txt']},
        {'name': 'appendix', 'cmd': 'cp Data/notes.csv out/appendix.txt', 'deps': ['Data/notes.csv'], 'outs': ['out/appendix.txt']},
        {'name': 'appendix-index', 'cmd': 'wc -l out/appendix.txt > out/appendix-index.txt', 'deps': ['out/appendix.txt'], 'outs': ['out/appendix-index.txt']},
    ]),
    '04-wide': ('Read the survey widely', [
        {'name': f'wide-{i}', 'cmd': f'cp Data/survey.csv out/wide-{i}.txt', 'deps': ['Data/survey.csv'], 'outs': [f'out/wide-{i}.txt']}
        for i in range(1, 9)
    ]),
    '05-cloud': ('Count the archive', [
        {'name': 'archive-rows', 'cmd': 'wc -l Data/archive.csv > out/archive-rows.txt', 'deps': ['Data/archive.csv'], 'outs': ['out/archive-rows.txt']},
        {'name': 'gone-rows', 'cmd': 'wc -l Data/gone.csv > out/gone-rows.txt', 'deps': ['Data/gone.csv'], 'outs': ['out/gone-rows.txt']},
    ]),
}
NEVER_BUILT = ('appendix', 'appendix-index')
DATALESS = ('Data/vendor.csv', 'Data/archive.csv')  # vendor.csv is unhashed here; archive.csv keeps its cached hash
ACCEPT_REASON = 'Relabelled codebook leaves the row count unchanged'
SENTENCES = {
    'clean': ['Data/survey.csv changed since this step last ran.'],
    'merge': ['Stale because upstream step clean is stale.'],
    'report': ['Stale because upstream step clean is stale.'],
    'vendor-join': ['Stale because upstream step clean is stale.', 'Data/vendor.csv is online-only here (2.3 MiB).'],
    'tables': ['Output out/tables.txt is missing.'],
    'summary': [f'Accepted after review, without a rerun: {ACCEPT_REASON}.'],
    'appendix': ['Never built.'],
    'appendix-index': ['Never built.'],
    'gone-rows': ['Data/gone.csv is not on disk, and no step produces it.'],
    'archive-rows': ['Up to date.'],
}
WIDE = ', '.join(['clean'] + [f'wide-{i}' for i in range(1, 6)]) + ' and 3 more'
EXTERNAL = 'No step writes it: it is an external input.'
FRESHNESS = {  # what Freshness says of each input, from each reader's own evidence
    'Data/survey.csv': [f'Changed since {WIDE} last ran.', EXTERNAL],
    'Data/codebook.csv': ['Changed since summary last ran; accepted after review, without a rerun.', EXTERNAL],
    'Data/notes.csv': ['Not compared by tables, whose output is missing.', 'Not yet read: appendix has never run.', EXTERNAL],
    'Data/vendor.csv': ['Online-only here (2.3 MiB), so vendor-join cannot check it on this machine.', EXTERNAL],
    'Data/archive.csv': ['Unchanged since archive-rows last ran.', EXTERNAL],
    'Data/gone.csv': ['Not on disk here, and no step produces it, so gone-rows cannot check it on this machine.'],
    'out/appendix.txt': ['Not yet read: appendix-index has never run.'],
}

LINKS = {  # what each step's sentences link: (action, value)
    'clean': [('file-open', 'Data/survey.csv')],
    'merge': [('related', 'clean')],
    'report': [('related', 'clean')],
    'vendor-join': [('related', 'clean'), ('file-open', 'Data/vendor.csv')],
    'tables': [('file-open', 'out/tables.txt')],
    'gone-rows': [('file-open', 'Data/gone.csv')],
}


def build_fixture(base: Path) -> Path:
    import yaml
    root = base / 'superRA'
    root.mkdir(parents=True)
    (root / 'task.md').write_text('---\ntitle: Readable staleness\nstatus: in-progress\n---\n\n## Objective\n\nExplain every state.\n')
    for path, (title, steps) in TASKS.items():
        (root / path).mkdir()
        (root / path / 'task.md').write_text(f'---\ntitle: {title}\nstatus: in-progress\n---\n\n## Objective\n\n{title}.\n\n'
                                             '## Reproduction\n\n```yaml\n' + yaml.safe_dump({'steps': steps}, sort_keys=False) + '```\n')
    (base / 'Data').mkdir()
    (base / 'out').mkdir()
    (base / 'Data/survey.csv').write_text('id,y\n1,2\n')
    (base / 'Data/notes.csv').write_text('note\nfirst\n')
    (base / 'Data/codebook.csv').write_text('var,label\ny,outcome\n')
    (base / 'Data/vendor.csv').write_bytes(b'v\n' * 1_200_000)
    (base / 'Data/archive.csv').write_text('row\n1\n2\n')
    (base / 'Data/gone.csv').write_text('row\n1\n')

    def run(*args):
        try:
            repro_run.main(['--plan-root', str(root), *args])
        except SystemExit as exc:
            assert not exc.code, args
    run('build', '--only', *[f'{t}#{s["name"]}' for t, (_, steps) in TASKS.items() for s in steps if s['name'] not in NEVER_BUILT])
    (base / 'Data/survey.csv').write_text('id,y\n1,3\n')        # clean: a changed input; merge, report: upstream
    (base / 'out/tables.txt').unlink()                         # tables: a missing output
    (base / 'Data/gone.csv').unlink()                          # gone-rows: a deleted external input
    (base / 'Data/codebook.csv').write_text('var,label\ny,the outcome\n')
    run('accept', '03-archive#summary', '--reason', ACCEPT_REASON)  # summary: accepted
    _repro_state.runner_paths(base).cache_file.unlink(missing_ok=True)
    try:  # cache archive.csv's hash, so it stays checkable once online-only
        repro_run.main(['--plan-root', str(root), 'status', '05-cloud#archive-rows'])
    except SystemExit:
        pass
    return root


def simulate_dataless(base: Path, patch) -> None:
    """Make the DATALESS files read as `SF_DATALESS` in this process."""
    stats = [os.stat(base / p) for p in DATALESS]
    dataless = {(s.st_dev, s.st_ino) for s in stats}
    patch.setattr(_repro_state, 'file_flags', lambda st: _repro_state.SF_DATALESS if (st.st_dev, st.st_ino) in dataless else 0)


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
def site(tmp_path_factory):
    base = tmp_path_factory.mktemp('readable-staleness')
    root = build_fixture(base)
    patch = pytest.MonkeyPatch()
    simulate_dataless(base, patch)
    patch.setattr(dashboard, 'DOC_MODE', False)
    previous = dashboard.PLAN_ROOT
    dashboard.PLAN_ROOT = root
    dashboard.rebuild_tree()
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
    yield {'url': f'http://127.0.0.1:{port}', 'root': root}
    server.should_exit = True
    thread.join(5)
    dashboard.PLAN_ROOT = previous
    patch.undo()


def open_page(browser, url, path='', **nav):
    page = browser.new_page(viewport={'width': 1440, 'height': 900})
    nav = {'layout': 'tree', 'expanded': list(TASKS), **nav}
    page.goto(f'{url}/#/{path}?repro=' + quote(json.dumps(nav)))
    return page


def causes(locator):
    return [' '.join(t.split()) for t in locator.locator(':scope > .rp-causes > li').all_inner_texts()]


def links(locator):
    return locator.locator('.rp-causes [data-rp-action]').evaluate_all('els => els.map(e => [e.dataset.rpAction, e.dataset.value])')


def at_step(page, name):
    page.wait_for_selector(f'#repro-detail[data-step="{name}"] .repro-status-line .rp-causes')


def at_file(page, path):
    page.wait_for_selector(f'#repro-detail[data-file="{path}"] .repro-freshness')


def test_step_reader_lists_every_cause_as_linked_sentences(browser, site):
    page = open_page(browser, site['url'], '01-clean', selected='clean')
    for name, expected in SENTENCES.items():
        page.evaluate('n => revealReproStep(n)', name)
        at_step(page, name)
        line = page.locator('#repro-detail .repro-status-line')
        assert causes(line) == expected, name
        assert [tuple(x) for x in links(line)] == LINKS.get(name, []), name
        assert page.evaluate(UNLINKED_NAMES) == [], name
    # No accept or revoke affordance anywhere on these pages.
    assert page.locator('#task-preview button, #task-preview a').filter(has_text='ccept').count() == 0
    page.close()


def test_changed_files_are_marked_in_inputs_and_outputs(browser, site):
    page = open_page(browser, site['url'], '01-clean', selected='clean')
    at_step(page, 'clean')
    changed = page.locator('#repro-detail [data-port-side="in"].is-changed')
    assert changed.count() == 1 and changed.locator('.rp-port').get_attribute('data-value') == 'Data/survey.csv'
    assert changed.is_visible()  # the Inputs disclosure opens on a changed input
    assert page.locator('#repro-detail .rp-change-tag').all_inner_texts() == ['changed']
    page.evaluate("revealReproStep('tables')")
    at_step(page, 'tables')
    missing = page.locator('#repro-detail [data-port-side="out"].is-changed')
    assert missing.locator('.rp-port').get_attribute('data-value') == 'out/tables.txt'
    assert missing.locator('xpath=following-sibling::div[1]').locator('.rp-change-tag').inner_text() == 'missing'
    page.evaluate("revealReproStep('merge')")
    at_step(page, 'merge')
    assert page.locator('#repro-detail .rp-change-tag').count() == 0
    page.close()


def test_step_table_lists_every_cause(browser, site):
    page = open_page(browser, site['url'], '02-model')
    page.wait_for_selector('#active-node .repro-steps')
    rows = page.locator('#active-node .repro-steps tbody tr')
    got = {rows.nth(i).locator('.repro-step-name').inner_text(): causes(rows.nth(i).locator('td').nth(2))
           for i in range(rows.count())}
    assert got == {name: SENTENCES[name] for name in ('merge', 'report', 'vendor-join')}
    rows.filter(has_text='vendor-join').locator('[data-rp-action=related][data-value=clean]').click()
    at_step(page, 'clean')
    page.close()


def test_explain_card_lists_every_cause_and_its_links_open_records(browser, site):
    page = open_page(browser, site['url'], '02-model', layout='graph')
    node = page.locator('#repro-node-vendor-join')
    node.wait_for()
    node.hover()
    card = page.locator('#rp-explain-card')
    page.wait_for_selector('#rp-explain-card .rp-explain-reason .rp-causes')
    assert causes(card.locator('.rp-explain-reason')) == SENTENCES['vendor-join']
    card.locator('.rp-explain-reason [data-rp-action=file-open]').click()
    at_file(page, 'Data/vendor.csv')
    assert card.count() == 0
    assert 'Online-only here (2.3 MiB)' in page.locator('#repro-detail .repro-freshness').inner_text()
    page.close()


@pytest.mark.parametrize('layout', ['tree', 'graph'])
def test_reason_file_freshness_writer_loop_and_back(browser, site, layout):
    page = open_page(browser, site['url'], '02-model', layout=layout, selected='merge')
    at_step(page, 'merge')
    page.locator('#repro-detail .repro-status-line [data-rp-action=related][data-value=clean]').click()
    at_step(page, 'clean')
    page.locator('#repro-detail .repro-status-line [data-value="Data/survey.csv"]').click()
    at_file(page, 'Data/survey.csv')
    fresh = page.locator('#repro-detail .repro-freshness')
    assert causes(fresh) == FRESHNESS['Data/survey.csv']
    assert fresh.locator('.rp-fresh-readers li').all_inner_texts()[0].split()[0] == 'clean'
    fresh.locator('.rp-causes [data-rp-action=related][data-value=clean]').click()
    at_step(page, 'clean')
    for record in (('file', 'Data/survey.csv'), ('step', 'clean'), ('step', 'merge')):
        page.go_back()
        (at_file if record[0] == 'file' else at_step)(page, record[1])

    page.evaluate("inspectFile('out/clean.csv', true)")
    at_file(page, 'out/clean.csv')
    fresh = page.locator('#repro-detail .repro-freshness')
    writer = fresh.locator('.rp-fresh-step')
    assert ' '.join(writer.locator('p').inner_text().split()).startswith('Written by clean, which is stale:')
    assert causes(writer) == SENTENCES['clean']
    assert [li.split()[0] for li in fresh.locator('.rp-fresh-readers li').all_inner_texts()] == ['merge', 'vendor-join']
    writer.locator('p [data-rp-action=related]').click()
    at_step(page, 'clean')
    page.go_back()
    at_file(page, 'out/clean.csv')
    assert page.evaluate(UNLINKED_NAMES) == []
    page.close()


def test_freshness_reads_each_readers_own_evidence(browser, site):
    page = open_page(browser, site['url'], '01-clean')
    for path, expected in FRESHNESS.items():
        page.evaluate("p => inspectFile(p, true)", path)
        at_file(page, path)
        assert causes(page.locator('#repro-detail .repro-freshness')) == expected, path
    page.close()


def test_unverified_labels_name_their_cause(browser, site):
    """A deleted external input reads `unverified · not on disk`, unhatched; online-only files keep their label and hatch."""
    page = open_page(browser, site['url'], '05-cloud', file='Data/gone.csv')
    at_file(page, 'Data/gone.csv')
    reader = page.locator('#repro-detail .rp-fresh-readers li', has=page.locator('[data-value="gone-rows"]'))
    assert ' '.join(reader.locator('.repro-step-state').inner_text().split()).endswith(' unverified · not on disk')
    assert 'rp-hatched' not in reader.locator('.repro-step-state').get_attribute('class')
    page.evaluate("revealReproStep('gone-rows')")
    at_step(page, 'gone-rows')
    assert ' '.join(page.locator('#repro-detail .repro-status-line .repro-step-state').inner_text().split()).endswith(' unverified · not on disk')
    page.close()
    page = open_page(browser, site['url'], '05-cloud', layout='graph')
    gone = page.locator('#repro-node-gone-rows')
    gone.wait_for()
    assert 'unverified · not on disk' in gone.inner_text() and 'rp-hatched' not in gone.get_attribute('class')
    assert 'rp-hatched' in page.locator('#repro-node-vendor-join').get_attribute('class')
    assert page.locator('#repro-node-vendor-join .repro-cloud-tag').count() == 1
    page.close()


def test_freshness_lists_many_stale_readers_with_build_menus(browser, site):
    page = open_page(browser, site['url'], '01-clean', file='Data/survey.csv')
    at_file(page, 'Data/survey.csv')
    fresh = page.locator('#repro-detail .repro-freshness')
    assert fresh.locator('h4').first.inner_text().split() == ['Readers', 'not', 'fresh', '9']
    shown = fresh.locator(':scope > .rp-fresh-readers > li')
    assert [li.split()[0] for li in shown.all_inner_texts()] == ['clean'] + [f'wide-{i}' for i in range(1, 6)]
    assert shown.locator('.rp-build-chip-reader').count() == 6
    more = fresh.locator('.rp-causes-more')
    assert more.locator('summary').inner_text() == '3 more'
    more.locator('summary').click()
    rest = more.locator('li')
    assert [li.split()[0] for li in rest.all_inner_texts()] == ['wide-6', 'wide-7', 'wide-8']
    assert rest.locator('.rp-build-chip-reader').evaluate_all('els => els.map(e => e.dataset.value)') == [
        '04-wide#wide-6', '04-wide#wide-7', '04-wide#wide-8']
    rest.locator('[data-rp-action=related][data-value="wide-8"]').click()
    at_step(page, 'wide-8')
    page.close()


def test_freshness_build_menu_and_explain_evidence(browser, site):
    page = open_page(browser, site['url'], '01-clean', file='Data/survey.csv')
    at_file(page, 'Data/survey.csv')
    evidence = page.locator('#repro-detail .rp-fresh-evidence')
    page.wait_for_selector('#repro-detail .rp-fresh-evidence .rp-fresh-recorded li')
    assert evidence.locator('p').first.inner_text().startswith('Current bytes ')
    row = ' '.join(evidence.locator('.rp-fresh-recorded li').first.inner_text().split())
    assert row.startswith('clean recorded ') and 'as its input' in row
    chip = page.locator('#repro-detail .rp-fresh-readers .rp-build-chip-reader').first
    assert chip.get_attribute('data-value') == '01-clean#clean'
    chip.click()
    menu = page.locator('#rp-build-menu')
    assert menu.is_visible()
    assert menu.locator('[data-mode=only] code').inner_text() == "superra repro build '01-clean#clean' --only"
    assert '1 step would run' in menu.locator('[data-mode=""]').inner_text()
    sent = []
    page.route('**/api/repro/build*', lambda route: (sent.append(json.loads(route.request.post_data)), route.fulfill(
        status=409, content_type='application/json', body=json.dumps({'detail': 'refused in test'})))
        if route.request.method == 'POST' else route.continue_())
    menu.locator('[data-mode=only]').click()
    page.wait_for_function('() => _reproBuild.error')
    assert sent == [{'target': '01-clean#clean', 'only': True, 'force': False}] and menu.count() == 0
    page.close()


def test_standalone_export_shows_sentences_without_evidence(browser, site, tmp_path):
    export = dashboard.generate_dashboard(site['root'], tmp_path / 'dashboard.html')
    page = browser.new_page(viewport={'width': 1440, 'height': 900})
    page.goto(export.as_uri() + '#/01-clean?repro=' + quote(json.dumps({'layout': 'tree', 'file': 'Data/survey.csv'})))
    at_file(page, 'Data/survey.csv')
    assert causes(page.locator('#repro-detail .repro-freshness')) == FRESHNESS['Data/survey.csv']
    assert page.locator('#repro-detail .rp-fresh-evidence, #repro-detail .rp-build-chip').count() == 0
    page.close()
