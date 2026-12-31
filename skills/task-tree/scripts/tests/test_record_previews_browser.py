"""Hover previews of tasks and steps: what a card says, where it opens, and what it leaves alone.

uv run --script tests/run_tests.py \
  skills/task-tree/scripts/tests/test_record_previews_browser.py

Runs on the readable-staleness fixture plus a task whose sections hold figures,
tables, mathematics and long lists. With RECORD_PREVIEW_SHOTS=<dir> set, also
saves screenshots of the cards.
"""
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import quote

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from dashboard_fixtures import browser  # noqa: E402,F401
from test_readable_staleness_browser import SENTENCES, TASKS, at_file, at_step, build_fixture, serve, texts  # noqa: E402
import _dashboard_export  # noqa: E402

from playwright.sync_api import expect  # noqa: E402

VIEWPORTS = {'wide': (1400, 900), 'narrow': (390, 844)}
EXPANDED = list(TASKS) + ['06-panel']

PANEL = """---
title: "Build the monthly panel"
status: in-progress
---

## Objective

![Coverage by month](../../Data/coverage.png)

Join the [clean survey](../01-clean/task.md#step-clean) to the **monthly returns** kept by [the archive](../03-archive/task.md), and keep firms with $n_i \\ge 12$ months. <!-- a note -->

| Column | Meaning |
|---|---|
| id | Firm |

Report every firm the join drops, by month and by exchange, with the reason it was dropped, so that a reader of the panel can tell a missing return from a firm that had already left the sample before the month began. Keep the list next to the panel.

### Scope

Only ordinary shares.

## Results

### The panel keeps 252 firms

- 252 firms remain in `panel.csv`.
- The join drops 3 firms.

```python
print('not in a preview')
```

### Later work

Extend the sample.

## Reproduction

```yaml
steps:
  - name: panel
    title: "Join returns to the survey"
    description: "Matches each firm-month to its survey answer and lists what it drops."
    cmd: python Code/join.py
    deps: [Code/join.py, Code/dates.py, Code/drops.py, Code/checks.py, Data/raw/returns.csv, Data/revised/returns.csv, out/clean.csv]
    outs: [out/panel.csv, out/drops.csv, out/coverage.png]
  - name: verify-panel
    kind: check
    title: "The panel has one row per firm-month"
    cmd: python Code/checks.py
    deps: [Code/checks.py, out/panel.csv]
```
"""


@pytest.fixture(scope='module')
def site(tmp_path_factory):
    base = tmp_path_factory.mktemp('record-previews')
    root = build_fixture(base)
    for path in ('Code/join.py', 'Code/dates.py', 'Code/drops.py', 'Code/checks.py', 'Data/raw/returns.csv', 'Data/revised/returns.csv'):
        (base / path).parent.mkdir(parents=True, exist_ok=True)
        (base / path).write_text('x\n')
    (root / '06-panel').mkdir()
    (root / '06-panel/task.md').write_text(PANEL)
    yield from serve(base, root)


def open_page(browser, url, path='', theme='light', viewport='wide', touch=False, **nav):
    width, height = VIEWPORTS[viewport]
    page = browser.new_page(viewport={'width': width, 'height': height}, has_touch=touch)
    page.set_default_timeout(10000)
    page.add_init_script(f"localStorage.setItem('dashboard-theme', '{theme}')")
    page.goto(f'{url}/#/{path}?repro=' + quote(json.dumps({'layout': 'tree', 'expanded': EXPANDED, **nav})))
    page.wait_for_function('() => window._reproData || typeof _reproData !== "undefined" && _reproData')
    return page


def preview(page):
    return page.locator('#file-peek.record-peek')


def words(locator):
    return ' '.join(locator.inner_text().split())


def focus_by_key(page, anchor):
    """Reach *anchor* the way a keyboard does, so the browser shows its focus ring."""
    anchor.evaluate("""el => { const stop = document.createElement('button'); stop.id = 'before'; el.before(stop); stop.focus({preventScroll: true}); }""")
    page.keyboard.press('Tab')
    page.evaluate("document.getElementById('before').remove()")
    assert anchor.evaluate('el => el === document.activeElement')


