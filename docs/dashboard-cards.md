# Dashboard card design

A task describes the research question. A step describes work that produces or checks a result. A file connects the two. **Keep the identity and destination of each record stable as its presentation changes.** Tree and Graph share the same reader.

## Use one name for each thing

| Name | Means |
| --- | --- |
| **Task** | A research question with its method and results |
| **Step** | One command that produces files |
| **Check** | A step that tests files and gives a verdict |
| **Inputs**, **Outputs** | The files a step or task reads and writes |
| **Used by** | The steps that read a file |
| **What this needs** | Everything that leads to a task, step or file |
| **What this affects** | Everything that follows from it. On a stale step, the steps marked affected. |
| **Build** | Make a result fresh again, running earlier steps first |
| **Run check** | Run a check, even one that has passed or was accepted |
| **Accept** | Keep a result with a reason, without running it. The step then reads **accepted**. |
| **External input** | A data file, figure or folder that no step writes. A script or text file the project owns is a **source file**. |

## Choose one of five forms

Use these presets everywhere a record appears. Change shared styles when a preset needs to evolve. Keep navigation, search and filters as controls with the same record labels and markers.

| Context | Form | Visible information | Primary action |
| --- | --- | --- | --- |
| Reading a sentence, a cause or a short cross-reference | Inline chip | Marker, kind, then the link text or record title, with any change or cloud | Open the record |
| Scanning Subtasks, the steps around a file or a file list | Compact card | Task, step and check rows with kind, title and state, or filename and folder | Open the record. Folding a group has its own target. |
| Reading a declaration in Details or Step declarations | Step card | Standard step row, purpose, evidence and file chips grouped by type | Open the step, reveal its command or select a file |
| Following a path on the graph | Task, step or check card, or a file row | Kind with the task's folder or the step's script, title or ID, and state. File rows carry the file name and the step it comes from or goes to. | Select and highlight the record |
| Inspecting a selection | Full reader | Kind, title, ID or path, state, actions, then evidence or preview | Inspect, trace or run an explicit command |

