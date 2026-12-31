"""Task headings remain addressable through closed folds in both readers."""
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import _dashboard_state
from conftest import _write_task_md
from dashboard_fixtures import _export_page, _live_page, _tiny_pdf, require_chromium, task_root

pytest.importorskip("playwright.sync_api")
from playwright.sync_api import expect

pytestmark = pytest.mark.usefixtures("require_chromium")

# scrollTop rounds to CSS pixels. Allow rounding at both ends of a reflow.
POSITION_TOLERANCE_PX = 2


@pytest.fixture
def outline(task_root):
    _write_task_md(task_root / "01-first/task.md", "Portfolio choice", "approved",
                   objective="Read the [spread](#return-spread).", results="""\
### Derivation for *general* utility
<!-- superra:fold -->

Supporting algebra.

#### Return spread
<!-- superra:fold -->

An extra dollar earns the **difference** in returns.

##### Weights

Use marginal utility.

###### Limits

Only one direction is feasible.

### Binding constraint

Keep this caveat visible.

### Evidence

First estimate.

### Evidence
<!-- superra:fold -->

Second estimate.

## Checks

### Replication

Recompute the estimates.
""")
    return task_root


def loaded(page):
    page.set_default_timeout(4500)
    page.locator("#active-node .active-node-title").wait_for()
    expect(page.locator(".ro-link").first).to_be_attached()


@pytest.mark.parametrize("reader", [_export_page, _live_page])
def test_nested_folds_and_jumps(outline, reader):
    with reader(outline, "#/01-first") as page:
        loaded(page)
        rows = page.locator(".ro-link")
        assert rows.all_text_contents() == [
            "Objective", "Results", "Derivation for general utility", "Return spread", "Weights",
            "Limits", "Binding constraint", "Evidence", "Evidence", "Checks", "Replication",
        ]
        assert page.locator(".ro-closed").all_text_contents() == [
            "Derivation for general utility", "Return spread", "Evidence",
        ]
        result = page.locator('[data-section="Results"] > .section-toggle')
        assert "superra:fold" not in result.text_content()
        assert "superra:fold" not in page.evaluate("SEARCH_INDEX.find(t => t.path === '01-first').text")
        assert page.locator(".rendered-md").get_by_text("Supporting algebra.").is_hidden()
        expect(page.locator(".rendered-md").get_by_text("Keep this caveat visible.")).to_be_visible()
        expect(page.locator(".rendered-md").get_by_text("First estimate.")).to_be_visible()
        expect(page.locator(".rendered-md").get_by_text("Second estimate.")).to_be_hidden()
        page.locator("h3.ro-heading").first.click()
        expect(page.locator(".rendered-md").get_by_text("Supporting algebra.")).to_be_visible()
        expect(page.locator(".rendered-md").get_by_text("An extra dollar", exact=False)).to_be_hidden()
        page.get_by_role("button", name="Fold Derivation for general utility").press("Enter")
        result.press("Space")
        expect(result).to_have_attribute("aria-expanded", "false")
        page.reload()
        loaded(page)
        expect(result).to_have_attribute("aria-expanded", "false")
        if not rows.first.is_visible():
            page.get_by_role("button", name="Contents", exact=True).click()
        rows.nth(4).click()
        expect(page.locator(".rendered-md").get_by_text("Use marginal utility.")).to_be_visible()
        expect(page.locator("h5.ro-heading")).to_be_focused()
        expect(result).to_have_attribute("aria-expanded", "true")
        expect(rows.nth(4)).to_have_attribute("aria-current", "location")
        assert page.locator(".ro-closed").all_text_contents() == ["Evidence"]
        page.reload()
        loaded(page)
        expect(page.locator(".rendered-md").get_by_text("Use marginal utility.")).to_be_visible()
        expect(page.locator(".rendered-md").get_by_text("Second estimate.")).to_be_hidden()


