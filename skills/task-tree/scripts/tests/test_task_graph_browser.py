"""Task-scoped graph and in-place Details cards in both dashboard modes."""
import json
import sys
from pathlib import Path
from urllib.parse import quote

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from dashboard_fixtures import browser
from test_readable_staleness_browser import build_fixture, serve
import _dashboard_export


@pytest.fixture(scope='module')
def site(tmp_path_factory):
    base = tmp_path_factory.mktemp('methods')
    root = build_fixture(base)

    def task(path, body):
        folder = root / path
        folder.mkdir()
        (folder / 'task.md').write_text(f'---\ntitle: {path}\nstatus: in-progress\n---\n\n'
                                        f'## Objective\n\nStudy the sample.\n\n## Details\n\n{body}\n')

    task('study', """Inspect this example first.

````md
```repro
name: example
```
````

```repro example
name: inert
```

<pre><code class="language-repro" data-repro-index="0">name: inert-html</code></pre>

> ```repro
> name: quoted
> ```

Count observations.

```repro
# Count only once.
name: count
title: Count rows
cmd: wc -l out/clean.csv > count.txt
deps: [out/clean.csv]
outs: [count.txt]
```

Then check the count.

~~~repro
name: verify
kind: check
cmd: test -s count.txt
deps: [count.txt]
~~~

## Reproduction

```yaml
steps:
  - name: record
    cmd: cp count.txt copy.txt
    deps: [count.txt]
    outs: [copy.txt]
```
""")
    task('study/sub', '```repro\nname: child\ncmd: cp copy.txt final.txt\ndeps: [copy.txt]\nouts: [final.txt]\n```')
    task('study-peer', '```repro\nname: peer\nkind: check\ncmd: test -s final.txt\ndeps: [final.txt]\n```')
    task('invalid', '```repro\nname: broken\nbad: true\n```')
    task('comparison', 'Read it in this order.\n\n## Results\n\nReview the totals.\n\n## Appendix\n\nNotes.')
    for i in range(16):
        task(f'comparison/part-{i:02}', 'Supporting calculation.')
    task('comparison/part-15/fit', '```repro\nname: fit\nkind: check\ncmd: "true"\n```')
    task('bundle', '')
    (root / 'bundle/task.md').write_text('---\ntitle: Bundle\nstatus: in-progress\n---\n')
    task('bundle/leaf', 'Estimate the totals.')
    task('long-lists', """```repro
name: compare-samples
cmd: julia Code/compare.jl
deps: [Code/compare.jl, A/x.csv, B/x.csv, A/y.csv, A/control.csv, A/dates.csv, Data/vendor.csv, inputs]
outs: [out/main.csv, out/main.pdf, out/alt.csv, out/subset.csv, out/extra.csv, out/late.csv, out/end.csv]
```
""")
    for path in ('Code/compare.jl', 'A/x.csv', 'B/x.csv', 'A/y.csv', 'A/control.csv', 'A/dates.csv',
                 'out/main.csv', 'out/main.pdf', 'out/alt.csv', 'out/subset.csv', 'out/extra.csv', 'out/end.csv'):
        (base / path).parent.mkdir(exist_ok=True)
        (base / path).touch()
    (base / 'inputs').mkdir()
    yield from serve(base, root)


def visit(page, url, layout='tree', path='study'):
    nav = {'layout': layout, 'expanded': ['study']}
    page.set_default_timeout(6000)
    page.goto(url + '#/' + path + '?repro=' + quote(json.dumps(nav)))
    page.wait_for_selector('#active-node .active-node-body')
    page.wait_for_function('!!_reproData')


def test_task_order_and_direct_child_navigation(browser, site):
    page = browser.new_page()
    visit(page, site['url'], path='comparison')
    order = '.active-node-body > [data-section=Objective] + .task-graph + [data-section=Details] + [data-section=Results] + #task-subtasks[open] + [data-section=Appendix]'
    page.wait_for_selector(order)
    assert page.locator('#task-subtasks .rp-subtask').count() == 16
    assert page.locator('.task-progress, #stat-approved').count() == 0
    page.locator('#task-subtasks summary').focus()
    page.keyboard.press('Tab')
    assert page.locator('#task-subtasks .rp-subtask').first.evaluate('e => e === document.activeElement')
    page.keyboard.press('Enter')
    page.wait_for_selector('.active-node-body[data-path="comparison/part-00"]')
    assert page.locator('#task-subtasks').is_hidden()
    page.go_back()
    page.wait_for_selector(order)
    page.locator('#nav-tree [data-path="comparison/part-01"] > .task-row .task-title-text').click()
    page.wait_for_selector('.active-node-body[data-path="comparison/part-01"]')
    visit(page, site['url'], path='study')
    page.wait_for_selector('.active-node-body > [data-section=Reproduction] + #task-subtasks[open]:last-child')
    visit(page, site['url'], path='bundle')
    page.wait_for_selector('.active-node-body > #task-subtasks[open]:first-child .rp-subtask')
    page.close()


