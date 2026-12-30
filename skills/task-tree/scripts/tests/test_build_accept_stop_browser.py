"""Build, Accept, Stop and the way from a figure to its source, as a researcher meets them.

uv run --script tests/run_tests.py \
  skills/task-tree/scripts/tests/test_build_accept_stop_browser.py

Each test names the reader-test question (P2, P3, ...) whose outcome it asserts. Builds are real: every
test runs the scripts of its own small project through the live server.
"""
import base64
import json
import os
import random
import re
import shutil
import signal
import socket
import subprocess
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
import _dashboard_live
import _dashboard_repro
import _dashboard_state
import plan_dashboard as dashboard
import repro_run
import uvicorn
from _repro_render import display_state
from _repro_store import lock_holder
from _worktree_discovery import WorktreeInfo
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


def declare(steps):
    import yaml
    rows = [{'name': name, 'title': title, 'runner': 'sh', 'script': f'code/{name}.sh', 'deps': deps,
             **({'outs': outs} if outs else {}), **({'kind': kind} if kind else {})}
            for name, title, kind, deps, outs in steps]
    return '\n## Reproduction\n\n```yaml\n' + yaml.safe_dump({'steps': rows}, sort_keys=False) + '```\n'


class Project:
    def __init__(self, base):
        self.base, self.root = base, base / 'superRA'
        (self.root / '02-analysis/attachments').mkdir(parents=True)
        self.write('superRA/task.md', '---\ntitle: A study\nstatus: in-progress\n---\n\n## Objective\n\nPrice assets.\n')
        self.write('superRA/config.yaml', 'reproduction:\n  runners:\n    sh: sh {script}\n')
        for task, steps in STEPS.items():
            self.task(task, steps)
        self.write('Data/raw.csv', 'id,ret\n1,2\n')
        for name, script in SCRIPTS.items():
            self.write(f'code/{name}.sh', script)
        for path in ('code/fig.png', 'superRA/02-analysis/attachments/photo.png'):
            (base / path).write_bytes(PNG)

    def write(self, path, text):
        target = self.base / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)

    def task(self, name, steps):
        self.write(f'superRA/{name}/task.md', f'---\ntitle: {name[3:].title()}\nstatus: in-progress\n---\n\n## Objective\n\nDo it.\n'
                   + (RESULTS if name == '02-analysis' else '') + declare(steps))

    def start(self, *args):
        """A build from a terminal, in its own process as a researcher would run it."""
        return subprocess.Popen([sys.executable, str(Path(repro_run.__file__)), '--task-root', str(self.root), 'build', *args],
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True)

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
    _dashboard_state._worktree_cache.clear()  # it is keyed by folder name, which tests share
    _dashboard_state._worktree_locks.clear()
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
    # The first graph can be from before a task that the test has just added.
    page.wait_for_function('step => typeof _reproData !== "undefined" && !!_reproData && (!step || step in workspaceStepIndex().state)',
                           arg=nav.get('selected'))
    return page


def words(locator):
    return ' '.join(locator.inner_text().split())


def plan(page):
    """The open Build panel's lists: heading, then the short name of each step in it."""
    page.wait_for_function("(m => m._plans[m.dataset.mode] !== undefined)(document.querySelector('#rp-build-menu'))")
    return page.evaluate("""() => Object.fromEntries([...document.querySelectorAll('.rp-plan h4')].map(h =>
      [h.textContent, [...h.nextElementSibling.querySelectorAll('li > .ref-step')].map(a => a.dataset.value)]))""")


def press(page):
    page.locator('#rp-build-menu [data-rp-action=build]').click()


def outcome(page, starts):
    status = page.locator('#repro-build-status .rp-build-done')
    expect(status).to_contain_text(starts, timeout=30000)
    return words(status)


def wait_for(path):
    deadline = time.monotonic() + 20
    while not path.exists():
        assert time.monotonic() < deadline, f'{path.name} never appeared'
        time.sleep(.05)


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
    assert outcome(page, 'Check passed') == 'Check passed. 1 earlier step ran first.'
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
    expect(page.locator('#repro-detail')).to_contain_text('Reason given: “I only reworded a comment.”')
    expect(page.locator('#header-count')).not_to_contain_text('affected')
    assert set(study.states().values()) == {'fresh'}
    page.close()


def test_accept_lists_a_data_file_that_changed_after_the_page_opened_and_every_later_change(browser, study):
    study.edit('analysis', before='# reworded\n')
    page = open_page(browser, study.url, selected='analysis')
    state(page, 'stale')
    (study.base / 'out/panel.csv').write_bytes(b'\0\1' * 300_000)  # outside the task tree, and no text to compare
    page.locator('#repro-detail .rp-accept-chip').click()
    panel, changed = page.locator('#rp-build-menu'), page.locator('#rp-build-menu .rp-accept-changes > ul > li')
    expect(changed).to_have_count(2)
    said = [words(row) for row in changed.all()]
    assert any(row.startswith('analysis.sh differs') and '+# reworded' in row for row in said)
    assert 'panel.csv differs from the version used for this step. Its changed lines cannot be shown.' in said
    page.wait_for_function("reproStatusIndex(_reproData).analysis.changes?.length === 2", timeout=10000)  # the page behind the panel caught up
    expect(page.locator('#repro-detail .rp-accept-chip')).to_have_attribute('aria-expanded', 'true')
    panel.locator('textarea').fill('I only reworded a comment.')
    study.edit('analysis', before='# reworded again\n')
    (study.base / TABLE).write_text('id,ret\n9,9\n')
    panel.get_by_role('button', name='Accept', exact=True).click()
    expect(panel.locator('.rp-build-error')).to_have_text('The files changed after you read this list, so nothing was accepted. '
                                                         'The list is up to date again. Read it, then decide.')
    assert study.states()['analysis'] == 'stale'
    expect(changed).to_have_count(3)
    assert '+# reworded again' in words(panel) and 'table.csv differs from the output this step recorded.' in words(panel)
    assert panel.locator('textarea').input_value() == 'I only reworded a comment.'
    assert page.evaluate("document.activeElement.className") == 'rp-accept-changes'
    assert 'This step will still read affected, because an earlier step is not current: Step: Build the panel.' in words(panel)
    panel.get_by_role('button', name='Accept', exact=True).click()
    state(page, 'affected')
    assert page.evaluate("document.activeElement.className") == 'reader-title repro-detail-title'
    page.close()


