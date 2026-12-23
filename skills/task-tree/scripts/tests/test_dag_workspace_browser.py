"""Rendered DAG navigation and canvas input, using an isolated research fixture.

uv run --script tests/run_tests.py \
  skills/task-tree/scripts/tests/test_dag_workspace_browser.py
"""
import json
import socket
import sys
import threading
import time
from pathlib import Path
from urllib.parse import quote, unquote

import pytest

pytest.importorskip('playwright.sync_api')
from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import _dashboard_export
import _dashboard_state
import plan_dashboard as dashboard
import uvicorn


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
def workspace(tmp_path_factory):
    base = tmp_path_factory.mktemp('dag-workspace')
    root = base / 'superRA'
    root.mkdir()
    (root / 'task.md').write_text('---\ntitle: DAG interaction fixture\nstatus: in-progress\n---\n\n## Objective\n\nInspect dependencies.\n')
    (root / 'config.yaml').write_text('reproduction:\n  runners:\n    sh: sh {script}\n')
    for i in range(4):
        owner = root / f'analysis-{i}'
        owner.mkdir()
        steps = []
        for j in range(4):
            name = f'step-{i}-{j}'
            deps = [f'out/{i}-{j-1}.txt'] if j else ['out/1-3.txt'] if i == 3 else []
            steps.append({'name': name, 'cmd': f'echo {name}', 'deps': deps, 'outs': [f'out/{i}-{j}.txt']})
        import yaml
        prerequisite = 'depends_on: [analysis-1]\n' if i == 2 else ''
        status = {1: 'revise', 2: 'implemented'}.get(i, 'in-progress')
        (owner / 'task.md').write_text(f'---\ntitle: Analysis {i} with a readable research question\nstatus: {status}\n{prerequisite}---\n\n## Objective\n\nRead analysis {i}. [Own step](#step-step-{i}-0). [Other step](../analysis-1/task.md#step-step-1-2).\n\n## Reproduction\n\n```yaml\n' + yaml.safe_dump({'steps': steps}) + '```\n')
    for path in ('analysis-0/phase-a', 'analysis-0/phase-b', 'analysis-0/phase-a/leaf'):
        owner = root / path
        owner.mkdir(parents=True, exist_ok=True)
        name = path.replace('/', '-')
        (owner / 'task.md').write_text(f'---\ntitle: {path}\nstatus: in-progress\n---\n\n## Objective\n\nInspect nested work.\n\n## Reproduction\n\n```yaml\nsteps:\n  - name: {name}\n    cmd: echo nested\n    outs: [out/{name}.txt]\n```\n')
    previous = _dashboard_state.TASK_ROOT
    _dashboard_state.TASK_ROOT = root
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
    yield {'url': f'http://127.0.0.1:{port}', 'base': base}
    server.should_exit = True
    thread.join(5)
    _dashboard_state.TASK_ROOT = previous


def enter(page, url, nav=None):
    url += '#/analysis-0?repro=' + quote(json.dumps(nav or {'layout': 'graph'}))
    page.goto(url)
    page.wait_for_selector('.rp-task')
    page.evaluate('fetchWorktrees()')
    page.evaluate('document.fonts.ready')


def test_dag_renders_and_selection_works(browser, workspace):
    page = browser.new_page(viewport={'width': 1372, 'height': 768})
    enter(page, workspace['url'])
    assert page.locator('.rp-task').count() >= 4
    page.locator('[data-rp-action=fold][data-value="analysis-0"]').click()
    page.wait_for_selector('#repro-node-step-0-0')
    page.locator('#repro-node-step-0-0').dispatch_event('click')
    assert page.evaluate('_reproSelected') == 'step-0-0'
    assert 'step-0-0' in page.locator('#repro-detail').inner_text()
    assert not page.locator('#repro-notice').inner_text()
    page.close()


@pytest.mark.parametrize('width,height', [(1400, 900), (390, 850)])
def test_task_title_and_step_inspect_and_disclosure_expands(browser, workspace, width, height):
    page = browser.new_page(viewport={'width': width, 'height': height})
    enter(page, workspace['url'])
    title = page.locator('.rp-task-title[data-value="analysis-0"]')
    fold = page.locator('.rp-task-fold[data-value="analysis-0"]')
    title.press('Enter')
    assert fold.get_attribute('aria-expanded') == 'false'
    assert fold.evaluate("el => el.parentElement.matches('.rp-task-head > .rp-task-actions') && !!el.previousElementSibling.matches('.rp-build-chip')")
    assert page.locator('#repro-node-step-0-0').count() == 0
    assert page.locator('.rp-task.is-selected').get_attribute('data-task') == 'analysis-0'
    assert page.locator('.rp-map-ports.rp-ports-out .rp-port').count() > 0
    assert page.locator('#dag-task-relations > summary').inner_text() == 'Dependencies'
    assert not page.locator('#task-files [data-side="in"]').count()
    assert page.locator('#task-files [data-side="out"] summary').text_content() == 'Outputs · 4'
    assert page.locator('#task-preview').is_visible()
    assert 'Analysis 0' in page.locator('#active-node h2').inner_text()

    def check_file_round_trip(owner):
        row = page.locator('.rp-map-ports .rp-port').first
        row.scroll_into_view_if_needed()
        filename = row.get_attribute('data-value')

        def geometry():
            return owner.evaluate("""el => {
              const canvas = el.closest('.repro-canvas');
              return [el.getBoundingClientRect().toJSON(), canvas.getBoundingClientRect().toJSON(),
                      {..._reproViewport}, canvas.scrollLeft, canvas.scrollTop];
            }""")

        def heights():
            return page.evaluate("""() => Object.fromEntries([...document.querySelectorAll('body *')]
              .filter(el => el.offsetHeight && !el.closest('.repro-canvas, #active-node'))
              .map((el, i) => [i + ' ' + el.tagName + '#' + el.id + '.' + el.className, el.getBoundingClientRect().height]))""")

        before, rows = geometry(), heights()
        row.click()
        assert page.locator('.repro-file-detail .repro-detail-name').inner_text() == filename
        assert geometry() == before, {k: (rows.get(k), v) for k, v in heights().items() if rows.get(k) != v}
        page.locator('[data-rp-action=file-close]').click()
        assert geometry() == before

    check_file_round_trip(page.locator('.rp-task.is-selected'))
    def covered_controls():
        return page.evaluate("""() => {
          const rails = [...document.querySelectorAll('.rp-map-ports')].map(el => el.getBoundingClientRect());
          return [...document.querySelectorAll('.rp-task-title, .rp-task-fold, .repro-node')].filter(el => {
            const r = el.getBoundingClientRect();
            return rails.some(p => p.left < r.right && p.right > r.left && p.top < r.bottom && p.bottom > r.top);
          }).map(el => el.dataset.value);
        }""")

    assert covered_controls() == []
    fold.press('Space')
    assert fold.get_attribute('aria-expanded') == 'true'
    assert 'Collapse' in fold.get_attribute('aria-label')
    assert covered_controls() == []
    step = page.locator('#repro-node-step-0-0')
    step.press('Enter')
    assert page.locator('.repro-detail-title').inner_text() == 'Step 0 0'
    assert page.locator('.reader-topline #reader-back').inner_text() == '← Back to task'
    check_file_round_trip(step)
    assert page.locator('.rp-map-ports.rp-ports-out .rp-port').count() > 0
    assert covered_controls() == []
    page.locator('#view-reproduction .repro-canvas').click(position={'x': 3, 'y': 3})
    assert page.locator('.repro-detail-title').is_visible()
    assert fold.get_attribute('aria-expanded') == 'true'
    fold.press('Enter')
    assert fold.get_attribute('aria-expanded') == 'false'
    assert step.count() == 0
    assert page.locator('body').evaluate('e => e.scrollWidth <= innerWidth')
    page.close()


def test_reader_back_returns_to_the_previous_selection(browser, workspace):
    page = browser.new_page(viewport={'width': 1400, 'height': 900})
    enter(page, workspace['url'])
    back = page.locator('.reader-topline #reader-back [data-rp-action=history-back]')
    page.locator('.rp-task-title[data-value="analysis-1"]').click()
    page.locator('.rp-task-title[data-value="analysis-2"]').click()
    assert page.evaluate('activePath') == 'analysis-2'
    assert page.locator('#dag-task-relations h3').first.text_content().startswith('What this needs')
    back.click()
    page.wait_for_function("activePath === 'analysis-1'")
    assert page.locator('.rp-task.is-selected').get_attribute('data-task') == 'analysis-1'
    page.locator('#dag-reader-controls [data-rp-action=show-selected]').evaluate('e => e.hidden = false')
    assert page.locator('.reader-topline').evaluate('e => e.offsetHeight + parseFloat(getComputedStyle(e).marginTop)') < 50
    page.close()


