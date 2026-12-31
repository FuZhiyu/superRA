"""Readable staleness: every cause as a linked sentence, changed files marked, and a file's Steps and checks.

uv run --script tests/run_tests.py \
  skills/task-tree/scripts/tests/test_readable_staleness_browser.py

The fixture holds a changed input, a stale upstream chain, a missing output, an
online-only input, and an accepted step. Online-only files are simulated as in
test_repro_states_browser.py.
"""
import json
import os
import sys
from pathlib import Path
from urllib.parse import quote

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _online_only
from _repro_store import runner_paths
import repro_run
from conftest import REF_TEXT
from test_dag_workspace_browser import UNLINKED_NAMES

pytest.importorskip('playwright.sync_api')
from playwright.sync_api import expect  # noqa: E402
import _dashboard_export  # noqa: E402
import _dashboard_state  # noqa: E402
from dashboard_fixtures import _start_app, browser  # noqa: E402,F401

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
    'clean': ['survey.csv differs from the version used for this step.'],
    'merge': ['Affected by clean: survey.csv differs from the version that step used.'],
    'report': ['Affected by clean: survey.csv differs from the version that step used.'],
    'vendor-join': ['Affected by clean: survey.csv differs from the version that step used.', 'vendor.csv is online-only here (2.3 MiB).'],
    'tables': ['Output tables.txt is missing here.'],
    'summary': [f'Accepted: not run on the current files. Reason given: “{ACCEPT_REASON}”'],
    'appendix': ['There’s no saved run for this step.'],
    'appendix-index': ['There’s no saved run for this step.'],
    'gone-rows': ['Input gone.csv is missing here.'],
    'archive-rows': ['The outputs match the current code and data.'],
}
ROW_EVIDENCE = {
    'Data/survey.csv': {'clean': None},
    'Data/codebook.csv': {'summary': 'used a different version; the result was accepted without a run'},
    'Data/notes.csv': {'tables': 'could not compare this input because an output is missing', 'appendix': 'has no saved comparison'},
    'Data/vendor.csv': {'vendor-join': 'could not verify this file here'},
    'Data/archive.csv': {'archive-rows': None},
    'Data/gone.csv': {'gone-rows': 'could not verify this file here'},
    'out/appendix.txt': {'appendix-index': 'has no saved comparison'},
}