def test_accept_waits_for_a_running_build_and_keeps_the_reason(browser, study):
    study.edit('analysis', before='# reworded\n')
    study.edit('panel', before='touch started\nsleep 3\n')
    page = open_page(browser, study.url, selected='analysis')
    page.locator('#repro-detail .rp-accept-chip').click()
    panel = page.locator('#rp-build-menu')
    page.wait_for_function("!!document.querySelector('#rp-build-menu').dataset.seen")
    panel.locator('textarea').fill('I only reworded a comment.')
    run = study.start('01-data')
    wait_for(study.base / 'started')
    panel.get_by_role('button', name='Accept', exact=True).click()
    expect(panel.locator('.rp-build-error')).to_contain_text('is running')
    expect(panel.get_by_role('button', name='Accept', exact=True)).to_be_disabled()
    run.communicate(timeout=20)
    expect(panel.locator('.rp-build-error')).to_have_text('', timeout=15000)
    assert panel.locator('textarea').input_value() == 'I only reworded a comment.'
    panel.get_by_role('button', name='Accept', exact=True).click()
    state(page, 'accepted')
    page.close()


def test_a_check_that_could_not_run_is_not_said_to_have_passed(browser, study):
    analysis, check = STEPS['02-analysis']
    study.task('02-analysis', [analysis, (*check[:3], [TABLE, 'Data/reference.csv'], [])])
    study.write('Data/reference.csv', 'id,ret\n1,2\n')
    study.build()
    study.edit('analysis', after='# reworded\n')
    page = open_page(browser, study.url, selected='check')
    (study.base / 'Data/reference.csv').unlink()
    page.locator('#repro-detail .rp-build-chip').click()
    plan(page)
    press(page)
    assert outcome(page, 'The check') == ('The check did not run. It needs reference.csv, which is not on this machine. '
                                          '1 earlier step ran.')
    expect(page.locator('#repro-detail .reader-head .repro-step-state')).not_to_contain_text('passed', timeout=15000)
    page.evaluate("reproStartBuild('02-analysis', '')")
    expect(page.locator('#repro-build-status')).not_to_contain_text('The check did not run')
    assert 'complete' not in outcome(page, 'did not run')
    page.close()


def test_a_check_that_passed_on_files_that_are_not_current_says_so(browser, study):
    (study.base / 'Data/raw.csv').unlink()
    (study.base / 'out/panel.csv').unlink()
    page = open_page(browser, study.url, selected='check')
    page.evaluate("reproStartBuild('02-analysis#check', '')")
    assert outcome(page, 'Check passed') == (
        'Check passed on the files as they are. Step: Build the panel did not run. It needs raw.csv, which is not on this machine. '
        'Step: Estimate the models did not run. It needs panel.csv, which is not on this machine. '
        'It still reads affected, because an earlier step is not current: Step: Build the panel, Step: Estimate the models.')
    state(page, 'affected')
    page.close()


def test_the_panel_refuses_what_the_build_would_refuse_and_names_the_wrong_definition(browser, study):
    """A wrong definition in one task: its own steps and those that need them cannot be built, other tasks can."""
    study.write('Data/other.csv', 'id\n1\n')
    study.write('code/other.sh', 'cp Data/other.csv out/other.csv\n')
    study.task('03-other', [('other', 'Copy the other file', None, ['Data/other.csv'], ['out/other.csv'])])
    study.write('code/late.sh', 'cat out/broken.csv\n')
    study.task('04-late', [('late', 'Read what the wrong step writes', 'check', ['out/broken.csv'], [])])
    task = study.root / '02-analysis/task.md'
    task.write_text(task.read_text().replace('steps:\n', 'steps:\n- name: broken\n  outs: [out/broken.csv]\n', 1))
    for path, target, wrong in [('02-analysis', '02-analysis', True), ('02-analysis', '02-analysis#check', True),
                                ('04-late', '04-late', True), ('03-other', '03-other', False)]:
        result = {}
        try:
            repro_run.main(['--task-root', str(study.root), 'build', target, '--dry-run'], build_result=result)
        except SystemExit:
            pass
        assert ('error' in result.get('summary', '')) is wrong, (target, result)
        page = open_page(browser, study.url, path, **({'selected': 'check'} if '#' in target else {}))
        page.evaluate('''target => { const chip = document.createElement('button'); chip.className = 'rp-build-chip';
            chip.dataset.value = target; document.body.append(chip); reproOpenBuildMenu(chip); }''', target)
        lists = plan(page)
        button = page.locator('#rp-build-menu [data-rp-action=build]')
        if wrong:
            assert 'Will run' not in lists and 'May run, if the files they read change' not in lists, lists
            expect(button).to_be_disabled()
            shown = words(page.locator('.rp-plan'))
            assert 'until' in shown and all(line.partition(': ')[2] in shown for line in result['detail']) and "'broken'" in shown, shown
            page.evaluate("reproSetBuildMode(document.querySelector('#rp-build-menu [data-mode=only]'))")
            plan(page)
            expect(button).to_be_disabled()
        else:
            assert lists['Will run'] == ['other']
            expect(button).to_be_enabled()
        page.close()
    page = open_page(browser, study.url, '03-other', layout='graph')
    count = page.locator('.rp-diagnostics summary')
    expect(count).to_have_text(re.compile('^1 error'))
    expect(count).not_to_contain_text('blocked')
    page.close()


