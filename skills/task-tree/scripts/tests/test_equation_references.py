"""A mention of a tagged equation leads to it and shows it on hover, in both readers."""
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from conftest import _write_task_md
from dashboard_fixtures import _export_page, _live_page, require_chromium, task_root

pytest.importorskip("playwright.sync_api")
from playwright.sync_api import expect

pytestmark = pytest.mark.usefixtures("require_chromium")

DERIVATION = r"""### Derivation
<!-- superra:fold -->

$$
u'(c_0) = \beta (1+r)\, u'(c_1) \tag{1}
$$

$$
\begin{align}
a &= b \tag{2a} \\
c &= d \tag{S2}
\end{align}
$$

$$
x = y \tag{5'}
$$

$$
p = q \tag{7}
$$

$$
p = r \tag{7}
$$

$$
\begin{align} m &= n \end{align}
$$

"""


@pytest.fixture
def equations(task_root):
    _write_task_md(task_root / "01-first/task.md", "Saving", "approved", objective=(
        "By equation (1), savings rise. Substitute (2a) into (S2), as Eqs. (1)–(2a) and (5') allow.\n\n"
        "- Plain: (3), (7), f(1), columns (1) and (2a), (1) of the price page, demand page, (1) to (S2), $g(1)$, `(1)`, [their equation (1)](https://example.com).\n\n"
        "| | (1) |\n|---|---|\n| Uses (S2) | 0.3 |"), results=DERIVATION)
    _write_task_md(task_root / "02-second/task.md", "Prices", "approved", objective=(
        "Start from [equation (1)](../01-first/task.md#eq-1), not [equation (9)](../01-first/task.md#eq-9). "
        "Plain (1) is not here.\n\n[Notes](attachments/notes.md)"))
    notes = task_root / "02-second/attachments/notes.md"
    notes.parent.mkdir()
    notes.write_text("# Notes\n\nBy (4), prices fall.\n\n" + "Text.\n\n" * 60 + "$$\nP = E[m x] \\tag{4}\n$$\n")
    return task_root


def loaded(page):
    page.set_default_timeout(4500)
    page.locator("#active-node .active-node-title").wait_for()


@pytest.mark.parametrize("reader", [_export_page, _live_page])
def test_mentions_link_to_the_tagged_equation(equations, reader):
    with reader(equations, "#/01-first") as page:
        loaded(page)
        links = page.locator(".rendered-md a[data-equation]")
        expect(links.first).to_be_visible()
        assert links.all_text_contents() == ["equation (1)", "(2a)", "(S2)", "Eqs. (1)", "(2a)", "(5')", "(S2)"]
        card, equation = page.locator("#file-peek"), page.locator(".rendered-md section").first
        expect(equation).to_be_hidden()
        links.first.hover()
        expect(card.locator(".katex-display")).to_be_visible()
        expect(card.locator(".katex-html .tag")).to_have_text("(1)")
        page.mouse.move(1, 1)
        expect(card).to_have_count(0)
        links.nth(2).focus()
        page.keyboard.press("Shift+Tab")
        expect(card.locator(".katex-html .tag")).to_contain_text("(2a)")
        page.keyboard.press("Enter")
        expect(page.locator(".rendered-md section").nth(1)).to_be_focused()
        links.first.click()
        expect(equation).to_be_in_viewport()
        expect(equation).to_be_focused()


@pytest.mark.parametrize("reader", [_export_page, _live_page])
def test_link_to_an_equation_of_another_task(equations, reader):
    with reader(equations, "#/02-second") as page:
        loaded(page)
        links = page.locator(".rendered-md a[data-equation]")
        expect(links).to_have_count(2)
        card = page.locator("#file-peek")
        links.nth(1).hover()
        expect(card).to_contain_text("No single equation (9) here.")
        links.first.hover()
        expect(card.locator(".rp-float-head")).to_have_text("Saving")
        expect(card.locator(".katex-html .tag")).to_have_text("(1)")
        # The link also names the task: its equation comes before the task's own preview, with no tooltip beside it.
        expect(links.first).to_have_attribute("data-ref-task", "01-first")
        expect(links.first).not_to_have_attribute("title", re.compile("."))
        expect(card.locator(".record-peek-text")).to_have_count(0)
        links.first.click()
        expect(page.locator("#active-node .active-node-title")).to_have_text("Saving")
        expect(page.locator(".rendered-md section").first).to_be_in_viewport()


@pytest.mark.parametrize("reader", [_export_page, _live_page])
def test_mention_in_an_attachment(equations, reader):
    with reader(equations, "#/02-second?attachment=attachments%2Fnotes.md") as page:
        loaded(page)
        link, equation = page.locator(".rendered-md a[data-equation]"), page.locator(".rendered-md section")
        expect(link).to_have_text("(4)")
        expect(equation).not_to_be_in_viewport()
        link.hover()
        expect(page.locator("#file-peek .katex-html .tag")).to_have_text("(4)")
        link.click()
        expect(equation).to_be_in_viewport()


@pytest.mark.parametrize("fixed_spacing", ["0px", "0.1px"])
def test_long_equation_fits_the_card(task_root, fixed_spacing):
    """The spacing keeps its width when the font shrinks, as rounded letter widths do on Linux."""
    wide = " + ".join(f"x_{{{n}}}" for n in range(60))
    _write_task_md(task_root / "01-first/task.md", "Long", "approved", objective="See (LONG-NAME).",
                   results=f"$$\n{wide} \\tag{{LONG-NAME}}\n$$")
    with _live_page(task_root, "#/01-first", viewport={"width": 700, "height": 600}) as page:
        loaded(page)
        page.add_style_tag(content=".equation-peek .katex-html * { letter-spacing:%s }" % fixed_spacing)
        page.locator("a[data-equation]").hover()
        card = page.locator("#file-peek")
        expect(card.locator(".tag")).to_be_visible()
        box, tag = card.bounding_box(), card.locator(".tag").bounding_box()
        assert box["x"] >= 0 and box["x"] + box["width"] <= 700
        last = card.locator(".katex-html > .base").last.bounding_box()
        assert last["x"] + last["width"] <= tag["x"]
        assert tag["x"] + tag["width"] <= box["x"] + box["width"]