LINKS = {  # what each step's sentences link: (action, value)
    'clean': [('file-open', 'Data/survey.csv')],
    'merge': [('related', 'clean'), ('file-open', 'Data/survey.csv')],
    'report': [('related', 'clean'), ('file-open', 'Data/survey.csv')],
    'vendor-join': [('related', 'clean'), ('file-open', 'Data/survey.csv'), ('file-open', 'Data/vendor.csv')],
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
        reference = (' Compare the [clean sample](../../out/clean.csv) with the [vendor data](../../Data/vendor.csv)'
                     ' and [report](../../out/report.txt).' if path == '02-model' else '')
        (root / path / 'task.md').write_text(f'---\ntitle: {title}\nstatus: in-progress\n---\n\n## Objective\n\n{title}.{reference}\n\n'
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
            repro_run.main(['--task-root', str(root), *args])
        except SystemExit as exc:
            assert not exc.code, args
    run('build', '--only', *[f'{t}#{s["name"]}' for t, (_, steps) in TASKS.items() for s in steps if s['name'] not in NEVER_BUILT])
    (base / 'Data/survey.csv').write_text('id,y\n1,3\n')        # clean: a changed input; merge, report: upstream
    (base / 'out/tables.txt').unlink()                         # tables: a missing output
    (base / 'Data/gone.csv').unlink()                          # gone-rows: a deleted external input
    (base / 'Data/codebook.csv').write_text('var,label\ny,the outcome\n')
    run('accept', '03-archive#summary', '--reason', ACCEPT_REASON)  # summary: accepted
    runner_paths(base).cache_file.unlink(missing_ok=True)
    try:  # cache archive.csv's hash, so it stays checkable once online-only
        repro_run.main(['--task-root', str(root), 'status', '05-cloud#archive-rows'])
    except SystemExit:
        pass
    return root


def simulate_dataless(base: Path, patch) -> None:
    """Make the DATALESS files read as `SF_DATALESS` in this process."""
    stats = [os.stat(base / p) for p in DATALESS]
    dataless = {(s.st_dev, s.st_ino) for s in stats}
    patch.setattr(_online_only, 'file_flags', lambda st: _online_only.SF_DATALESS if (st.st_dev, st.st_ino) in dataless else 0)


def serve(base: Path, root: Path, *, simulate=True):
    """Serve the fixture at *root* with its online-only files simulated; yields the site."""
    patch = pytest.MonkeyPatch()
    if simulate:
        simulate_dataless(base, patch)
    patch.setattr(_dashboard_state, 'DOC_MODE', False)
    # Keep real checkout names out of the fictional reader and its screenshots.
    patch.setattr(_dashboard_state, 'discover_worktrees', lambda: [])
    previous = _dashboard_state.TASK_ROOT
    _dashboard_state.TASK_ROOT = root
    _dashboard_state.rebuild_tree()
    url, stop = _start_app()
    yield {'url': url, 'root': root}
    stop()
    _dashboard_state.TASK_ROOT = previous
    patch.undo()


@pytest.fixture(scope='module')
def site(tmp_path_factory):
    base = tmp_path_factory.mktemp('readable-staleness')
    yield from serve(base, build_fixture(base))


def open_page(browser, url, path='', **nav):
    page = browser.new_page(viewport={'width': 1440, 'height': 900})
    nav = {'layout': 'tree', 'expanded': list(TASKS), **nav}
    page.goto(f'{url}/#/{path}?repro=' + quote(json.dumps(nav)))
    return page


def texts(locator):
    return locator.evaluate_all(f'els => els.map({REF_TEXT})')


def causes(locator):
    return texts(locator.locator(':scope > .rp-causes > li'))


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
        # Only a step that changed itself can be accepted.
        expect(page.locator('#task-preview').get_by_role('button', name='Accept', exact=True)).to_have_count(int(name == 'clean'))
    page.close()


@pytest.mark.parametrize('offline', [False, True])
def test_file_groups_and_evidence_use_only_the_status_payload(browser, site, tmp_path, offline):
    if offline:
        page = browser.new_page()
        page.goto(_dashboard_export.generate_dashboard(site['root'], tmp_path / 'dashboard.html').as_uri()
                  + '#/01-clean?repro=' + quote(json.dumps({'selected': 'clean'})))
    else:
        page = open_page(browser, site['url'], '01-clean', selected='clean')
    at_step(page, 'clean')
    requests = []
    page.on('request', lambda req: requests.append(req.url))
    result = page.evaluate("""() => {
      const paths = ['run.jl', 'A/x.csv', 'B/x.csv', 'out', 'Data/vendor.csv', 'Data/survey.csv', 'C/x.csv'];
      const groups = reproFileGroups(paths, p => p, 1, (_, p) => reproKeepFile(p));
      const f = {logical:'run.jl', producers:['both'], readers:['first','both','last']};
      const use = outcome => ({node:f.logical, role:'dependency', outcome});
      const uses = reproFileReaderGroups(f, {
        first:{status:'fresh', files:[use('matches')]},
        both:{status:'stale', files:[{node:f.logical, role:'output', outcome:'unknown'}, use('changed')]},
        last:{status:'stale', local_status:'fresh', files:[use('matches')]}
      });
      const check = {kind:'check', status:'missing', changes:[{kind:'output', node:'stamp', change:'missing'}]};
      const unknown = {status:'stale', origin:'start', local_status:'unverified', reason:'raw diagnostic'};
      return {
        groups:groups.map(g => [g.type, g.hidden, g.rows.map(r => [r.path, r.extra])]),
        evidence:reproFileRowEvidence(uses, f.readers.length),
        label:reproChannels({status:'unverified'}).label,
        check:reproReasonParts(check, {}),
        unknown:reproReasonParts(unknown, {start:{status:'failed'}}),
        missing:reproReasonParts(null, {}),
        origin:reproReasonParts(reproStatusIndex(_reproData).merge, reproStatusIndex(_reproData))
      };
    }""")
    assert result == {
        'groups': [
            ['data', 2, [['A/x.csv', False], ['B/x.csv', True], ['Data/vendor.csv', False],
                         ['Data/survey.csv', False], ['C/x.csv', True]]],
            ['code', 0, [['run.jl', False]]], ['folder', 0, [['out', False]]]],
        'evidence': {'first': 'used this version', 'both': 'used a different version', 'last': 'used this version'},
        'label': 'unverified',
        'check': [['There’s no saved result for this check.']],
        'unknown': [['Affected by ', {'step': 'start'}, ', whose last run failed.'],
                    ['This computer can’t verify all the files for this step.']],
        'missing': [['No status is available for this step.']],
        'origin': [['Affected by ', {'step': 'clean'}, ': ', {'file': 'Data/survey.csv'}, ' differs from the version that step used.']],
    }
    assert requests == []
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
    assert missing.locator('.rp-port .rp-change-tag').inner_text() == 'missing'
    page.evaluate("revealReproStep('merge')")
    at_step(page, 'merge')
    assert page.locator('#repro-detail .rp-change-tag').count() == 0
    page.close()


def test_step_cards_list_every_cause(browser, site):
    page = open_page(browser, site['url'], '02-model')
    page.wait_for_selector('#active-node .repro-steps')
    rows = page.locator('#active-node .repro-steps .step-card')
    got = {rows.nth(i).locator('.repro-step-name .ref-name').inner_text(): causes(rows.nth(i).locator('.step-card-body'))
           for i in range(rows.count())}
    assert got == {name: SENTENCES[name] for name in ('merge', 'report', 'vendor-join')}
    rows.filter(has_text='vendor-join').locator('[data-rp-action=related][data-value=clean]').click()
    at_step(page, 'clean')
    page.close()


def test_graph_preview_lists_every_cause(browser, site):
    page = open_page(browser, site['url'], '02-model', layout='graph')
    node = page.locator('#repro-node-vendor-join')
    node.wait_for()
    node.hover()
    reason = page.locator('#file-peek .brief-reason')
    reason.locator('.rp-causes').wait_for()
    assert causes(reason) == SENTENCES['vendor-join']
    assert [tuple(x) for x in links(reason)] == LINKS['vendor-join']
    page.close()


def changes(page, owner):
    """The What changed section of the step (#repro-detail) or task (#active-node) on the page, opened."""
    section = page.locator(owner + ' .record-changes')
    section.locator(':scope > summary').click()
    section.locator('section, .repro-hint:not([role=status])').first.wait_for()
    return section


def change_rows(section):
    return section.locator('section:first-child > ul > li').evaluate_all(
        'els => els.map(li => [li.querySelector(".ref-file")?.dataset.value, [...li.querySelectorAll(":scope > .ref-step")].map(s => s.dataset.value)])')


@pytest.mark.parametrize('layout,width', [('tree', 1440), ('graph', 1440), ('tree', 390)])
def test_step_page_shows_what_changed_when_opened(browser, site, layout, width):
    page = browser.new_page(viewport={'width': width, 'height': 900})
    asked = []
    page.on('request', lambda request: asked.append(request.url) if '/api/repro/explain' in request.url else None)
    page.goto(f"{site['url']}/#/01-clean?repro=" + quote(json.dumps({'layout': layout, 'expanded': list(TASKS), 'selected': 'clean'})))
    at_step(page, 'clean')
    section = page.locator('#repro-detail .record-changes')
    assert section.get_attribute('open') is None and not asked
    changes(page, '#repro-detail')
    assert len(asked) == 1
    assert change_rows(section) == [['Data/survey.csv', []]]
    assert 'snapshot from the build here' in section.locator('.version-evidence').inner_text()
    assert section.locator('.repro-log').inner_text().splitlines()[-2:] == ['-1,2', '+1,3']  # the only file, so its lines show
    assert section.evaluate('el => el.scrollWidth <= el.clientWidth + 1')
    section.locator('.ref-file').click()
    at_file(page, 'Data/survey.csv')
    page.go_back()
    at_step(page, 'clean')
    expect(section.locator('.repro-log')).to_be_visible()  # Back returns to the open section
    page.close()


def test_what_changed_shows_only_where_something_did(browser, site, tmp_path):
    page = open_page(browser, site['url'], '02-model', selected='merge')
    for name in ('merge', 'tables', 'summary', 'appendix', 'archive-rows'):  # upstream, missing, accepted, never run, current
        page.evaluate('n => revealReproStep(n)', name)
        at_step(page, name)
        assert page.locator('#repro-detail .record-changes').count() == 0, name
    page.close()
    page = open_page(browser, site['url'], '02-model')
    page.wait_for_selector('#active-node .task-graph')
    assert page.locator('#active-node .record-changes').count() == 0
    page.close()
    export = _dashboard_export.generate_dashboard(site['root'], tmp_path / 'dashboard.html')  # no server to ask
    page = browser.new_page()
    page.goto(export.as_uri() + '#/01-clean?repro=' + quote(json.dumps({'layout': 'tree', 'selected': 'clean'})))
    at_step(page, 'clean')
    assert page.locator('.record-changes').count() == 0
    page.close()


def test_task_page_lists_each_change_once_with_the_steps_it_reached(browser, site):
    page = open_page(browser, site['url'], '04-wide')
    section = changes(page, '#active-node')
    wide = [s['name'] for s in TASKS['04-wide'][1]]
    assert change_rows(section) == [['Data/survey.csv', wide]]
    assert section.locator('.repro-log').count() == 1
    assert section.locator('section').count() == 1
    page.close()
    page = open_page(browser, site['url'])
    section = changes(page, '#active-node')
    assert change_rows(section) == [['Data/survey.csv', ['clean', *wide]]]
    others = section.locator('section').nth(1)
    assert others.locator('h4').inner_text() == 'Steps that are not current for another reason'
    named = others.locator(':scope > ul > li')
    assert {named.nth(i).locator(':scope > .ref-step').get_attribute('data-value'): causes(named.nth(i)) for i in range(named.count())} == {
        name: SENTENCES[name] for name in ('merge', 'report', 'vendor-join', 'tables', 'appendix', 'appendix-index', 'gone-rows')}
    others.locator(':scope > ul > li > .ref-step[data-value=tables]').click()
    at_step(page, 'tables')
    page.close()


@pytest.mark.parametrize('owner,path,nav', [('#repro-detail', '01-clean', {'selected': 'clean'}), ('#active-node', '04-wide', {})])
def test_a_refresh_keeps_what_changed_open_and_brings_it_up_to_date(browser, site, owner, path, nav):
    page = open_page(browser, site['url'], path, **nav)
    section = changes(page, owner)
    section.evaluate('el => { el.seen = true; }')
    survey = site['root'].parent / 'Data/survey.csv'
    before = survey.read_text()
    try:
        survey.write_text('id,y\n1,4\n')
        page.evaluate('() => { onReproUpdated(); }')
        expect(section.locator('.repro-log')).to_contain_text('+1,4', timeout=10000)
        assert section.evaluate('el => el.seen && el.open')
        # Lines longer than their box stay where the reader scrolled them.
        survey.write_text('id,y\n' + ''.join(f'{i},4\n' for i in range(60)))
        page.evaluate('() => { onReproUpdated(); }')
        lines = section.locator('.repro-log')
        expect(lines).to_contain_text('+59,4', timeout=10000)
        lines.evaluate('el => { el.scrollTop = 100; }')
        page.evaluate('''async () => {
            const frame = () => new Promise(requestAnimationFrame);
            await frame();
            renderReproDetail(_reproSelected);
            const task = document.querySelector('#active-node > .task-node');  // its page is drawn again after a save
            if (task) { task._source = ''; await loadActiveNode(activePath); }
            await frame();
        }''')
        assert section.evaluate('el => el.seen && el.open') and lines.evaluate('el => el.scrollTop') == 100
    finally:
        survey.write_text(before)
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
    assert not causes(fresh)  # The reader rows already state each comparison.
    assert texts(fresh.locator('.fn-out .record-task .record-title'))[0] == 'Clean the survey'
    assert texts(fresh.locator('.fn-out .fn-group > summary'))[0] == '1 step'
    fresh.locator('.fn-group').first.locator('summary').click()
    fresh.locator('.fn-step[data-value=clean]').click()
    at_step(page, 'clean')
    for record in (('file', 'Data/survey.csv'), ('step', 'clean'), ('step', 'merge')):
        page.go_back()
        (at_file if record[0] == 'file' else at_step)(page, record[1])

    page.evaluate("inspectFile('out/clean.csv', true)")
    at_file(page, 'out/clean.csv')
    fresh = page.locator('#repro-detail .repro-freshness')
    writer = fresh.locator('.fn-in .fn-row')
    assert writer.locator('.fn-step').get_attribute('data-value') == 'clean'
    assert writer.locator('.repro-step-state').inner_text() == 'stale'
    assert causes(writer.locator('.fn-causes')) == SENTENCES['clean']
    assert fresh.locator('.fn-out .fn-step').evaluate_all('els => els.map(e => e.dataset.value)') == ['merge', 'vendor-join']
    writer.locator('.fn-step').click()
    at_step(page, 'clean')
    page.go_back()
    at_file(page, 'out/clean.csv')
    assert page.evaluate(UNLINKED_NAMES) == []
    page.close()


def test_freshness_reads_each_readers_own_evidence(browser, site):
    page = open_page(browser, site['url'], '01-clean')
    for path, expected in ROW_EVIDENCE.items():
        page.evaluate("p => inspectFile(p, true)", path)
        at_file(page, path)
        assert not causes(page.locator('#repro-detail .repro-freshness')), path
        for name, said in expected.items():
            row = page.locator('#repro-detail .fn-row', has=page.locator(f'.fn-step[data-value="{name}"]'))
            assert row.count() == 1
            assert row.locator('.fn-evidence').all_text_contents() == ([said] if said else []), (path, name)
    page.close()


def test_unverified_labels_name_their_cause(browser, site):
    """A deleted external input reads `unverified · not on disk`; online-only files keep their label and cloud."""
    page = open_page(browser, site['url'], '05-cloud', file='Data/gone.csv')
    at_file(page, 'Data/gone.csv')
    reader = page.locator('#repro-detail .fn-out .fn-row', has=page.locator('[data-value="gone-rows"]'))
    assert reader.locator('.repro-step-state').inner_text() == 'unverified · not on disk'
    page.evaluate("revealReproStep('gone-rows')")
    at_step(page, 'gone-rows')
    assert ' '.join(page.locator('#repro-detail .reader-head .repro-step-state').inner_text().split()) == 'unverified · not on disk'
    page.close()
    page = open_page(browser, site['url'], '05-cloud', layout='graph')
    gone = page.locator('#repro-node-gone-rows')
    gone.wait_for()
    assert 'unverified · not on disk' in gone.inner_text() and not gone.locator('.repro-cloud').count()
    assert 'affected · online-only' in page.locator('#repro-node-vendor-join').inner_text()
    assert page.locator('#repro-node-vendor-join .repro-cloud-tag').count() == 1
    page.close()


def test_freshness_lists_every_reader_with_build_menus(browser, site):
    """Steps and checks names every reader once with its state, grouped by task past the cap and searchable."""
    page = open_page(browser, site['url'], '01-clean', file='Data/survey.csv')
    at_file(page, 'Data/survey.csv')
    fresh = page.locator('#repro-detail .repro-freshness')
    assert fresh.locator('.fn-out h4').inner_text() == 'Used by'
    assert texts(fresh.locator('.fn-out .record-task .record-title')) == ['Clean the survey', 'Read the survey widely']
    assert texts(fresh.locator('.fn-out .fn-group > summary')) == ['1 step', '8 steps']
    fresh.locator('.fn-group').nth(1).locator('summary').click()
    rows = fresh.locator('.fn-group').nth(1).locator('.fn-row')
    assert rows.locator('.fn-step').evaluate_all('els => els.map(e => e.dataset.value)') == [f'wide-{i}' for i in range(1, 9)]
    assert rows.locator('.repro-step-state').all_inner_texts() == ['stale'] * 8
    assert rows.locator('.rp-build-chip-reader').evaluate_all('els => els.map(e => e.dataset.value)') == [f'04-wide#wide-{i}' for i in range(1, 9)]
    page.locator('#repro-detail .fn-search').fill('wide-8')
    assert fresh.locator('.fn-step:visible').evaluate_all('els => els.map(e => e.dataset.value)') == ['wide-8']
    fresh.locator('.fn-step[data-value="wide-8"]').click()
    at_step(page, 'wide-8')
    page.close()


def test_freshness_build_menu_and_explain_evidence(browser, site):
    page = open_page(browser, site['url'], '01-clean', file='Data/survey.csv')
    at_file(page, 'Data/survey.csv')
    evidence = page.locator('#repro-detail .rp-fresh-evidence')
    assert evidence.is_hidden()
    assert 'Current bytes' not in page.locator('#repro-detail').inner_text()
    assert 'differs from the version used by each step' in page.locator('#repro-detail .repro-freshness').inner_text()
    page.get_by_text('Technical details', exact=True).click()
    page.wait_for_selector('#repro-detail .rp-fresh-evidence .rp-fresh-recorded li')
    assert evidence.locator('p').first.inner_text().startswith('Current bytes ')
    row = texts(evidence.locator('.rp-fresh-recorded li'))[0]
    assert row.startswith('clean recorded ') and 'as its input' in row
    page.locator('#repro-detail .fn-search').fill('clean')
    chip = page.locator('#repro-detail .fn-out .rp-build-chip-reader').first
    assert chip.get_attribute('data-value') == '01-clean#clean'
    chip.click()
    menu = page.locator('#rp-build-menu')
    assert menu.is_visible()
    expect(menu.locator('.rp-plan li')).to_have_count(1)
    sent = []
    page.route('**/api/repro/build*', lambda route: (sent.append(json.loads(route.request.post_data)), route.fulfill(
        status=409, content_type='application/json', body=json.dumps({'detail': 'refused in test'})))
        if route.request.method == 'POST' else route.continue_())
    menu.locator('.rp-build-more summary').click()
    menu.locator('[data-rp-action=build-mode][data-mode=only]').click()
    menu.locator('[data-rp-action=build]').click()
    expect(page.locator('#repro-build-status')).to_contain_text('Build not started. refused in test')
    assert sent == [{'target': '01-clean#clean', 'only': True, 'force': False}] and menu.count() == 0
    page.close()


def test_standalone_export_shows_sentences_without_evidence(browser, site, tmp_path):
    export = _dashboard_export.generate_dashboard(site['root'], tmp_path / 'dashboard.html')
    page = browser.new_page(viewport={'width': 1440, 'height': 900})
    page.goto(export.as_uri() + '#/01-clean?repro=' + quote(json.dumps({'layout': 'tree', 'file': 'Data/survey.csv'})))
    at_file(page, 'Data/survey.csv')
    assert page.locator('#repro-detail .repro-freshness').inner_text().count('differs from the version used by each step') == 1
    assert page.locator('#repro-detail .rp-fresh-evidence, #repro-detail .rp-build-chip').count() == 0
    page.close()


@pytest.fixture(scope='module')
def comparisons(tmp_path_factory):
    """Real runner records for different names, verification files and review baselines."""
    import yaml

    base = tmp_path_factory.mktemp('comparisons')
    root = base / 'superRA'
    root.mkdir()
    (root / 'config.yaml').write_text('reproduction:\n  vars:\n    OUT: output\n')
    (root / 'task.md').write_text('---\ntitle: Compare estimates\nstatus: in-progress\n---\n')
    (base / 'output').mkdir()
    (base / 'inputs').mkdir()
    for name in ('a.csv', 'b.csv', 'input.csv', 'shared.csv', 'inputs/item.csv', 'interactive.csv', 'kept.csv'):
        (base / name).write_text('value\n1\n')

    def declare(task, steps):
        (root / task).mkdir()
        (root / task / 'task.md').write_text(
            f'---\ntitle: {task}\nstatus: in-progress\n---\n\n## Objective\n\nCompare samples.\n\n'
            '## Reproduction\n\n```yaml\n' + yaml.safe_dump({'steps': steps}) + '```\n')

    def copy(name, deps, out):
        return {'name': name, 'cmd': f'cp {deps[0]} {out}', 'deps': deps, 'outs': [out]}

    def tracked(name):
        out = f'output/{name}.csv'
        return {'name': name, 'cmd': f'cp input.csv {out} && echo first > {out}.stamp',
                'deps': ['input.csv'], 'outs': [{'path': out, 'sidecar': out + '.stamp'}]}

    declare('study', [
        copy('reviewed', ['a.csv', 'b.csv'], 'estimate.csv'),
        copy('interactive', ['a.csv'], 'interactive.csv'),
        copy('kept', ['input.csv'], 'kept.csv'),
        tracked('missing-record'), tracked('different-record'),
        dict(copy('writer', ['input.csv'], 'output/item.csv'), outs=['${OUT}/item.csv']),
        copy('reader', ['a.csv', 'b.csv', 'input.csv', 'inputs/item.csv', 'output/item.csv', 'inputs'], 'report.csv'),
    ])
    for i in range(1, 8):
        declare(f'sample-{i}', [copy(f'read-{i}', ['shared.csv'], f'sample-{i}.csv')])

    def run(*args):
        try:
            repro_run.main(['--task-root', str(root), *args])
        except SystemExit as exc:
            assert not exc.code, args

    run('build', 'study#writer', 'study#reader', 'study#reviewed', 'study#missing-record',
        'study#different-record', 'sample-7')
    for path in ('a.csv', 'b.csv'):
        (base / path).write_text('value\n2\n')
    run('accept', 'study#reviewed', 'study#interactive', 'study#kept', '--reason', 'Reviewed the estimates')
    (base / 'a.csv').write_text('value\n1\n')
    (base / 'shared.csv').write_text('value\n3\n')
    run('build', *(f'sample-{i}' for i in range(1, 7)))
    (base / 'output/item.csv').write_text('value\n5\n')
    (base / 'output/missing-record.csv.stamp').unlink()
    (base / 'output/different-record.csv.stamp').write_text('second\n')
    yield from serve(base, root, simulate=False)


@pytest.mark.parametrize('offline', [False, True])
def test_reader_comparisons_keep_their_files_and_baselines(browser, comparisons, tmp_path, offline):
    url = _dashboard_export.generate_dashboard(comparisons['root'], tmp_path / 'study.html').as_uri() if offline else comparisons['url']
    page = browser.new_page(viewport={'width': 1440, 'height': 900})
    page.set_default_timeout(6000)
    page.goto(url + '#/study')
    card = page.locator('#step-reader')
    inputs = card.locator('.step-files').first
    expect(inputs.locator('.file-type-label')).to_have_text(['Data', 'Folder'])
    alias = inputs.locator('[data-value="output/item.csv"]')
    expect(alias).to_be_visible()
    expect(alias.locator('.rp-change-tag')).to_have_text('changed')
    assert inputs.locator('[data-value="inputs/item.csv"] .rp-change-tag, [data-value="inputs"] .rp-change-tag').count() == 0
    assert sorted(links(card)) == [
        ['file-open', 'b.csv'], ['file-open', 'output/item.csv']]
    assert causes(page.locator('#step-reviewed .step-card-body')) == [
        'a.csv matches the saved run but differs from the accepted version.']
    assert causes(page.locator('#step-interactive .step-card-body')) == [
        'a.csv differs from the accepted version.']
    assert causes(page.locator('#step-missing-record .step-card-body')) == [
        'missing-record.csv or its verification file is missing here.']
    assert causes(page.locator('#step-different-record .step-card-body')) == [
        'different-record.csv has a different verification record.']
    alias.click()
    at_file(page, 'output/item.csv')
    detail = page.locator('#repro-detail')
    expect(detail.locator('.fn-out .fn-evidence')).to_have_text('used a different version')
    detail.locator('.fn-step[data-value=reader]').click()
    at_step(page, 'reader')
    expect(detail.locator('[data-value="output/item.csv"] .rp-change-tag')).to_be_visible()
    page.evaluate("inspectFile('a.csv', true)")
    at_file(page, 'a.csv')
    for name, words in [('reviewed', 'matches the saved run but differs from the accepted version'),
                        ('interactive', 'differs from the accepted version')]:
        row = detail.locator('.fn-row', has=page.locator(f'.fn-step[data-value="{name}"]'))
        expect(row.locator('.fn-evidence')).to_have_text(words)
    page.evaluate("inspectFile('b.csv', true)")
    at_file(page, 'b.csv')
    for name, words in [('reviewed', 'differs from the saved run but matches the accepted version'),
                        ('reader', 'used a different version')]:
        row = detail.locator('.fn-row', has=page.locator(f'.fn-step[data-value="{name}"]'))
        expect(row.locator('.fn-evidence')).to_have_text(words)
    expect(detail.locator('.repro-freshness')).not_to_contain_text('differs from the version used by each step')
    page.evaluate("inspectFile('kept.csv', true)")
    at_file(page, 'kept.csv')
    expect(detail.locator('.fn-in .fn-causes')).to_contain_text('Accepted: not run on the current files.')
    page.evaluate("inspectFile('output/missing-record.csv', true)")
    at_file(page, 'output/missing-record.csv')
    expect(detail.locator('.reader-head .reader-state')).to_have_text('file or record missing')
    preview = detail.locator('.repro-file-preview')
    if offline:
        expect(preview).to_contain_text('offline export')
    else:
        expect(preview).to_contain_text('value')
        detail.get_by_text('Technical details', exact=True).click()
        expect(detail.locator('.rp-fresh-evidence')).to_contain_text('Verification file missing here.')
    page.evaluate("inspectFile('input.csv', true)")
    at_file(page, 'input.csv')
    incomplete = detail.locator('.fn-row', has=page.locator('.fn-step[data-value=missing-record]'))
    expect(incomplete.locator('.fn-evidence')).to_contain_text('an output check is incomplete')
    page.evaluate("inspectFile('shared.csv', true)")
    at_file(page, 'shared.csv')
    different = detail.locator('.fn-row', has=page.locator('.fn-step[data-value=read-7]'))
    expect(different).to_be_visible()
    expect(different.locator('.fn-evidence')).to_have_text('used a different version')
    expect(detail.locator('.fn-out .fn-row')).to_have_count(7)
    search = detail.locator('.fn-search')
    search.fill('read-2')
    expect(detail.locator('.fn-out .fn-step:visible code')).to_have_text(['read-2'])
    search.clear()
    different.locator('.fn-step').click()
    at_step(page, 'read-7')
    page.close()