def test_only_markdown_headings_fold(task_root):
    _write_task_md(task_root / "01-first/task.md", "Examples", "approved",
                   objective="""\
### Open by default

<!-- superra:fold -->

Still open.

~~~markdown
### A code example
<!-- superra:fold -->
~~~

> ### A quote

- ### A list item

<h3>Raw heading</h3>

<details><summary>Old proof</summary>

### Inside HTML

Old text.

</details>

### Empty
### A real heading
<!-- superra:fold -->
Hidden text.

### Final

Visible text.
""")
    with _export_page(task_root, "#/01-first") as page:
        loaded(page)
        assert page.locator(".ro-link").all_text_contents() == [
            "Objective", "Open by default", "Empty", "A real heading", "Final"]
        assert page.locator(".ro-closed").all_text_contents() == ["A real heading"]
        expect(page.locator(".rendered-md").get_by_text("Still open.")).to_be_visible()
        expect(page.locator(".rendered-md").get_by_text("Hidden text.")).to_be_hidden()
        assert page.locator(".rendered-md pre").inner_text().count("superra:fold") == 1
        page.locator(".rendered-md").get_by_text("Old proof").click()
        expect(page.locator(".rendered-md").get_by_text("Old text.")).to_be_visible()
        assert page.locator("h3", has_text="Empty").locator("button").count() == 0


@pytest.mark.parametrize("live", [False, True])
def test_documentation_page_folds_only_marked_subsections(task_root, monkeypatch, live):
    monkeypatch.setattr(_dashboard_state, "DOC_MODE", live)
    (task_root / "01-first/task.md").write_text("""\
---
title: "Which results are fresh"
status: not-started
depends_on: []
---

## Objective

A result is fresh if nothing in its step has changed.

## Other cases

The objective of every other rule is in the reference.

### When a script fails
<!-- superra:fold -->

Its step reads failed.

### When a file is missing
<!-- superra:fold -->

Build the step again.
""")
    reader = _live_page(task_root, "#/01-first") if live else _export_page(task_root, "#/01-first", doc_mode=True)
    with reader as page:
        loaded(page)
        text = page.locator(".rendered-md")
        rows = page.locator(".ro-link")
        assert rows.all_text_contents() == [
            "Which results are fresh", "Other cases", "When a script fails", "When a file is missing"]
        assert page.locator(".ro-closed").all_text_contents() == ["When a script fails", "When a file is missing"]
        expect(text.get_by_text("Its step reads failed.")).to_be_hidden()

        section = page.locator('[data-section="Other cases"] > .section-toggle')
        assert not page.locator("button.section-toggle").count()
        assert section.evaluate("el => el.tabIndex") == -1
        section.click()
        expect(text.get_by_text("The objective of every other rule")).to_be_visible()

        page.locator("h3.ro-heading").first.click()
        expect(text.get_by_text("Its step reads failed.")).to_be_visible()
        page.locator("h3.ro-heading").first.click()
        expect(text.get_by_text("Its step reads failed.")).to_be_hidden()

        page.set_viewport_size({"width": 390, "height": 844})
        page.get_by_role("button", name="Contents", exact=True).click()
        page.locator(".ro-sheet[open] .ro-link").nth(2).click()
        expect(text.get_by_text("Its step reads failed.")).to_be_visible()
        expect(page.locator("h3.ro-heading").first).to_be_focused()

        for query, match in [("build the step", "Build the step again."), ("the objective", "The objective of every")]:
            page.keyboard.press("/")
            page.locator("#search-palette-input").fill(query)
            page.keyboard.press("Enter")
            expect(text.locator("p", has_text=match)).to_be_focused()