def finger(page):
    cdp = page.context.new_cdp_session(page)
    return lambda action, *points: cdp.send('Input.dispatchTouchEvent', {'type': 'touch' + action, 'touchPoints': list(points)})


def middle(anchor):
    return anchor.evaluate('el => { const b = el.getBoundingClientRect(); return {x: b.x + b.width / 2, y: b.y + b.height / 2}; }')


def settle(page):
    """A status refresh redraws cards and graphs, so one that lands during a gesture takes its anchor away.
    Wait for the first and hold off the later ones, which have a test of their own."""
    page.evaluate('''async () => {
        window.onReproUpdated = () => {};
        while (_reproNext || _reproPending) await (_reproPending || _reproNext).catch(() => {});
        await document.fonts.ready;
        await new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)));
    }''')
    page.wait_for_timeout(250)


# Where a preview opens: the page to load, how to get there, the anchor, and the title of its card.
def step_reader(page):
    page.evaluate("revealReproStep('merge')")
    at_step(page, 'merge')


def file_reader(page):
    page.evaluate("inspectFile('Data/survey.csv', true)")
    at_file(page, 'Data/survey.csv')
    page.evaluate("document.querySelectorAll('#task-preview details').forEach(d => d.open = true)")


def own_graph(page):
    """A task's own graph draws once its section is open and in view."""
    page.evaluate("document.querySelectorAll('#task-preview details').forEach(d => d.open = true)")
    page.locator('task-graph-view').evaluate("el => el.scrollIntoView({block: 'center'})")
    page.wait_for_selector('task-graph-view .repro-node, task-graph-view .rp-task')


PLACES = {
    'prose step': ('06-panel', None, '#active-node a.ref-step', 'Clean'),
    'prose task': ('06-panel', None, '#active-node a.ref-task', 'Archive the tables'),
    'cause sentence': ('02-model', step_reader, '#repro-detail .rp-causes .ref-step[data-value=clean]', 'Clean'),
    'reader header': ('02-model', step_reader, '#repro-detail .reader-kind .ref-task', 'Estimate the model'),
    'subtask card': ('', None, '.rp-subtask[data-value="06-panel"]', 'Build the monthly panel'),
    'used in, task': ('01-clean', file_reader, '#repro-detail .fn-task[data-value="04-wide"]', 'Read the survey widely'),
    'used in, step': ('01-clean', file_reader, '#repro-detail .fn-step[data-value=wide-1]', 'Wide 1'),
    "a task's own graph, step": ('06-panel', own_graph, 'task-graph-view .repro-node[data-step=panel]', 'Join returns to the survey'),
    "a task's own graph, task": ('', own_graph, 'task-graph-view .rp-task[data-task="01-clean"] .rp-task-title', 'Clean the survey'),
}
GRAPH_PLACES = {
    'project graph, step out of date': ('#view-reproduction .repro-node[data-step=panel]', 'Join returns to the survey'),
    'project graph, step': ('#view-reproduction .repro-node[data-step=archive-rows]', 'Archive rows'),
    'project graph, task': ('#view-reproduction .rp-task[data-task="05-cloud"] .rp-task-title', 'Count the archive'),
}


def places(browser, url, theme, viewport, touch=False):
    """Each place a preview opens, as (name, page, anchor, title of its card)."""
    for name, (path, go, selector, title) in PLACES.items():
        page = open_page(browser, url, path, theme, viewport, touch)
        page.wait_for_selector('#active-node .rendered-md')
        if go:
            go(page)
        anchor = page.locator(selector).first
        anchor.wait_for()
        settle(page)
        anchor.evaluate("el => el.scrollIntoView({block: 'center'})")
        page.wait_for_timeout(250)
        yield name, page, anchor, title
        page.close()
    yield from graph_places(browser, url, theme, viewport, touch)


def graph_places(browser, url, theme, viewport, touch=False):
    for name, (selector, title) in GRAPH_PLACES.items():
        page = open_page(browser, url, '', theme, viewport, touch, layout='graph')
        anchor = page.locator(selector)
        anchor.wait_for()
        settle(page)
        page.evaluate("s => { const el = document.querySelector(s), c = document.querySelector('.repro-canvas').getBoundingClientRect(), a = el.getBoundingClientRect();"
                      " _reproViewport.x += c.left + c.width / 2 - a.left - a.width / 2; _reproViewport.y += c.top + 60 - a.top; reproTransform(); }", selector)
        yield name, page, anchor, title
        page.close()


