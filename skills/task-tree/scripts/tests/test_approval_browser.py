"""Approve, Undo, who checked a task, and the comment box, as a researcher meets them on the page.

uv run --script tests/run_tests.py skills/task-tree/scripts/tests/test_approval_browser.py
"""
import re
import shutil
import sys
from pathlib import Path

import pytest

pytest.importorskip('playwright.sync_api')
from playwright.sync_api import expect

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _approval
import _dashboard_export
import _dashboard_state
from _worktree_discovery import WorktreeInfo
from test_build_accept_stop_browser import Project, open_page, study, words  # noqa: F401
from test_dag_workspace_browser import browser  # noqa: F401

FINDING = '\n## Review Notes\n\n> 1. **[BLOCKING]** The joint test rejects the model, but the text says that it holds.\n'
WIDTHS = pytest.mark.parametrize('width', [1280, 390])
HINT = 'This records that the researcher checked the task. You can undo it. The agent is told with your next message.'


def mark(project, path, status, record='', notes=''):
    """Give the task this status, as an agent or an editor would write it."""
    file = project.root / path / 'task.md'
    fields = f'status: {status}\n' + (f'approved_by: {record}\n' if record else '')
    file.write_text(re.sub(r'status: .*\n(approved_by: .*\n)?', fields, file.read_text(), count=1) + notes)


def head(project, path='02-analysis'):
    text = (project.root / path / 'task.md').read_text().split('---')[1]
    return [line for line in text.splitlines() if line.startswith(('status', 'approved_by'))]


def buttons(page):
    return page.locator('#active-node .task-approval button').all_inner_texts()


def status(page):
    """The page's words for the status, without the counts of what is out of date."""
    return words(page.locator('#active-node .reader-meta')).split(' · ')[0]


def panel(page):
    page.locator('#active-node .rp-accept-chip').click()
    page.wait_for_selector('#rp-build-menu .rp-panel-actions')
    return page.locator('#rp-build-menu')


def press(page, name):
    page.locator('#rp-build-menu').get_by_role('button', name=name, exact=True).click()


def shows(page, *labels):
    expect(page.locator('#active-node .task-approval button')).to_have_text(list(labels), timeout=15000)


@WIDTHS
def test_approve_takes_two_clicks_and_undo_one(browser, study, width):  # noqa: F811
    mark(study, '02-analysis', 'implemented')
    page = open_page(browser, study.url, width=width)
    shows(page, '✓ Approve')
    box = panel(page)
    assert words(box) == f'Approve: Analysis All results of this task are current. Approve it if you have checked them. {HINT} Approve Cancel'
    press(page, 'Cancel')
    assert head(study) == ['status: implemented'] and box.count() == 0
    panel(page)
    press(page, 'Approve')
    shows(page, 'Undo approval')
    assert head(study) == ['status: approved', 'approved_by: researcher']
    assert status(page) == '02-analysis approved checked by the researcher'
    on_status = "document.activeElement === document.querySelector('#active-node .reader-meta')"
    assert page.evaluate(on_status)
    page.wait_for_timeout(2500)  # the live update brings the same
    assert status(page) == '02-analysis approved checked by the researcher' and buttons(page) == ['Undo approval']
    assert page.evaluate(on_status)
    page.locator('#active-node').get_by_role('button', name='Undo approval').click()
    shows(page, '✓ Approve')
    assert head(study) == ['status: implemented'] and status(page) == '02-analysis implemented'
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    page.close()


@pytest.mark.parametrize('theme', ['light', 'dark'])
def test_too_many_presses_of_enter_do_not_undo_the_approval(browser, study, theme):  # noqa: F811
    mark(study, '02-analysis', 'implemented')
    page = open_page(browser, study.url)
    page.evaluate('theme => document.documentElement.dataset.theme = theme', theme)
    page.locator('#active-node .rp-accept-chip').focus()
    page.keyboard.press('Enter')
    page.wait_for_selector('#rp-build-menu .rp-panel-actions')
    page.locator('#rp-build-menu').get_by_role('button', name='Approve', exact=True).focus()
    for _ in range(6):
        page.keyboard.press('Enter')
        page.wait_for_timeout(60)
    shows(page, 'Undo approval')
    page.keyboard.press('Enter')
    page.wait_for_timeout(500)
    assert head(study) == ['status: approved', 'approved_by: researcher']
    assert [change['action'] for change in _approval._read_log(study.root)['02-analysis']] == ['approve']
    line = page.evaluate("""() => { const s = getComputedStyle(document.activeElement), probe = document.createElement('i');
        probe.style.color = 'var(--accent)'; document.body.append(probe);
        return [document.activeElement.className, s.outlineStyle, s.outlineColor === getComputedStyle(probe).color]; }""")
    assert line == ['reader-meta', 'solid', True]
    page.keyboard.press('Tab')
    assert page.evaluate("!!document.activeElement.closest('#active-node')")
    page.close()