@pytest.mark.parametrize('offline', [False, True])
def test_grouped_lists_preserve_paths_late_exceptions_and_disclosures(browser, site, tmp_path, offline):
    page = browser.new_page(viewport={'width': 1360, 'height': 900})
    url = _dashboard_export.generate_dashboard(site['root'], tmp_path / 'lists.html').as_uri() if offline else site['url']
    visit(page, url, path='long-lists')
    card = page.locator('#step-compare-samples')
    card.locator('.step-files').first.wait_for()
    inputs, outputs = card.locator('.step-files').all()
    paths = lambda box: box.locator('.file-target:visible').evaluate_all('rows=>rows.map(r=>r.dataset.value)')
    assert inputs.locator('.file-type-label').all_inner_texts() == ['Data', 'Code', 'Folder']
    assert paths(inputs) == ['A/x.csv', 'B/x.csv', 'A/y.csv', 'Data/vendor.csv', 'Code/compare.jl', 'inputs']
    assert inputs.locator('.rp-port-note').all_inner_texts()[:2] == ['A/', 'B/']
    compact = ['out/main.csv', 'out/alt.csv', 'out/subset.csv', 'out/late.csv', 'out/main.pdf']
    assert paths(outputs) == compact
    assert outputs.locator('[data-value="out/late.csv"] .rp-change-tag').inner_text() == 'missing'
    inputs.locator('summary').press('Enter')
    page.evaluate('refreshReproCards()')
    assert paths(inputs)[3:6] == ['A/control.csv', 'A/dates.csv', 'Data/vendor.csv']
    assert len(paths(outputs)) == 5
    card.locator('.repro-step-name').click()
    pane = page.locator('#repro-detail')
    pane.locator('[data-outputs]').wait_for()
    assert paths(pane.locator('[data-outputs]')) == compact
    assert pane.locator('[data-value="Data/vendor.csv"].file-target').is_visible()
    pane.locator('[data-outputs] summary').first.press('Enter')
    assert paths(pane.locator('[data-outputs]'))[3:5] == ['out/extra.csv', 'out/late.csv']
    page.locator('#btn-reproduction').click()
    page.wait_for_selector('.rp-map-ports')
    assert page.locator('.rp-map-ports.rp-ports-out .rp-port-row').count() == 5
    assert page.locator('.rp-map-ports [data-value="out/late.csv"]').is_visible()
    page.locator('.rp-map-ports.rp-ports-out [data-rp-action=port-reader]').click()
    assert paths(pane.locator('[data-outputs]')) == [
        'out/main.csv', 'out/alt.csv', 'out/subset.csv', 'out/extra.csv', 'out/late.csv', 'out/end.csv', 'out/main.pdf']
    pane.locator('[data-value="B/x.csv"].file-target').click()
    assert page.locator('#repro-detail[data-file="B/x.csv"]').is_visible()
    page.close()


def test_mixed_cards_and_source(browser, site):
    page = browser.new_page()
    visit(page, site['url'])
    assert page.locator('.step-card').evaluate_all('els => els.map(e => e.id)') == ['step-count', 'step-verify', 'step-record']
    assert page.locator('.task-graph + [data-section="Details"] #step-verify.is-check').count() == 1
    assert page.locator('[data-section="Details"] .repro-source').count() == 2
    assert page.locator('[data-section="Details"] pre:visible').filter(has_text='name: inert').count() == 2
    assert page.locator('[data-section="Reproduction"] .section-label').inner_text() == 'Step declarations'
    page.locator('#step-count .repro-step-name').click()
    page.locator('#repro-detail [data-rp-action=declaration]').click()
    source = page.locator('.repro-source[open] .commentable-block')
    source.wait_for()
    assert '# Count only once.' in source.inner_text()
    assert source.get_attribute('data-section') == 'Details'
    assert source.locator('.comment-gutter-btn').count() == 1
    visit(page, site['url'], path='invalid')
    page.locator('pre:visible').filter(has_text='bad: true').wait_for()
    assert not page.locator('.step-card,.task-graph').count()
    page.close()


