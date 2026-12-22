"""Build, Accept, Stop and the way from a figure to its source, as a researcher meets them.

uv run --script tests/run_tests.py \
  skills/task-tree/scripts/tests/test_build_accept_stop_browser.py

Each test names the reader-test question (P2, P3, ...) whose outcome it asserts. Builds are real: every
test runs the scripts of its own small project through the live server.
"""
import base64
import json
import os
import re
import socket
import sys
import threading
import time
from pathlib import Path
from urllib.parse import quote

import pytest

pytest.importorskip('playwright.sync_api')
from playwright.sync_api import expect

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _dashboard_export
import _dashboard_repro
import _dashboard_state
import plan_dashboard as dashboard
import repro_run
import uvicorn
from test_dag_workspace_browser import browser  # noqa: F401

PNG = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==')
FIGURE, TABLE = 'superRA/02-analysis/attachments/fig.png', 'superRA/02-analysis/attachments/table.csv'
STEPS = {
    '01-data': [('panel', 'Build the panel', None, ['Data/raw.csv'], ['out/panel.csv'])],
    '02-analysis': [('analysis', 'Estimate the models', None, ['out/panel.csv'], [FIGURE, TABLE]),
                    ('check', 'Check the headline', 'check', [TABLE], [])],
}
SCRIPTS = {
    'panel': 'mkdir -p out\ncp Data/raw.csv out/panel.csv\n',
    'analysis': f'cp code/fig.png {FIGURE}\ncp out/panel.csv {TABLE}\n',
    'check': f'test -s {TABLE}\n',
}
RESULTS = ('\n## Results\n\n![The alphas](attachments/fig.png)\n\n[Table 1](attachments/table.csv "embed")\n\n'
           '![Not made by a step](attachments/photo.png)\n')


class Project:
    def __init__(self, base):
        self.base, self.root = base, base / 'superRA'
        (self.root / '02-analysis/attachments').mkdir(parents=True)
        self.write('superRA/task.md', '---\ntitle: A study\nstatus: in-progress\n---\n\n## Objective\n\nPrice assets.\n')
        self.write('superRA/config.yaml', 'reproduction:\n  runners:\n    sh: sh {script}\n')
        import yaml
        for task, steps in STEPS.items():
            rows = [{'name': name, 'title': title, 'runner': 'sh', 'script': f'code/{name}.sh', 'deps': deps,
                     **({'outs': outs} if outs else {}), **({'kind': kind} if kind else {})}
                    for name, title, kind, deps, outs in steps]
            self.write(f'superRA/{task}/task.md', f'---\ntitle: {task[3:].title()}\nstatus: in-progress\n---\n\n## Objective\n\nDo it.\n'
                       + (RESULTS if task == '02-analysis' else '')
                       + '\n## Reproduction\n\n```yaml\n' + yaml.safe_dump({'steps': rows}, sort_keys=False) + '```\n')
        self.write('Data/raw.csv', 'id,ret\n1,2\n')
        for name, script in SCRIPTS.items():
            self.write(f'code/{name}.sh', script)
        for path in ('code/fig.png', 'superRA/02-analysis/attachments/photo.png'):
            (base / path).write_bytes(PNG)

    def write(self, path, text):
        target = self.base / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)

    def edit(self, name, before='', after=''):
        self.write(f'code/{name}.sh', before + SCRIPTS[name] + after)

    def build(self, *targets):
        try:
            repro_run.main(['--task-root', str(self.root), 'build', *(targets or ['.'])])
        except SystemExit:
            pass

    def states(self):
        from _repro_acceptance import load_graph
        from _repro_state import compute_status
        from _repro_store import runner_paths
        graph = load_graph(self.root, self.base)
        return {e.step.name: e.status for e in compute_status(graph, runner_paths(self.base, self.root)).entries}


@pytest.fixture
def study(tmp_path, monkeypatch):
    project = Project(tmp_path)
    project.build()
    monkeypatch.setattr(_dashboard_repro.dashboard_jobs, '_login_env', lambda root: dict(os.environ, PWD=str(root)))
    monkeypatch.setattr(_dashboard_state, 'TASK_ROOT', project.root)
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
    project.url = f'http://127.0.0.1:{port}/'
    yield project
    server.should_exit = True
    thread.join(5)


