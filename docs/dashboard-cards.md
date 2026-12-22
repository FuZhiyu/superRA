# Dashboard card design

A task describes the research question. A step describes work that produces or checks a result. A file connects the two. **Keep the identity and destination of each record stable as its presentation changes.** Tree and Graph share the same reader.

## Choose one of five forms

Use these presets everywhere a record appears. Change shared styles when a preset needs to evolve. Keep navigation, search and filters as controls with the same record labels and markers.

| Context | Form | Visible information | Primary action |
| --- | --- | --- | --- |
| Reading a sentence, a cause or a short cross-reference | Inline chip | Marker, descriptive link text or record title, relevant change or cloud | Open the record |
| Scanning Subtasks, Source, Used in or a file list | Compact card | Task and step rows with titles and states, or filename and folder | Open the record. Folding a group has its own target. |
| Reading a declaration in Details or Step declarations | Step card | Standard step row, purpose, evidence and file chips grouped by type | Open the step, reveal its command or select a file |
| Following a path on the graph | Node or file row | Title or ID, state and the first code input on step nodes. File rows carry the leaf and connection summary. | Select and highlight the record |
| Inspecting a selection | Full reader | Kind, title, ID or path, state, actions, then evidence or preview | Inspect, trace or run an explicit command |

A hover preview supplements the corresponding control. A tap reaches the full reader directly. Keep Build and other commands separate from navigation.

![A changed script makes the estimates stale. The step lists its inputs and outputs by type.](assets/dashboard-step-card.png)

## Keep the same identity across forms

| Record | Marker | Primary label | Secondary information |
| --- | --- | --- | --- |
| Task | Workflow status bar | Task title | Task path and workflow badge |
| Step | Freshness glyph | Authored title when available | Stable monospace `name`, Build step or Check step, state in words |
| File | File type icon in state color | Monospace filename | Folder, change or online-only tag, connected steps where relevant |