def reader_text(page):
    """The reader's visible words once they stop changing, less the Graph-only controls."""
    # Lazy diagrams mount independently when they scroll into view. Compare
    # their summaries along with the rest of the reader, excluding the canvas.
    script = """() => { const hide = [...document.querySelectorAll('#dag-reader-controls, task-graph-view')];
      const d = hide.map(e => e.style.display); hide.forEach(e => e.style.display = 'none');
      const t = document.getElementById('task-preview').innerText; hide.forEach((e, i) => e.style.display = d[i]); return t; }"""
    text, previous = page.evaluate(script), None
    while text != previous:
        page.wait_for_timeout(250)
        previous, text = text, page.evaluate(script)
    return ' '.join(text.split())


@pytest.mark.parametrize('width,height', [(1400, 900), (390, 850)])
def test_one_reader_shows_the_same_record_in_both_layouts(browser, workspace, width, height):
    records = {
        'task with connections': ('analysis-2', {}),
        'task with subtasks': ('analysis-0', {}),
        'step': ('analysis-1', {'selected': 'step-1-2'}),
        'file': ('analysis-1', {'file': 'out/1-3.txt'}),
    }
    ready = {'task with connections': '#dag-task-relations:not([hidden])', 'task with subtasks': '#task-subtasks:not([hidden])',
             'step': '#repro-detail[data-step="step-1-2"]', 'file': '#repro-detail[data-file="out/1-3.txt"]'}
    for record, (path, state) in records.items():
        seen = {}
        for layout in ('tree', 'graph'):
            page = browser.new_page(viewport={'width': width, 'height': height})
            page.goto(workspace['url'] + f'#/{path}?repro=' + quote(json.dumps({**state, 'layout': layout})))
            if width <= 620 and layout == 'graph' and not state:
                page.wait_for_selector('.repro-canvas')
                assert page.locator('#task-preview').is_hidden()
                page.locator('#navigation-toggle').click()
            page.wait_for_selector(ready[record])
            assert page.locator('#btn-workspace' if layout == 'tree' else '#btn-reproduction').get_attribute('class').endswith('active')
            assert page.locator('#task-preview').is_visible()
            assert page.locator('#dag-reader-controls').is_visible() == (layout == 'graph')
            seen[layout] = reader_text(page)
            page.close()
        assert seen['tree'] == seen['graph'], record


READER_AT = "p => activePath === p && [...document.querySelectorAll('#active-node .active-node-body')].some(b => b.dataset.path === p)"


def test_one_reader_tree_links_open_in_place_and_back_retraces(browser, workspace):
    page = browser.new_page(viewport={'width': 1400, 'height': 900})
    back = page.locator('#reader-back [data-rp-action=history-back]')
    title = page.locator('#active-node .active-node-title')
    relations = page.locator('#dag-task-relations')

    def at(path):
        page.wait_for_function(READER_AT, arg=path)

    def open_relations(path):
        at(path)
        page.wait_for_function("p => !document.getElementById('dag-task-relations').hidden && document.getElementById('dag-task-relations').dataset.owner === p", arg=path)
        relations.evaluate('d => d.open = true')

    page.goto(workspace['url'] + '#/analysis-2')
    open_relations('analysis-2')
    relations.get_by_role('button', name='Analysis 1 with a readable research question').click()
    at('analysis-1')
    assert title.inner_text() == 'Analysis 1 with a readable research question'
    back.click()
    at('analysis-2')
    assert title.inner_text() == 'Analysis 2 with a readable research question'

    page.locator('#crumbs .crumb', has_text='root').click()
    at('')
    page.locator('#task-subtasks [data-value="analysis-0"]').click()
    at('analysis-0')
    page.locator('#task-subtasks [data-value="analysis-0/phase-a"]').click()
    at('analysis-0/phase-a')
    back.click()
    at('analysis-0')
    page.locator('#task-subtasks [data-value="analysis-0/phase-a"]').click()
    at('analysis-0/phase-a')
    page.locator('#task-subtasks [data-value="analysis-0/phase-a/leaf"]').click()
    at('analysis-0/phase-a/leaf')
    back.click()
    at('analysis-0/phase-a')
    back.click()
    at('analysis-0')

    page.evaluate("setActive('analysis-1')")
    open_relations('analysis-1')
    route = relations.locator('.rp-dep-task', has=page.locator('[data-value="analysis-3"]')).locator('.rp-dep-evidence')
    route.evaluate('d => d.open = true')
    route.locator('.rp-dep-file[data-value="out/1-3.txt"]').click()
    page.wait_for_selector('#repro-detail[data-file="out/1-3.txt"]')
    assert page.locator('#btn-workspace.active').count() == 1
    page.locator('#repro-detail .fn-in .fn-step[data-value="step-1-3"]').click()
    page.wait_for_selector('#repro-detail[data-step="step-1-3"]')
    page.locator('#reader-back').get_by_role('button', name='← Back to file').click()
    page.wait_for_selector('#repro-detail[data-file="out/1-3.txt"]')
    page.locator('#reader-back [data-rp-action=file-close]').click()
    page.wait_for_function("!document.querySelector('#repro-detail[data-file]')")
    at('analysis-1')
    page.locator('#step-step-1-2 .file-target[data-value="out/1-2.txt"]').click()
    page.wait_for_selector('#repro-detail[data-file="out/1-2.txt"]')
    page.locator('#reader-back [data-rp-action=file-close]').click()
    page.wait_for_function("!document.querySelector('#repro-detail[data-file]')")
    at('analysis-1')
    page.locator('.repro-step-name[data-step="step-1-0"]').click()
    page.wait_for_selector('#repro-detail[data-step="step-1-0"]')
    owner = page.locator('#crumbs .crumb.active')
    page.wait_for_function("() => !document.querySelector('#crumbs .crumb.active').disabled")
    assert owner.inner_text() == 'Analysis 1 with a readable research question'
    owner.click()
    page.wait_for_function("!document.querySelector('#repro-detail[data-step]')")
    at('analysis-1')
    assert title.is_visible() and page.locator('#btn-workspace.active').count() == 1
    page.close()


UNLINKED_NAMES = """() => {
  const g = _reproData.graph, names = new Set();
  g.steps.forEach(s => { names.add(s.name); (s.outs || []).forEach(o => names.add(o.path.logical)); (s.deps || []).forEach(d => names.add(d.logical)); });
  Object.keys(pathTitles).forEach(p => p && names.add(pathTitles[p]));
  const found = [], walker = document.createTreeWalker(document.getElementById('task-preview'), NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) {
    const el = walker.currentNode.parentElement, text = walker.currentNode.textContent;
    if (!el.getClientRects().length || el.closest('a,button,[role=button],pre,.reader-title,.reader-slug,#dag-reader-controls')) continue;
    names.forEach(name => { if (text.includes(name)) found.push(name); });
  }
  return found;
}"""


def test_one_reader_names_are_links(browser, workspace):
    """Outside the record's own heading and code blocks, every task, step, and file the reader names is a control."""
    for path, state in [('analysis-1', {}), ('analysis-1', {'selected': 'step-1-3'}), ('analysis-1', {'file': 'out/1-3.txt'})]:
        page = browser.new_page(viewport={'width': 1400, 'height': 900})
        page.goto(workspace['url'] + f'#/{path}?repro=' + quote(json.dumps({**state, 'layout': 'tree'})))
        page.wait_for_function(READER_AT, arg=path)
        page.wait_for_selector('#active-node .repro-steps', state='attached')
        page.wait_for_selector('#repro-detail[data-step]' if 'selected' in state else
                               '#repro-detail[data-file]' if 'file' in state else '#active-node .repro-steps')
        page.evaluate("document.querySelectorAll('#task-preview details').forEach(d => d.open = true)")
        assert page.evaluate(UNLINKED_NAMES) == [], state
        page.close()