def test_simultaneous_graphs(browser, site):
    page = browser.new_page(viewport={'width': 1400, 'height': 900})
    errors, loads = [], []
    page.on('pageerror', lambda e: errors.append(str(e)))
    page.on('request', lambda req: loads.append(req.url) if '/api/repro/' in req.url else None)
    visit(page, site['url'], 'graph')
    local = page.locator('.task-graph')
    page.locator('#step-count [data-rp-action=locate-step]').click()
    local.locator('.repro-node.is-selected[data-step=count]').wait_for()
    project = page.locator('#view-reproduction')
    project.locator('#repro-node-count').wait_for()
    assert local.locator('.repro-node').count() == 3
    assert local.locator('.rp-task').count() == 1
    for graph in (local, project):
        child = graph.locator('.rp-task[data-task="study/sub"]')
        assert child.locator('.rp-task-summary').inner_text() == '1 step · 1 never run'
        assert child.locator('.rp-task-freshness').get_attribute('title') == '1 step · 1 never run'
    assert local.locator('.rp-task-fold').get_attribute('aria-expanded') == 'false'
    assert page.evaluate("""() => [...document.querySelectorAll('.task-graph [id]')].every(
        n => document.querySelectorAll('#' + CSS.escape(n.id)).length === 1)""")
    snapshot = page.evaluate('JSON.stringify([_reproViewport,_reproNav,location.hash])')
    local.locator('[data-rp-action=enlarge]').click()
    local.locator('dialog[open] .rp-task-fold').press('Enter')
    local.locator('[data-step=child]').wait_for()
    assert not local.locator('[data-step=peer],[data-step=clean]').count()
    local.locator('[data-step=child]').press('Enter')
    local.locator('.rp-task-fold').press('Enter')
    assert local.locator('.rp-task-summary').is_visible()
    assert not local.locator('.rp-selected-inside').is_visible()
    local.locator('.rp-task-fold').press('Enter')
    local.locator('[data-rp-action=fit]').click()
    plot = local.locator('.repro-plot')
    initial = plot.get_attribute('style')
    canvas = local.locator('.repro-canvas')
    canvas.press('+')
    canvas.press('ArrowLeft')
    assert plot.get_attribute('style') != initial
    canvas.press('0')
    wire = local.locator('.rp-wire[data-from=count][data-to=verify]')
    wire.press('Enter')
    file = local.locator('.task-evidence [data-value="count.txt"]')
    file.hover()
    page.locator('dialog #file-peek').wait_for()
    assert page.evaluate('JSON.stringify([_reproViewport,_reproNav,location.hash])') == snapshot
    assert len([url for url in loads if '/graph' in url or '/status' in url]) == 2, loads
    page.keyboard.press('Escape')  # closes the file's preview only
    assert not page.locator('#file-peek').count() and local.locator('dialog[open]').is_visible()
    page.keyboard.press('Escape')
    local.locator('dialog').wait_for(state='hidden')
    local.locator('.task-evidence [data-value="count.txt"]').click()
    page.locator('#repro-detail[data-file="count.txt"]').wait_for()
    page.go_back()
    local.locator('.repro-canvas').wait_for()
    local.locator('[data-step=child]').click()
    local.locator('[data-rp-action=show-card]').click()
    page.locator('#step-child .repro-step-name:focus').wait_for()
    assert not errors
    page.close()