Use the [existing state model](../skills/task-tree/references/internals.md#dashboard-plan_dashboardpy) for every form. The state label and glyph report what a build would do. A tint, plain surface or hatch distinguishes local evidence, upstream influence and online-only files. Reserve dashed card edges for checks. Keep selection and keyboard focus distinct from freshness.

- **Step cards** follow declaration order. A description states the purpose. The separate cause explains the current state. **Command** reveals the logical command. The step reader carries the ID, full resolved command and parameters. Omit empty output groups.
- **File groups** keep Inputs and Outputs separate. Label the types only when the list mixes them. Within each type, keep declaration order and distinguish identical names by folder. Step cards and the step reader’s Outputs show the first three of each type. Keep focused, changed, missing and unavailable files visible beyond that limit. Expanding a group reveals the other rows in place. Give the longer list more room on wide cards and stack the columns on narrow cards.
- **Compact cards** use the shared `.record-card` surface, 1 px border and 8 px radius. Use the same `.record-row` for a single record and a group. The owning task leads in the larger semibold type. Steps follow in body type. Align both status badges, moving them below their titles on narrow screens. Wrap titles and expose full file paths to assistive technology.
- **File actions** use the shared `.reader-btn` preset for both links and buttons. Build the group with `artifactActionRow` and `addArtifactAction`. Keep the buttons together beside the filename, moving the group below it when space runs out.
- **Touch and keyboard** use native buttons, links and disclosures. Keep standalone touch targets at least 40 px tall and inline chips within the line height. Never put a button inside another button.

## Trace a task’s steps

**Reproduction** sits after Objective and counts all steps in the task’s subtree. With two to six steps, the graph opens by default. The reader remembers the disclosure for each task and worktree. The graph loads when the open section comes into view.

- **Subtasks** in the task reader follow Results, or the end of the body when there are no Results. A child title opens the full task. The graph itself includes children only when they or their descendants have steps. Each folded node summarizes freshness for that subtree. Select its chevron to expand it.
- **Show in graph** on a step card focuses its node. Select a node for its files and **Show step card** to return to the method. Select an edge to inspect the files it carries. With no selection, Inputs lists files the subtree reads from outside, including scripts. Outputs lists files consumed outside the subtree or left as final products.
- **Enlarge** keeps the same steps, folds and selection. Escape returns to the reader. A narrow pane lays out the same dependencies from top to bottom.
- **Drag** to pan, pinch or Ctrl-scroll to zoom. Ordinary scrolling moves the page. On the focused canvas use arrow keys to pan, plus and minus to zoom, and zero to fit. Tab reaches steps and edges. Enter selects them.

<picture>
  <source media="(max-width: 560px)" srcset="assets/dashboard-task-graph-phone.png">
  <img width="784" src="assets/dashboard-task-graph.png" alt="The model comparison feeds the GRS check and the interactive grid. A second check reads both the grid and the original estimates.">
</picture>

## Read the project graph

On a phone, open the map at full height. Selecting a task, step or file opens its details. A direct step or file link opens the same record. Drag the divider to share the screen between the map and the reader. Closing details keeps the map position, zoom and filters.

Show the selection name and, for a subset, the number of highlighted steps out of those in view. Hover over **Status key** or focus it with the keyboard to see the counts by state. Escape dismisses it. On touch screens, tap the key. **Files** filters connections by the file types they carry. It leaves the file lists and steps available.

In **Connections**, count files once on the disclosure for each list. On the map, show up to five files per side. Use the reader’s type headings on mixed lists. Let each heading and each **Reads** or **Writes** card fold independently. Start open on a new selection and keep the folds through refreshes. Reserve space for the open cards so folding leaves the map in place. Flag additional exceptions on **View all**.

Show **Offline copy** once in the shared header of an export.

Keep the links from a file to its source and uses in **Freshness**. Group the steps under the task that owns them. **Task** carries its review or workflow status. **Step** carries its own freshness. A graph summary counts the steps in a task’s subtree. Approval stays independent of those counts. Describe differences relative to each saved run. Keep exact hashes and run records under **Technical details** or **Run & evidence**.

![An approved task with a stale step. The script changed after the saved run.](assets/dashboard-source-card.png)

## File icons

Use the same six icons from `REPRO_FILE_TYPES` in cards, prose, filters, attachments and the graph. A table grid identifies data, a landscape identifies figures, lines identify text and angle brackets identify code. Reserve the tabbed folder for directories and the folded page for other files. Check that the icons remain distinct in monochrome at inline size.

File chips use the same freshness colors for the icon and a light background tint. Green means fresh, amber means stale, red means failed and purple means unverified. Use **missing** for a file known to be absent. Use **no saved run** when the file exists but its source step has no saved result. An external input with no recorded change stays neutral. Spell out the state on hover or focus. Align the label with the surrounding text baseline within 1 px.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/dashboard-file-icons-dark.png">
  <img width="640" src="assets/dashboard-file-icons.png" alt="Six file types side by side in compact cards and inline links">
</picture>

Online-only files have a dashed icon outline and a cloud. Keep the interior strokes of outlined icons solid. Availability is independent of freshness. The graph hatches a step whose local check needs online-only files. Its border and glyph still show the reported state.

<img width="365" src="assets/dashboard-cloud-file.png" alt="Online-only data file with a dashed table outline, cloud, size and directory">

The graph’s status key uses gray for missing and purple for unverified. A question mark on a neutral surface means the dashboard has no status data.

<img width="290" src="assets/dashboard-graph-key.png" alt="Graph status key showing the five states, fill patterns and connection types">

## Author once in Markdown

The [step contract](../skills/task-tree/references/task-file-contract.md#reproduction-section) defines the YAML source. Keep `name` stable for links and builds. Give a step a short verb-led `title` and use `description` for what the reader learns from it. Existing steps without either field keep their ID. A Details card sits where its `repro` fence appeared. **Step declarations** groups cards from a legacy Reproduction section. Use **View declaration** in the step reader for the original YAML. Keep source available when comments, errors or missing graph data require it.

| Intent | Markdown in a task | Dashboard |
| --- | --- | --- |
| Cite a step | `[Check the estimates](#step-check-estimates)` | Step chip with the author’s words |
| Cite a declared file | `[monthly estimates](../../out/estimates.csv)` | File chip with the author’s words |
| Show a figure in the text | `![Monthly estimates](attachments/estimates.png)` | Inline image |
| Show a PDF inline | `[Monthly estimates](attachments/estimates.pdf "embed")` | Keep the source link and show one page at a time below the paragraph |
| Read a PDF | `[Monthly estimates](attachments/estimates.pdf)` | Open the document in the reader with controls for multiple pages |
| Show an interactive figure | `[Explore returns](attachments/returns.html "embed")` | Source link and a sandboxed view |
| Show a LaTeX table | `[Joint test](attachments/models.tex "embed")` | Source link followed by the rendered table |
| Inspect data inline | `[Monthly returns](../data/returns.csv "embed")` | Source link followed by a scrollable sample |
| Cite a section | `[Sampling rules](attachments/notes.md#sampling-rules)` | Open the attachment at the heading |
| Cite a specific line | `[estimator](../../Code/model.jl#L42)` | Jump to the line in the source preview |

The `"embed"` title asks the dashboard to show content inline. Other Markdown readers keep a clickable source link. Image syntax asks those readers to decode the file as an image.

Resolve relative file links from the document’s directory. Match a declared path or an unambiguous resolved path. Open ordinary project files and attachments in the reader. Keep heading and line references in the URL. Reserve the local application for explicit **Open** actions. A modified click follows the link destination. Keep external URLs, offline fallbacks and sandboxed HTML handling intact.

On a live dashboard, saving an embedded image, PDF, table or HTML attachment updates just that item. Keep other previews and the reader in place. A refreshed PDF stays on its current page when possible. Switching back to a hidden page picks up edits made while it was away. An offline copy keeps its exported content.

## Inline PDFs

Use the link title `"embed"` to place the figure after its paragraph or list item. Select the link to open the full reader. A single page needs no controls. For a longer PDF, keep **Previous page**, **Page 1 of 2** and **Next page** above the figure. Each document has its own page position.

Live dashboards can read relative project files. Put the PDF in the task’s `attachments/` directory for offline use. A file outside the preview or export limits keeps its link and displays a short explanation.

## Inline LaTeX tables

Use the [Markdown embed convention](../skills/communicate/references/markdown.md#inline-small-tables-link-large-ones) for a table the reader needs to interpret the result. A relative project path works in the live dashboard. Standalone exports carry tables in the task’s `attachments/` directory.

<img width="660" src="assets/dashboard-tex-table.png" alt="CAPM and FF3 estimates with F and p-value grouped under GRS joint test, and mean absolute alpha in a separate column">

Keep the source link in its sentence, including any file chip and freshness state. Place the table after the paragraph or list item. Use the card surface, tabular numerals and the author’s column alignment. Preserve grouped headers, partial rules, math, significance stars and notes. Scroll wide tables inside the card. Keep the source available when conversion fails and flag incomplete previews.

## Inline data tables

Show the sample below its citation when readers need the rows to interpret the text. Use the same card as a LaTeX table. Keep column names and types visible while scrolling. Right-align numeric columns in embedded tables, hover previews and the file reader. Preserve precision and leading zeros. Use muted `null` for missing values and keep empty strings blank.

<img width="660" src="assets/dashboard-data-table.png" alt="Sample CSV with five monthly returns, right-aligned numeric columns and inferred types under each column name">

Load as the card approaches the viewport. Use the file reader’s limits and show the format, sample size, inferred types and any truncation in the footer. The source link stays available on failure. Offline previews use only the attachments already packed in the export.

## File preview in the reader

Selecting a file or following its link loads the preview automatically in Tree and Graph. Keep keyboard focus in place. Show the preview under the actions, with type and size beside **Preview**. In a short reader or below the map, put the figure directly below its filename and keep the file actions within reach underneath. An unavailable file needs only a short explanation.

Center the whole image or the current PDF page. Fit it to the reader width and the space below the controls, keeping its proportions. Keep small raster images at their original size. Recalculate when the pane changes size. Scrolling leaves the figure steady. Short text and tables take their natural height. Long samples scroll inside the preview. A selected or hovered `.tex` file renders as a table through the [inline LaTeX table](#inline-latex-tables) renderer and falls back to its source text.

For a PDF, show page one immediately. Only a document with more than one page gets previous and next buttons. Keep the page in view across unrelated updates. An offline export can display a PDF included as a task attachment. A regular Markdown link to the PDF opens that reader. Use image syntax for raster images or SVG.

## Preview on hover and keyboard focus

On touch screens, hold a file button for half a second for a quick look. Moving or scrolling cancels the hold. A short tap still opens the reader.

After 300 ms on a file, including the selected filename above the graph, show its path and a loading indicator with a status message. Keep the message visible with reduced motion. Online-only files show availability and size without reading content. The offline export keeps navigation and skips live previews.

For CSV, Arrow, Feather, Parquet and Stata, show column names, types and up to five rows by five columns. The file reader’s **Preview** shows up to 50 rows and 24 columns. If the decoder reaches its budget, keep the available schema and explain the limit.

<img width="630" src="assets/dashboard-arrow-hover.png" alt="Fresh monthly returns link with an Arrow preview showing five rows and three typed columns">

Leaving the link, moving focus or pressing Escape cancels the hover. Reuse recent samples without the initial delay after checking the current file. See [preview limits](../skills/task-tree/references/internals.md#dashboard-plan_dashboardpy).

## Maintain the design

Change the [reader](../skills/task-tree/scripts/templates/dashboard-reader.js), [graph](../skills/task-tree/scripts/templates/dashboard-graph.js) and [styles](../skills/task-tree/scripts/templates/dashboard.css) alongside this spec. Use `reproTaskLink`, `reproStepLink` and `proseRecordRef` for inline references. `taskCardButton` and `stepCardButton` own the compact rows, including the header in `stepCardHTML`. Use `readerFileButton` for files and `readerHeadHTML` for detail headers. The [showcase analysis](../superRA/showcase-analysis/02-analysis/task.md#details) exercises builds, checks and long output lists.

Run the [task graph](../skills/task-tree/scripts/tests/test_task_graph_browser.py), [reader](../skills/task-tree/scripts/tests/test_reader_anatomy_browser.py), [chip](../skills/task-tree/scripts/tests/test_reference_chips_browser.py) and [navigation](../skills/task-tree/scripts/tests/test_dag_workspace_browser.py) checks with `uv run --script tests/run_tests.py`. Inspect Tree, a narrow Graph reader and a 390 px phone in both themes. Check Back, keyboard focus, source comments, unavailable data and standalone export.