def test_a_page_that_switched_worktrees_follows_the_one_it_shows(browser, study, monkeypatch, tmp_path_factory):
    away = Project.__new__(Project)
    away.base = tmp_path_factory.mktemp('side') / 'study'
    away.root = away.base / 'superRA'
    shutil.copytree(study.base, away.base)
    listed = [WorktreeInfo(path=str(p.base), branch=branch, head='a' * 40, task_root=str(p.root), tree_title=None, is_current=False,
                           is_locked=False, is_prunable=False, is_agent=False, last_activity=1.0) for p, branch in ((study, 'main'), (away, 'side'))]
    monkeypatch.setattr(_dashboard_state, 'discover_worktrees', lambda: listed)
    page = open_page(browser, study.url, selected='panel')
    page.evaluate("""() => { window.calls = [];
      for (const name of ['onFullReload', 'onReproUpdated']) {
        const original = window[name];
        window[name] = (...args) => { calls.push(name); return original(...args); };
      } }""")

    def switch(label):
        page.select_option('#worktree-select', label=label)
        page.wait_for_function('() => _sseOpened && _sseSource?.readyState === 1 && !!_reproData')
        page.wait_for_timeout(2500)
        page.evaluate('calls.length = 0')

    def step(name):
        page.wait_for_function('([name, word]) => reproDisplayState(reproStatusIndex(_reproData)[name], false) === word', arg=name, timeout=15000)
    page.wait_for_function("document.querySelectorAll('#worktree-select option').length === 2")
    for label, here, hidden in [('side', away, study), ('main', study, away), ('side', away, study)]:
        switch(label)
        hidden.edit('panel', after=f'# hidden {time.time()}\n')
        page.wait_for_timeout(2500)
        assert page.evaluate('calls') == [], 'an edit in the worktree that the page left'
        here.edit('panel', after=f'# {time.time()}\n')
        step(['panel', 'stale'])
        page.wait_for_timeout(2500)
        assert page.evaluate('calls') == ['onReproUpdated']
        page.evaluate('calls.length = 0')
        name = f'1{len(list(here.root.iterdir()))}-new'
        here.task(name, [])
        page.wait_for_selector(f'#nav-tree [data-path="{name}"]', timeout=15000)
        page.wait_for_timeout(2500)
        assert page.evaluate('calls.filter(c => c === "onFullReload")') == ['onFullReload']
        title = here.root / 'task.md'
        title.write_text(title.read_text().replace('title: ', f'title: {label} '))
        expect(page.locator('#header-title')).to_contain_text(label, timeout=15000)
        assert here.start('01-data').wait(60) == 0
        step(['panel', 'fresh'])
        # A late answer from the worktree the page left changes nothing.
        page.evaluate("""() => { const before = _reproKnown;
          reproTakeKnown('elsewhere', {at: Date.now(), moved: Date.now(), build: null, states: {}, started: {}});
          if (_reproKnown !== before) throw new Error('taken'); }""")
    page.close()


def test_an_open_page_follows_a_run_from_the_command_line(browser, study):
    """The script reads two files it does not declare, so each run changes nothing a build records but how it ended."""
    study.edit('panel', after='if test -e slow; then printf half > out/panel.csv; touch started; sleep 60; fi\n')
    study.edit('check', before='test ! -e broken || exit 1\n')
    study.build()
    lock = (study.root / '.repro/lock.json').read_bytes()
    page = open_page(browser, study.url, selected='check')
    state(page, 'passed')
    (study.base / 'broken').touch()
    assert study.start('02-analysis#check').wait(30) == 1
    state(page, 'failed')
    (study.base / 'broken').unlink()
    assert study.start('02-analysis#check').wait(30) == 0
    state(page, 'passed')
    page.close()

    page = open_page(browser, study.url, '01-data', selected='panel')
    state(page, 'fresh')
    (study.base / 'slow').touch()
    run = study.start('01-data', '--force')
    wait_for(study.base / 'started')
    state(page, 'running')
    expect(page.locator('#repro-build-status')).to_contain_text('Building outside the dashboard')
    os.killpg(run.pid, signal.SIGINT)
    assert run.wait(30) == 1
    state(page, 'stale')
    expect(page.locator('#repro-build-status')).to_be_hidden()
    assert study.states()['panel'] == 'stale' and (study.root / '.repro/lock.json').read_bytes() == lock
    page.close()


def test_only_this_shows_what_the_build_runs_and_never_calls_an_affected_result_current(browser, study):
    study.edit('panel', after='echo 2,3 >> out/panel.csv\n')
    page = open_page(browser, study.url, selected='analysis')
    state(page, 'affected')
    page.locator('#repro-detail .rp-build-chip').click()
    page.locator('.rp-build-more summary').click()
    page.locator('[data-rp-action=build-mode][data-mode=only]').click()
    assert plan(page) == {}
    expect(page.locator('.rp-plan')).to_have_text('Nothing will run, because nothing here has changed.It still reads affected, '
                                                  'because an earlier step is not current: Step: Build the panel.')
    expect(page.locator('#rp-build-menu [data-rp-action=build]')).to_be_disabled()
    assert 'already current' not in words(page.locator('#rp-build-menu .rp-plan'))
    study.edit('analysis', after='# reworded\n')
    page.reload()
    page.wait_for_function('typeof _reproData !== "undefined" && !!_reproData')
    page.evaluate("""() => { const chip = document.createElement('button'); chip.className = 'rp-build-chip'; chip.dataset.value = '02-analysis';
        chip.dataset.rpAction = 'build-menu'; document.querySelector('#repro-detail').append(chip); reproOpenBuildMenu(chip); }""")
    page.locator('.rp-build-more summary').click()
    page.locator('[data-rp-action=build-mode][data-mode=only]').click()
    assert plan(page) == {'Will run': ['analysis'], 'May run, if the files they read change': ['check']}
    assert 'This task will still read affected, because an earlier step is not current: Step: Build the panel.' in words(page.locator('.rp-plan'))
    press(page)
    assert outcome(page, 'Build complete') == ('Build complete. 1 step ran, and 1 had not changed. '
                                               'It still reads affected, because an earlier step is not current: Step: Build the panel.')
    page.close()


def test_a_stop_still_reports_the_failure_before_it_and_the_keyboard_follows(browser, study):
    study.task('03-extra', [('first', 'Try the first model', None, ['Data/raw.csv'], ['out/first.csv']),
                            ('second', 'Try the second model', None, ['Data/raw.csv'], ['out/second.csv'])])
    study.write('code/first.sh', "echo 'KeyError: ret' >&2\nexit 3\n")
    study.write('code/second.sh', 'touch started\nsleep 60\n')
    page = open_page(browser, study.url, '03-extra', selected='second')
    state(page, 'never run')  # the server walked the tree before this task was written
    page.evaluate("""() => { const chip = document.createElement('button'); chip.className = 'rp-build-chip'; chip.dataset.value = '03-extra';
        chip.dataset.rpAction = 'build-menu'; document.querySelector('#repro-detail').append(chip); reproOpenBuildMenu(chip); }""")
    plan(page)
    page.locator('#rp-build-menu [data-rp-action=build]').focus()
    page.keyboard.press('Enter')
    page.wait_for_function("document.activeElement.dataset.rpAction === 'build-stop'")
    wait_for(study.base / 'started')
    page.keyboard.press('Enter')
    said = outcome(page, 'Build stopped')
    assert said == ('Build stopped. Step: Try the second model had not changed any of its files and now reads never run. '
                    'Build failed at Step: Try the first model. $ sh code/first.sh KeyError: ret')
    assert page.evaluate("document.activeElement.className") == 'rp-build-head'
    study.write('code/second.sh', 'cp Data/raw.csv out/second.csv\n')
    assert study.start('03-extra#second').wait(30) == 0
    expect(page.locator('#repro-build-status')).to_be_hidden()
    page.close()


