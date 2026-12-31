"""The pictures of the documentation site, taken from a real run of the showcase study.

DOCS_PICTURES=docs/site/02-dashboard/attachments \
  uv run --script tests/run_tests.py tests/test_docs_pictures.py

The study is copied to a temporary folder as a project of its own and built there. A comment is
then added to 02_analysis.py, so every picture shows the same moment: one step stale, three affected.
"""
import base64
import json
import os
import re
import shutil
import socket
import subprocess
import time
from pathlib import Path
from urllib.parse import quote

import pytest

REPO = Path(__file__).resolve().parents[1]
STUDY = REPO / 'superRA' / 'showcase-analysis'
SHOTS = os.environ.get('DOCS_PICTURES')
ANALYSIS = 'estimate-test-plot'

# Draws a numbered circle on the corner of each target, kept inside the window.
BADGES = """targets => {
  targets.forEach(([number, selector, text, place]) => {
    const found = [...document.querySelectorAll(selector)].filter(e => e.getClientRects().length && e.innerText.includes(text)).pop();
    if (!found) throw new Error('no element for number ' + number + ': ' + selector);
    const box = found.getBoundingClientRect(), badge = document.createElement('div'), words = document.createRange();
    words.selectNodeContents(found);
    const [x, y] = {left: [box.left - 30, box.top + box.height / 2 - 13],
                    corner: [box.left - 13, box.top - 13],
                    right: [words.getBoundingClientRect().right + 6, box.top + box.height / 2 - 13], below: [box.left + box.width / 2 - 13, box.bottom + 3],
                    margin: [box.left - 54, box.top]}[place];
    badge.textContent = number;
    badge.style.cssText = 'position:fixed;z-index:99999;width:26px;height:26px;border-radius:13px;background:#1f4e79;color:#fff;'
      + 'border:2px solid #fff;box-shadow:0 1px 4px rgba(0,0,0,.4);box-sizing:border-box;'
      + 'font:700 13px/22px system-ui,sans-serif;text-align:center;pointer-events:none;'
      + 'left:' + Math.max(1, Math.min(innerWidth - 27, x)) + 'px;top:' + Math.max(1, y) + 'px';
    document.body.appendChild(badge);
  });
}"""
AS_WEBP = """async png => {
  const image = new Image();
  image.src = 'data:image/png;base64,' + png;
  await image.decode();
  const canvas = Object.assign(document.createElement('canvas'), {width: image.width, height: image.height});
  canvas.getContext('2d').drawImage(image, 0, 0);
  return canvas.toDataURL('image/webp', 0.88).split(',')[1];
}"""