def one_signal(page, anchor, title):
    """The card is the only thing that opened, and it leaves nothing to click or tab to."""
    card = preview(page)
    expect(card.locator('.reader-title')).to_have_text(title)
    assert page.locator('#ref-note').count() == 0
    assert anchor.evaluate("el => [el, ...el.querySelectorAll('*')].filter(e => e.title && !e.closest('svg, .ref-lead')).map(e => e.title)") == []
    box, size = card.bounding_box(), page.viewport_size
    assert box['x'] >= 0 and box['y'] >= 0 and box['x'] + box['width'] <= size['width'] and box['y'] + box['height'] <= size['height'], box
    assert card.evaluate("c => [...c.querySelectorAll('a, button, [tabindex], summary')].filter(e => !e.closest('[inert]')).length") == 0
    assert card.locator('a[href], details, img, table').count() == 0
    assert card.evaluate('c => c.scrollHeight <= c.clientHeight + 1')


@pytest.mark.parametrize('theme,viewport', [('light', 'wide'), ('dark', 'narrow')])
def test_hover_and_focus_open_one_preview_in_every_place(browser, site, theme, viewport):
    for name, page, anchor, title in places(browser, site['url'], theme, viewport):
        url = page.url
        anchor.hover()
        preview(page).wait_for()
        one_signal(page, anchor, title)
        page.keyboard.press('Escape')
        assert preview(page).count() == 0, name
        page.mouse.move(1, 1)
        anchor.hover()
        preview(page).wait_for()
        page.mouse.move(1, 1)
        expect(preview(page)).to_have_count(0)
        focus_by_key(page, anchor)
        preview(page).wait_for()
        one_signal(page, anchor, title)
        anchor.evaluate('el => el.blur()')
        assert preview(page).count() == 0, name
        assert page.url == url, name


def test_a_touch_hold_previews_and_a_tap_opens(browser, site):
    for name, page, anchor, title in places(browser, site['url'], 'light', 'narrow', touch=True):
        touch, url, point = finger(page), page.url, middle(anchor)
        touch('Start', point)
        if name.startswith('prose'):  # a held link in prose keeps the browser's own menu
            page.wait_for_timeout(650)
            touch('End')
            assert preview(page).count() == 0, name
            continue
        preview(page).wait_for()
        touch('End')
        one_signal(page, anchor, title)
        assert page.url == url, name
        preview(page).tap()
        assert preview(page).count() == 0 and page.url == url, name
        anchor.tap()
        page.wait_for_function("u => location.href !== u || document.querySelector('#local-step-files')?.children.length", arg=url)
        assert preview(page).count() == 0, name


def test_a_held_card_longer_than_its_room_scrolls(browser, site):
    page = open_page(browser, site['url'], '06-panel', viewport='narrow', touch=True)
    page.set_viewport_size({'width': 390, 'height': 600})
    own_graph(page)
    settle(page)
    anchor, touch, card = page.locator('task-graph-view .repro-node[data-step=panel]'), finger(page), preview(page)
    anchor.evaluate("el => el.scrollIntoView({block: 'center'})")
    page.wait_for_timeout(250)
    touch('Start', middle(anchor))
    card.wait_for()
    touch('End')
    assert card.evaluate('c => c.scrollHeight > c.clientHeight + 20')
    at = middle(card)
    touch('Start', at)
    for step in range(1, 9):
        touch('Move', {'x': at['x'], 'y': at['y'] - 12 * step})
        page.wait_for_timeout(16)
    touch('End')
    page.wait_for_function("() => document.getElementById('file-peek').scrollTop > 20")
    expect(card.get_by_text('coverage.png')).to_be_in_viewport()
    card.tap()
    expect(card).to_have_count(0)
    page.close()