def test_a_failed_step_s_own_page_shows_its_error_once(browser, study):
    study.edit('analysis', before="echo 'KeyError: ret' >&2\nexit 3\n")
    page = open_page(browser, study.url, selected='analysis')
    page.locator('#repro-detail .rp-build-chip').click()
    plan(page)
    press(page)
    state(page, 'failed')
    expect(page.locator('#repro-build-status .rp-build-end')).to_have_count(0)
    assert outcome(page, 'Build failed') == 'Build failed at Step: Estimate the models.'
    assert 'KeyError: ret' in page.locator('#repro-detail [data-run-log]').inner_text()
    page.evaluate("revealReproStep('panel')")
    expect(page.locator('#repro-build-status .rp-build-end')).to_contain_text('KeyError: ret')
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
    assert said.startswith('Build failed at Step: Estimate the models. The check did not run.')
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
    wait_for(study.base / 'started')
    # Closing the page does not stop the build; the next page still offers Stop.
    page.close()
    page = open_page(browser, study.url, selected='analysis')
    page.locator('#repro-build-status').get_by_role('button', name='Stop').click()
    said = outcome(page, 'Build stopped')
    assert said == 'Build stopped. 1 step had finished and kept its result. Step: Estimate the models ' + (
        'had started to change its files' if writes else 'had not changed any of its files') + ' and now reads stale.'
    state(page, 'stale')
    expect(page.locator('#repro-detail .rp-accept-chip')).to_have_count(0 if writes else 1)
    assert study.states()['panel'] == 'fresh' and study.states()['analysis'] == 'stale'
    assert 'failed' not in page.locator('body').inner_text()
    page.close()


def test_a_stop_after_a_step_wrote_new_output_gives_the_later_step_its_state_now(browser, study):
    study.edit('analysis', before='if test -e slow; then touch started; sleep 60; fi\n')
    study.build()
    study.edit('panel', after='echo 2,3 >> out/panel.csv\n')
    (study.base / 'slow').touch()
    page = open_page(browser, study.url, selected='analysis')
    state(page, 'affected')
    page.evaluate("reproStartBuild('02-analysis', '')")
    wait_for(study.base / 'started')
    page.locator('#repro-build-status').get_by_role('button', name='Stop').click()
    said = ('Build stopped. 1 step had finished and kept its result. '
            'Step: Estimate the models had not changed any of its files and now reads stale.')
    assert outcome(page, 'Build stopped') == said
    state(page, 'stale')
    page.wait_for_timeout(4000)
    assert outcome(page, 'Build stopped') == said
    page.reload()
    assert outcome(page, 'Build stopped') == said
    page.close()


def test_an_open_page_follows_an_edit_to_a_file_outside_the_task_tree(browser, study, tmp_path_factory):
    far = tmp_path_factory.mktemp('elsewhere')
    (far / 'rates.csv').write_text('1\n')
    study.write('Data/parts/one.csv', '1\n')
    study.task('03-extra', [('extra', 'Read files from elsewhere', None, ['Data/parts', 'Data/r*.csv', str(far / 'rates.csv')], ['out/extra.csv'])])
    study.write('code/extra.sh', f'cat Data/parts/* {far}/rates.csv > out/extra.csv\n')
    study.build()
    page = open_page(browser, study.url, '03-extra', selected='extra')
    state(page, 'fresh')
    for path in (study.base / 'code/extra.sh', far / 'rates.csv', study.base / 'Data/parts/two.csv', study.base / 'Data/raw.csv',
                 study.base / 'out/extra.csv'):
        before = path.read_text() if path.exists() else None
        path.write_text((before or '') + '# 2\n')
        state(page, 'stale')
        path.write_text(before) if before is not None else path.unlink()
        state(page, 'fresh')
    page.close()


def test_a_file_that_keeps_changing_hides_no_other_edit_and_does_not_keep_the_page_reading(browser, study, monkeypatch):
    monkeypatch.setattr(_dashboard_live, 'FILE_CHECK_SHARE', 1)  # a slow machine does not stretch the 5 s between two reads
    reads, read = [], _dashboard_repro._repro_status_payload
    monkeypatch.setattr(_dashboard_repro, '_repro_status_payload', lambda *args: reads.append(1) or read(*args))
    study.task('03-extra', [('extra', 'Write for a long time', None, ['Data/raw.csv'], ['out/extra.csv'])])
    study.write('code/extra.sh', 'touch started\nwhile test ! -e enough; do echo 1 >> out/extra.csv; sleep .2; done\n')
    page = open_page(browser, study.url, selected='panel')
    state(page, 'fresh')
    build = study.start('03-extra')
    wait_for(study.base / 'started')
    study.edit('panel', after='# 2\n')
    state(page, 'stale')
    assert build.poll() is None
    (study.base / 'enough').touch()
    assert build.wait(30) == 0

    study.edit('panel')
    state(page, 'fresh')
    page.evaluate("revealReproStep('analysis')")
    state(page, 'fresh')
    done = threading.Event()

    def keep_writing():
        while not done.wait(.2):
            with (study.base / 'out/panel.csv').open('a') as out:
                out.write('1,2\n')
    writer = threading.Thread(target=keep_writing)
    writer.start()
    try:
        page.evaluate("revealReproStep('panel')")
        state(page, 'stale')
        reads.clear()
        page.wait_for_timeout(12000)
        assert 1 <= len(reads) <= 3
        study.edit('check', after='# 2\n')
        page.evaluate("revealReproStep('check')")
        state(page, 'stale')
    finally:
        done.set()
        writer.join()
    page.close()


def test_an_input_edited_during_the_run_is_named_as_the_reason(browser, study):
    study.edit('analysis', after='echo "# edited" >> code/analysis.sh\n')
    page = open_page(browser, study.url, selected='panel')
    page.evaluate("reproStartBuild('02-analysis#analysis', '')")
    said = 'analysis.sh changed while the step was running. Build it again.'
    assert outcome(page, 'Build failed') == f'Build failed at Step: Estimate the models. {said}'
    page.evaluate("revealReproStep('analysis')")
    state(page, 'failed')
    expect(page.locator('#repro-detail .rp-causes li').first).to_have_text(said, timeout=15000)
    page.close()