def test_links_search_and_short_task(outline):
    _write_task_md(outline / "02-second/task.md", "Second task", "not-started",
                   objective="See [the second estimate](../01-first/task.md#evidence-1).")
    with _export_page(outline, "#/02-second") as page:
        loaded(page)
        expect(page.locator(".ro-trigger, .ro-tray").first).to_be_hidden()
        page.get_by_role("link", name="the second estimate").click()
        expect(page.locator(".rendered-md").get_by_text("Second estimate.")).to_be_visible()
        expect(page.locator("h3.ro-heading", has_text="Evidence").nth(1)).to_be_focused()
        page.locator(".rendered-md a", has_text="spread").click()
        expect(page.locator(".rendered-md").get_by_text("An extra dollar")).to_be_visible()
        page.locator("h3.ro-heading").first.click()
        page.keyboard.press("/")
        page.locator("#search-palette-input").fill("marginal utility")
        page.keyboard.press("Enter")
        match = page.locator(".rendered-md p", has_text="Use marginal utility.")
        expect(match).to_be_visible()
        expect(match).to_be_focused()


def test_math_heading_links_and_task_scope(task_root):
    for directory in ("01-first", "02-second"):
        _write_task_md(task_root / directory / "task.md", directory, "approved", objective="""\
### Returns $x$ at the optimum
<!-- superra:fold -->

#### Weights $w$ and $z$

Weight each return.

### [See weights](#weights-w-and-z)

Sibling paragraph.
""")
    with _export_page(task_root, "#/01-first") as page:
        loaded(page)
        assert page.locator(".ro-link").all_text_contents() == [
            "Objective", "Returns x at the optimum", "Weights w and z", "See weights"]
        page.get_by_role("link", name="See weights").click()
        expect(page.locator("h4.ro-heading")).to_be_focused()
        expect(page.locator(".rendered-md").get_by_text("Sibling paragraph.")).to_be_visible()
        page.evaluate("setActive('02-second')")
        expect(page.locator("h4.ro-heading")).to_be_hidden()
        page.evaluate("setActive('01-first')")
        expect(page.locator("h4.ro-heading")).to_be_visible()


def test_contents_tracks_pane_and_keyboard(outline):
    task = outline / "01-first/task.md"
    task.write_text(task.read_text() + "\n".join(f"\n### Test {i}\n\nEvidence {i}.\n" for i in range(35)))
    with _export_page(outline, "#/01-first") as page:
        page.set_viewport_size({"width": 1500, "height": 810})
        loaded(page)
        page.wait_for_load_state()
        page.evaluate("document.fonts.ready")
        tray = page.locator(".ro-tray")
        trigger = page.locator(".ro-trigger")
        rows = page.locator(".ro-link")
        expect(tray).to_be_visible()
        assert page.locator("#active-node").evaluate(
            "el => el.getBoundingClientRect().right < document.querySelector('.ro-tray').getBoundingClientRect().left")
        rows.nth(6).click()
        heading = page.locator(".ro-heading", has_text="Binding constraint")
        y = heading.bounding_box()["y"]
        bar = page.locator(".reader-topline").bounding_box()
        assert y > bar["y"] + bar["height"]
        # A locator click can scroll a sticky control to its original position
        # before pointerdown. Hit its visible coordinates as a reader would.
        pin = page.get_by_role("button", name="Unpin contents").bounding_box()
        page.mouse.click(pin["x"] + pin["width"] / 2, pin["y"] + pin["height"] / 2)
        expect(page.locator(".ro-floating")).to_be_visible()
        assert abs(heading.bounding_box()["y"] - y) < POSITION_TOLERANCE_PX
        expect(page.get_by_role("button", name="Pin contents", exact=True)).to_be_focused()
        page.keyboard.press("Enter")
        expect(trigger).to_be_hidden()
        assert abs(heading.bounding_box()["y"] - y) < POSITION_TOLERANCE_PX
        page.locator("#task-preview").evaluate("e => e.scrollTop = e.scrollHeight")
        expect(rows.last).to_have_attribute("aria-current", "location")
        for width, surface in [(1120, ".ro-floating"), (360, ".ro-sheet[open]")]:
            page.set_viewport_size({"width": width, "height": 720})
            expect(tray).to_be_hidden()
            trigger.click()
            expect(page.locator(surface)).to_be_visible()
            page.keyboard.press("Home")
            expect(rows.first).to_be_focused()
            page.keyboard.press("ArrowDown")
            expect(rows.nth(1)).to_be_focused()
            page.keyboard.press("End")
            expect(rows.last).to_be_focused()
            page.keyboard.press("Escape")
            expect(tray).to_be_hidden()
            expect(trigger).to_be_focused()
            trigger.click()
            page.keyboard.press("Home")
            page.keyboard.press("Enter")
            expect(tray).to_be_hidden()
            expect(page.locator(".section-toggle").first).to_be_focused()
            assert page.locator("#task-preview").evaluate("e => e.scrollWidth <= e.clientWidth + 1")
        trigger.click()
        page.get_by_role("button", name="Back to the title").click()
        expect(page.locator(".active-node-title")).to_be_focused()
        assert page.locator("#task-preview").evaluate("e => e.scrollTop") == 0