def test_a_press_during_a_refresh_acts_at_once_and_survives_it(browser, site):
    page = browser.new_page(viewport={'width': 1400, 'height': 900})
    visit(page, site['url'], 'graph')
    local = page.locator('.task-graph')
    page.locator('#step-count [data-rp-action=locate-step]').click()
    fold = local.locator('.rp-task-fold')
    fold.wait_for()
    page.wait_for_function('!_reproPending && document.querySelector("task-graph-view").data === _reproData')
    held = []
    page.route('**/api/repro/graph*', lambda route: held.append(route))

    def loading():
        for _ in range(200):
            if held:
                return held.pop()
            page.wait_for_timeout(20)
        raise AssertionError('the refresh never asked for the graph')

    def press_while_loading(control):
        page.evaluate('() => { onReproUpdated(false); }')
        route = loading()
        control.press('Enter')
        return route

    route = press_while_loading(fold)
    assert fold.get_attribute('aria-expanded') == 'true'
    route.continue_()
    page.wait_for_function('!_reproPending')
    assert local.locator('[data-step=child]').count() == 1
    assert local.locator('.rp-task-fold').get_attribute('aria-expanded') == 'true'
    page.evaluate('document.querySelector("task-graph-view").draw()')
    assert local.locator('.rp-task-fold:focus').count() == 1, 'a redraw keeps keyboard focus'
    # Connections are drawn by position, and the refresh removes an earlier one.
    pressed = local.locator('.rp-wire[data-from=count][data-to=verify]')
    route = press_while_loading(pressed)
    response = route.fetch()
    graph = response.json()
    kept = [e for e in graph['step_edges'] if (e['from'], e['to']) != ('count', 'record')]
    assert len(kept) < len(graph['step_edges'])
    route.fulfill(response=response, json={**graph, 'step_edges': kept})
    page.wait_for_function('!_reproPending')
    assert local.locator('.rp-wire[aria-pressed=true]').count() == 1
    assert pressed.get_attribute('aria-pressed') == 'true'
    folded = 'v => document.querySelector(".task-graph .rp-task-fold")?.getAttribute("aria-expanded") === v && !_reproPending'
    page.wait_for_function(folded, arg='true')
    press_while_loading(fold).continue_()
    page.wait_for_function(folded, arg='false')
    # A failed load that a newer one follows takes nothing away.
    route = press_while_loading(fold)
    page.evaluate('() => { onReproUpdated(false); }')
    page.wait_for_timeout(500)
    assert not held, 'the next read waits for this one'
    route.abort()
    loading().continue_()
    page.wait_for_function(folded, arg='true')
    title = local.locator('.rp-task-title').first
    title.focus()
    page.evaluate('document.querySelector("task-graph-view").draw()')
    assert local.locator('.rp-task-title:focus').count() == 1, 'a redraw keeps focus on a task title'
    page.close()


def test_standalone_phone_and_cleanup(browser, site, tmp_path):
    export = _dashboard_export.generate_dashboard(site['root'], tmp_path / 'methods.html')
    page = browser.new_page(viewport={'width': 390, 'height': 844}, has_touch=True)
    visit(page, export.as_uri())
    local = page.locator('.task-graph')
    page.locator('#step-verify [data-rp-action=locate-step]').click()
    local.locator('.repro-node.is-selected[data-step=verify]').wait_for()
    assert local.evaluate('d => d.scrollWidth <= d.clientWidth')
    page.wait_for_function("""() => {
      const c = document.querySelector('.task-graph .repro-canvas').getBoundingClientRect();
      return [...document.querySelectorAll('.task-graph [data-node-id]')].every(n => {
        const b = n.getBoundingClientRect();
        return b.left >= c.left && b.right <= c.right && b.top >= c.top && b.bottom <= c.bottom;
      });
    }""")
    assert not local.locator('[data-peek]').count()
    local.locator('[data-rp-action=show-card]').press('Enter')
    assert page.locator('#step-verify .repro-step-name:focus').count() == 1
    local.locator('summary').first.click()
    page.wait_for_function("Object.keys(localStorage).some(k => k.startsWith('task-graph:') && localStorage[k] === 'closed')")
    page.reload()
    local.wait_for()
    assert not local.locator('.repro-canvas').count()
    local.locator('summary').first.click()
    local.locator('.repro-canvas').wait_for()
    page.evaluate("setActive('01-clean')")
    page.locator('#step-clean').wait_for()
    assert not local.locator('.repro-canvas').count()
    page.close()