def test_a_finger_that_moves_on_pans_the_graph_without_a_preview(browser, site):
    for name, page, anchor, _ in graph_places(browser, site['url'], 'light', 'narrow', touch=True):
        touch, point, before = finger(page), middle(anchor), anchor.bounding_box()
        moved = {'x': point['x'] - 40, 'y': point['y'] + 30}
        touch('Start', point)
        touch('Move', moved)
        page.wait_for_timeout(650)
        assert preview(page).count() == 0, name
        touch('End')
        assert abs(anchor.bounding_box()['x'] - before['x']) > 20, name
        point = middle(anchor)
        touch('Start', point)
        preview(page).wait_for()
        touch('Move', {'x': point['x'] + 30, 'y': point['y']})
        assert preview(page).count() == 0, name
        touch('End')


def test_the_enlarged_graph_shows_its_previews_on_top(browser, site):
    page = open_page(browser, site['url'], '06-panel')
    page.wait_for_selector('#active-node .rendered-md')
    own_graph(page)
    page.locator('task-graph-view').get_by_role('button', name='Enlarge').click()
    node = page.locator('dialog[open] .repro-node[data-step=panel]')
    node.hover()
    expect(preview(page).locator('.reader-title')).to_have_text('Join returns to the survey')
    assert preview(page).evaluate("c => !!c.closest('dialog[open]')")
    page.keyboard.press('Escape')  # closes the preview only
    assert preview(page).count() == 0
    expect(node).to_be_visible()
    page.keyboard.press('Escape')
    expect(page.locator('dialog[open]')).to_have_count(0)
    page.close()


def test_the_wheel_moves_the_graph_out_from_under_its_preview(browser, site):
    for name, page, anchor, _ in graph_places(browser, site['url'], 'light', 'wide'):
        anchor.hover()
        preview(page).wait_for()
        page.mouse.wheel(0, 8)
        expect(preview(page)).to_have_count(0)


def test_a_step_preview_says_what_it_is_where_it_stands_and_its_files(browser, site):
    page = open_page(browser, site['url'], '06-panel')
    node = page.locator('task-graph-view .repro-node[data-step=panel]')
    node.scroll_into_view_if_needed()
    node.hover()
    card = preview(page)
    card.wait_for()
    assert words(card.locator('.reader-kind')) == 'STEP in Task: 06-panel'
    assert words(card.locator('.reader-meta')) == 'panel never run'
    assert words(card.locator('.step-description')) == 'Matches each firm-month to its survey answer and lists what it drops.'
    assert words(card.locator('.brief-reason')) == 'There’s no saved run for this step.'
    # Three of each type, the rest counted, and a folder where two files share a name.
    assert [words(g) for g in card.locator('.step-files').all()] == [
        'Inputs Data returns.csv raw/ returns.csv revised/ clean.csv Code join.py dates.py drops.py +1 more',
        'Outputs Data panel.csv missing drops.csv missing Figure coverage.png missing']
    assert 'python' not in card.inner_text()
    page.close()


@pytest.mark.parametrize('name', ['clean', 'merge', 'vendor-join', 'tables', 'summary', 'gone-rows'])
def test_a_step_preview_gives_the_reason_the_reader_gives(browser, site, name):
    page = open_page(browser, site['url'], '02-model')
    page.wait_for_selector('#active-node .repro-steps')
    page.evaluate("""n => { const p = document.createElement('p'); p.id = 'sample'; p.innerHTML = reproStepLink(n); document.getElementById('active-node').prepend(p); }""", name)
    page.locator('#sample .ref').hover()
    preview(page).wait_for()
    assert texts(preview(page).locator('.rp-causes li')) == SENTENCES[name]
    page.close()


def test_a_step_preview_lists_each_file_as_the_steps_own_page_does(browser, site):
    """A tag comes from this step's run, so a file that only another step reads as changed carries none."""
    page = open_page(browser, site['url'])
    rows = page.evaluate("""() => {
        const chips = html => { const box = document.createElement('div'); box.innerHTML = html; return [...box.querySelectorAll('.step-files .ref-file')].map(a => a.outerHTML); };
        const statuses = reproStatusIndex(_reproData), all = Object.values(workspaceStepIndex().byName).map(step => {
            const own = chips(stepCardHTML(step, statuses));
            return chips(stepBriefHTML(step.name)).map(html => ({step: step.name, html, same: own.includes(html)}));
        }).flat();
        return {count: all.length, different: all.filter(r => !r.same),
                elsewhere: all.filter(r => { const box = document.createElement('div'); box.innerHTML = r.html; return reproFileState(box.firstChild.dataset.value).tag && !box.querySelector('.rp-change-tag'); }).length};
    }""")
    assert rows['count'] > 20 and rows['different'] == []
    assert rows['elsewhere'] > 0
    page.close()


