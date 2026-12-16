"""Task-scoped graph and in-place Details cards in both dashboard modes."""
import json
import sys
from pathlib import Path
from urllib.parse import quote

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_readable_staleness_browser import browser, build_fixture, dashboard, serve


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
    yield from serve(base, root)


def visit(page, url, layout='tree', path='study'):
    nav = {'layout': layout, 'expanded': ['study']}
    page.set_default_timeout(6000)
    page.goto(url + '#/' + path + '?repro=' + quote(json.dumps(nav)))
    page.wait_for_selector('#active-node .active-node-body')
    page.wait_for_function('!!_reproData')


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
        assert child.locator('.rp-task-summary').inner_text().startswith('1 step · ')
        assert child.locator('.rp-task-freshness').get_attribute('title').startswith('1 step · ')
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


def test_standalone_phone_and_cleanup(browser, site, tmp_path):
    export = dashboard.generate_dashboard(site['root'], tmp_path / 'methods.html')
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
    saved = page.evaluate("""() => {
      const view = document.querySelector('task-graph-view');
      window.originalLayout = view.layout;
      const transform = view.plot.style.transform;
      const status = _reproData.status.steps.find(e => e.name === 'count');
      status.status = status.local_status = 'failed';
      refreshReproCards();
      return transform;
    }""")
    assert graph.locator('.is-selected.rp-failed[data-step=count]').count() == 1
    assert page.evaluate("document.querySelector('task-graph-view').layout === originalLayout")
    assert graph.locator('.repro-plot').evaluate('p => p.style.transform') == saved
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