@WIDTHS
def test_results_that_are_not_current_are_named_and_do_not_prevent_it(browser, study, width):  # noqa: F811
    mark(study, '02-analysis', 'implemented')
    study.edit('panel', after='# reworded\n')
    page = open_page(browser, study.url, width=width)
    box = panel(page)
    assert 'You can approve this task, but 2 of its results are not current. Not current' in words(box)
    assert [words(row) for row in box.locator('li').all()] == ['Step: Estimate the models affected', 'Check: Check the headline affected']
    press(page, 'Approve')
    shows(page, 'Undo approval')
    page.close()


def test_a_task_without_steps_says_nothing_about_results(browser, study):  # noqa: F811
    study.task('03-text', [])
    mark(study, '03-text', 'implemented')
    _dashboard_state.rebuild_tree()
    page = open_page(browser, study.url, '03-text')
    assert words(panel(page)) == f'Approve: Text Approve this task if you have checked it. {HINT} Approve Cancel'
    page.close()


def test_steps_that_cannot_be_read_are_not_taken_for_none(browser, study):  # noqa: F811
    mark(study, '02-analysis', 'implemented', notes='\nProse after the steps.\n')
    _dashboard_state.rebuild_tree()
    page = open_page(browser, study.url)
    assert 'Whether the results of this task are current could not be read. Approve it if you have checked them.' in words(panel(page))
    page.close()


@WIDTHS
def test_an_open_blocking_finding_prevents_it_and_is_shown(browser, study, width):  # noqa: F811
    earlier = '\n## Details\n\n### Review Notes\n<!-- superra:fold -->\n\nNotes on the inputs.\n'
    mark(study, '02-analysis', 'implemented', notes=earlier + FINDING)
    page = open_page(browser, study.url, width=width)
    other = page.get_by_role('heading', level=3, name='Review Notes').get_by_role('button')
    expect(other).to_have_attribute('aria-expanded', 'false')
    notes = page.locator('#active-node .active-node-body > [data-section="Review Notes"]')
    heading = notes.locator('.section-toggle')
    heading.click()
    expect(heading).to_have_attribute('aria-expanded', 'false')
    box = panel(page)
    assert words(box) == ('Approve: Analysis This task cannot be approved yet, because a blocking review finding is open. Open finding '
                          'The joint test rejects the model, but the text says that it holds. '
                          'Ask the agent to correct it and have it checked again. Go to the review notes Close')
    assert box.locator('.is-primary').count() == 0
    press(page, 'Go to the review notes')
    expect(heading).to_have_attribute('aria-expanded', 'true')
    expect(heading).to_be_focused()
    expect(notes.locator('blockquote')).to_be_in_viewport()
    expect(other).to_have_attribute('aria-expanded', 'false')
    expect(notes).to_be_in_viewport()
    assert notes.evaluate('e => e.contains(document.activeElement)')
    assert box.count() == 0 and head(study) == ['status: implemented']
    page.close()


@pytest.mark.parametrize('case', ['text', 'finding', 'status'])
def test_what_the_agent_writes_before_the_second_click_is_kept_and_shown(browser, study, case):  # noqa: F811
    mark(study, '02-analysis', 'implemented')
    page = open_page(browser, study.url)
    box = panel(page)
    mark(study, '02-analysis', 'revise' if case == 'status' else 'implemented', notes=FINDING if case == 'finding' else '\nThe agent added this.\n')
    written = (study.root / '02-analysis/task.md').read_text()
    if case == 'text':
        page.wait_for_function("document.querySelector('#active-node').textContent.includes('The agent added this.')")
    press(page, 'Approve')
    expect(box.locator('[role=alert]')).to_have_text('The task has changed since you opened this. Read it again, then decide.')
    assert (study.root / '02-analysis/task.md').read_text() == written
    if case == 'text':
        press(page, 'Approve')
        shows(page, 'Undo approval')
        assert (study.root / '02-analysis/task.md').read_text() == written.replace('status: implemented', 'status: approved\napproved_by: researcher')
    else:
        assert box.locator('.is-primary').count() == 0
        assert ('a blocking review finding is open' if case == 'finding' else 'This one is now revise.') in words(box)
        press(page, 'Close')
    page.close()