def test_comment_anchors_survive_grouping_and_live_edits(outline):
    with _live_page(outline, "#/01-first") as page:
        loaded(page)
        page.locator(".rendered-md a", has_text="spread").click()
        paragraph = page.locator(".commentable-block", has_text="An extra dollar")
        assert paragraph.get_attribute("data-source") == "An extra dollar earns the **difference** in returns."
        assert "superra:fold" not in page.locator("[data-source]").evaluate_all(
            "els => els.map(el => el.dataset.source).join(' ')")
        paragraph.hover()
        paragraph.locator(".comment-gutter-btn").click()
        page.locator(".comment-form textarea").fill("Explain the weights.")
        page.locator(".comment-form textarea").press("Control+Enter")
        expect(paragraph.locator(".comment-body")).to_have_text("Explain the weights.")
        page.locator("h3.ro-heading").first.click()
        expect(paragraph).to_be_hidden()
        # Wait for the comment's own SSE echo before testing the next save.
        page.wait_for_function("!withinCommentEditWindow('01-first')")
        task = outline / "01-first/task.md"
        task.write_text(task.read_text().replace("Supporting algebra.", "New paragraph.\n\nSupporting algebra."))
        expect(page.locator(".rendered-md p", has_text="New paragraph.")).to_be_attached(timeout=12000)
        expect(paragraph).to_be_hidden()
        page.get_by_role("button", name="1 unresolved comment under Derivation").click()
        expect(paragraph.locator(".comment-body")).to_be_visible()
        expect(paragraph.locator(".comment-item")).to_be_focused()
        assert not page.locator(".comment-orphan-warning").count()


def test_step_declaration_in_fold(task_root):
    (task_root.parent / "validate.py").write_text("assert True\n")
    _write_task_md(task_root / "01-first/task.md", "With steps", "approved", objective="""\
Inspect the [check](#step-sanity).

## Details

### Diagnostics
<!-- superra:fold -->

```repro
name: sanity
kind: check
cmd: python3 validate.py
deps: [validate.py]
```
""")
    with _live_page(task_root, "#/01-first") as page:
        loaded(page)
        card = page.locator("#step-sanity")
        expect(card).to_be_attached()
        expect(card).to_be_hidden()
        page.locator("a[href*='step=sanity']").first.click()
        page.locator("#repro-detail [data-rp-action=declaration]").click()
        expect(page.locator(".repro-source pre")).to_be_visible()
        expect(card).to_be_visible()
        page.locator(".ro-heading").click()
        page.evaluate("showStepCard(workspaceStepIndex().byName.sanity)")
        expect(card.locator(".repro-step-name")).to_be_focused()
        expect(card).to_be_visible()