def test_an_output_the_run_did_not_write_is_named_with_the_ways_out(browser, study):
    study.write('code/analysis.sh', f'cp code/fig.png {FIGURE}\n')
    page = open_page(browser, study.url, selected='analysis')
    page.evaluate("reproStartBuild('02-analysis', '')")
    assert re.sub(r' (?=[,.])', '', outcome(page, 'Build not complete')) == (  # a file's state mark can add a space
        'Build not complete. 1 later step did not run. Step: Estimate the models ended without an error but did not write table.csv, '
        'so it now reads stale. Its page lists four ways out.')
    state(page, 'stale')
    detail = page.locator('#repro-detail')
    expect(detail.locator('.repro-status-line li').first).to_have_text('The last run did not write table.csv.')
    expect(detail.locator('[data-unwritten-exits] li')).to_have_count(4)
    expect(detail.locator('[data-outputs]')).to_contain_text('not written')
    page.evaluate("revealReproStep('check')")
    state(page, 'affected')
    expect(detail.locator('.repro-status-line')).to_contain_text('Estimate the models')
    page.evaluate("revealReproStep('analysis')")
    state(page, 'stale')
    detail.locator('.rp-accept-chip').click()
    panel = page.locator('#rp-build-menu')
    page.wait_for_function("!!document.querySelector('#rp-build-menu').dataset.seen")
    assert re.search(r'The last run did not write table\.csv ?\.', words(panel))
    panel.locator('textarea').fill('The table does not depend on the change.')
    panel.get_by_role('button', name='Accept', exact=True).click()
    state(page, 'accepted')
    expect(detail.locator('[data-unwritten-exits]')).to_have_count(0)
    page.close()


@pytest.mark.parametrize('entry', ['deps', 'ignored_deps'])
def test_code_a_step_does_not_list_is_named_until_it_is_listed_or_ignored(browser, study, entry):
    study.write('code/helpers.sh', 'x=1\n')
    study.edit('analysis', before='. code/helpers.sh\n')
    study.build()
    page = open_page(browser, study.url, selected='analysis')
    state(page, 'fresh')
    section = page.locator('#repro-detail [data-unlisted]')
    assert words(section).lower() == (
        'code this step does not list 1 superra does not notice a change in this file. add the line to the step’s deps, or to '
        'ignored_deps if the file cannot change the result. - code/helpers.sh loaded by code/analysis.sh')
    task = study.root / '02-analysis/task.md'
    declared = '  deps:\n  - out/panel.csv\n'
    assert declared in task.read_text()
    task.write_text(task.read_text().replace(declared, declared + ('' if entry == 'deps' else '  ignored_deps:\n') + '  - code/helpers.sh\n'))
    expect(section).to_have_count(0, timeout=15000)
    state(page, 'stale' if entry == 'deps' else 'fresh')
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
    # A fragment change can return before the browser commits the new history entry.
    needs = page.locator('.artifact-lineage').get_by_role('button', name='What this needs')
    expect(needs).to_be_visible()
    page.reload()
    needs.click()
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


def test_a_message_goes_once_a_later_run_started_or_a_state_changed(browser, study):
    """The run from the command line is over before the page asks again, so only the run records can tell."""
    study.task('03-extra', [('extra', 'Try another model', None, ['Data/raw.csv'], ['out/extra.csv'])])
    study.write('code/extra.sh', 'cp Data/raw.csv out/extra.csv\n')
    study.edit('check', before='test ! -e broken || exit 1\n')
    study.build()
    page = open_page(browser, study.url, selected='check')
    status = page.locator('#repro-build-status')

    def check():
        page.evaluate("reproStartBuild('02-analysis#check', '')")
        return outcome(page, 'Check')

    assert check() == 'Check passed.'
    page.reload()
    expect(status).to_contain_text('Check passed.')
    study.write('code/extra.sh', 'exit 1\n')
    assert study.start('03-extra', '--force').wait(30) == 1
    expect(status).to_be_hidden()
    page.reload()
    page.wait_for_function('typeof _reproData !== "undefined" && !!_reproData')
    expect(status).to_be_hidden()

    assert check() == 'Check passed.'
    (study.base / 'broken').touch()
    assert study.start('02-analysis#check').wait(30) == 1
    state(page, 'failed')
    expect(status).to_be_hidden()
    page.reload()
    state(page, 'failed')
    expect(status).to_be_hidden()

    assert check().startswith('Check failed')
    (study.base / 'broken').unlink()
    assert study.start('02-analysis#check').wait(30) == 0
    state(page, 'passed')
    expect(status).to_be_hidden()

    page.evaluate("reproStartBuild('02-analysis', 'force')")
    assert outcome(page, 'Build complete') == 'Build complete. 2 steps ran, and 1 was already current.'
    study.edit('analysis', after='# reworded\n')
    state(page, 'affected')
    expect(status).to_be_hidden()
    page.reload()
    state(page, 'affected')
    expect(status).to_be_hidden()
    page.close()


def test_a_message_stays_for_hours_and_a_dismissed_one_stays_away(browser, study):
    study.edit('check', before="echo 'KeyError: ret' >&2\nexit 3\n")
    page = open_page(browser, study.url, selected='panel')
    page.evaluate("reproStartBuild('02-analysis#check', '')")
    outcome(page, 'Check failed')
    local = study.root / '.repro/local'
    for name, keys in (('dashboard-build', ['started_at']), ('dashboard-result', ['ended_at']), ('last-run', ['started_at'])):
        path = local / f'{name}.json'
        record = json.loads(path.read_text())
        path.write_text(json.dumps(record | {key: record[key] - 5 * 3600 for key in keys}))
    page.reload()
    assert 'KeyError: ret' in outcome(page, 'Check failed')

    status = page.locator('#repro-build-status')
    status.get_by_role('button', name='Dismiss').click()
    expect(status).to_be_hidden()
    page.reload()
    page.wait_for_function('typeof _reproData !== "undefined" && !!_reproData')
    page.wait_for_timeout(2500)
    expect(status).to_be_hidden()
    page.evaluate("reproStartBuild('02-analysis#check', '')")
    outcome(page, 'Check failed')
    page.close()


def test_a_page_reads_the_states_one_at_a_time(browser, study):
    page = open_page(browser, study.url, selected='check')
    page.wait_for_timeout(1000)
    page.evaluate("""() => {
      const read = window.fetch; window.reads = 0; window.open_ = 0; window.most = 0;
      window.fetch = async (url, options) => {
        if (!String(url).includes('/api/repro/status')) return read(url, options);
        reads++; most = Math.max(most, ++open_);
        await new Promise(done => setTimeout(done, 300));
        try { return await read(url, options); } finally { open_--; }
      };
    }""")
    page.evaluate("() => { for (let i = 0; i < 5; i++) onReproUpdated(); }")
    page.wait_for_function('reads === 1 && open_ === 1')
    page.evaluate("() => { for (let i = 0; i < 5; i++) onReproUpdated(); }")
    page.wait_for_function('reads === 2 && open_ === 0')
    page.wait_for_timeout(1000)
    assert page.evaluate('[reads, most]') == [2, 1]
    study.edit('check', before='exit 1\n')
    assert study.start('02-analysis#check').wait(30) == 1
    state(page, 'failed')
    assert page.evaluate('most') == 1
    page.close()