def test_undo_after_the_agent_changed_the_status_leaves_its_text(browser, study):  # noqa: F811
    mark(study, '02-analysis', 'approved', 'reviewer')
    page = open_page(browser, study.url)
    shows(page, '✓ Approve', 'Undo approval')
    page.evaluate('_sseSource.close()')
    mark(study, '02-analysis', 'revise', notes='\nThe agent added this.\n')
    written = (study.root / '02-analysis/task.md').read_text()
    page.locator('#active-node').get_by_role('button', name='Undo approval').click()
    expect(page.locator('#open-toast')).to_have_text('There is no approval to undo. This task is now revise.')
    assert (study.root / '02-analysis/task.md').read_text() == written
    page.close()


@WIDTHS
@pytest.mark.parametrize('record, note, so_far', [
    ('reviewer', ' checked by a separate reviewer', 'So far, this task was checked by a separate reviewer.'),
    ('agent', ' checked by the agent only', 'So far, this task was checked by the agent only.'),
    ('', '', 'This task is already approved, but who checked it is not recorded.'),
])
def test_the_researcher_can_approve_after_somebody_else(browser, study, width, record, note, so_far):  # noqa: F811
    mark(study, '02-analysis', 'approved', record)
    page = open_page(browser, study.url, width=width)
    shows(page, '✓ Approve', 'Undo approval')
    assert status(page) == '02-analysis approved' + note
    assert so_far in words(panel(page))
    press(page, 'Approve')
    shows(page, 'Undo approval')
    assert status(page) == '02-analysis approved checked by the researcher'
    page.close()


def test_a_parent_and_other_states_offer_nothing(browser, study):  # noqa: F811
    study.task('03-more/01-part', [])
    study.task('03-more', [])
    for path in ('03-more', '03-more/01-part'):
        mark(study, path, 'approved', 'reviewer')
    mark(study, '01-data', 'in-progress')
    _dashboard_state.rebuild_tree()
    page = open_page(browser, study.url, '03-more')
    expect(page.locator('#active-node .active-node-head .badge')).to_have_text('approved')
    assert status(page) == '03-more approved' and buttons(page) == []
    page.close()
    page = open_page(browser, study.url, '01-data')
    expect(page.locator('#active-node .rp-build-chip')).to_be_visible()
    assert buttons(page) == []
    page.close()


def test_the_page_keeps_an_approval_that_changes_the_parents_too(browser, study):  # noqa: F811
    for path in ('03-more/01-part/01-step', '03-more/01-part', '03-more'):
        study.task(path, [])
        mark(study, path, 'implemented')
    _dashboard_state.rebuild_tree()
    path = '03-more/01-part/01-step'
    page = open_page(browser, study.url, path)
    rows = '#nav-tree .task-row:visible'
    before = [words(row) for row in page.locator(rows).all()]
    for given in ('approved', 'implemented'):
        if given == 'approved':
            panel(page)
            press(page, 'Approve')
        else:
            page.locator('#active-node').get_by_role('button', name='Undo approval').click()
        page.wait_for_timeout(2500)
        assert status(page).startswith(f'{path} {given}')
        assert head(study, '03-more')[0] == f'status: {given}'
        for row in ('03-more', '03-more/01-part', path):
            assert page.locator(f'#nav-tree .task-node[data-path="{row}"]').get_attribute('data-status') == given
        assert page.locator(rows).count() == len(before)  # no branch folded
    page.close()