def test_one_reader_grouped_file_names_its_tasks_as_links(browser, tmp_path):
    """A file read by more steps than the reader lists one by one groups them by task; each task heading opens the task."""
    import yaml
    root = tmp_path / 'superRA'
    root.mkdir()
    (root / 'task.md').write_text('---\ntitle: Grouped\nstatus: in-progress\n---\n\n## Objective\n\nx\n')
    tasks = {'writer': [{'name': 'write', 'cmd': 'echo w', 'outs': ['shared.txt']}]}
    for c in range(3):
        tasks[f'consumer-{c}'] = [{'name': f'read-{c}-{s}', 'cmd': 'echo r', 'deps': ['shared.txt'], 'outs': [f'out/{c}-{s}.txt']} for s in range(3)]
    for name, steps in tasks.items():
        (root / name).mkdir()
        (root / name / 'task.md').write_text(f'---\ntitle: {name.title()} task\nstatus: in-progress\n---\n\n## Objective\n\nx\n\n## Reproduction\n\n```yaml\n' + yaml.safe_dump({'steps': steps}) + '```\n')
    export = _dashboard_export.generate_dashboard(root)
    for layout in ('tree', 'graph'):
        page = browser.new_page(viewport={'width': 1400, 'height': 900})
        page.goto(export.as_uri() + '#/writer?repro=' + quote(json.dumps({'file': 'shared.txt', 'layout': layout})))
        page.wait_for_selector('#repro-detail[data-file="shared.txt"] .fn-group')
        assert page.locator('.fn-group').count() == 3
        page.evaluate("document.querySelectorAll('#task-preview details').forEach(d => d.open = true)")
        assert page.evaluate(UNLINKED_NAMES) == [], layout
        group = page.locator('.record-group', has=page.locator('[data-value="consumer-1"]'))
        group.locator('summary').press('Enter')
        assert group.locator('.fn-step:visible').count() == 0
        group.locator('.fn-task').click()
        page.wait_for_function(READER_AT, arg='consumer-1')
        assert page.locator('#btn-workspace' if layout == 'tree' else '#btn-reproduction').get_attribute('class').endswith('active')
        page.close()


@pytest.mark.parametrize('first,second', [('#btn-workspace', '#btn-reproduction'), ('#btn-reproduction', '#btn-workspace')])
def test_one_reader_layout_switch_keeps_place_and_back(browser, workspace, first, second):
    page = browser.new_page(viewport={'width': 1400, 'height': 900})
    page.goto(workspace['url'] + '#/analysis-1')
    page.locator(first).click()
    page.wait_for_selector('#active-node .active-node-title')
    page.evaluate("reproFollowTask('analysis-0')")
    page.wait_for_function("document.querySelector('#active-node .active-node-title').textContent.startsWith('Analysis 0')")
    page.wait_for_selector('#active-node .section-content.uncapped .repro-steps')
    page.evaluate('document.fonts.ready')
    assert page.locator('#task-preview').evaluate('el => (el.scrollTop = 260, el.scrollTop)') == 260
    marker = """() => { const bar = document.querySelector('.reader-topline').getBoundingClientRect(), pane = document.getElementById('task-preview');
      window._anchor = window._anchor || document.elementFromPoint(pane.getBoundingClientRect().left + pane.clientWidth / 2, bar.bottom + 8);
      return [window._anchor.textContent.slice(0, 40), Math.round(window._anchor.getBoundingClientRect().top - bar.bottom), pane.scrollTop]; }"""
    text, offset, _ = page.evaluate(marker)
    page.locator(second).click()
    page.wait_for_timeout(400)
    after_text, after_offset, scroll = page.evaluate(marker)
    assert (after_text, scroll > 0) == (text, True)
    assert abs(after_offset - offset) <= 2
    assert page.evaluate('activePath') == 'analysis-0'
    page.locator('#reader-back [data-rp-action=history-back]').click()
    page.wait_for_function("activePath === 'analysis-1'")
    assert page.locator(second + '.active').count() == 1
    page.close()


def test_one_reader_history_url_names_the_layout_shown(browser, workspace):
    """A history step keeps the layout and rewrites the URL to name it, so a reload keeps it; a hash link names its own."""
    page = browser.new_page(viewport={'width': 1400, 'height': 900})

    def shows(path, layout):
        page.wait_for_function(READER_AT, arg=path)
        page.wait_for_selector(f'#btn-{layout}.active')

    page.goto(workspace['url'] + '#/analysis-0')
    shows('analysis-0', 'workspace')
    page.evaluate("reproFollowTask('analysis-1')")
    shows('analysis-1', 'workspace')
    page.locator('#btn-reproduction').click()
    shows('analysis-1', 'reproduction')
    page.go_back()
    shows('analysis-0', 'reproduction')
    page.reload()
    shows('analysis-0', 'reproduction')
    page.locator('#btn-workspace').click()
    shows('analysis-0', 'workspace')
    page.go_forward()
    shows('analysis-1', 'workspace')
    page.reload()
    shows('analysis-1', 'workspace')
    page.evaluate("location.hash = '#/analysis-2?repro=' + encodeURIComponent(JSON.stringify({layout: 'graph'}))")
    shows('analysis-2', 'reproduction')
    page.close()


def test_task_title_and_step_keep_files_reachable_on_a_short_phone(browser, workspace):
    page = browser.new_page(viewport={'width': 390, 'height': 550})
    enter(page, workspace['url'])
    assert page.locator('#task-preview').is_hidden()
    title = page.locator('.rp-task-title[data-value="analysis-1"]')
    title.press('Enter')
    page.wait_for_selector('.active-node-body[data-path=analysis-1]')
    page.get_by_role('button', name='Back to graph').click()
    assert page.locator('#view-reproduction .repro-canvas').is_visible()
    assert page.locator('.rp-map-ports .rp-port').first.is_visible()
    assert page.locator('#task-preview').is_hidden()
    page.locator('.rp-task-fold[data-value="analysis-1"]').press('Space')
    step = page.locator('#repro-node-step-1-0')
    step.press('Enter')
    assert page.locator('.repro-detail-title').inner_text() == 'Step 1 0'
    page.get_by_role('button', name='Back to graph').click()
    assert step.is_visible()
    page.close()


def test_graph_task_chip_opens_a_closed_reader(browser, workspace):
    page = browser.new_page(viewport={'width': 390, 'height': 744}, has_touch=True, is_mobile=True)
    enter(page, workspace['url'], {'layout': 'graph', 'expanded': ['analysis-0']})
    task = page.locator('#repro-step-count .ref-task[data-value="analysis-0"]')
    task.wait_for()
    assert page.locator('#task-preview').is_hidden()
    task.tap()
    page.wait_for_selector('#task-preview .active-node-body[data-path="analysis-0"]')
    page.locator('#navigation-toggle').tap()
    assert page.locator('#task-preview').is_hidden()
    task.press('Enter')
    page.wait_for_selector('#task-preview .active-node-body[data-path="analysis-0"]')
    page.close()


def test_graph_refresh_updates_a_task_outside_the_loaded_sidebar(browser, workspace):
    page = browser.new_page()
    path = 'analysis-0/phase-a/leaf'
    page.goto(workspace['url'] + '/#/analysis-2')
    page.wait_for_selector('#active-node .repro-steps')
    # The fixture fits in the initial tree. Leave this branch to be fetched on demand.
    page.evaluate('path => document.getElementById(navNodeId(path))?.remove()', path)
    page.evaluate("inspectFile('out/analysis-0-phase-a-leaf.txt', true)")
    card = page.locator('#repro-detail .fn-in .record-task')
    card.wait_for()
    assert page.evaluate('path => !document.getElementById(navNodeId(path))', path)
    assert card.locator('.record-title').inner_text() == path
    assert card.locator('.badge').inner_text() == 'in-progress'
    graph = page.evaluate('_reproData.graph')
    changed = next(t for t in graph['dependencies']['tasks'] if t['path'] == path)
    changed.update(title='Check both samples', status='revise')
    page.route('**/api/repro/graph*', lambda route: route.fulfill(json=graph))
    page.evaluate('() => { onReproUpdated(); }')
    page.locator('#repro-detail .fn-in .record-task .badge-revise').wait_for(timeout=5000)
    assert card.locator('.record-title').inner_text() == 'Check both samples'
    assert card.get_attribute('data-value') == path
    page.close()


def test_status_key_hover_and_keyboard(browser, workspace):
    page = browser.new_page()
    enter(page, workspace['url'])
    trigger = page.locator('.rp-legend-menu summary')
    body = page.locator('.rp-legend-menu .rp-menu-body')
    assert body.is_hidden()
    trigger.hover()
    body.hover()
    page.wait_for_timeout(240)
    assert body.is_visible() and 'stale' in body.inner_text()
    page.keyboard.press('Escape')
    assert body.is_hidden()
    page.mouse.move(1, 1)
    trigger.hover()
    assert body.is_visible()
    page.mouse.move(1, 1)
    body.wait_for(state='hidden', timeout=1000)
    page.keyboard.press('Tab')
    trigger.focus()
    assert body.is_visible()
    page.keyboard.press('Escape')
    assert body.is_hidden() and trigger.evaluate('e => document.activeElement === e')
    page.keyboard.press('Tab')
    page.keyboard.press('Shift+Tab')
    assert body.is_visible()
    page.keyboard.press('Tab')
    assert body.is_hidden()
    page.close()