A [preview](#preview-on-hover-and-keyboard-focus) supplements the corresponding control. A tap reaches the full reader directly. Keep Build and other commands separate from navigation.

![A changed script makes the estimates stale. The step lists its inputs and outputs by type.](assets/dashboard-step-card.png)

## Keep the same identity across forms

| Record | Marker | Primary label | Secondary information |
| --- | --- | --- | --- |
| Task | Folder | Task title | Task path, workflow badge and what is not fresh, as in `approved · 1 stale, 4 affected` |
| Step or check | State mark: round for a step, a box for a check | Authored title when available | Stable monospace `name`, state in words |
| File | File type icon in state color | Monospace filename | Folder, change or online-only tag, connected steps where relevant |

**The label and the shape name the kind,** never the fill. Every card starts with **Task**, **Step** or **Check**.

- **Task** — a white header over the steps it holds, with a light border and a larger title. It carries no state color and states its counts in words, such as `3 steps, 2 checks`, or `no steps`. A folded task with several steps looks like a stack.
- **Step** — a white card with a colored left edge.
- **Check** — a smaller rounded card with a colored border. Its button reads **Run check**.

An **inline chip** takes the shape of the card it opens:

| Chip | Shape | Reads |
| --- | --- | --- |
| Task | Light border, folder | `Task:` and the name |
| Step | Colored left edge, round mark | `Step:` and the name |
| Check | Rounded colored border, checkbox | `Check:` and the name |
| File | Code font, file type icon, tint of its own state | The name, then a small state mark unless the file is fresh or a tag already gives the state |

- **Hover and keyboard focus** open its [preview](#preview-on-hover-and-keyboard-focus). **Screen readers** hear the task and the state in words: `Check in 02-analysis · affected`.
- **A long chip wraps** inside its line and keeps the punctuation that follows it. Its box stays open where the line breaks, so the parts read as one chip.
- **Focus** is a ring in the text color. **Selection** is a ring in the accent color.

Mark state the same way in every form. Keep selection and keyboard focus distinct from state. **Give each fact one signal:** the word names the state, and the mark, edge and fill all agree with it.

| Word | Marks | Meaning | What to do |
| --- | --- | --- | --- |
| **fresh** | Filled circle (steps) | The outputs match the current code and data | Nothing |
| **passed** | Ticked box (checks) | The check held on the current files | Nothing |
| **stale** | Half-filled circle or box | This step or check changed itself: its script, inputs, command or outputs. Or its last run did not write an output. | Build, or accept with a reason |
| **affected** | Empty circle or box | Nothing here changed, but an earlier step is not fresh. It may turn out fresh. | Go to the step it names |
| **failed** | Cross, or a crossed box | The script stopped with an error, or the check did not hold | Read **Run log** on its page |
| **accepted** | Dash in a circle or box | Kept with a reason, not run on the current files | Run it if in doubt |

- **Rarer states** keep a word and a mark of their own: **missing** (an output is not here), **never run**, **unverified** (this computer cannot read one of the files) and **running**. A status the dashboard does not recognize reads **unknown**, never fresh, passed or accepted.
- **Fill a card when its state is its own.** Leave an affected card white, because nothing in it changed.
- **The last run time follows the state** on a step's or check's card, in secondary text: `stale · 42.4 s`. A step with no recorded run on this computer shows none, and a running one counts up on the graph.
- **An affected step names its cause** with a link. One with changes of its own as well reads stale.
- **An unverified step gives its reason:** `online-only`, `not on disk` or `unreadable`. A cloud is the one mark for online-only files, whatever the state.
- **A task** counts what is not fresh in its subtree in words, such as `1 stale, 4 affected`. The page header counts the project: `3/3 tasks approved · 1 stale, 4 affected`.
- **A dashed line** means one thing: a link between tasks with no file behind it.

- **Step cards** follow declaration order. A description states the purpose. The separate cause explains the current state. **Command** reveals the logical command. The step reader carries the ID, full resolved command and parameters. Omit empty output groups.
- **File groups** keep Inputs and Outputs separate. Label the types only when the list mixes them. Within each type, keep declaration order and distinguish identical names by folder. Step cards and the step reader’s Outputs show the first three of each type. Keep focused, changed, missing and unavailable files visible beyond that limit. Expanding a group reveals the other rows in place. Give the longer list more room on wide cards and stack the columns on narrow cards.
- **Causes** list this step's own changes apart from those of an earlier step. Show the first four and fold the rest. An output that the last run did not write has the tag `not written`, and the step reader lists the four ways out under the cause.
- **What changed** is a folded section on the page of a step, and of a task for every step inside it. It loads when opened and lists each changed file or step definition once, with the source of both versions and the changed lines. On a task's page, each row names the steps that the change reached, and a second list gives the steps that are not fresh for another reason. Leave the section out when nothing changed.
- **Code this step does not list** follows Outputs in the step reader. Each row is the line to add and the script that loads the file. It is a warning, so it changes neither the state nor its marks.
- **Compact cards** use the shared `.record-card` surface, 1 px border and 8 px radius. Use the same `.record-row` for a single record and a group. The owning task leads in the larger semibold type. Steps follow in body type. Align both status badges, moving them below their titles on narrow screens. Wrap titles and expose full file paths to assistive technology.
- **File actions** use the shared `.reader-btn` preset for both links and buttons. Build the group with `artifactActionRow` and `addArtifactAction`. Keep the buttons together beside the filename, moving the group below it when space runs out.
- **Touch and keyboard** use native buttons, links and disclosures. Keep standalone touch targets at least 40 px tall and inline chips within the line height. Never put a button inside another button.

## Task headings and Contents

The task tree switches files. **Contents** lists the current task’s headings in order, with nested headings indented. The live reader, offline export and documentation site use the same [fold hint](../skills/communicate/references/markdown.md#task-headings-and-folds). On the documentation site, major sections always stay open and the page title replaces Objective in the list. Readers that ignore it show the full text. Existing `<details>` blocks keep their browser controls. Their summaries stay out of Contents.

- **Heading** toggles the text beneath it. **Contents** keeps closed branches in the list, marks them **Folded** and highlights the current heading. Choosing a row, following a link or jumping to a search match, comment or step opens only the folds needed to reach it.
- **Placement** follows the size of the reading pane. With at least two destinations, offer Contents in the sticky toolbar. Below 580 px wide or 360 px tall, use a bottom sheet. At 1,050 × 450 px or larger in Tree, offer pinning beside the text. Start pinned with five or more headings.
- **Tab memory** distinguishes the worktree, task, heading path and occurrence among identical siblings. A fresh session starts from the file’s defaults.

## Trace a task’s steps

**Reproduction** sits after Objective and counts all steps in the task’s subtree. With two to six steps, the graph opens by default. The reader remembers the disclosure for each task and worktree. The graph loads when the open section comes into view.

- **Subtasks** in the task reader follow Results, or the end of the body when there are no Results. A child title opens the full task. The graph itself includes children only when they or their descendants have steps. Each folded node counts the states in that subtree. Select its chevron to expand it.
- **Show in graph** on a step card focuses its node. Select a node for its files and **Show step card** to return to the method. Select an edge to inspect the files it carries. With no selection, Inputs lists files the subtree reads from outside, including scripts. Outputs lists files consumed outside the subtree or left as final products.
- **Enlarge** keeps the same steps, folds and selection. Escape returns to the reader. A narrow pane lays out the same dependencies from top to bottom.
- **Drag** to pan, pinch or Ctrl-scroll to zoom. Ordinary scrolling moves the page. On the focused canvas use arrow keys to pan, plus and minus to zoom, and zero to fit. Tab reaches steps and edges. Enter selects them.

<picture>
  <source media="(max-width: 560px)" srcset="assets/dashboard-task-graph-phone.png">
  <img width="784" src="assets/dashboard-task-graph.png" alt="The model comparison feeds the GRS check and the interactive grid. A second check reads both the grid and the original estimates.">
</picture>

## Read the project graph

On a phone, open the map at full height. Selecting a task, step or file opens its details. A direct step or file link opens the same record. Drag the divider to share the screen between the map and the reader. Closing details keeps the map position, zoom and filters.

The map opens on the selected step or task at 80%, or fitted when all of it fits at 80% or more. **Fit** and **Project overview** fit it on request. Overview also clears the filters and folds the groups.

A selection lights the tasks and steps directly linked to it and fades the rest without moving the map. A folded task stays lit when it holds a lit step.

A sentence above the map counts what it shows: `3 tasks hold the research questions and results. 3 steps run the scripts that produce them. 2 checks test them.` Each card grows to fit its name, state and counts.

Show the selection name and, for a subset, the number of highlighted steps out of those in view. Hover over **Status key** or focus it with the keyboard to see the counts by state. Escape dismisses it. On touch screens, tap the key. **Files** filters the arrows by the file types they carry. It leaves the file lists and steps available.

In **Dependencies**, **What this needs** comes before **What this affects**. Count files once on the disclosure for each list. On the map, show up to five files per side. Use the reader’s type headings on mixed lists. Let each heading and each **Inputs** or **Outputs** card fold independently. Start open on a new selection and keep the folds through refreshes. Reserve space for the open cards so folding leaves the map in place. Flag additional exceptions on **View all**.

Show **Offline copy** once in the shared header of an export, shortened to **Offline** on a narrow screen.

**Steps and checks** on a file page gives the step it is an **Output of**, then the checks, then the steps it is **Used by**. **Checks that read this file** lists every one with its verdict, whatever the filters hide. A check that reads a file may test only part of it. Group the steps under the task that owns them. With more than six steps on a side, lead with the exceptions, fold the rest by task and offer a search. **Task** carries its review or workflow status. **Step** carries its own state. A graph summary counts the steps in a task’s subtree. Approval stays independent of those counts. Describe differences relative to each saved run. Keep exact hashes and run records under **Technical details** or **Run & evidence**.

![An approved task with a stale step. The script changed after the saved run.](assets/dashboard-source-card.png)

## Build, accept and stop

Write every message as a complete sentence, and name steps and files with links. An offline copy has none of these controls.

- **Build does one thing:** it makes the chosen result fresh again, running earlier steps first. Its panel says which steps will run, which may run, and the longest the build should take. If a wrong definition would stop the build, it says so instead, names the definition and grays the button.
  - The time is an estimate from the last runs. A step with no recorded time is named.
  - **More** holds **Only this step** (**Only this task** on a task) and **Run again anyway**.
  - An affected result is never called fresh. When only earlier steps are not fresh, say so and link to them.
- **Run check** always runs the check. The steps before it run only if they are not fresh.
- **Accept** sits beside Build on a stale step. Its panel lists every changed input, output and definition, read from the files when it opens, and needs a written reason. It writes the same record as `superra repro accept`.
  - If a file changes after that, nothing is accepted. The panel lists the changes again and keeps the reason.
  - An affected step has **Go to its cause** instead.
  - A result cannot be accepted after a failed run, or after a run stopped once it had changed an output. The refusal says so.
- **Stop is not a failure.** A stopped step keeps its earlier result when its outputs are untouched, and reads **stale** when they changed.
- **The banner says what happened** when a build ends.
  - **Passed or complete:** only when everything asked for ran or was fresh. Otherwise name the check or step that did not run, and why. A check can pass while an earlier step could not run: say that it passed on the files as they are, and name that step.
  - **Failed:** the step, and the end of its output. When the command itself ended normally, the reason instead, such as an input that changed while the step was running or an output that does not exist. On that step's own page the output is under **Run log**, so the banner is one sentence.
  - **Not complete:** each step that ended without an error but did not write an output, the file, and how many later steps did not run.
  - **Stopped:** each step it stopped, whether its files changed, its state now, and any step that had already failed.
  - **Nothing ran:** why, and the file a step needs when one is not on this computer.
  - **The states change with the message.** Each step shows the newest thing known about it, and a step that has ended never reads **running**, also while another build runs. A step reads **unknown** while its state depends on a changed file that has not been read yet.
  - **The message goes** once a later run starts, a step of the build no longer has the state it had when the build ended, or the reader dismisses it. No time limit applies, and a dismissed message stays away after a reload.
- **The page follows every run,** also one started or stopped in a terminal, and every edit to a file that a step declares.
- **The keyboard follows the build:** to **Stop** while it runs, then to the message. After Accept it goes to the step's name.

## Filter Tree and Graph

Both layouts share one filter bar, shown while a filter is active. It holds a chip per filter, the count of matching tasks and steps, and **Clear**. Facets narrow each other. Values within a facet add up.

| Facet | Matches |
| --- | --- |
| Task status | Tasks with, or without, the chosen workflow states |
| Step state | The word on the step's or check's card. **Needs a rebuild** picks what is stale, missing, failed or never run, and what those affect. Tree keeps the tasks that own a match. |
| Subtree | Tasks inside any **In** root and outside every **Not in** root |
| Dependencies | What the chosen tasks, steps and files need, what they affect, or both. The chip switches between **Needs**, **Affects** and **Both**. |

- **Counts predict the click.** Count each value under the other active facets. Keep a value with no matches in the list, dimmed.
- **The picker** lists facets and quick filters when empty, and matching states, tasks, steps and files once the reader types.
- **The row menu** opens on right-click, `⋯`, Shift+F10 or a half-second press, which moving or scrolling cancels. Touch opens it as a bottom sheet.
- **The address** holds the layout, selection, filters and open record, so a copied link restores them. Back retraces records and keeps the current layout. Switching layouts keeps the passage being read in view.

## File icons

Use the same six icons from `REPRO_FILE_TYPES` in cards, prose, filters, attachments and the graph. A table grid identifies data, a landscape identifies figures, lines identify text and angle brackets identify code. Reserve the branching tree for directories, because the folder marks a task, and the folded page for other files. Check that the icons remain distinct in monochrome at inline size.

File chips use the same freshness colors for the icon and a light background tint. Green means fresh, amber means stale, red means failed and purple means unverified. A file whose step is only affected keeps the amber icon on a plain background. The small state mark carries the same facts without color. An output reads its step's state, so the output of an unverified step reads unverified even when the file itself matches its record. Use **missing** for a file known to be absent. Use **no saved run** when the file exists but its source step has no saved result. A file no step writes stays neutral until it changes. Spell out the state on hover or focus. Align the label with the surrounding text baseline within 1 px.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/dashboard-file-icons-dark.png">
  <img width="640" src="assets/dashboard-file-icons.png" alt="Six file types side by side in compact cards and inline links">
</picture>

Online-only files have a cloud beside their name or size. Availability is independent of freshness.

<img width="365" src="assets/dashboard-cloud-file.png" alt="Online-only data file with its size and directory">

<img width="560" src="site/02-dashboard/attachments/status-key.webp" alt="Status key: each word with its marks, its meaning and what to do">

## Author once in Markdown

The [step contract](../skills/task-tree/references/task-file-contract.md#reproduction-section) defines the YAML source. Keep `name` stable for links and builds. Give a step a short verb-led `title` and use `description` for what the reader learns from it. Existing steps without either field keep their ID. A Details card sits where its `repro` fence appeared. **Step declarations** groups cards from a legacy Reproduction section. Use **View declaration** in the step reader for the original YAML. Keep source available when comments, errors or missing graph data require it.

| Intent | Markdown in a task | Dashboard |
| --- | --- | --- |
| Cite a step | `[Check the estimates](#step-check-estimates)` | Step chip with the author’s words |
| Cite a declared file | `[monthly estimates](../../out/estimates.csv)` | File chip with the author’s words |
| Show a figure in the text | `![Monthly estimates](attachments/estimates.png)` | Inline image that opens its file page when clicked |
| Show a PDF inline | `[Monthly estimates](attachments/estimates.pdf "embed")` | Keep the source link and show one page at a time below the paragraph |
| Read a PDF | `[Monthly estimates](attachments/estimates.pdf)` | Open the document in the reader with controls for multiple pages |
| Show an interactive figure | `[Explore returns](attachments/returns.html "embed")` | Source link and a sandboxed view |
| Show a LaTeX table | `[Joint test](attachments/models.tex "embed")` | Source link followed by the rendered table |
| Inspect data inline | `[Monthly returns](../data/returns.csv "embed")` | Source link followed by a scrollable sample |
| Cite a section | `[Sampling rules](attachments/notes.md#sampling-rules)` | Open the attachment at the heading |
| Cite a specific line | `[estimator](../../Code/model.jl#L42)` | Jump to the line in the source preview |

Resolve relative file links from the document’s directory. Match a declared path or an unambiguous resolved path. Open ordinary project files and attachments in the reader. Keep heading and line references in the URL. Reserve the local application for explicit **Open** actions. A modified click follows the link destination. Keep external URLs and sandboxed HTML handling intact. In an export, a link to a declared file opens its record, and a link to any other file it does not hold stays as plain text.

On a live dashboard, saving an embedded image, PDF, table or HTML attachment updates just that item. Keep other previews and the reader in place. A refreshed PDF stays on its current page when possible. Switching back to a hidden page picks up edits made while it was away. An offline copy keeps its exported content.

**A figure leads to its source.** Clicking an embedded image, PDF or table opens its file page. The page of a declared file, and its preview as an attachment, offer **What this needs** and **What this affects**.

## Inline PDFs

A single page needs no controls. For a longer PDF, keep **Previous page**, **Page 1 of 2** and **Next page** above the figure. Each document has its own page position.

Live dashboards can read relative project files. Put the PDF in the task’s `attachments/` directory for offline use. A file outside the preview or export limits keeps its link and displays a short explanation.

## Inline LaTeX tables

[When to embed a table](../skills/communicate/references/markdown.md#inline-small-tables-link-large-ones) is an authoring choice.

<img width="660" src="assets/dashboard-tex-table.png" alt="CAPM and FF3 estimates with F and p-value grouped under GRS joint test, and mean absolute alpha in a separate column">

Keep the source link in its sentence, including any file chip and freshness state. Place the table after the paragraph or list item. Use the card surface, tabular numerals and the author’s column alignment. Preserve grouped headers, partial rules, math, significance stars and notes. Scroll wide tables inside the card. Keep the source available when conversion fails and flag incomplete previews.

## Inline data tables

Use the same card as a LaTeX table. Keep column names and types visible while scrolling. Right-align numeric columns in embedded tables, hover previews and the file reader. Preserve precision and leading zeros. Use muted `null` for missing values and keep empty strings blank.

<img width="660" src="assets/dashboard-data-table.png" alt="Sample CSV with five monthly returns, right-aligned numeric columns and inferred types under each column name">

Load as the card approaches the viewport. Use the file reader’s limits and show the format, sample size, inferred types and any truncation in the footer. The source link stays available on failure. Offline previews use only the attachments already packed in the export.

## File preview in the reader

Selecting a file or following its link loads the preview automatically in Tree and Graph. Keep keyboard focus in place. Show the preview under the actions, with type and size beside **Preview**. In a short reader or below the map, put the figure directly below its filename and keep the file actions within reach underneath. An unavailable file needs only a short explanation.

Center the whole image or the current PDF page. Fit it to the reader width and the space below the controls, keeping its proportions. Keep small raster images at their original size. Recalculate when the pane changes size. Scrolling leaves the figure steady. Short text and tables take their natural height. Long samples scroll inside the preview. A selected or hovered `.tex` file renders as a table through the [inline LaTeX table](#inline-latex-tables) renderer and falls back to its source text.

For a PDF, show page one immediately. Only a document with more than one page gets previous and next buttons. Keep the page in view across unrelated updates. An offline export can display a PDF included as a task attachment.

## Preview on hover and keyboard focus

A file, task, step or equation opens the same quick look after 300 ms of hover or keyboard focus. On touch screens, hold a chip, compact card or graph box for half a second. Moving or scrolling cancels the hold. A click or short tap still opens the reader, or jumps to the equation, at once.

- **One preview at a time.** Nothing inside it can be clicked. Leaving, moving focus, scrolling or pressing Escape closes it. In the enlarged graph, the first Escape closes the preview and the next closes the graph.
- **None where it would repeat the page:** the sidebar, breadcrumb, search and filter lists, and a full step card.

### A task or step

| Record | The preview shows |
| --- | --- |
| Task | Title, path, status, steps counted by state, then about four lines each of Objective and Results. Figures, tables and code stay out. |
| Step or check | Title, name, owning task, purpose and state, the reason when it is not fresh, then up to three inputs and outputs of each type |

- **Graph boxes.** A task box opens its preview from the title, a step box from anywhere on it. The preview stands beside the box when it is too tall to fit above or below.
- **One signal.** The control under the preview has no browser tooltip.
- **On a touch screen,** a held card longer than its room scrolls.
- **Cost.** A step preview uses what the page has loaded. A task preview fetches that task's text when it opens. An offline export previews every task and step it contains.

### A file

After 300 ms on a file, including the selected filename above the graph, show its path and a loading indicator with a status message. Keep the message visible with reduced motion. Online-only files show availability and size without reading content. The offline export keeps navigation and skips live previews.

For CSV, Arrow, Feather, Parquet and Stata, show column names, types and up to five rows by five columns. The file reader’s **Preview** shows up to 50 rows and 24 columns. If the decoder reaches its budget, keep the available schema and explain the limit.

<img width="630" src="assets/dashboard-arrow-hover.png" alt="Fresh monthly returns link with an Arrow preview showing five rows and three typed columns">

Reuse recent samples without the initial delay after checking the current file. The byte and time limits are constants in [`_data_preview.py`](../skills/task-tree/scripts/_data_preview.py).

### An equation

Mentions such as (3) or equation (3) link to the [tagged equation](../skills/communicate/references/markdown.md#math-renders-through-katex) of the same task, attachment or Markdown file. The card shows the equation without a heading; one from another task is headed by that task's title. The card also works in the offline export. A mention stays plain text when no equation or more than one carries the number, when the text places it on another page, and after "column".

## Maintain the design

Architecture and invariants are in the [dashboard internals](../skills/task-tree/references/dashboard-internals.md). Change the [reader](../skills/task-tree/scripts/templates/dashboard-reader.js), [graph](../skills/task-tree/scripts/templates/dashboard-graph.js) and [styles](../skills/task-tree/scripts/templates/dashboard.css) alongside this spec. Use `reproTaskLink`, `reproStepLink` and `proseRecordRef` for inline references. `taskCardButton` and `stepCardButton` own the compact rows, including the header in `stepCardHTML`. Use `readerFileButton` for files and `readerHeadHTML` for detail headers. `taskBriefHTML` and `stepBriefHTML` fill the preview, and `recordChanges` writes **What changed**. The [showcase analysis](../superRA/showcase-analysis/02-analysis/task.md#details) exercises builds, checks and long output lists.

Run the [build, accept and stop](../skills/task-tree/scripts/tests/test_build_accept_stop_browser.py), [task graph](../skills/task-tree/scripts/tests/test_task_graph_browser.py), [reader](../skills/task-tree/scripts/tests/test_reader_anatomy_browser.py), [chip](../skills/task-tree/scripts/tests/test_reference_chips_browser.py), [task and step preview](../skills/task-tree/scripts/tests/test_record_previews_browser.py), [equation](../skills/task-tree/scripts/tests/test_equation_references.py) and [navigation](../skills/task-tree/scripts/tests/test_dag_workspace_browser.py) checks with `uv run --script tests/run_tests.py`. Inspect Tree, a narrow Graph reader and a 390 px phone in both themes. Check Back, keyboard focus, source comments, unavailable data and standalone export.