def test_fold_choices_stay_in_their_worktree(outline, monkeypatch):
    other = outline.parent / "other/superRA"
    shutil.copytree(outline, other)
    with _live_page(outline, "#/01-first") as page:
        loaded(page)
        monkeypatch.setitem(_dashboard_state._worktree_cache, "other", _dashboard_state._build_worktree_state("other", other))
        caret = page.locator(".ro-heading").first.locator(".ro-caret")
        caret.click()
        expect(caret).to_have_attribute("aria-expanded", "true")
        page.evaluate("switchWorktree('other')")
        expect(caret).to_have_attribute("aria-expanded", "false")
        page.evaluate("switchWorktree('')")
        expect(caret).to_have_attribute("aria-expanded", "true")


def test_live_insert_keeps_the_selected_heading_in_place(outline):
    task = outline / "01-first/task.md"
    task.write_text(task.read_text() + "\n\nMore evidence." * 40)
    with _live_page(outline, "#/01-first", viewport={"width": 1450, "height": 720}) as page:
        loaded(page)
        page.evaluate("document.fonts.ready")
        row = page.locator(".ro-link", has_text="Binding constraint")
        row.click()
        heading = page.locator(".ro-heading", has_text="Binding constraint")
        y = heading.bounding_box()["y"]
        task.write_text(task.read_text().replace("Read the", "New context.\n\n" * 8 + "Read the"))
        expect(page.locator(".rendered-md p", has_text="New context.")).to_have_count(8, timeout=12000)
        expect(row).to_have_attribute("aria-current", "location")
        assert abs(heading.bounding_box()["y"] - y) < POSITION_TOLERANCE_PX


def test_resize_keeps_the_target_among_repeated_headings(task_root):
    cases = "\n".join(f"""
### Case {i}
<!-- superra:fold -->

#### Evidence
<!-- superra:fold -->

Answer for case {i}.
""" for i in range(40))
    _write_task_md(task_root / "01-first/task.md", "Scenarios", "approved",
                   objective="Check the [estimate](#evidence-35).", results=cases)
    with _export_page(task_root, "#/01-first") as page:
        page.set_viewport_size({"width": 1450, "height": 800})
        loaded(page)
        page.get_by_role("link", name="estimate").click()
        row = page.locator(".ro-link", has_text="Evidence").nth(35)
        expect(row).to_have_attribute("aria-current", "location")
        page.set_viewport_size({"width": 360, "height": 710})
        # The pinned sidebar animates away as the reader takes the full width.
        page.wait_for_function("document.getElementById('task-preview').clientWidth === innerWidth")
        expect(page.locator(".rendered-md p", has_text="Answer for case 35.")).to_be_in_viewport()
        page.locator(".ro-trigger").click()
        expect(row).to_be_focused()
        expect(page.locator(".ro-closed")).to_have_count(78)


@pytest.mark.parametrize("reader", [_export_page, _live_page])
def test_mid_section_paragraph_survives_reflow_or_edit(task_root, reader):
    task = task_root / "01-first/task.md"
    paragraphs = "\n\n".join(f"Case {n}. " + "Earlier returns affect the estimate. " * 8 for n in range(40))
    _write_task_md(task, "Estimates", "approved", objective="Compare.",
                   results="### Discussion\n\n" + paragraphs)
    with reader(task_root, "#/01-first") as page:
        page.set_viewport_size({"width": 1450, "height": 770})
        loaded(page)
        page.evaluate("document.fonts.ready")
        paragraph = page.locator(".rendered-md p", has_text="Case 25.")
        paragraph.evaluate("el => el.scrollIntoView({block:'center'})")
        expect(page.locator(".ro-link", has_text="Discussion")).to_have_attribute("aria-current", "location")
        offset = "el => el.getBoundingClientRect().top - el.closest('#task-preview').getBoundingClientRect().top"
        before = paragraph.evaluate(offset)
        if reader is _live_page:
            task.write_text(task.read_text().replace("Case 3.", "New evidence.\n\n" * 25 + "Case 3."))
            expect(page.locator(".rendered-md p", has_text="New evidence.")).to_have_count(25, timeout=12000)
        else:
            page.set_viewport_size({"width": 360, "height": 710})
            page.wait_for_function("document.getElementById('task-preview').clientWidth === innerWidth")
        expect(paragraph).to_be_in_viewport()
        assert abs(paragraph.evaluate(offset) - before) < POSITION_TOLERANCE_PX