def test_phone_opens_on_the_map_and_keeps_selection_links(browser, workspace):
    page = browser.new_page(viewport={'width': 390, 'height': 844}, has_touch=True, is_mobile=True)
    page.set_default_timeout(6000)
    page.add_init_script("localStorage.setItem('dashboard-dag-preview', JSON.stringify({visible:true, bottom:300}))")
    enter(page, workspace['url'], {'layout': 'graph', 'expanded': ['analysis-0']})
    reader = page.locator('#task-preview')
    canvas = page.locator('#view-reproduction .repro-canvas')
    assert reader.is_hidden() and canvas.bounding_box()['height'] > 560
    assert not page.locator('.repro-gesture-hint').count()
    assert 'Arrow keys pan' in canvas.get_attribute('aria-label')
    key = page.locator('.rp-legend-menu summary')
    key.tap()
    assert page.locator('.rp-legend-menu .rp-menu-body').is_visible()
    key.tap()
    assert page.locator('.rp-legend-menu .rp-menu-body').is_hidden()
    page.locator('#navigation-toggle').tap()
    assert reader.is_visible()
    page.locator('#btn-workspace').tap()
    page.locator('#btn-reproduction').tap()
    assert reader.is_hidden()
    step = page.locator('#repro-node-step-0-0')
    step.tap()
    page.wait_for_selector('#repro-detail[data-step="step-0-0"]')
    state = '() => [_reproViewport, _reproHiddenTypes, _workspaceFilters]'
    before = page.evaluate(state)
    page.locator('#navigation-toggle').tap()
    assert reader.is_hidden() and page.evaluate(state) == before
    page.reload()
    page.wait_for_selector('#repro-detail[data-step="step-0-0"]')
    assert reader.is_visible()
    assert page.evaluate("JSON.parse(localStorage.getItem('dashboard-dag-preview')).visible")
    page.close()


def test_build_menu_and_explain_card(browser, workspace):
    page = browser.new_page(viewport={'width': 1372, 'height': 768})
    enter(page, workspace['url'])
    page.locator('[data-rp-action=fold][data-value="analysis-1"]').click()
    page.wait_for_selector('#repro-node-step-1-0')
    chip = page.locator('.rp-task[data-task="analysis-1"] .rp-build-chip')
    page.mouse.move(2, 2)
    page.evaluate('document.activeElement.blur()')  # the fold toggle keeps focus, which reveals the chip
    page.wait_for_function('el => getComputedStyle(el).opacity === "0"', arg=chip.element_handle())
    page.locator('.rp-task[data-task="analysis-1"] .rp-task-head').hover()
    page.wait_for_function('el => getComputedStyle(el).opacity === "1"', arg=chip.element_handle())
    chip.click()
    menu = page.locator('#rp-build-menu')
    expect(menu.locator('.rp-plan li')).to_have_count(4)
    assert menu.locator('.rp-plan h4').all_inner_texts() == ['Will run']
    expect(menu.locator('.rp-build-item').first).to_be_hidden()
    menu.locator('.rp-build-more summary').click()
    assert menu.locator('.rp-build-label').all_inner_texts() == ['Only this task', 'Run again anyway']
    page.keyboard.press('Escape')
    assert page.locator('#rp-build-menu').count() == 0
    page.locator('#repro-node-step-1-0').hover()
    page.wait_for_selector('#rp-explain-card .rp-causes')
    assert page.locator('#rp-explain-card .rp-explain-evidence').count() == 0
    assert 'step-1-0' in page.locator('#rp-explain-card').inner_text()
    page.mouse.move(2, 2)
    page.wait_for_selector('#rp-explain-card', state='detached')
    page.locator('#repro-node-step-1-0').hover()
    page.get_by_role('button', name='Show details', exact=True).click()
    page.wait_for_selector('#rp-explain-card.is-pinned')
    canvas = page.locator('#view-reproduction .repro-canvas')
    canvas.click(position={'x': 2, 'y': 2})
    canvas.press('ArrowRight')
    assert page.locator('#rp-explain-card').is_visible()
    page.locator('#rp-explain-card').get_by_role('button', name='Close').click()
    page.locator('.rp-task[data-task="analysis-2"] .rp-task-summary').hover()
    page.wait_for_selector('#rp-explain-card[data-target="analysis-2"]')
    assert 'no saved run' in page.locator('#rp-explain-card').inner_text()
    step_chip = page.locator('#repro-node-step-1-0 + .rp-build-chip-step')
    assert step_chip.get_attribute('data-value') == 'analysis-1#step-1-0'
    page.close()




def faded(page, selector):
    return sorted(page.eval_on_selector_all(selector, 'els => els.map(e => e.dataset.step || e.dataset.task)'))


def test_selection_traces_dependencies_and_the_filter_keeps_them(browser, workspace):
    page = browser.new_page(viewport={'width': 1372, 'height': 768})
    enter(page, workspace['url'], {'layout': 'graph', 'expanded': ['analysis-1', 'analysis-2', 'analysis-3']})
    page.wait_for_selector('#repro-node-step-1-3')
    page.evaluate("""() => { window._layouts = 0; const layout = reproLayoutCards;
      reproLayoutCards = m => { if (!m.local) window._layouts++; return layout(m); }; }""")
    page.locator('#repro-node-step-1-3').dispatch_event('click')
    assert faded(page, '.has-lineage .repro-node.in-lineage') == ['step-1-2', 'step-1-3', 'step-3-0']
    assert faded(page, '.has-lineage .rp-task:not(.in-lineage)') == ['analysis-0', 'analysis-2']
    scope = page.locator('#repro-step-count')
    assert scope.locator('.ref-step .ref-name').inner_text() == 'step-1-3'
    assert scope.text_content().endswith('step-1-3 · 3 of 19 steps')
    page.locator('.rp-task-title[data-value="analysis-1"]').dispatch_event('click')
    assert faded(page, '.has-lineage .repro-node.in-lineage') == [f'step-1-{j}' for j in range(4)] + ['step-3-0']
    assert faded(page, '.has-lineage .rp-task:not(.in-lineage)') == ['analysis-0']
    assert scope.locator('.ref-task').get_attribute('data-value') == 'analysis-1'
    assert '5 of 19 steps' in scope.inner_text()
    assert page.evaluate('window._layouts') <= 2, 'only the changed selection needs a new port footprint'
    page.locator('.rp-legend-menu summary').hover()
    assert page.locator('.rp-legend-menu .repro-legend-item[data-state=missing] .repro-count').inner_text() == '5'

    page.locator('#active-node [data-rp-action=lineage-task][data-direction=down]').click()
    page.wait_for_function("!document.querySelector('.rp-task[data-task=\"analysis-0\"]')")
    assert chips(page) == ['What Analysis 1 with a readable research question affects'], 'a new anchor starts downstream'
    assert page.locator('#filter-trigger').inner_text() == 'Filter · 1'
    page.reload()
    page.wait_for_selector('#repro-node-step-1-3')
    assert page.locator('.rp-task[data-task="analysis-0"]').count() == 0
    page.locator('#btn-workspace').click()
    page.wait_for_function("document.querySelector('#nav-tree .task-node[data-path=analysis-2]\')")
    assert matched(page) == ['analysis-1', 'analysis-2', 'analysis-3']
    page.locator('[data-wf-dir=both]').click()
    assert chips(page) == ['What Analysis 1 with a readable research question needs and affects']
    page.locator('[data-wf-dir=up]').click()
    assert chips(page) == ['What Analysis 1 with a readable research question needs']
    assert matched(page) == ['analysis-1']
    page.locator('.wf-clear').click()
    assert page.locator('#workspace-filter-bar').is_hidden()
    assert page.locator('#nav-tree .task-node[data-path="analysis-0"]').is_visible()
    assert 'filters' not in unquote(page.url)
    page.close()


def chips(page):
    return [label.removeprefix('Edit ') for label in page.eval_on_selector_all('.wf-chip-edit,.wf-chip.is-lineage', 'els => els.map(e => e.getAttribute("aria-label"))')]