def open_page(browser, url, path='02-analysis', width=1280, **nav):
    page = browser.new_page(viewport={'width': width, 'height': 900})
    page.set_default_timeout(15000)
    page.goto(f'{url}#/{path}?repro=' + quote(json.dumps({'layout': 'tree', **nav})))
    page.wait_for_function('typeof _reproData !== "undefined" && !!_reproData')
    return page


def words(locator):
    return ' '.join(locator.inner_text().split())


def plan(page):
    """The open Build panel's lists: heading, then the short name of each step in it."""
    page.wait_for_function("!!document.querySelector('#rp-build-menu')._plans")
    return page.evaluate("""() => Object.fromEntries([...document.querySelectorAll('.rp-plan h4')].map(h =>
      [h.textContent, [...h.nextElementSibling.querySelectorAll('li > .ref-step')].map(a => a.dataset.value)]))""")


def press(page):
    page.locator('#rp-build-menu [data-rp-action=build]').click()


def outcome(page, starts):
    status = page.locator('#repro-build-status .rp-build-done')
    expect(status).to_contain_text(starts, timeout=30000)
    return words(status)


def state(page, word):
    expect(page.locator('#repro-detail .reader-head .repro-step-state')).to_have_text(re.compile(word), timeout=15000)


def test_p2_p3_run_check_names_what_will_run_and_skips_what_did_not_change(browser, study):
    study.edit('panel', after='# reworded\n')
    page = open_page(browser, study.url, selected='check')
    page.get_by_role('button', name='Run check Check the headline').click()
    assert plan(page) == {'Will run': ['panel', 'check'], 'May run, if the files they read change': ['analysis']}
    panel = words(page.locator('#rp-build-menu'))
    assert re.search(r'At most about \S+ \S+, going by the last runs\.', panel)
    assert 'superra' not in panel and page.locator('.rp-build-item').first.is_hidden()
    press(page)
    assert outcome(page, 'Build complete') == 'Build complete. 2 steps ran, and 1 was already current.'
    state(page, 'passed')
    page.close()


def test_a_check_that_passed_or_was_accepted_still_runs(browser, study):
    page = open_page(browser, study.url, selected='check')
    state(page, 'passed')
    for _ in range(2):
        page.locator('#repro-detail .rp-build-chip').click()
        assert plan(page) == {'Will run': ['check']}
        page.locator('.rp-build-more summary').click()
        assert page.locator('.rp-build-label').all_inner_texts() == ['Only this check']
        press(page)
        assert outcome(page, 'Check passed') == 'Check passed.'
        page.locator('#repro-build-status').get_by_role('button', name='Dismiss').click()
        expect(page.locator('#repro-build-status')).to_be_hidden()
        study.edit('check', after='# reworded\n')
        repro_run.main(['--task-root', str(study.root), 'accept', '02-analysis#check', '--reason', 'Comment.'])
        page.reload()
        page.wait_for_function('typeof _reproData !== "undefined" && !!_reproData')
        state(page, 'accepted|passed')
    page.close()


def test_a_step_that_never_ran_has_no_time_and_is_named(browser, study):
    (study.base / 'superRA/.repro/local/runs/analysis.json').unlink()
    study.edit('panel', after='echo 2,3 >> out/panel.csv\n')
    page = open_page(browser, study.url, selected='analysis')
    page.locator('#repro-detail .rp-build-chip').click()
    plan(page)
    assert re.search(r'plus the steps with no recorded time, going by the last runs\. No recorded time for Step: Estimate the models\.',
                     words(page.locator('.rp-plan-time')))
    page.close()


def test_more_changes_what_the_build_will_do(browser, study):
    page = open_page(browser, study.url, selected='analysis')
    page.locator('#repro-detail .rp-build-chip').click()
    assert plan(page) == {}
    expect(page.locator('.rp-plan')).to_have_text('Nothing will run. This result is already current.')
    expect(page.locator('#rp-build-menu [data-rp-action=build]')).to_be_disabled()
    page.locator('.rp-build-more summary').click()
    again = page.locator('[data-rp-action=build-mode][data-mode=force]')
    again.click()
    assert plan(page) == {'Will run': ['analysis']} and again.get_attribute('aria-pressed') == 'true'
    again.click()
    assert plan(page) == {}
    page.close()