@pytest.mark.parametrize("reader", [_export_page, _live_page])
def test_search_reveals_a_display_equation(task_root, reader):
    _write_task_md(task_root / "01-first/task.md", "Portfolio", "approved", objective="Estimate.",
                   results=r"""### Diagnostics
<!-- superra:fold -->

#### Risk
<!-- superra:fold -->

$$
\operatorname{volatility}(r_t) = \sigma
$$

### Other checks
<!-- superra:fold -->

Compare the two samples.
""")
    with reader(task_root, "#/01-first") as page:
        loaded(page)
        equation = page.locator(".rendered-md section", has=page.locator(".katex-display"))
        expect(equation).to_be_attached()
        expect(equation).to_be_hidden()
        page.keyboard.press("/")
        page.locator("#search-palette-input").fill("volatility")
        expect(page.locator(".search-result-snippet mark")).to_have_text("volatility")
        page.keyboard.press("Enter")
        expect(equation).to_be_visible()
        expect(equation).to_be_focused()
        assert page.locator(".ro-closed").all_text_contents() == ["Other checks"]


@pytest.fixture
def illustrated(task_root):
    """A task whose four charts push the discussion of them below the first screen."""
    task = task_root / "01-first/task.md"
    charts = "\n\n".join(f"![Chart {n}](attachments/chart-{n}.svg)" for n in range(4))
    cases = "\n\n".join(f"Case {n}. " + "Earlier returns affect the estimate. " * 8 for n in range(12))
    _write_task_md(task, "Estimates", "approved", objective="Compare.",
                   results=f"### Charts\n\n{charts}\n\n### Discussion\n\n{cases}")
    (task.parent / "attachments").mkdir(exist_ok=True)
    for n in range(4):
        draw_chart(task, n)
    return task


def draw_chart(task, n, height=500):
    (task.parent / f"attachments/chart-{n}.svg").write_text(
        f'<svg xmlns="http://www.w3.org/2000/svg" width="600" height="{height}"><rect width="600" height="{height}"/></svg>')


CHARTS_LOADED = """() => { const charts = [...document.querySelectorAll('.rendered-md img')];
    return charts.length === 4 && charts.every(img => img.complete && img.naturalWidth); }"""
FROM_PANE_TOP = "el => el.getBoundingClientRect().top - document.getElementById('task-preview').getBoundingClientRect().top"


@pytest.mark.parametrize("reader", [_export_page, _live_page])
def test_link_reaches_a_heading_below_pictures_still_loading(task_root, illustrated, reader):
    with reader(task_root, "#/01-first?anchor=discussion") as page:
        loaded(page)
        page.wait_for_function(CHARTS_LOADED)
        page.wait_for_function(f"({FROM_PANE_TOP})(document.querySelectorAll('h3.ro-heading')[1]) < 100")
        expect(page.locator(".ro-link", has_text="Discussion")).to_have_attribute("aria-current", "location")


def settled(page):
    page.evaluate("document.fonts.ready")
    page.evaluate("new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)))")