def matched(page):
    """Task paths the Tree shows as matches, not context; the root excluded."""
    return sorted(page.eval_on_selector_all('#nav-tree .task-node', """els => els.filter(e => e.dataset.path
      && !e.classList.contains('filter-context') && !e.closest('.task-node[style*="none"]')).map(e => e.dataset.path)"""))


def graph_steps(page):
    return sorted(page.eval_on_selector_all('#view-reproduction .repro-node[data-step]', 'els => els.map(e => e.dataset.step)'))


def varied_states(route):
    """Serve every step `missing` except a stale chain in analysis-1, one fresh, and one failed step."""
    response = route.fetch()
    data = response.json()
    states = {'step-1-0': ('stale', 'stale'), 'step-1-1': ('stale', 'fresh'), 'step-2-0': ('fresh', 'fresh'), 'step-3-0': ('failed', 'failed')}
    for entry in data['steps']:
        if entry['name'] in states:
            entry['status'], entry['local_status'] = states[entry['name']]
    route.fulfill(response=response, json=data)


def show_graph(page, expanded):
    page.locator('#btn-reproduction').click()
    page.evaluate(f"reproNavigate({{expanded:{json.dumps(expanded)}}},false)")
    page.wait_for_function('!!document.querySelector("#view-reproduction .repro-node[data-step]")')
    steps = graph_steps(page)
    page.locator('#btn-workspace').click()
    return steps


def open_add(page):
    page.locator('#filter-trigger').click()
    page.wait_for_selector('#wf-pop .wf-pop-search')


def test_filter_bar_facets_filter_tree_and_graph(browser, workspace):
    page = browser.new_page(viewport={'width': 1372, 'height': 768})
    page.route('**/api/repro/status*', varied_states)
    page.goto(workspace['url'] + '#/analysis-0')
    page.wait_for_function('!!_reproData && document.querySelector("#nav-tree .task-node[data-path=analysis-3]")')
    assert page.locator('#workspace-filter-bar').is_hidden()

    # Task status: a typed value, then the editor's only, group, and is-not controls.
    open_add(page)
    page.keyboard.type('revis')
    page.keyboard.press('Enter')
    assert chips(page) == ['Status is revise'] and matched(page) == ['analysis-1']
    assert show_graph(page, ['analysis-0', 'analysis-1']) == [f'step-1-{j}' for j in range(4)], 'Graph keeps only matching tasks'
    page.locator('[data-wf-edit=status]').click()
    row = page.locator('#wf-pop .wf-row:has([data-wf-value="status|implemented"])')
    assert row.locator('.wf-cnt').inner_text() == '1', 'counts ignore the facet being edited'
    row.hover()
    row.locator('.wf-only').click()
    assert chips(page) == ['Status is implemented'] and matched(page) == ['analysis-2']
    page.locator('[data-wf-group="status|not-started,in-progress,revise"]').click()
    assert chips(page) == ['Status is any of implemented, in-progress, not-started +1']
    page.locator('[data-wf-neg=true]').click()
    assert chips(page)[0].startswith('Status is not') and 'analysis-1' not in matched(page)
    page.keyboard.press('Escape')
    page.locator('[data-wf-remove=status]').click()
    assert page.locator('#workspace-filter-bar').is_hidden()

    # Step state: the group toggle, then one value; a typed state adds another. Affected steps are a state of their own.
    open_add(page)
    page.locator('#wf-pop [data-wf-item]:has-text("Step state")').click()
    attention = page.locator('[data-wf-group="steps|stale,missing,failed,never-run"]')
    attention.click()
    assert chips(page) == ['Steps are failed, stale, missing, never run'] and attention.inner_text() == 'none'
    attention.click()
    assert page.locator('#workspace-filter-bar').is_hidden() and attention.inner_text() == 'all'
    page.locator('input[data-wf-value="steps|stale"]').check()
    assert chips(page) == ['Steps are stale'] and matched(page) == ['analysis-1']
    assert page.locator('#workspace-filter-bar .wf-count').inner_text() == '1 of 8 tasks · 1 of 19 steps'
    page.locator('input[data-wf-value="steps|affected"]').check()
    assert page.locator('#workspace-filter-bar .wf-count').inner_text() == '1 of 8 tasks · 2 of 19 steps'
    page.keyboard.press('Escape')
    open_add(page)
    page.keyboard.type('failed')
    page.keyboard.press('Enter')
    assert chips(page) == ['Steps are failed, stale, affected'] and matched(page) == ['analysis-1', 'analysis-3']
    page.locator('#btn-reproduction').click()
    page.evaluate("reproNavigate({expanded:['analysis-1','analysis-3']},false)")
    page.wait_for_selector('#repro-node-step-3-0')
    assert graph_steps(page) == ['step-1-0', 'step-1-1', 'step-3-0']
    page.locator('#btn-workspace').click()
    page.locator('.wf-clear').click()

    # Task subtree: a typed task adds an In chip; the not-under switch edits a separate Not in list.
    open_add(page)
    page.keyboard.type('Analysis 0')
    page.keyboard.press('Enter')
    assert chips(page) == ['In Analysis 0 with a readable research question']
    assert matched(page) == ['analysis-0', 'analysis-0/phase-a', 'analysis-0/phase-a/leaf', 'analysis-0/phase-b']
    page.locator('[data-wf-edit=scope-in]').click()
    assert page.locator('input[data-wf-scope="analysis-0/phase-a"]').is_disabled()
    page.locator('[data-wf-scope-list=out]').click()
    page.locator('input[data-wf-scope="analysis-0/phase-a"]').check()
    assert chips(page) == ['In Analysis 0 with a readable research question', 'Not in analysis-0/phase-a']
    assert matched(page) == ['analysis-0', 'analysis-0/phase-b']
    page.keyboard.press('Escape')
    assert show_graph(page, ['analysis-0', 'analysis-0/phase-a', 'analysis-0/phase-b']) == ['analysis-0-phase-b'] + [f'step-0-{j}' for j in range(4)]
    page.locator('[data-wf-remove=scope-in]').click()
    assert chips(page) == ['Not in analysis-0/phase-a'] and matched(page) == ['analysis-0', 'analysis-0/phase-b', 'analysis-1', 'analysis-2', 'analysis-3']
    page.locator('[data-wf-edit=scope-out]').click()
    assert page.locator('[data-wf-scope-list=out]').get_attribute('aria-pressed') == 'true', 'a Not in chip opens on its own list'
    page.keyboard.press('Escape')
    page.locator('.wf-clear').click()
    open_add(page)
    page.keyboard.type('Analysis 3')
    page.locator('#wf-pop [data-wf-in="analysis-3"]').click()
    assert chips(page) == ['In Analysis 3 with a readable research question'] and matched(page) == ['analysis-3']
    page.locator('.wf-clear').click()

    # Dependencies: the picker anchors a step without typing; the chip changes direction directly.
    open_add(page)
    page.locator('#wf-pop [data-wf-item]:has-text("Dependencies of a task or step")').click()
    page.locator('[data-wf-depdir=up]').click()
    page.locator('[data-wf-pick="step|step-1-3"]').click()
    assert chips(page) == ['What step-1-3 needs'] and matched(page) == ['analysis-1']
    page.locator('[data-wf-dir=down]').click()
    assert chips(page) == ['What step-1-3 affects'] and matched(page) == ['analysis-1', 'analysis-3']
    assert 'filter-context' in page.locator('#nav-tree .task-node[data-path=""]').get_attribute('class'), 'the root is context'
    page.locator('[data-wf-dir=up]').click()
    assert chips(page) == ['What step-1-3 needs'] and matched(page) == ['analysis-1']
    page.locator('[data-wf-dir=down]').click()
    page.keyboard.press('Escape')
    open_add(page)
    page.keyboard.type('Analysis 2')
    page.keyboard.press('Shift+Enter')
    assert chips(page) == ['What step-1-3 affects', 'What Analysis 2 with a readable research question affects']

    page.reload()
    page.wait_for_function('!!_reproData')
    assert chips(page) == ['What step-1-3 affects', 'What Analysis 2 with a readable research question affects']
    page.locator('.wf-clear').click()
    assert page.evaluate('location.hash').find('filters') == -1
    page.close()