def test_a_current_step_gives_no_reason(browser, site):
    page = open_page(browser, site['url'], '05-cloud')
    page.locator('task-graph-view .repro-node[data-step=archive-rows]').hover()
    card = preview(page)
    card.wait_for()
    assert words(card.locator('.reader-state')) == 'fresh' and card.locator('.rp-causes').count() == 0
    page.close()


def test_a_task_preview_opens_with_its_objective_and_results(browser, site):
    page = open_page(browser, site['url'], '')
    page.locator('.rp-subtask[data-value="06-panel"]').hover()
    card = preview(page)
    card.locator('section').first.wait_for()
    assert words(card.locator('.reader-meta')) == '06-panel in-progress'
    assert words(card.locator('.brief-steps')) == '1 step, 1 check · 2 never run'
    objective, results = card.locator('section').all()
    text = words(objective)
    assert text.startswith('Objective Join the clean survey to the monthly returns kept by the archive, and keep firms with')
    assert objective.locator('.katex').count() == 1 and objective.locator('strong').inner_text() == 'monthly returns'
    assert not any(word in text for word in ('Coverage', 'Column', 'Only ordinary shares', 'a note'))
    # A section that opens with a heading gives the text under it, and code stays out.
    assert words(results) == 'Results 252 firms remain in panel.csv. The join drops 3 firms.'
    assert 'Extend' not in results.inner_text() and 'print' not in results.inner_text()
    line = objective.locator('.record-peek-lines').evaluate('e => [e.clientHeight, parseFloat(getComputedStyle(e).lineHeight)]')
    assert line[0] <= 4 * line[1] + 12
    page.mouse.move(1, 1)
    # Without Results the card holds the Objective alone.
    page.locator('.rp-subtask[data-value="03-archive"]').hover()
    expect(card.locator('.reader-title')).to_have_text('Archive the tables')
    expect(card.locator('h4')).to_have_text(['Objective'])
    assert words(card.locator('.brief-steps')) == '4 steps · 1 missing, 2 never run, 1 accepted'
    page.close()


def test_only_an_open_task_preview_asks_for_anything(browser, site):
    page = open_page(browser, site['url'], '06-panel')
    page.wait_for_selector('#active-node a.ref-step[data-state=stale]')
    page.wait_for_timeout(500)
    asked = []
    page.on('request', lambda r: asked.append(re.sub(r'^https?://[^/]+', '', r.url)))
    page.locator('#active-node a.ref-step').hover()
    preview(page).wait_for()
    page.mouse.move(1, 1)
    page.wait_for_timeout(300)
    assert asked == []
    page.locator('#active-node a.ref-task').hover()
    preview(page).locator('section').first.wait_for()
    assert asked == ['/node/03-archive']
    page.close()


def test_a_slow_task_is_abandoned_and_a_failed_one_says_so(browser, site):
    page = open_page(browser, site['url'], '')
    held = []
    page.route('**/node/02-model', lambda route: held.append(route))
    page.route('**/node/04-wide', lambda route: route.fulfill(status=404, body='gone'))
    page.locator('.rp-subtask[data-value="02-model"]').hover()
    card = preview(page)
    expect(card.locator('.record-peek-text')).to_have_text('Loading the task…')
    with page.expect_event('requestfailed', lambda r: r.url.endswith('/node/02-model')):
        page.locator('.rp-subtask[data-value="01-clean"]').hover()
    expect(card.locator('section')).to_have_text('ObjectiveClean the survey.')
    page.wait_for_timeout(200)
    assert len(held) == 1 and card.count() == 1 and card.locator('.reader-title').inner_text() == 'Clean the survey'
    page.locator('.rp-subtask[data-value="04-wide"]').hover()
    expect(card.locator('.record-peek-text')).to_have_text('Could not load this task.')
    page.close()