@pytest.fixture(scope='module')
def study(tmp_path_factory):
    """The study as a project of its own: built, committed, then edited."""
    project = tmp_path_factory.mktemp('docs') / 'asset-pricing-study'
    shutil.copytree(STUDY, project / 'superRA')
    for name in ('config.yaml', 'superra'):
        shutil.copy(REPO / 'superRA' / name, project / 'superRA' / name)
    for path in (project / 'superRA').rglob('*'):
        if path.suffix in ('.md', '.py'):
            path.write_text(path.read_text().replace('superRA/showcase-analysis/', 'superRA/'))
    env = {**os.environ, 'CLAUDE_PLUGIN_ROOT': str(REPO)}

    def run(*args):
        done = subprocess.run(args, cwd=project, env=env, capture_output=True, text=True)
        assert done.returncode == 0, done.stdout + done.stderr

    run('git', 'init', '-q')
    run('./superRA/superra', 'repro', 'build', '.')
    run('git', 'add', '-A')
    run('git', '-c', 'user.name=Researcher', '-c', 'user.email=researcher@example.com', 'commit', '-qm', 'Study')
    script = project / 'superRA' / 'analysis' / '02_analysis.py'
    script.write_text(script.read_text() + '\n# Pricing errors are in percent per month.\n')

    with socket.socket() as free:
        free.bind(('127.0.0.1', 0))
        port = free.getsockname()[1]
    server = subprocess.Popen(
        ['./superRA/superra', 'dashboard', '--foreground', '--local', '--no-open', '--port', str(port)],
        cwd=project, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    for _ in range(300):
        try:
            socket.create_connection(('127.0.0.1', port), .2).close()
            break
        except OSError:
            time.sleep(.1)
    yield f'http://127.0.0.1:{port}/'
    os.killpg(server.pid, 15)
    server.wait(10)


def address(study, task, **view):
    return f'{study}#/{task}?repro={quote(json.dumps(view))}' if view else f'{study}#/{task}'


@pytest.mark.skipif(not SHOTS, reason='DOCS_PICTURES names no directory')
def test_docs_pictures(study):
    from playwright.sync_api import sync_playwright
    out = Path(SHOTS)
    out.mkdir(parents=True, exist_ok=True)
    graph = dict(layout='graph', expanded=['02-analysis'], selected=ANALYSIS)

    with sync_playwright() as play:
        chrome = play.chromium.launch()
        desk = chrome.new_context(viewport={'width': 1360, 'height': 800}, device_scale_factor=1.5)
        page, encoder = desk.new_page(), desk.new_page()

        def show(target, url, wait=2500):
            target.goto('about:blank')
            target.goto(url)
            target.wait_for_function("document.body.innerText.includes('1 stale, ')")
            target.wait_for_timeout(wait)
            return target

        def save(target, name, **options):
            png = base64.b64encode(target.screenshot(**options)).decode()
            (out / f'{name}.webp').write_bytes(base64.b64decode(encoder.evaluate(AS_WEBP, png)))

        def around(elements, margin):
            """The smallest rectangle of the window that holds all the elements."""
            return page.evaluate("""([elements, margin]) => {
              const boxes = elements.map(e => document.querySelector(e).getBoundingClientRect());
              const [left, top] = ['left', 'top'].map(side => Math.min(...boxes.map(b => b[side])) - margin);
              const [right, bottom] = ['right', 'bottom'].map(side => Math.max(...boxes.map(b => b[side])) + margin);
              return {x: left, y: top, width: right - left, height: bottom - top};
            }""", [elements, margin])

        def details():
            page.locator('button').filter(has_text='Details').first.click()
            page.wait_for_timeout(500)

        # Welcome: the whole dashboard, with the graph and the record of one task.
        show(page, address(study, '02-analysis', layout='graph', expanded=['01-data', '02-analysis']))
        page.mouse.move(5, 5)
        page.wait_for_timeout(500)
        save(page, 'workspace')

        # Quickstart: a comment on the goal of a task.
        show(page, address(study, '02-analysis'))
        goal = page.locator('#active-node .commentable-block').filter(has_text='The core of the study').first
        goal.hover()
        goal.locator('.comment-gutter-btn').click()
        page.locator('.comment-form textarea').fill('Please also report Newey-West standard errors.')
        page.wait_for_timeout(500)
        save(page, 'comment', clip=around(['#active-node .commentable-block:has(.comment-form)', '.comment-form'], 14))

        # Quickstart and From raw data to results: the graph without the record beside it.
        # First the edited step and the two that use its files, large enough for a phone.
        cards = [f'#repro-node-{name}' for name in (ANALYSIS, 'alpha-explorer', 'check-grs-headline')]
        show(page, address(study, '', layout='graph', expanded=['02-analysis']))
        details()
        while int(page.locator('#repro-zoom').inner_text().rstrip('%')) < 125:
            page.get_by_role('button', name='Zoom in').click()
            page.wait_for_timeout(300)
        canvas, box = page.locator('#view-reproduction .repro-canvas').bounding_box(), around(cards, 40)
        page.mouse.move(700, 700)
        page.mouse.down()
        page.mouse.move(700 + canvas['x'] - box['x'], 700 + canvas['y'] - box['y'], steps=5)
        page.mouse.up()
        page.mouse.move(5, 5)
        page.wait_for_timeout(500)
        save(page, 'graph-after-edit', clip=around(cards, 14))
        details()

        page.set_viewport_size({'width': 1360, 'height': 520})
        show(page, address(study, '', layout='graph', expanded=['01-data', '02-analysis']))
        details()
        page.get_by_role('button', name='Fit', exact=True).first.click()
        page.mouse.move(5, 5)
        page.wait_for_timeout(500)
        save(page, 'study-after-edit', clip=around([f'.rp-task[data-task="{task}"]' for task in ('01-data', '02-analysis')], 8))
        details()
        page.set_viewport_size({'width': 1360, 'height': 700})

        # The dashboard on one page: Tree, then Graph, with one run of numbers.
        show(page, address(study, '02-analysis'))
        page.locator('#active-node .rendered-md p').first.hover()
        page.wait_for_timeout(400)
        page.evaluate(BADGES, [
            [1, '#header-count', '', 'right'],
            [2, '#btn-find', '', 'below'],
            [3, '#btn-workspace', '', 'below'],
            [4, '#nav-tree .task-row', '02-analysis', 'corner'],
            [5, '#active-node button, #active-node a', 'Open task.md', 'below'],
            [6, '#active-node button, #active-node a', 'What this needs', 'below'],
            [7, '#active-node p', 'The core of the study', 'margin'],
        ])
        save(page, 'tree-numbered')

        show(page, address(study, '02-analysis', **graph))
        page.evaluate(BADGES, [
            [8, 'summary', 'Status key', 'left'],
            [9, '.rp-task-fold[data-value="01-data"]', '', 'below'],
            [10, f'#repro-node-{ANALYSIS}', '', 'corner'],
            [11, '#repro-detail p, #repro-detail li, #repro-detail div', 'differs from the version', 'right'],
            [12, '#repro-detail button', 'Build', 'below'],
        ])
        save(page, 'graph-numbered')

        # The dashboard on one page: the quick look at a data set, and the interactive exhibit.
        show(page, address(study, '02-analysis'))
        link = page.locator('#active-node .rendered-md a').filter(has_text='monthly panel').first
        link.scroll_into_view_if_needed()
        link.hover()
        page.locator('#file-peek table').wait_for()
        page.wait_for_timeout(500)
        save(page, 'quick-look', clip=around(['#file-peek'], -2))
        page.mouse.move(5, 5)

        exhibit = 'iframe.artifact-embed-frame'
        page.locator(exhibit).first.scroll_into_view_if_needed()
        page.frame_locator(exhibit).first.locator('.cell').first.click()
        page.locator(exhibit).first.evaluate("e => e.scrollIntoView({block: 'center'})")
        page.mouse.move(5, 5)
        page.wait_for_timeout(1000)
        save(page.locator(exhibit).first, 'interactive-exhibit')

        # From raw data to results: a file between the step that writes it and those that read it.
        page.set_viewport_size({'width': 1360, 'height': 500})
        show(page, address(study, '01-data', layout='graph', file='superRA/data/ff_panel.parquet'))
        page.locator('.data-preview-scroll table').first.wait_for()
        page.mouse.move(5, 5)
        page.wait_for_timeout(500)
        save(page, 'file-page')
        page.set_viewport_size({'width': 1360, 'height': 700})

        # From raw data to results: the choices on the edited step.
        for action in ('Build', 'Accept'):
            show(page, address(study, '02-analysis', **graph))
            page.locator('#repro-detail').get_by_role('button', name=re.compile(f'^{action}')).first.click()
            page.wait_for_timeout(1500)
            save(page, f'{action.lower()}-panel', clip=page.evaluate("""() => {
              const panel = [...document.querySelectorAll('#rp-build-menu, .rp-accept, [id*=accept]')].find(e => e.getClientRects().length);
              const b = panel.getBoundingClientRect();
              return {x: b.x, y: b.y, width: b.width, height: b.height};
            }"""))

        # Reference: every mark, and the phone layout.
        show(page, address(study, '02-analysis', **graph))
        page.locator('.rp-legend-menu summary').click()
        page.wait_for_timeout(500)
        save(page.locator('.rp-legend-menu .rp-menu-body'), 'status-key')
        phone = chrome.new_context(viewport={'width': 390, 'height': 780}, device_scale_factor=1.5, is_mobile=True, has_touch=True).new_page()
        show(phone, address(study, '02-analysis'))
        save(phone, 'phone-tree')
        show(phone, address(study, '02-analysis', **graph))
        save(phone, 'phone-graph')
        chrome.close()
