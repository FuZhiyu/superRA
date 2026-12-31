# Markdown Mechanics

## Task headings and folds

**Use Markdown headings for foldable task sections.** Start at `###` under each [major section](../../task-tree/references/task-file-contract.md#task-anatomy). Nest one level at a time through `######`.

**Keep findings, limits, requirements and unresolved issues visible.** Subsections start expanded. To start supporting work folded, put `<!-- superra:fold -->` alone on the next line after its heading. The fold ends at the next heading of equal or higher rank or the end of the section.

```markdown
### Derivation for general utility and correlated returns
<!-- superra:fold -->

The first-order condition follows from a small transfer between assets.
```

## File references

**Cite files with Markdown links.** Resolve the path from the citing document’s directory. Use a descriptive label in prose and the filename in a file list. A bare or backticked path stays plain text.

The edit hook suggests links for unambiguous backticked paths in task prose once per task per session. Keep commands and literal examples as code.

| Reader’s goal | Markdown |
|---|---|
| Inspect a file (default) | `[monthly returns](../data/returns.csv)` |
| Cite specific lines | `[model.jl:42](../code/model.jl#L42)` or `[model.jl:40–50](../code/model.jl#L40-L50)` |
| Show an image inline | `![Monthly returns](attachments/returns.png)` |
| [Show a PDF inline](#figures) | `[Monthly returns](attachments/returns.pdf "embed")` |
| [Embed a LaTeX or data table](#inline-small-tables-link-large-ones) | `[Monthly returns](../data/returns.csv "embed")` |

Whole-file links to declared inputs and outputs become clickable dashboard chips with your label. Hover or focus for a live preview. Line anchors keep their source location. HTML attachments use [their own link and embed forms](html.md).

## Math renders through KaTeX

- Inline: `$...$` — e.g., `The return $r_t$ is defined as ...`
- Display: `$$...$$`:

```
$$
r_t = \frac{p_t - p_{t-1}}{p_{t-1}}
$$
```

- Use `\text{...}` for words inside math mode.
- Prefer LaTeX math over Unicode for subscripts, superscripts, fractions, sums, integrals.

**Number the equations you cite with `\tag`, and cite them in plain text as `equation (1)` or `(1)`.** The dashboard links each mention to its equation and shows the equation on hover.

```markdown
$$
u'(c_0) = \beta (1+r)\, u'(c_1) \tag{1}
$$

By equation (1), savings rise.
```

- **Unique numbers:** use each number once per file, across all its sections.
- **Several rows:** put one `\tag` after `\end{aligned}`, or one on every row of `align`.
- **Equation in another task:** link it, as in `[equation (2)](../demand/task.md#eq-2)`. A plain `(2)` means this file's equation.
- **Other LaTeX references:** `\label`, `\ref` and `\eqref` render as errors.

Three patterns render broken in the dashboard with no error:

- **Blank-line-separate every display `$$` block.** A blank line above and below the `$$` fence lines, none inside. The dashboard's `markdown-it-texmath` (`delimiters: 'dollars'`) `$$` block rule cannot interrupt an open paragraph, so a text line directly above the opening `$$` swallows the equation into that paragraph.
- **Write KaTeX-undefined operators as `\operatorname{...}`.** `\diag`, `\cov`, `\var`, `\corr`, `\Cov`, `\Var`, `\E`, `\plim`, `\argmin`, `\argmax`, `\sgn`, `\tr`, `\rank` work in a `.tex` document but are undefined in KaTeX and render as an error. Use `\operatorname{diag}`, `\operatorname{Cov}`, etc.
- **Keep each inline `$…$` span on a single line.** Never hard-wrap between an opening `$` and its closing `$` — the inline rule has no dotAll flag, so a split span renders as raw literal text with visible backslashes. Escape a literal `$` in prose as `\$`.

The task hook runs this check on edited `.md` files under a task root and surfaces non-blocking feedback. For standalone Markdown, or when no hook ran, use the self-diagnose CLI; it reports but never edits:

```
uv run --script <skill-dir>/scripts/check_markdown.py path/to/file.md
```

where `<skill-dir>` is the directory holding this `SKILL.md`. Stdlib-only, so `python3 <skill-dir>/scripts/check_markdown.py …` also works.

## Inline small tables, link large ones

**Add the link title `"embed"` when readers need the table inline.** For offline dashboards, link a file under the task’s `attachments/`.

- **LaTeX** — `[Baseline regressions](../tables/baseline.tex "embed")` renders a self-contained `tabular` fragment or `table` float.
- **Data** — CSV, Arrow, Feather, Parquet and Stata show up to the first 50 rows and 24 columns.

Keep short Markdown tables inline (about 15 rows or fewer). Omit the title for a citation alone.

```markdown
See [output/summary_stats.csv](../output/summary_stats.csv).
```

When inlining, keep alignment syntax consistent and put units in the headers:

```markdown
| Variable      | Mean   | SD    | N       |
|---------------|-------:|------:|--------:|
| Return (%)    |   0.08 |  1.24 | 252,341 |
| Volume (M)    |  12.40 |  8.15 | 252,341 |
```

## Figures

Figures live in an `attachments/` directory beside the file that embeds them — `ATTACH_DIR` below, or the directory the caller passes in.

### Materialize

Task figures are written directly into the task's `attachments/` by the analysis script — no copying. Standalone reports copy figures into their own `attachments/` so the artifact is self-contained:

```bash
mkdir -p "${ATTACH_DIR}"
```

**PDF figures.** The dashboard shows one page at a time. Other Markdown readers keep the source link. For an inline image outside the dashboard, render the first page with Poppler’s `pdftoppm`.

```bash
pdftoppm -png -r 200 -singlefile path/to/figure.pdf "${ATTACH_DIR}/description"
```

**PNG / JPG / other raster:** copy directly:

```bash
cp path/to/figure.png "${ATTACH_DIR}/description.png"
```

### Embed

```markdown
![Descriptive caption](ATTACH_DIR/description.png)

Source: [Original](relative/path/to/original/figure.pdf)
```

- **Caption:** describe the figure, never "Figure 1" — it is the figure's documentation for skimmers.
- **Source line:** the original path the analysis script produced, not the copy in `ATTACH_DIR`, so a future reader can regenerate the figure.

## Raw HTML is dashboard-only

Reach for it only for layouts markdown cannot express — flow diagrams, side-by-side cards, styled callouts. Prose, lists, tables, code, and math stay plain markdown.

An interactive page is a standalone HTML file: [html.md](html.md).

The dashboard renders task markdown with `html: true` and sanitizes the result with DOMPurify before display, so:

- **`class` and `style` survive** — style inline with `style="..."`, or reach the dashboard CSS tokens (`var(--text)`, `var(--bg-alt)`, etc.) via `class`/`style` so a diagram themes with the page.
- **Scripts, iframes, event handlers (`onclick=`, `onerror=`), and `javascript:` URLs are stripped.** Nothing interactive survives — build static layouts, not widgets.

GitHub's renderer strips `style` and most attributes, so a block that looks right in the dashboard renders unstyled there. Keep the meaning legible without the styling, or keep such content out of GitHub-read files.