def test_legacy_filter_hashes_load(browser, workspace):
    page = browser.new_page(viewport={'width': 1372, 'height': 768})
    legacy = {'layout': 'tree', 'filters': {'statuses': ['revise'], 'tasks': None, 'lineage': {'anchors': [{'task': 'analysis-1'}], 'direction': 'up'}}}
    page.goto(workspace['url'] + '#/analysis-0?repro=' + quote(json.dumps(legacy)))
    page.wait_for_function('!!_reproData')
    assert chips(page) == ['Status is revise', 'What Analysis 1 with a readable research question needs']
    everything_but_analysis_0 = ['', 'analysis-1', 'analysis-2', 'analysis-3']
    page.goto(workspace['url'] + '#/analysis-1?repro=' + quote(json.dumps({'layout': 'tree', 'filters': {'tasks': everything_but_analysis_0}})))
    page.wait_for_function('document.querySelectorAll(".wf-chip").length === 1')
    assert chips(page) == ['Not in Analysis 0 with a readable research question']
    assert matched(page) == ['analysis-1', 'analysis-2', 'analysis-3']
    page.close()


def test_tree_row_menu_by_mouse_and_keyboard(browser, workspace):
    page = browser.new_page(viewport={'width': 1372, 'height': 768})
    page.goto(workspace['url'] + '#/analysis-0')
    page.wait_for_function('!!_reproData && document.querySelector("#nav-tree .task-node[data-path=analysis-1]")')
    row = page.locator('#nav-tree .task-node[data-path="analysis-1"] > .task-row')
    row.click(button='right')
    menu = page.locator('#row-menu[role=menu]')
    assert menu.locator('[role=menuitem]').all_text_contents() == ['⊂Show only this subtree', '⊄Hide this subtree',
        '⇡What this needs', '⇣What this affects', '⇅What this needs and affects', '↗View task']
    assert page.evaluate('document.activeElement.dataset.rowAction') == 'in'
    page.keyboard.press('ArrowDown')
    assert page.evaluate('document.activeElement.dataset.rowAction') == 'out'
    page.keyboard.press('Escape')
    assert menu.count() == 0 and page.evaluate('document.activeElement.closest(".task-node").dataset.path') == 'analysis-1'

    more = row.locator('.task-row-more')
    page.evaluate('document.activeElement.blur()')
    page.mouse.move(700, 700)
    assert more.is_hidden()
    width = row.locator('.badge').bounding_box()['x']
    row.hover()
    assert more.is_visible() and row.locator('.badge').bounding_box()['x'] == width, 'the ⋯ overlays the row end'
    more.click()
    assert 'is-sheet' not in menu.get_attribute('class') and more.get_attribute('aria-expanded') == 'true'
    page.evaluate('document.activeElement.blur()')
    page.keyboard.press('Escape')
    assert menu.count() == 0 and page.evaluate('document.activeElement.closest(".task-node").dataset.path') == 'analysis-1'
    row.hover()
    more.click()
    menu.locator('[data-row-action=out]').click()
    assert chips(page) == ['Not in Analysis 1 with a readable research question'] and 'analysis-1' not in matched(page)
    page.locator('.wf-clear').click()

    # Hiding inside an In subtree keeps the In chip and the hidden leaf's parent.
    page.locator('#nav-tree .task-node[data-path="analysis-0"] > .task-row').click(button='right')
    menu.locator('[data-row-action=in]').click()
    page.evaluate("restoreExpandedNavPaths(['analysis-0', 'analysis-0/phase-a'])")
    page.locator('#nav-tree .task-node[data-path="analysis-0/phase-a/leaf"] > .task-row').click(button='right')
    menu.locator('[data-row-action=out]').click()
    assert chips(page) == ['In Analysis 0 with a readable research question', 'Not in analysis-0/phase-a/leaf']
    assert matched(page) == ['analysis-0', 'analysis-0/phase-a', 'analysis-0/phase-b']
    page.locator('.wf-clear').click()

    row.focus()
    page.keyboard.press('Shift+F10')
    for _ in range(2):
        page.keyboard.press('ArrowDown')
    page.keyboard.press('Enter')
    assert chips(page) == ['What Analysis 1 with a readable research question needs']
    page.locator('.wf-clear').click()

    page.locator('#nav-tree .task-node[data-path=""] > .task-row').click(button='right')
    assert menu.locator('[data-row-action]').evaluate_all('els => els.map(e => e.dataset.rowAction)') == ['in', 'out', 'open'], \
        'the project root offers no dependency items'
    page.keyboard.press('Escape')
    page.close()


def test_phone_divider_resizes_by_touch_and_keyboard_without_changing_the_desktop_height(browser, workspace):
    page = browser.new_page(viewport={'width': 390, 'height': 744}, has_touch=True, is_mobile=True)
    page.add_init_script("""if (!localStorage.getItem('dashboard-dag-preview'))
      localStorage.setItem('dashboard-dag-preview', JSON.stringify({bottom:310}))""")
    enter(page, workspace['url'], {'layout': 'graph', 'expanded': ['analysis-0']})
    page.locator('#repro-node-step-0-0').tap()
    page.wait_for_selector('#repro-detail[data-step="step-0-0"]')
    grip = page.locator('#dag-preview-resizer')
    grip.wait_for()
    low, high = [int(grip.get_attribute('aria-value' + key)) for key in ('min', 'max')]
    assert high - low >= 200
    grip.press('Home')
    assert int(grip.get_attribute('aria-valuenow')) == low
    zoom = page.evaluate('_reproViewport.zoom')
    url = page.url
    # Start outside the thin visible handle, within its touch target.
    rect = grip.bounding_box()
    x, y = round(rect['x'] + rect['width'] / 2), round(rect['y'] + rect['height'] / 2) - 14
    cdp = page.context.new_cdp_session(page)
    for action, dy in [('Start', 0), ('Move', 60), ('Move', 140), ('End', None)]:
        cdp.send('Input.dispatchTouchEvent', {'type': 'touch' + action,
                                             'touchPoints': [] if dy is None else [{'x': x, 'y': y - dy}]})
    assert abs(int(grip.get_attribute('aria-valuenow')) - low - 140) <= 1
    assert page.url == url and page.evaluate('_reproViewport.zoom') == zoom
    grip.press('End')
    assert int(grip.get_attribute('aria-valuenow')) == high
    assert page.locator('#view-reproduction .repro-canvas').bounding_box()['height'] >= 99
    assert page.evaluate("JSON.parse(localStorage.getItem('dashboard-dag-preview')).bottom") == 310
    page.reload()
    page.wait_for_selector('#repro-detail[data-step="step-0-0"]')
    grip.wait_for()
    assert abs(int(grip.get_attribute('aria-valuenow')) - high) <= 1
    page.close()


def test_graph_pinch_pan_and_rotate(browser, workspace):
    page = browser.new_page(viewport={'width': 390, 'height': 844}, has_touch=True, is_mobile=True)
    enter(page, workspace['url'])
    canvas = page.locator('#view-reproduction .repro-canvas')
    box = canvas.bounding_box()
    zoom = page.locator('.repro-viewport-controls').bounding_box()
    assert zoom['y'] + zoom['height'] <= box['y']
    cdp = page.context.new_cdp_session(page)

    def touch(action, *xs):
        points = [{'x': x, 'y': box['y'] + box['height'] / 2} for x in xs]
        cdp.send('Input.dispatchTouchEvent', {'type': 'touch' + action, 'touchPoints': points})

    before = page.evaluate('_reproViewport.zoom')
    touch('Start', 145, 245)
    touch('Move', 95, 295)
    touch('End')
    page.wait_for_function('z => _reproViewport.zoom > 1.5 * z', arg=before)
    x = page.evaluate('_reproViewport.x')
    touch('Start', 180)
    touch('Move', 240)
    touch('End')
    page.wait_for_function('x => _reproViewport.x > x + 40', arg=x)
    page.set_viewport_size({'width': 844, 'height': 390})
    page.locator('#task-preview').wait_for(state='hidden')
    page.locator('#navigation-toggle').tap()
    page.get_by_role('button', name='Back to graph').tap()
    assert canvas.is_visible()
    assert page.evaluate('document.documentElement.scrollHeight === innerHeight')
    page.close()