def test_a_status_that_changed_shows_at_the_next_hover(browser, site):
    page = open_page(browser, site['url'], '')
    row, card = page.locator('.rp-subtask[data-value="03-archive"]'), preview(page)
    row.hover()
    expect(card.locator('.badge')).to_have_text('in-progress')
    task = site['root'] / '03-archive/task.md'
    before = task.read_text()
    try:
        task.write_text(before.replace('status: in-progress', 'status: approved').replace('Archive the tables.', 'Archive every table.'))
        expect(row).to_have_attribute('data-status', 'approved', timeout=15000)
        page.mouse.move(1, 1)
        expect(card).to_have_count(0)
        row.hover()
        expect(card.locator('.badge')).to_have_text('approved')
        expect(card.locator('section')).to_have_text('ObjectiveArchive every table.')
    finally:
        task.write_text(before)
    page.close()


def test_a_preview_goes_when_an_update_replaces_what_it_names(browser, site):
    page = open_page(browser, site['url'], '')
    row = page.locator('.rp-subtask[data-value="03-archive"]')
    row.hover()
    preview(page).wait_for()
    # The next pointer event lands elsewhere: the replaced row never hears it leave.
    page.evaluate("""() => { const row = document.querySelector('.rp-subtask[data-value="03-archive"]'); row.replaceWith(row.cloneNode(true));
      document.body.dispatchEvent(new PointerEvent('pointerover', {bubbles: true, pointerType: 'mouse'})); }""")
    assert not page.evaluate("document.getElementById('file-peek')?._anchor.isConnected === false")
    page.close()


def test_a_click_opens_the_record_and_leaves_no_preview(browser, site):
    page = open_page(browser, site['url'], '', layout='graph')
    node = page.locator('#repro-node-archive-rows')
    node.wait_for()
    node.hover()
    preview(page).wait_for()
    node.click()
    at_step(page, 'archive-rows')
    page.wait_for_timeout(700)
    assert preview(page).count() == 0
    page.mouse.move(1, 1)
    node.hover()
    preview(page).wait_for()
    page.close()
    page = open_page(browser, site['url'], '06-panel')
    link = page.locator('#active-node a.ref-step')
    link.hover()
    link.click()  # before the preview opens
    at_step(page, 'clean')
    page.wait_for_timeout(500)
    assert preview(page).count() == 0
    page.close()


def test_a_preview_too_tall_for_either_side_stands_beside_its_box(browser, site):
    page = open_page(browser, site['url'], '', layout='graph')
    page.set_viewport_size({'width': 1400, 'height': 620})
    node = page.locator('#repro-node-panel')
    node.wait_for()
    settle(page)
    page.evaluate('reproSetReader(false)')  # the graph takes the whole width
    page.wait_for_function("document.querySelector('.repro-canvas').clientWidth > 1300")
    for share, side in ((.15, 'right'), (.8, 'left')):  # .8 leaves no room on the right
        page.evaluate("""share => { const c = document.querySelector('.repro-canvas').getBoundingClientRect(), a = document.querySelector('#repro-node-panel').getBoundingClientRect();
            _reproViewport.x += innerWidth * share - a.left; _reproViewport.y += c.top + c.height / 2 - a.top - a.height / 2; reproTransform(); }""", share)
        point = middle(node)
        page.mouse.move(point['x'], point['y'])  # hover() would first scroll the box to the middle
        preview(page).wait_for()
        box, card = node.bounding_box(), preview(page).bounding_box()
        assert abs(box['x'] - 1400 * share) < 1  # still where the test put it
        gap = card['x'] - box['x'] - box['width'] if side == 'right' else box['x'] - card['x'] - card['width']
        assert 0 < gap <= 20, side
        assert card['y'] >= 8 and card['y'] + card['height'] <= 613
        page.mouse.move(1, 1)
        expect(preview(page)).to_have_count(0)
    page.close()