@pytest.mark.parametrize("read", ["picture", "heading", "contents"])
def test_edit_keeps_the_place_near_pictures(task_root, illustrated, read):
    with _live_page(task_root, "#/01-first", viewport={"width": 1450, "height": 770}) as page:
        loaded(page)
        page.wait_for_function(CHARTS_LOADED)
        page.evaluate("document.fonts.ready")
        place = page.locator(".rendered-md img").nth(2) if read == "picture" else page.locator("h3.ro-heading").nth(1)
        if read == "contents":
            page.get_by_role("button", name="Contents", exact=True).click()
            page.locator(".ro-link", has_text="Discussion").click()
        else:
            place.evaluate("el => el.scrollIntoView({block:'center'})")
        settled(page)
        before = place.evaluate(FROM_PANE_TOP)
        illustrated.write_text(illustrated.read_text().replace("Case 11.", "New evidence. Case 11."))
        expect(page.locator(".rendered-md p", has_text="New evidence.")).to_have_count(1, timeout=12000)
        page.wait_for_function(CHARTS_LOADED)
        assert abs(place.evaluate(FROM_PANE_TOP) - before) < POSITION_TOLERANCE_PX


def reading(page, heading, y):
    """Scroll until the heading stands y pixels below the top of the pane."""
    heading.evaluate("(el, y) => { document.getElementById('task-preview').scrollTop += el.getBoundingClientRect().top"
                     " - document.getElementById('task-preview').getBoundingClientRect().top - y; }", y)
    settled(page)
    return heading.evaluate(FROM_PANE_TOP)


@pytest.mark.parametrize("y", [200, 385])
@pytest.mark.parametrize("name", ["estimates.tex", "estimates.pdf"])
def test_edit_keeps_the_place_below_an_exhibit(task_root, name, y):
    task = task_root / "01-first/task.md"
    cases = "\n\n".join(f"Case {n}. " + "Earlier returns affect the estimate. " * 8 for n in range(12))
    _write_task_md(task, "Estimates", "approved", objective="Compare.",
                   results=f"### Exhibit\n\n[Estimates](attachments/{name} \"embed\")\n\n### Discussion\n\n{cases}")
    (task.parent / "attachments").mkdir(exist_ok=True)
    rows = " \\\\\n".join(f"{n} & {n / 7:.3f}" for n in range(30))
    exhibit = _tiny_pdf() if name.endswith(".pdf") else f"\\begin{{tabular}}{{lr}}\n{rows}\n\\end{{tabular}}\n".encode()
    (task.parent / "attachments" / name).write_bytes(exhibit)
    shown = ".artifact-embed canvas" if name.endswith(".pdf") else ".artifact-embed td"
    with _live_page(task_root, "#/01-first", viewport={"width": 1450, "height": 770}) as page:
        loaded(page)
        page.locator(shown).first.wait_for(timeout=12000)
        heading = page.locator("h3.ro-heading").nth(1)
        before = reading(page, heading, y)
        assert abs(before - y) < POSITION_TOLERANCE_PX
        task.write_text(task.read_text().replace("Case 11.", "New evidence. Case 11."))
        expect(page.locator(".rendered-md p", has_text="New evidence.")).to_have_count(1, timeout=12000)
        page.locator(shown).first.wait_for(timeout=12000)
        settled(page)
        assert abs(heading.evaluate(FROM_PANE_TOP) - before) < POSITION_TOLERANCE_PX


def test_growth_above_after_an_edit_leaves_the_text_in_place(task_root):
    """The heading of the next section is in view, and the one being read about is not."""
    task = task_root / "01-first/task.md"
    cases = "\n\n".join(f"Case {n}. " + "Earlier returns affect the estimate. " * 8 for n in range(12))
    _write_task_md(task, "Estimates", "approved", objective="Compare.",
                   results=f"### Cases\n\n{cases}\n\n### Discussion\n\n{cases}")
    with _live_page(task_root, "#/01-first", viewport={"width": 1450, "height": 770}) as page:
        loaded(page)
        heading = page.locator("h3.ro-heading").nth(1)
        before = reading(page, heading, 200)
        task.write_text(task.read_text() + "\n\nNew evidence.")
        expect(page.locator(".rendered-md p", has_text="New evidence.")).to_have_count(1, timeout=12000)
        first = page.locator(".rendered-md p", has_text="Case 0.").first
        for height in range(24, 264, 24):
            first.evaluate("(el, height) => { el.style.paddingBottom = height + 'px'; }", height)
            settled(page)
        assert abs(heading.evaluate(FROM_PANE_TOP) - before) < POSITION_TOLERANCE_PX