def test_p6_accept_shows_the_change_needs_a_reason_and_clears_what_follows(browser, study):
    study.edit('analysis', before='# reworded\n')
    page = open_page(browser, study.url, selected='check')
    state(page, 'affected')
    assert page.locator('#repro-detail .rp-accept-chip').count() == 0
    page.get_by_role('button', name='Go to its cause').click()
    page.wait_for_selector('#repro-detail[data-step=analysis]')
    state(page, 'stale')
    page.locator('#repro-detail .rp-accept-chip').click()
    panel = page.locator('#rp-build-menu')
    page.wait_for_function("!!document.querySelector('#rp-build-menu').dataset.seen")
    send = panel.get_by_role('button', name='Accept', exact=True)
    expect(send).to_be_disabled()
    assert '+# reworded' in panel.locator('pre').inner_text() and '@@' not in panel.inner_text()
    assert 'analysis.sh differs from the version used for this step.' in words(panel)
    panel.locator('textarea').fill('   ')
    expect(send).to_be_disabled()
    panel.locator('textarea').fill('I only reworded a comment.')
    send.click()
    expect(panel).to_have_count(0)
    state(page, 'accepted')
    assert 'Reason given: “I only reworded a comment.”' in words(page.locator('#repro-detail'))
    expect(page.locator('#header-count')).not_to_contain_text('affected')
    assert set(study.states().values()) == {'fresh'}
    page.close()


def test_accept_is_refused_when_the_file_changes_under_the_open_panel(browser, study):
    study.edit('analysis', before='# reworded\n')
    page = open_page(browser, study.url, selected='analysis')
    page.evaluate('onReproUpdated = () => {}')
    page.locator('#repro-detail .rp-accept-chip').click()
    page.wait_for_function("!!document.querySelector('#rp-build-menu').dataset.seen")
    page.locator('#rp-build-menu textarea').fill('I only reworded a comment.')
    study.edit('analysis', before='# reworded\n', after='echo 9,9 >> out/other.csv\n')
    page.locator('#rp-build-menu [data-rp-action=accept]').click()
    expect(page.locator('#rp-build-menu .rp-build-error')).to_contain_text('changed')
    assert study.states()['analysis'] == 'stale'
    page.close()


def test_p7_p8_a_build_that_ran_nothing_names_the_file_it_needs(browser, study):
    (study.base / 'Data/raw.csv').unlink()
    (study.base / 'out/panel.csv').unlink()
    page = open_page(browser, study.url, '01-data', selected='panel')
    page.locator('#repro-detail .rp-build-chip').click()
    assert plan(page) == {'Cannot run here': ['panel']}
    needs = 'Step: Build the panel {}needs raw.csv, which is not on this machine.'
    assert needs.format('') in words(page.locator('.rp-plan'))
    page.evaluate("reproStartBuild('01-data#panel', '')")
    said = outcome(page, 'Nothing ran')
    assert said == 'Nothing ran. Step: Build the panel did not run. It needs raw.csv, which is not on this machine.'
    assert 'blocked' not in said and 'complete' not in said
    page.close()


def test_p10_a_failure_names_its_step_and_shows_its_error(browser, study):
    study.edit('analysis', before="echo 'KeyError: no column named ret' >&2\nexit 3\n")
    page = open_page(browser, study.url, selected='check')
    page.locator('#repro-detail .rp-build-chip').click()
    plan(page)
    press(page)
    said = outcome(page, 'Build failed')
    assert said.startswith('Build failed at Step: Estimate the models. 1 later step did not run.')
    assert said.endswith('KeyError: no column named ret')
    page.locator('#repro-build-status .rp-build-head .ref-step').click()
    page.wait_for_selector('#repro-detail[data-step=analysis]')
    state(page, 'failed')
    assert 'KeyError: no column named ret' in page.locator('#repro-detail [data-run-log]').inner_text()
    assert page.locator('#repro-detail .rp-accept-chip').count() == 0
    study.edit('analysis', after='# fixed\n')
    study.build()
    expect(page.locator('#repro-build-status')).to_be_hidden(timeout=15000)  # a later run retires the message
    page.close()