@pytest.mark.parametrize('ending, layout', [
    ('finished', 'graph'), ('finished', 'tree'), ('failed', 'graph'), ('stopped', 'graph'), ('terminal', 'tree'), ('killed', 'graph')])
def test_a_slow_read_never_leaves_a_step_running_after_the_build(browser, study, monkeypatch, ending, layout):
    """Every frame after the build check says nothing runs is looked at, while the status read takes 4 more seconds."""
    first = {'finished': 'fresh', 'failed': 'failed', 'stopped': 'stale', 'terminal': 'fresh', 'killed': 'unknown'}[ending]
    study.edit('panel', after='touch started\nwhile test ! -e go; do sleep .05; done\ntest ! -e broken\n')
    page = open_page(browser, study.url, '01-data', selected='panel', layout=layout)
    if ending in ('terminal', 'killed'):
        run = study.start('.')
    else:
        page.evaluate("reproStartBuild('.', '')")
    wait_for(study.base / 'started')
    page.wait_for_function("_reproBuild.running && _reproData.status.steps.some(e => e.name === 'panel' && e.running)")
    read = _dashboard_repro.compute_status
    monkeypatch.setattr(_dashboard_repro, 'compute_status', lambda *args, **kwargs: (time.sleep(4), read(*args, **kwargs))[1])
    page.evaluate("""since => {
      window.frames_ = [];
      (function look() {
        if (_reproBuild.running === false && !_reproBuild.unknown) frames_.push({
          running: document.querySelectorAll('[data-state=running], .is-running, .rp-running').length,
          word: document.querySelector('#repro-detail .reader-head .repro-step-state').textContent,
          card: document.querySelector('.repro-node[data-step=panel] .repro-node-label')?.textContent,
          header: document.querySelector('#header-count').textContent,
          message: document.querySelector('#repro-build-status').textContent,
          read: (r => r.status.read_at > since && !reproOvertaken(r) && !r.status.steps.some(e => e.running))(_reproData.read || _reproData)});
        requestAnimationFrame(look);
      })();
    }""", time.time())
    if ending == 'failed':
        (study.base / 'broken').touch()
    if ending == 'stopped':
        page.locator('#repro-build-status').get_by_role('button', name='Stop').click()
    elif ending == 'killed':
        os.killpg(run.pid, signal.SIGKILL)
    else:
        (study.base / 'go').touch()
    page.wait_for_function('frames_.length && frames_.at(-1).read', timeout=40000)
    frames = page.evaluate('frames_')
    (study.base / 'go').touch()
    assert len([f for f in frames if not f['read']]) > 30  # the read was slow, so the states before it were on show
    assert not [f for f in frames if f['running'] or 'running' in f['header'] or 'Building' in f['message']]
    if ending == 'killed' and frames[0]['word'] == 'stale':
        first = 'stale'  # a read during the run had already hashed what the step wrote
    assert frames[0]['word'] == first and (layout == 'tree' or first in frames[0]['card'])
    said = {'finished': 'Build complete', 'failed': 'Build failed', 'stopped': 'Build stopped'}.get(ending, '')
    assert frames[0]['message'].strip().startswith(said)
    if first == 'fresh':
        assert frames[0]['header'].strip() == frames[-1]['header'].strip() == '0/2 tasks approved'
    else:
        assert f"{3 if first == 'unknown' else 1} {first}" in frames[0]['header']  # nothing after a killed step is known
    page.close()


MORE = 'echo 3,4 >> out/panel.csv\n'


@pytest.mark.parametrize('case, target, shown', [
    ('changed', '01-data', ['fresh', 'stale', 'affected']),
    ('identical', '01-data', ['fresh', 'fresh', 'passed']),
    ('changed in a terminal', '01-data', ['fresh', 'stale', 'affected']),
    ('only this step', '02-analysis#analysis', ['stale', 'affected', 'stale']),
    ('later step edited', '01-data', ['fresh', 'stale', 'affected']),
    ('killed', '01-data', ['unknown', 'unknown', 'unknown'])])
def test_every_frame_after_a_build_shows_what_the_next_read_finds(browser, study, monkeypatch, case, target, shown):
    """The states of all three steps, the cards of the last two and the counts, while that read takes 2 more seconds."""
    built = 'analysis' if case == 'only this step' else 'panel'
    ends = {'identical': '', 'only this step': f'echo 3,4 >> {TABLE}\n'}.get(case, MORE)
    if case == 'only this step':
        study.edit('panel', after='# edited\n')
    study.edit(built, after=ends + 'touch started\nwhile test ! -e go; do sleep .05; done\n')
    page = open_page(browser, study.url, selected='analysis', layout='graph')
    if case in ('changed in a terminal', 'killed'):
        run = study.start(target)
    else:
        page.evaluate('([target, only]) => reproStartBuild(target, only)', [target, 'only' if case == 'only this step' else ''])
    wait_for(study.base / 'started')
    page.wait_for_function("name => _reproBuild.running && _reproData.status.steps.some(e => e.name === name && e.running)", arg=built)
    if case == 'later step edited':
        study.edit('analysis', after='# edited\n')
        page.wait_for_function("reproDisplayState(_reproData.status.steps.find(e => e.name === 'analysis')) === 'stale'")
    read = _dashboard_repro.compute_status
    monkeypatch.setattr(_dashboard_repro, 'compute_status', lambda *args, **kwargs: (time.sleep(2), read(*args, **kwargs))[1])
    page.evaluate("""since => {
      window.frames_ = [];
      const card = name => document.querySelector('.repro-node[data-step=' + name + '] .rp-mark').dataset.state;
      const state = name => reproDisplayState(reproStatusIndex(_reproData)[name], name === 'check');
      (function look() {
        const read = _reproData.read || _reproData;
        if (_reproBuild.running === false && !_reproBuild.unknown) frames_.push({
          states: ['panel', 'analysis', 'check'].map(state), cards: ['analysis', 'check'].map(card),
          header: document.querySelector('#header-count').textContent, message: document.querySelector('#repro-build-status').textContent,
          read: read.status.read_at > since && !reproOvertaken(read) && !read.status.steps.some(e => e.running)});
        requestAnimationFrame(look);
      })();
    }""", time.time())
    if case == 'killed':
        os.killpg(run.pid, signal.SIGKILL)
    else:
        (study.base / 'go').touch()
    page.wait_for_function('frames_.length && frames_.at(-1).read', timeout=40000)
    page.wait_for_timeout(300)
    frames = page.evaluate('frames_')
    (study.base / 'go').touch()
    before, after = ([f for f in frames if f['read'] == done] for done in (False, True))
    found = ['stale', 'stale', 'affected'] if case == 'killed' else shown
    assert len(before) > 30
    for part, states in ((before, shown), (after, found)):
        if case == 'killed' and part[0]['states'] == found:
            states = found  # a read during the run had already hashed the half-written file
        odd = [f for f in part if f['states'] != states or f['cards'] != states[1:] or f['header'] != part[0]['header']]
        assert not odd, (len(odd), len(part), odd[0], odd[-1])
    assert case == 'killed' or before[0]['header'] == after[0]['header']
    if 'terminal' not in case and case != 'killed':
        assert frames[0]['message'].strip().startswith('Build complete')
    page.close()