def test_tree_row_menu_on_touch(browser, workspace):
    context = browser.new_context(viewport={'width': 1180, 'height': 820}, has_touch=True)
    page = context.new_page()
    page.goto(workspace['url'] + '#/analysis-0')
    page.wait_for_function('!!_reproData && document.querySelector("#nav-tree .task-node[data-path=analysis-2]")')
    cdp = context.new_cdp_session(page)
    row = page.locator('#nav-tree .task-node[data-path="analysis-2"] > .task-row')
    more = row.locator('.task-row-more')
    assert more.is_visible(), 'touch has no hover, so the ⋯ always shows'
    hit = more.bounding_box()
    assert min(hit['width'], hit['height']) >= 44
    assert row.locator('.task-title-text').bounding_box()['width'] > 100

    def press(dx=0, hold=700):
        box = row.locator('.badge').bounding_box()
        x, y = box['x'] + box['width'] / 2, box['y'] + box['height'] / 2
        cdp.send('Input.dispatchTouchEvent', {'type': 'touchStart', 'touchPoints': [{'x': x, 'y': y}]})
        if dx:
            cdp.send('Input.dispatchTouchEvent', {'type': 'touchMove', 'touchPoints': [{'x': x + dx, 'y': y}]})
        page.wait_for_timeout(hold)
        cdp.send('Input.dispatchTouchEvent', {'type': 'touchEnd', 'touchPoints': []})
        page.wait_for_timeout(100)

    press()
    sheet = page.locator('#row-menu.is-sheet')
    assert sheet.is_visible() and 'analysis-2' in sheet.locator('.row-menu-path').inner_text()
    assert page.evaluate('activePath') == 'analysis-0', 'the touch ending a long-press does not open the task'
    sheet.locator('[data-row-action=cancel]').tap()
    page.wait_for_selector('#row-menu', state='detached')

    press(dx=30)
    assert page.locator('#row-menu').count() == 0, 'moving cancels the long-press'

    more.tap()
    assert sheet.is_visible()
    page.locator('.row-menu-backdrop').tap(position={'x': 20, 'y': 20})
    page.wait_for_selector('#row-menu', state='detached')

    row.locator('.badge').tap()
    page.wait_for_function('activePath === "analysis-2"')
    context.close()


def test_five_chips_never_overflow_the_page(browser, workspace):
    nav = {'layout': 'tree', 'filters': {'status': {'neg': True, 'values': ['archived', 'postponed']}, 'steps': ['failed', 'missing', 'stale'],
           'scope': {'in': ['analysis-0', 'analysis-1'], 'out': ['analysis-0/phase-a']}, 'lineage': [{'task': 'analysis-1', 'direction': 'up'}]}}
    for width in (390, 768, 1440):
        for theme in ('light', 'dark'):
            page = browser.new_page(viewport={'width': width, 'height': 800})
            page.add_init_script(f'localStorage.setItem("dashboard-theme", "{theme}")')
            page.goto(workspace['url'] + '#/analysis-1?repro=' + quote(json.dumps(nav)))
            page.wait_for_function('!!_reproData && document.querySelectorAll(".wf-chip").length === 5')
            overflow = page.evaluate('document.documentElement.scrollWidth - document.documentElement.clientWidth')
            assert overflow <= 0, f'{width}px {theme}: {overflow}px horizontal overflow'
            page.close()

def _tiny_pdf(draw=b'0 0 1 rg 20 20 160 60 re f'):
    objs = [b'<< /Type /Catalog /Pages 2 0 R >>', b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
            b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 100] /Contents 4 0 R >>']
    objs.append(b'<< /Length %d >>\nstream\n%s\nendstream' % (len(draw), draw))
    out, offsets = bytearray(b'%PDF-1.4\n'), []
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += b'%d 0 obj\n%s\nendobj\n' % (i, body)
    xref = len(out)
    out += b'xref\n0 %d\n0000000000 65535 f \n' % (len(objs) + 1) + b''.join(b'%010d 00000 n \n' % o for o in offsets)
    out += b'trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n' % (len(objs) + 1, xref)
    return bytes(out)


def test_file_hover_preview(browser, workspace):
    figs = workspace['base'] / 'figs'
    figs.mkdir(exist_ok=True)
    (figs / 'table.csv').write_text('year,ret\n2001,0.10\n')
    (figs / 'fig.pdf').write_bytes(_tiny_pdf())
    page = browser.new_page(viewport={'width': 1372, 'height': 768})
    enter(page, workspace['url'])
    page.locator('[data-rp-action=fold][data-value="analysis-0"]').click()
    page.wait_for_selector('#repro-node-step-0-0')
    page.locator('#repro-node-step-0-0').dispatch_event('click')
    output = page.locator('#repro-detail [data-peek="out/0-0.txt"]')
    assert output.get_attribute('title') is None
    output.hover()
    page.wait_for_selector('#file-peek :text("Not built yet")')
    page.evaluate("""() => ['figs/table.csv', 'figs/fig.pdf'].forEach(path => {
      const a = document.createElement('a'); a.href = '#'; a.textContent = path; a.dataset.peek = path; a.style.display = 'block';
      document.querySelector('#repro-detail').prepend(a); })""")
    page.locator('[data-peek="figs/table.csv"]').hover()
    page.wait_for_selector('#file-peek tbody td:text-is("0.10")')
    assert page.evaluate('_pdfjs') is None
    page.locator('[data-peek="figs/fig.pdf"]').hover()
    page.wait_for_selector('#file-peek img[src^="data:image/png"]')
    page.mouse.move(2, 2)
    page.wait_for_selector('#file-peek', state='detached')
    page.close()


def test_selected_graph_filename_previews_without_a_click(browser, workspace):
    page = browser.new_page(viewport={'width': 1372, 'height': 768})
    enter(page, workspace['url'], {'layout': 'graph', 'file': 'out/0-0.txt'})
    name = page.locator('#repro-step-count [data-peek="out/0-0.txt"]')
    assert name.get_attribute('title') is None
    name.hover()
    expect(page.locator('#file-peek .rp-float-head')).to_have_text('out/0-0.txt')
    page.keyboard.press('Escape')
    page.wait_for_selector('#file-peek', state='detached')
    page.mouse.move(2, 2)
    page.locator('.rp-legend-menu summary').focus()
    page.keyboard.press('Shift+Tab')
    assert name.evaluate('e => document.activeElement === e')
    page.wait_for_selector('#file-peek')
    page.keyboard.press('Escape')
    page.wait_for_selector('#file-peek', state='detached')
    assert name.evaluate('e => document.activeElement === e')
    page.close()


def test_step_reader_file_previews_on_hover(browser, workspace):
    page = browser.new_page(viewport={'width': 1372, 'height': 768})
    enter(page, workspace['url'])
    page.locator('[data-rp-action=fold][data-value="analysis-0"]').click()
    page.wait_for_selector('#repro-node-step-0-0')
    page.locator('#repro-node-step-0-0').dispatch_event('click')
    row = page.locator('#repro-detail .rp-port[data-peek="out/0-0.txt"]')
    row.hover()
    page.wait_for_selector('#file-peek')
    page.mouse.move(2, 2)
    page.wait_for_selector('#file-peek', state='detached')
    page.close()


def test_text_preview_is_syntax_highlighted(browser, workspace):
    figs = workspace['base'] / 'figs'
    figs.mkdir(exist_ok=True)
    (figs / 'calc.py').write_text('def mean(xs):\n    return sum(xs) / len(xs)\n')
    (figs / 'notes.txt').write_text('def is not code here\n')
    page = browser.new_page(viewport={'width': 1372, 'height': 768})
    enter(page, workspace['url'])
    page.evaluate("""() => ['figs/calc.py', 'figs/notes.txt'].forEach(path => {
      const a = document.createElement('a'); a.href = '#'; a.textContent = path; a.dataset.peek = path;
      a.style.cssText = 'display:block;position:relative;z-index:999;background:#fff';
      document.body.prepend(a); })""")
    page.locator('[data-peek="figs/calc.py"]').hover()
    page.wait_for_selector('#file-peek .file-peek-text .hljs-keyword:text-is("def")')
    colors = page.evaluate("""() => { const text = document.querySelector('#file-peek .file-peek-text');
      return [getComputedStyle(text.querySelector('.hljs-keyword')).color, getComputedStyle(text).color]; }""")
    assert colors[0] != colors[1], 'a keyword is drawn in the plain text colour'
    page.locator('[data-peek="figs/notes.txt"]').hover()
    page.wait_for_selector('#file-peek .file-peek-text:has-text("def is not code here")')
    assert page.locator('#file-peek .file-peek-text [class^="hljs-"]').count() == 0
    page.close()


def test_task_body_file_links_preview_on_hover(browser, workspace):
    figs = workspace['base'] / 'figs'
    figs.mkdir(exist_ok=True)
    (figs / 'table.csv').write_text('year,ret\n2001,0.10\n')
    page = browser.new_page(viewport={'width': 1372, 'height': 768})
    enter(page, workspace['url'])
    page.evaluate("""() => { const div = document.createElement('div');
      div.innerHTML = renderMarkdown('[table](../../figs/table.csv#L2)', null, 'analysis-0');
      div.style.cssText = 'position:relative;z-index:999;background:#fff';
      document.body.prepend(div); }""")
    link = page.locator('a:has-text("table")').first
    assert link.get_attribute('data-peek') == 'figs/table.csv'
    link.hover()
    page.wait_for_selector('#file-peek tbody td:text-is("0.10")')
    page.close()