@pytest.mark.parametrize('writes', [False, True])
def test_p18_stop_leaves_each_step_reading_what_its_files_support(browser, study, writes):
    study.edit('panel', after='# reworded\n')
    study.edit('analysis', before=(f'printf half > {TABLE}\n' if writes else '') + 'touch started\nsleep 60\n')
    page = open_page(browser, study.url, selected='analysis')
    page.locator('#repro-detail .rp-build-chip').click()
    plan(page)
    press(page)
    page.wait_for_function("document.querySelector('#repro-detail').dataset.state === 'running'")
    assert page.locator('#repro-detail .rp-accept-chip').count() == 0
    while not (study.base / 'started').exists():
        time.sleep(.05)
    # Closing the page does not stop the build; the next page still offers Stop.
    page.close()
    page = open_page(browser, study.url, selected='analysis')
    page.locator('#repro-build-status').get_by_role('button', name='Stop').click()
    said = outcome(page, 'Build stopped')
    assert said == 'Build stopped. 1 step had finished and kept its result. Step: Estimate the models ' + (
        'had started to change its files, so it stays out of date until you build it again.' if writes
        else 'had not changed any of its files, so it is as it was before.')
    state(page, 'stale')
    expect(page.locator('#repro-detail .rp-accept-chip')).to_have_count(0 if writes else 1)
    assert study.states()['panel'] == 'fresh' and study.states()['analysis'] == 'stale'
    assert 'failed' not in page.locator('body').inner_text()
    page.close()


@pytest.mark.parametrize('surface', ['live', 'export'])
def test_p13_a_figure_and_a_table_lead_to_their_source(browser, study, surface):
    url = study.url
    if surface == 'export':
        out = study.base / 'dashboard.html'
        out.write_text(_dashboard_export.render_standalone_html(study.root), encoding='utf-8')
        url = out.as_uri()
    page = open_page(browser, url)
    figure = page.locator('#active-node a.figure-link', has=page.get_by_alt_text('The alphas'))
    figure.wait_for()
    page.wait_for_selector('#active-node a.figure-link[data-ref-file]')
    figure.focus()
    page.keyboard.press('Enter')
    page.wait_for_selector(f'#repro-detail[data-file="{FIGURE}"]')
    page.get_by_role('button', name='What this needs').first.click()
    page.wait_for_function('JSON.stringify(_workspaceFilters).includes("fig.png")')

    if surface == 'live':
        page.close()
        page = open_page(browser, url)
        cell = page.locator('.artifact-embed[data-table-source][data-embed-state=shown]')
        cell.wait_for()
        cell.click()
        page.wait_for_selector(f'#repro-detail[data-file="{TABLE}"]')
    page.goto(url + '#/02-analysis?attachment=' + quote('attachments/fig.png'))
    page.reload()
    page.locator('.artifact-lineage').get_by_role('button', name='What this needs').click()
    page.wait_for_function('JSON.stringify(_workspaceFilters).includes("fig.png")')
    page.close()


def test_a_picture_no_step_made_opens_its_own_page(browser, study):
    page = open_page(browser, study.url)
    page.locator('#active-node a.figure-link', has=page.get_by_alt_text('Not made by a step')).click()
    page.wait_for_function("location.hash.includes('photo.png')")
    expect(page.get_by_role('button', name='Back to task').first).to_be_visible()
    page.wait_for_timeout(300)
    assert page.locator('.artifact-lineage button').count() == 0
    page.close()


def test_the_offline_copy_has_neither_button(browser, study):
    study.edit('analysis', before='# reworded\n')
    out = study.base / 'dashboard.html'
    out.write_text(_dashboard_export.render_standalone_html(study.root), encoding='utf-8')
    for selected in ('analysis', 'check'):
        for layout in ('tree', 'graph'):
            page = open_page(browser, out.as_uri(), selected=selected, layout=layout)
            page.wait_for_selector(f'#repro-detail[data-step={selected}]', state='attached')
            assert page.locator('.rp-build-chip, .rp-accept-chip').count() == 0
            page.close()