@pytest.mark.parametrize('where', ['page', 'terminal'])
def test_a_second_build_does_not_bring_back_the_states_from_before_the_first(browser, study, monkeypatch, where):
    study.task('03-extra', [('second', 'Copy the raw data', None, ['Data/raw.csv'], ['out/second.csv'])])
    study.write('code/second.sh', 'sleep 1\ncp Data/raw.csv out/second.csv\n')
    study.edit('panel', after=MORE)
    page = open_page(browser, study.url, selected='analysis', layout='graph')
    page.wait_for_function("reproStatusIndex(_reproData).second")
    read = _dashboard_repro.compute_status
    monkeypatch.setattr(_dashboard_repro, 'compute_status', lambda *args, **kwargs: (time.sleep(4), read(*args, **kwargs))[1])

    def build(target):
        if where == 'terminal':
            assert study.start(target).wait(30) == 0
        else:
            page.evaluate("target => reproStartBuild(target, '')", target)
    build('01-data')
    page.wait_for_function("reproDisplayState(reproStatusIndex(_reproData).panel) === 'fresh' && !_reproBuild.running")
    page.evaluate("""() => {
      window.frames_ = [];
      (function look() {
        frames_.push(['panel', 'analysis', 'check'].map(name => reproDisplayState(reproStatusIndex(_reproData)[name], name === 'check')).join()
          + ' ' + ['analysis', 'check'].map(name => document.querySelector('.repro-node[data-step=' + name + '] .rp-mark').dataset.state).join());
        requestAnimationFrame(look);
      })();
    }""")
    build('03-extra')
    page.wait_for_timeout(9000)
    assert set(page.evaluate('frames_')) == {'fresh,stale,affected stale,affected'}
    assert page.evaluate("reproDisplayState(reproStatusIndex(_reproData).second)") == 'fresh'
    page.close()


BEFORE = {'panel': set(), 'analysis': {'panel'}, 'check': {'panel', 'analysis'}, 'second': {'panel'}, 'third': {'panel', 'second'}}
CHAINS = tuple(BEFORE)  # two chains that share their first step


class Truth(threading.Thread):
    """Reads every state of the project over and over, straight from its files."""

    def __init__(self, study):
        super().__init__(daemon=True)
        from _repro_acceptance import load_graph
        from _repro_state import HashCache, compute_status
        from _repro_store import runner_paths
        paths, graph, cache = runner_paths(study.base, study.root), load_graph(study.root, study.base), HashCache()
        self.paths = paths
        self.seen, self.over = [], threading.Event()  # (from, to, states), one row per change
        self.read = lambda: {e.step.name: display_state(e) for e in compute_status(
            graph, paths, cache=cache, completed_locks={}, live_build=lock_holder(paths)).entries}

    def run(self):
        while not self.over.is_set():
            began = time.time()
            states = self.read()
            if self.seen and self.seen[-1][2] == states:
                self.seen[-1][1] = time.time()
            else:
                self.seen.append([began, time.time(), states])
            time.sleep(.002)


WATCH = """names => {
  window.frames_ = [];
  const card = name => document.querySelector('#view-reproduction .repro-node[data-step=' + name + '] .rp-mark')?.dataset.state;
  (function look() {
    const read = _reproData && (_reproData.read || _reproData), index = _reproData && reproStatusIndex(_reproData);
    const frame = {states: names.map(n => reproDisplayState(index?.[n], n === 'check').replace('-', ' ')),
      cards: names.map(card).map(s => s?.replace('-', ' ')), at: read ? reproOvertaken(read) ? _reproKnown.at : read.status.read_at || 0 : 0};
    const key = JSON.stringify(frame);
    if (window.last_ !== key) frames_.push(Object.assign({t: Date.now() / 1000}, frame));
    window.last_ = key;
    requestAnimationFrame(look);
  })();
}"""


def random_actions(study, page, rng, runs):
    """Builds from the page and a terminal that overlap reads, edits, stops and kills."""
    def script(name, extra):
        early, late = (round(rng.uniform(0, .5), 2) for _ in range(2))
        study.write(f'code/{name}.sh', f'sleep {early}\n{SCRIPTS[name]}{extra}sleep {late}\n')

    for turn in range(14):
        kind = rng.choice(['page', 'page', 'terminal', 'terminal', 'script', 'input', 'output', 'stop', 'kill', 'read'])
        target = rng.choice(['.', '01-data', '02-analysis', '03-extra', '02-analysis#analysis', '03-extra#second'])
        if kind == 'page':
            page.evaluate('([target, mode]) => { reproStartBuild(target, mode); }', [target, rng.choice(['', '', 'only', 'force'])])
        elif kind == 'terminal':
            runs.append(study.start(target, *rng.choice([(), (), ('--only',), ('--force',), ('-j', '2')])))
        elif kind == 'script':
            name = rng.choice(CHAINS)
            grow = {'panel': 'echo {} >> out/panel.csv\n', 'analysis': f'echo {{}} >> {TABLE}\n', 'second': 'echo {} >> out/second.csv\n',
                    'third': 'echo {} >> out/third.csv\n', 'check': '# {}\n'}[name].format(turn)
            script(name, rng.choice([grow, grow, f'# {turn}\n', '', 'exit 3\n', grow + 'exit 3\n']))
        elif kind == 'input':
            study.write('Data/raw.csv', f'id,ret\n1,{rng.choice([2, turn])}\n')
        elif kind == 'output':
            study.write(rng.choice(['out/panel.csv', TABLE, 'out/second.csv']), f'by hand {turn}\n')
        elif kind in ('stop', 'kill'):
            job = study.root / '.repro/local/dashboard-build.json'
            pids = [run.pid for run in runs if run.poll() is None]
            if rng.random() < .5 and page.evaluate('!!(_reproBuild.running && _reproBuild.job?.alive)'):
                pids = [json.loads(job.read_text())['pid']]
            for pid in pids[:1]:
                try:
                    os.killpg(pid, signal.SIGTERM if kind == 'stop' else signal.SIGKILL)
                except (ProcessLookupError, PermissionError):  # it has just ended
                    pass
        else:
            page.evaluate('() => { onReproUpdated(); }')
        page.wait_for_timeout(rng.choice([0, 50, 300, 800, 1500]))