def test_reader_scroll_refresh_and_worktree_boundary(browser, site):
    page = browser.new_page(viewport={'width': 1300, 'height': 800})
    visit(page, site['url'])
    graph = page.locator('.task-graph')
    graph.scroll_into_view_if_needed()
    canvas = graph.locator('.repro-canvas')
    canvas.wait_for()
    canvas.hover()
    before = page.evaluate("document.querySelector('#task-preview').scrollTop")
    page.mouse.wheel(0, 80)
    page.wait_for_function("old => document.querySelector('#task-preview').scrollTop > old", arg=before)
    page.locator('#step-count [data-rp-action=locate-step]').click()
    canvas.press('+')
    # One call, so that no refresh from the server falls between the two looks.
    seen = page.evaluate("""() => {
      const look = () => {
        const view = document.querySelector('task-graph-view');
        return {layout: view.layout, signature: view.signature, transform: view.plot.style.transform};
      };
      const before = look();
      const status = _reproData.status.steps.find(e => e.name === 'count');
      status.status = status.local_status = 'failed';
      refreshReproCards();
      const after = look(), same = after.layout === before.layout;
      delete before.layout; delete after.layout;
      return {before, after, same,
              failed: document.querySelectorAll('.task-graph .is-selected.rp-failed[data-step=count]').length};
    }""")
    assert seen['after'] == seen['before']
    assert seen['same'] and seen['failed'] == 1, seen
    # Reproduce a jump from the previous card while a graph reload is pending.
    page.evaluate("""async () => {
      const snapshot = _reproData;
      let finish;
      _reproPending = new Promise(resolve => {finish = resolve;});
      _reproData = null;
      const jump = document.querySelector('.task-graph').locate('verify');
      _reproData = {...snapshot};
      refreshReproCards();
      finish(_reproData);
      _reproPending = null;
      await jump;
    }""")
    assert graph.locator('.repro-node.is-selected[data-step=verify]').count() == 1
    graph.locator('[data-rp-action=enlarge]').click()
    # The worktree switch must discard the old dialog synchronously,
    # even before the next worktree's graph or task resolves.
    assert page.evaluate("""() => {
      const view = document.querySelector('task-graph-view');
      applyWorktree('other', 'study');
      return !view.isConnected && !document.querySelector('.task-graph, dialog[open]');
    }""")
    page.close()


def test_layout_only_visits_this_task(browser, site):
    page = browser.new_page()
    visit(page, site['url'], path='01-clean')
    result = page.evaluate("""() => {
      const g = _reproData.graph;
      for (let i = 0; i < 5000; i++) {
        g.steps.push({name:'extra-' + i, task:'extra/' + i, deps:[], outs:[]});
        g.dependencies.tasks.push({path:'extra/' + i});
        if (i) g.step_edges.push({from:'extra-' + (i-1), to:'extra-' + i, via:'out/' + i});
      }
      _reproData = {..._reproData};
      workspaceStepIndex(); reproFiles(); reproFileState('out/clean.csv');
      const layouts = [], layout = reproHierarchyLayout;
      reproHierarchyLayout = m => { layouts.push(m.nodes.map(n => n.id)); return layout(m); };
      const start = performance.now();
      refreshReproCards();
      const collapsed = layouts.length, closed = performance.now() - start;
      document.querySelector('.task-graph').locate('clean');
      return {collapsed, layouts, total:g.steps.length, closed, opened:performance.now() - start - closed};
    }""")
    assert result['collapsed'] == 0 and result['layouts'] == [['clean']], result
    print('Task graph timings in ms', result)
    page.close()


def test_a_save_of_the_open_task_leaves_its_graph_as_it_is(browser, site):
    """A step that goes takes only the selection with it, and the graph is fitted anew, as at every
    change of its steps. The last test, because it changes the task that the others open."""
    page = browser.new_page(viewport={'width': 1300, 'height': 800})
    visit(page, site['url'])
    graph, file = page.locator('.task-graph'), site['root'] / 'study/task.md'
    page.locator('#step-count [data-rp-action=locate-step]').click()
    graph.locator('.rp-task-fold').click()
    graph.locator('[data-rp-action=enlarge]').click()
    page.evaluate('() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)))')
    canvas = graph.locator('.repro-canvas')
    canvas.press('+')
    canvas.press('ArrowRight')

    def look():
        return page.evaluate("""() => {
          const view = document.querySelector('task-graph-view');
          return {selected: view.plot.querySelector('.is-selected')?.dataset.step, open: [...view.expanded],
                  enlarged: view.dialog.matches(':modal'), transform: view.plot.style.transform};
        }""")

    def save(text, topic):
        file.write_text(text.replace('Study the sample.', f'Study the {topic}.'))
        page.locator('.active-node-body', has_text=f'Study the {topic}.').wait_for()
        page.wait_for_function('!_reproNext && !_reproPending')
        return look()

    text, before = file.read_text(), look()
    assert (before['selected'], before['open'], before['enlarged']) == ('count', ['study/sub'], True)
    assert save(text, 'panel') == before
    start = text.index('```repro\n# Count only once.')
    after = save(text[:start] + text[text.index('Then check the count.'):], 'rest')
    assert graph.locator('[data-step=count]').count() == 0
    assert (after['selected'], after['open'], after['enlarged']) == (None, ['study/sub'], True)
    page.close()