def remote(page):
    """Serve the page as a browser on another machine sees it."""
    def rewrite(route):
        if route.request.resource_type != 'document':
            return route.continue_()
        response = route.fetch()
        route.fulfill(response=response, body=response.text().replace('window.LOCAL_OPEN = true', 'window.LOCAL_OPEN = false'))
    page.route('**/*', rewrite)


def test_remote_file_links_open_the_reading_pane(browser, workspace):
    figs = workspace['base'] / 'figs'
    figs.mkdir(exist_ok=True)
    (figs / 'big.csv').write_text('year,ret\n' + '2001,0.10\n' * 300_000)
    (figs / 'fig.pdf').write_bytes(_tiny_pdf())
    context = browser.new_context(viewport={'width': 1180, 'height': 820}, has_touch=True)
    page = context.new_page()
    remote(page)
    enter(page, workspace['url'])
    assert page.evaluate('window.LOCAL_OPEN') is False
    page.locator('[data-rp-action=fold][data-value="analysis-0"]').click()
    page.wait_for_selector('#repro-node-step-0-0')
    page.locator('#repro-node-step-0-0').dispatch_event('click')
    page.locator('#repro-detail .rp-port-row:has([data-value="out/0-0.txt"]) [data-rp-action=file-open]').dispatch_event('click')
    link = page.locator('#repro-detail .repro-file-detail a.hc-btn')
    assert link.get_attribute('href') == '#/analysis-0?file=out%2F0-0.txt'
    link.tap()
    page.wait_for_selector('#active-node :text("Not built yet.")')
    assert page.locator('#file-peek').count() == 0
    assert 'file=out%2F0-0.txt' in page.url and page.evaluate('_reproSelected') == ''
    page.goto(workspace['url'] + '#/analysis-0?file=figs%2Fbig.csv')
    table = page.locator('#active-node').get_by_role('region', name='Data preview')
    assert table.locator('th').first.inner_text().splitlines()[0] == 'year'
    assert table.locator('tbody tr').first.locator('td').all_inner_texts() == ['2001', '0.10']
    with page.expect_response(lambda response: '/files/figs/fig.pdf?v=' in response.url):
        page.goto(workspace['url'] + '#/analysis-0?file=figs%2Ffig.pdf')
    canvas = page.locator('#active-node .artifact-pdf-preview canvas')
    expect(canvas).to_be_visible()
    assert canvas.evaluate("e => e.width === 2 * e.height")
    assert not page.locator('#active-node .pdf-pages').count()
    page.locator('.attachment-owner-action').tap()
    page.wait_for_function("location.hash.indexOf('file=') === -1")
    context.close()


def test_project_markdown_resolves_against_its_own_folder(browser, workspace):
    notes = workspace['base'] / 'notes'
    notes.mkdir(exist_ok=True)
    (notes / 'README.md').write_text('# Notes\n\n![fig](fig.svg)\n\n[table](table.csv#L2)\n')
    (notes / 'table.csv').write_text('a\n1\n')
    page = browser.new_page(viewport={'width': 1372, 'height': 768})
    remote(page)
    page.goto(workspace['url'] + '#/analysis-0?file=notes%2FREADME.md')
    # The output can arrive after the Markdown report. Verify the actual image.
    image = "document.querySelector('#active-node .rendered-md img')"
    page.wait_for_function(f"{image}?._embedVersion === null", timeout=5000)
    (notes / 'fig.svg').write_text('<svg xmlns="http://www.w3.org/2000/svg" width="127" height="40"/>')
    page.wait_for_function(f"{image}.naturalWidth === 127", timeout=5000)
    assert page.evaluate(f"new URL({image}.src).pathname") == '/files/notes/fig.svg'
    link = page.locator('#active-node .rendered-md a:has-text("table")')
    assert link.get_attribute('data-file-page') == 'notes/table.csv'
    page.close()


def test_standalone_export_links_only_files_it_can_show(browser, tmp_path):
    """A file the graph declares opens its record; the words of any other link stay as text."""
    root = tmp_path / 'superRA'
    (root / 'a').mkdir(parents=True)
    (root / 'task.md').write_text('---\ntitle: Export\nstatus: in-progress\n---\n\n## Objective\n\nx\n')
    (root / 'a' / 'task.md').write_text('---\ntitle: A\nstatus: in-progress\n---\n\n## Objective\n\n[table](../../figs/t.csv) [notes](../../notes.txt#L3)\n\n'
                                       '## Reproduction\n\n```yaml\nsteps:\n  - name: table\n    cmd: echo table\n    outs: [figs/t.csv]\n```\n')
    out = _dashboard_export.generate_dashboard(root)
    page = browser.new_page()
    page.goto(out.as_uri() + '#/a')
    notes = page.locator('#active-node a:has-text("notes")')
    notes.wait_for()
    assert notes.get_attribute('href') is None
    link = page.locator('#active-node a[data-ref-file="figs/t.csv"]')
    link.wait_for()
    assert link.get_attribute('data-file-page') is None and link.get_attribute('data-peek') is None
    record = link.get_attribute('href')
    link.press('Enter')
    expect(page.locator('.repro-file-detail .repro-detail-name')).to_have_text('figs/t.csv')
    page.close()
    # The address also opens the record in a tab of its own.
    page = browser.new_page()
    page.goto(out.as_uri() + record)
    expect(page.locator('.repro-file-detail .repro-detail-name')).to_have_text('figs/t.csv')
    page.close()


def test_drawer_keyboard_navigation(browser, workspace):
    page = browser.new_page(viewport={'width': 390, 'height': 840})
    page.goto(workspace['url'] + '#/analysis-0')
    page.wait_for_selector('#nav-tree [tabindex="0"]', state='attached')
    page.locator('#nav-hamburger').click()
    assert page.locator('.drawer-close:focus').count()
    page.keyboard.press('Shift+Tab')
    assert page.locator('#nav-tree .task-row:focus').count()
    page.keyboard.press('Shift+F10')
    page.wait_for_selector('#row-menu')
    page.keyboard.press('Escape')
    assert page.locator('#row-menu').count() == 0
    assert page.locator('#nav-tree .task-row:focus').count()
    page.keyboard.press('Tab')
    assert page.locator('.drawer-close:focus').count()
    page.keyboard.press('Escape')
    assert page.locator('#nav-hamburger:focus').count()
    page.close()


def test_sidebar_rail_leaves_reader_clickable(browser, workspace):
    page = browser.new_page(viewport={'width': 1400, 'height': 900}, reduced_motion='reduce')
    page.add_init_script("localStorage.setItem('dashboard-sidebar-pinned', '0')")
    page.goto(workspace['url'])
    page.wait_for_selector('#workspace.sb-unpinned')
    divider = page.locator('#sidebar-resizer')
    assert divider.evaluate("el => getComputedStyle(el).pointerEvents") == 'none'
    page.locator('.theme-toggle').focus()
    page.keyboard.press('Tab')
    page.wait_for_function("document.querySelector('#sidebar').getBoundingClientRect().left === 0")
    assert page.locator('#pin-toggle:focus').count()
    assert divider.evaluate("el => getComputedStyle(el).pointerEvents") == 'auto'
    page.close()


def test_selection_reuses_sidebar_badges_and_refresh_updates_both_views(browser, workspace):
    page = browser.new_page()
    page.goto(workspace['url'] + '/#/analysis-0')
    badge = '#task-analysis-0 .nav-repro-rollup'
    page.wait_for_selector(badge)
    page.evaluate("""() => {
        window.originalGlyph = document.querySelector('#task-analysis-0 .nav-repro-rollup .rp-mark');
        setActive('analysis-1');
        return _lastSidebarUpdate;
    }""")
    assert page.evaluate("originalGlyph.isConnected")
    page.evaluate("showView('reproduction')")
    page.wait_for_selector('.rp-task')
    page.route('**/api/repro/status*', lambda route: route.fulfill(json={
        'steps': [{'name': 'step-0-0', 'status': 'failed'}], 'read_at': time.time(), 'build': None
    }))
    page.evaluate("() => { onReproUpdated(); }")
    page.wait_for_selector('.rp-task[data-task="analysis-0"] .rp-count[data-state=failed]')
    assert page.locator(badge + ' .rp-count[data-state=failed]').count() == 1
    page.close()