@pytest.fixture
def short_ending(task_root):
    """A task whose last heading cannot reach the top of the page."""
    task = task_root / "01-first/task.md"
    cases = "\n\n".join(f"Case {n}. " + "Earlier returns affect the estimate. " * 8 for n in range(20))
    _write_task_md(task, "Estimates", "approved", objective="Compare.",
                   results=f"### Cases\n\n{cases}\n\n<details><summary>Old proof</summary>\n\n{cases}\n\n</details>"
                           "\n\n### Verdict\n\nKeep the estimate.")
    return task


@pytest.mark.parametrize("keyboard", [False, True])
def test_opening_something_after_a_jump_leaves_it_in_place(task_root, short_ending, keyboard):
    with _live_page(task_root, "#/01-first?anchor=verdict", viewport={"width": 1450, "height": 770}) as page:
        loaded(page)
        settled(page)
        proof = page.locator(".rendered-md summary")
        before = proof.evaluate(FROM_PANE_TOP)
        assert before > 100
        proof.press("Enter") if keyboard else proof.click()
        expect(page.locator(".rendered-md details")).to_have_attribute("open", "")
        settled(page)
        assert abs(proof.evaluate(FROM_PANE_TOP) - before) < POSITION_TOLERANCE_PX


def test_edit_below_a_jump_leaves_the_heading_in_place(task_root, short_ending):
    with _live_page(task_root, "#/01-first?anchor=verdict", viewport={"width": 1450, "height": 770}) as page:
        loaded(page)
        settled(page)
        heading = page.locator("h3.ro-heading").nth(1)
        before = heading.evaluate(FROM_PANE_TOP)
        assert before > 150
        (short_ending.parent / "attachments").mkdir(exist_ok=True)
        draw_chart(short_ending, 0, height=900)
        short_ending.write_text(short_ending.read_text() + "\n\nNew evidence.\n\n![Chart](attachments/chart-0.svg)")
        page.wait_for_function("document.querySelector('.rendered-md img')?.naturalHeight === 900", timeout=12000)
        settled(page)
        assert abs(heading.evaluate(FROM_PANE_TOP) - before) < POSITION_TOLERANCE_PX


def test_scrolling_wins_over_pictures_that_arrive(task_root, illustrated):
    with _live_page(task_root, "#/01-first?anchor=discussion", viewport={"width": 1450, "height": 770}) as page:
        loaded(page)
        page.wait_for_function(CHARTS_LOADED)
        settled(page)
        heading = page.locator("h3.ro-heading").nth(1)
        before = heading.evaluate(FROM_PANE_TOP)
        page.evaluate("""() => {
            const pane = document.getElementById('task-preview');
            pane.dispatchEvent(new WheelEvent('wheel', {bubbles: true}));
            pane.scrollTop -= 200;
            document.querySelector('.rendered-md img').style.height = '900px';
        }""")
        settled(page)
        assert abs(heading.evaluate(FROM_PANE_TOP) - before - 200) < POSITION_TOLERANCE_PX


def test_edit_shows_a_picture_redrawn_with_it(task_root, illustrated):
    with _live_page(task_root, "#/01-first") as page:
        loaded(page)
        page.wait_for_function(CHARTS_LOADED)
        draw_chart(illustrated, 1, height=300)
        illustrated.write_text(illustrated.read_text().replace("Case 0.", "New evidence. Case 0."))
        expect(page.locator(".rendered-md p", has_text="New evidence.")).to_have_count(1, timeout=12000)
        page.wait_for_function("document.querySelectorAll('.rendered-md img')[1].naturalHeight === 300", timeout=12000)