def test_navigation_lists_and_a_full_step_card_open_none(browser, site):
    page = open_page(browser, site['url'], '02-model')
    page.wait_for_selector('#active-node .repro-steps')
    page.locator('summary', has_text='Reproduction').first.scroll_into_view_if_needed()
    page.evaluate("document.querySelectorAll('#task-preview details').forEach(d => d.open = true)")
    for selector in ('#nav-tree .task-node[data-path="03-archive"] .task-row', '#crumbs a, #crumbs button', '#step-merge .record-step'):
        anchor = page.locator(selector).first
        anchor.scroll_into_view_if_needed()
        anchor.hover()
        page.wait_for_timeout(450)
        assert page.locator('#file-peek').count() == 0, selector
    page.keyboard.press('Escape')
    page.close()


def spoken(page, name):
    nodes = page.context.new_cdp_session(page).send('Accessibility.getFullAXTree')['nodes']
    return {n.get('description', {}).get('value') for n in nodes if ' '.join(n.get('name', {}).get('value', '').split()) == name}


def test_screen_readers_hear_the_kind_the_task_and_the_state(browser, site):
    page = open_page(browser, site['url'], '06-panel')
    page.wait_for_selector('#active-node a.ref-step[data-state=stale]')
    assert spoken(page, 'Step: clean survey') == {'Step in 01-clean · stale · clean'}
    assert spoken(page, 'Task: the archive') == {'Task 03-archive · in-progress · 1 missing, 2 never run · Archive the tables'}
    page.locator('#active-node a.ref-step').hover()
    preview(page).wait_for()
    assert spoken(page, 'Step: clean survey') == {'Step in 01-clean · stale · clean'}
    page.close()


def test_exports_preview_what_they_hold(browser, site, tmp_path):
    def exported(name, path, **options):
        out = _dashboard_export.generate_dashboard(site['root'], tmp_path / name, **options)
        page = browser.new_page(viewport={'width': 1400, 'height': 900})
        page.goto(out.as_uri() + '#/' + path)
        return page

    page = exported('all.html', '06-panel')
    page.locator('#active-node a.ref-task').hover()
    expect(preview(page).locator('section')).to_have_text('ObjectiveArchive the tables.')
    page.mouse.move(1, 1)
    page.locator('#active-node a.ref-step').hover()
    expect(preview(page).locator('.reader-title')).to_have_text('Clean')
    assert words(preview(page).locator('.rp-causes')) == SENTENCES['clean'][0]
    page.close()

    # The archive is outside this export, so its name is plain text and opens nothing.
    page = exported('one.html', '', root='06-panel')
    link = page.locator('#active-node a', has_text='the archive')
    link.hover()
    page.wait_for_timeout(450)
    assert page.locator('#file-peek').count() == 0
    note = page.evaluate("() => { const box = document.createElement('p'); box.innerHTML = reproTaskLink('03-archive'); return [box.firstChild.title, box.firstChild.hasAttribute('aria-description')]; }")
    assert note[0].startswith('Task 03-archive') and not note[1]
    own_graph(page)
    page.locator('task-graph-view .repro-node[data-step=panel]').hover()
    expect(preview(page).locator('.reader-title')).to_have_text('Join returns to the survey')
    page.close()

    page = exported('docs.html', '06-panel', doc_mode=True)
    links = page.locator('#active-node a[href]')
    links.first.wait_for()
    for link in links.all():
        if link.is_visible():
            link.hover()
            page.wait_for_timeout(400)
            assert preview(page).count() == 0
    page.close()


SHOTS = os.environ.get('RECORD_PREVIEW_SHOTS')


@pytest.mark.skipif(not SHOTS, reason='RECORD_PREVIEW_SHOTS names no directory')
@pytest.mark.parametrize('name,theme,viewport,place', [
    ('step-preview-light-1400', 'light', 'wide', 'prose step'),
    ('task-preview-dark-1400', 'dark', 'wide', 'subtask card'),
    ('step-preview-light-390', 'light', 'narrow', "a task's own graph, step"),
])
def test_screenshots(browser, site, name, theme, viewport, place):
    out = Path(SHOTS)
    out.mkdir(parents=True, exist_ok=True)
    for found, page, anchor, _ in places(browser, site['url'], theme, viewport):
        if found != place:
            continue
        anchor.hover()
        preview(page).wait_for()
        page.wait_for_timeout(300)
        page.screenshot(path=str(out / f'{name}.png'))
        page.close()
        break