def test_an_open_page_follows_a_change_of_who_checked(browser, study):  # noqa: F811
    mark(study, '02-analysis', 'approved', 'agent')
    page = open_page(browser, study.url)
    expect(page.locator('#active-node .reader-meta')).to_contain_text('checked by the agent only')
    page.wait_for_timeout(1500)
    mark(study, '02-analysis', 'approved', 'researcher')
    expect(page.locator('#active-node .reader-meta')).to_contain_text('checked by the researcher', timeout=15000)
    shows(page, 'Undo approval')
    page.close()


def test_a_shared_copy_shows_who_checked_and_has_no_button(browser, study):  # noqa: F811
    mark(study, '02-analysis', 'approved', 'reviewer')
    mark(study, '01-data', 'implemented')
    out = study.base / 'dashboard.html'
    out.write_text(_dashboard_export.render_standalone_html(study.root), encoding='utf-8')
    for path, note in (('02-analysis', 'checked by a separate reviewer'), ('01-data', 'implemented')):
        page = open_page(browser, out.as_uri(), path)
        expect(page.locator('#active-node .reader-meta')).to_contain_text(note)
        assert page.locator('#active-node .rp-accept-chip').count() == 0
        assert page.get_by_role('button', name=re.compile('approv', re.I)).count() == 0
        page.close()


def test_approve_goes_to_the_worktree_that_is_shown(browser, study, monkeypatch, tmp_path_factory):  # noqa: F811
    mark(study, '02-analysis', 'implemented')
    away = Project.__new__(Project)
    away.base = tmp_path_factory.mktemp('side') / 'study'
    away.root = away.base / 'superRA'
    shutil.copytree(study.base, away.base)
    listed = [WorktreeInfo(path=str(p.base), branch=branch, head='a' * 40, task_root=str(p.root), tree_title=None, is_current=False,
                           is_locked=False, is_prunable=False, is_agent=False, last_activity=1.0) for p, branch in ((study, 'main'), (away, 'side'))]
    monkeypatch.setattr(_dashboard_state, 'discover_worktrees', lambda: listed)
    page = open_page(browser, study.url)
    page.wait_for_function("document.querySelectorAll('#worktree-select option').length === 2")
    box = panel(page)
    page.select_option('#worktree-select', label='side')
    page.wait_for_function('() => _sseOpened && _sseSource?.readyState === 1 && !!_reproData')
    assert box.count() == 0
    shows(page, '✓ Approve')
    panel(page)
    press(page, 'Approve')
    shows(page, 'Undo approval')
    assert head(away) == ['status: approved', 'approved_by: researcher'] and head(study) == ['status: implemented']
    assert list(_approval._read_log(away.root)) == ['02-analysis'] and _approval._read_log(study.root) == {}
    page.select_option('#worktree-select', label='main')
    shows(page, '✓ Approve')
    page.close()


@WIDTHS
@pytest.mark.parametrize('theme', ['light', 'dark'])
def test_the_comment_box_says_that_the_agent_gets_it_and_uses_the_accent(browser, study, theme, width):  # noqa: F811
    mark(study, '02-analysis', 'implemented')
    page = browser.new_page(viewport={'width': width, 'height': 900})
    page.add_init_script(f"localStorage.setItem('dashboard-theme', '{theme}')")
    page.goto(study.url + '#/02-analysis')
    block = page.locator('#active-node [data-section=Objective] .commentable-block').first
    block.hover()
    block.locator('.comment-gutter-btn').click()
    box = block.locator('textarea')
    outline = """e => { const s = getComputedStyle(e), probe = document.body.appendChild(document.createElement('i'));
      probe.style.color = 'var(--accent)'; const accent = getComputedStyle(probe).color; probe.remove();
      return [document.activeElement === e, s.outlineStyle, s.outlineWidth, s.outlineColor === accent]; }"""
    assert box.evaluate(outline) == [True, 'solid', '2px', True]
    expect(block.locator('.comment-form')).to_contain_text('The agent receives your comment with your next message.')
    box.fill('Which months?')
    # A comment being written stays while the task is approved, and the head follows.
    panel(page)
    press(page, 'Approve')
    shows(page, 'Undo approval')
    page.wait_for_timeout(1500)
    assert box.input_value() == 'Which months?'
    block.get_by_role('button', name='Comment', exact=True).click()
    block.get_by_role('button', name='Edit').click()
    assert block.locator('textarea').evaluate(outline) == [True, 'solid', '2px', True]
    page.close()