@pytest.mark.parametrize('seed', range(int(os.environ.get('SUPERRA_BUILD_SEQUENCES', 3))))
def test_in_any_sequence_of_builds_each_state_shown_is_true_since_the_last_change(browser, study, monkeypatch, seed):
    """Each state shown holds at some moment since the page last asked, and the page has asked since any build event."""
    rng, runs = random.Random(seed), []
    study.task('03-extra', [('second', 'Fit the second model', None, ['out/panel.csv'], ['out/second.csv']),
                            ('third', 'Draw the second table', None, ['out/second.csv'], ['out/third.csv'])])
    monkeypatch.setitem(SCRIPTS, 'second', 'cp out/panel.csv out/second.csv\n')
    monkeypatch.setitem(SCRIPTS, 'third', 'cp out/second.csv out/third.csv\n')
    for name in ('second', 'third'):
        study.write(f'code/{name}.sh', SCRIPTS[name])
    study.build()
    read = _dashboard_repro.compute_status

    def slow(*args, **kwargs):
        time.sleep(rng.choice([0, .3, 1, 3]))
        report = read(*args, **kwargs)
        time.sleep(rng.choice([0, .3, 1]))
        return report
    monkeypatch.setattr(_dashboard_repro, 'compute_status', slow)
    page = open_page(browser, study.url, '', layout='graph', expanded=['01-data', '02-analysis', '03-extra'])
    page.wait_for_selector('.repro-node[data-step=third]')
    truth = Truth(study)
    truth.start()
    page.wait_for_timeout(300)
    page.evaluate(WATCH, CHAINS)
    random_actions(study, page, rng, runs)
    for run in runs:
        run.wait(60)
    deadline, agreed = time.monotonic() + 60, 0
    while agreed < 8:  # for two seconds without a build
        shown, final = page.evaluate('frames_.at(-1).states'), truth.read()
        idle = lock_holder(truth.paths) is None and page.evaluate('!reproBuildBusy()')
        agreed = agreed + 1 if idle and shown == [final[name] for name in CHAINS] else 0
        assert time.monotonic() < deadline, (seed, shown, final, idle)
        page.wait_for_timeout(250)
    frames, now = page.evaluate('[frames_, Date.now() / 1000]')
    truth.over.set()
    truth.join(10)
    page.close()

    rows = truth.seen  # a state holds from the reading before it to the reading after it
    rows = [(rows[i - 1][1] if i else 0, rows[i + 1][0] if i + 1 < len(rows) else now, row[2]) for i, row in enumerate(rows)]

    def running(states):
        return {name for name in CHAINS if states[name] == 'running'}
    events = [(began, running(states)) for (_, _, was), (began, _, states) in zip(rows, rows[1:]) if running(was) != running(states)]
    for number, frame in enumerate(frames):
        event, busy = max((e for e in events if e[0] <= frame['at']), default=(0, set()))
        for name, shown, card in zip(CHAINS, frame['states'], frame['cards']):
            # What a running step may be writing counts as it was when that step started.
            since = event if busy & BEFORE[name] else frame['at']
            assert card == shown
            assert shown == 'unknown' or any(
                states[name] == shown for began, ended, states in rows if ended >= since and began <= frame['t'] + .1), \
                (seed, number, name, frame, since, [(row[0], row[1], row[2][name]) for row in rows if row[1] >= since - 2][:12])
        assert number == 0 or frame['at'] >= frames[number - 1]['at']
    for event, _ in events:  # the page learns of a build's step within this many seconds, however slow the reads are
        on_show = [f for f in frames if f['t'] <= event + 4][-1]
        assert event + 4 > now or on_show['at'] >= event, (seed, event, on_show)


def test_a_failed_build_says_so_after_it_restored_an_input_of_a_later_step(browser, study):
    study.task('03-extra', [('one', 'Make one', None, ['Data/raw.csv'], ['out/one.csv']),
                            ('two', 'Make two', None, ['Data/raw.csv'], ['out/two.csv']),
                            ('three', 'Join them', None, ['out/one.csv', 'out/two.csv'], ['out/three.csv'])])
    for name in ('one', 'two'):
        study.write(f'code/{name}.sh', f'cp Data/raw.csv out/{name}.csv\n')
    study.write('code/three.sh', 'cat out/one.csv out/two.csv > out/three.csv\n')
    study.build()
    (study.base / 'out/one.csv').unlink()
    study.write('code/two.sh', "echo 'KeyError: ret' >&2\nexit 3\n")
    page = open_page(browser, study.url, '03-extra', selected='three')
    page.evaluate("reproStartBuild('03-extra', '')")
    said = 'Build failed at Step: Make two. 1 later step did not run. $ sh code/two.sh KeyError: ret'
    assert outcome(page, 'Build failed') == said
    state(page, 'affected')
    page.wait_for_timeout(1500)
    assert outcome(page, 'Build failed') == said
    page.reload()
    assert outcome(page, 'Build failed') == said
    page.close()


def test_a_read_with_no_answer_is_dropped_and_the_next_one_starts(browser, study):
    page = open_page(browser, study.url, selected='check')
    state(page, 'passed')
    page.evaluate("""() => {
      REPRO_READ_LIMIT_MS = 1500;
      const read = window.fetch;
      window.silent = '/api/repro/status';
      window.dropped = [];
      window.fetch = (url, options) => {
        if (!silent || !String(url).split('?')[0].endsWith(silent) || options?.method) return read(url, options);
        const path = silent;
        silent = null;
        return new Promise((_, fail) => options.signal.addEventListener('abort', () => { dropped.push(path); fail(options.signal.reason); }));
      };
    }""")
    study.edit('check', before='exit 1\n')
    assert study.start('02-analysis#check').wait(30) == 1
    page.wait_for_function('dropped.length === 1')
    state(page, 'failed')
    page.evaluate("() => { silent = '/api/repro/build'; reproStartBuild('02-analysis#check', ''); }")
    outcome(page, 'Check failed')
    assert page.evaluate('dropped') == ['/api/repro/status', '/api/repro/build']
    page.close()
