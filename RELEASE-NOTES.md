# superRA Release Notes

## [Unreleased]

## [0.7.0] - 2026-12-30

The dashboard is easier to read and to act on: one word per state, and buttons that say what they will do and what they did. Agents see your dashboard comments by themselves, and an approved task says who checked it. The documentation now starts with a Quickstart that brings in a project you already have and shows the dashboard along the way.

**Upgrade all coauthors together.** Task files can now contain entries that older versions do not handle:

- **`repro` fences in `## Details`:** older versions silently leave these steps, builds and checks alike, out of the graph.
- **The step keys `title`, `description`, `ignored_deps` and `may_skip`:** older versions reject them as unknown.
- **`approved_by`:** older versions can read the file but do not keep the record right. Rewriting a file drops it, and changing a status can leave the earlier name in place.

### Added

- **Navigate a long task with [Contents](docs/site/09-reference/01-controls-and-marks/task.md#a-tasks-page).** Select a heading in the text to fold it, or in Contents to jump to it. The dashboard and offline export remember your choices in the tab. Authors can [start a subsection folded](skills/communicate/references/markdown.md#task-headings-and-folds) while keeping the full text readable in other Markdown readers. A documentation site built with `--doc-mode` has both too, and its major sections always stay open.
- **Equation numbers are links with a preview.** When a task numbers an equation with `\tag{3}`, the dashboard and the offline export link every (3) or equation (3) in that task to it. Hold the mouse over the number to see the equation, or click it to go there. Existing tasks need no change. Agents now follow [one way of numbering and citing equations](skills/communicate/references/markdown.md#math-renders-through-katex), which includes a link form for an equation in another task.
- **Resume a literature review and check each claim.** The [literature-review skill](docs/site/05-domain-skills/05-literature-review/task.md) screens papers against your inclusion rule and compares their findings. It keeps the search log and synthesis in the task, with quotes and page numbers in Zotero notes or local Markdown files.
- **Agents can save to Zotero, not only read it.** The [Zotero skill](docs/site/06-utility-skills/07-zotero-paper-reader/task.md) adds papers by DOI, arXiv ID, ISBN or BibTeX, attaches PDFs, writes notes, and changes tags and collections. It also searches the text of the papers in one collection and lists a paper's citations and references. Saving needs Zotero 10 and your one-time permission. It never deletes, and it reports likely duplicates instead of saving them.
- **Read the method and its executable steps together.** In `## Details`, place [one `repro` fence per build or check](skills/task-tree/references/task-file-contract.md#reproduction-section). The dashboard maps the task’s steps in place, even when expanded. Existing `## Reproduction` sections still work and can coexist with fences. Move each step once, preserving its name and definition to keep links and freshness intact.
- **Reproduction cards** show each step’s command, state, inputs and outputs. Select a file card or a Markdown link to a declared file to see the steps around it. The [card design spec](docs/dashboard-cards.md) covers each display.
- **Steps accept optional `title` and `description` fields.** Keep `name` as the stable ID.
- **A normal dashboard launch automatically tries Tailscale Serve.** The local URL stays available. With verified HTTPS, the host owner's Tailscale account can [pair a browser](docs/site/09-reference/05-phone/task.md) using a private, single-use link valid for five minutes. A launch from a terminal prints the link, and an agent requests it with `dashboard --link`. That browser can read files, comment and run builds across enabled worktrees for seven days. Use `dashboard --local` to keep the server local or `dashboard revoke all` to cancel access.
- **Set dashboard and reproduction defaults across projects** in `~/.config/superra/config.yaml`. [Project settings](docs/site/09-reference/06-settings/task.md) take precedence, so a project can enable automatic serving even when your default is `off`.
- **Embed a PDF in task text** with the Markdown link title `"embed"`, as in `[Monthly estimates](attachments/estimates.pdf "embed")`. The dashboard keeps the source link and shows one page below the paragraph, with page controls only for a multi-page document. See [Inline PDFs](docs/dashboard-cards.md#inline-pdfs).
- **Embedded files refresh in place.** Saving an embedded figure, PDF, table or HTML attachment updates that item on the open page. Other embeds, the scroll position and the current PDF page stay put.
- **Accept a result from the dashboard.** **Accept** sits beside **Build** on a stale step, lists every file that changed and asks for a reason. It writes the same record as `superra repro accept`. An affected step links to its cause instead.
- **superRA warns about code that a step loads and does not list,** since a later change to that file would go unnoticed. It reads Python imports, R `source`, Stata `do`, `run` and `include`, and shell `source`. The step's page, `superra task check` and the agent's feedback after an edit name the file and the line to add. List the file under `deps`, or under the new key `ignored_deps` if it cannot change the result. The warning changes no state.
- **Tasks and steps have a quick look, as files do.** Hold the mouse over one in a text, a list or the graph, reach it with the keyboard, or touch and hold it in a list or the graph. A task shows its status, its steps by state and the start of its Objective and Results. A step shows its purpose, state, reason, inputs and outputs. Offline exports have the same [previews](docs/dashboard-cards.md#preview-on-hover-and-keyboard-focus). In the graph, this replaces the separate card on a step that is not fresh.
- **See what changed on the page of a step or task.** The folded section **What changed** lists each file that differs from the last run, with its changed lines and, for a task, the steps it reached. It replaces **Show details** on the graph's card.
- **A figure leads to its source.** Clicking a figure or table in a task opens its page, with what it needs one click away.
- **The agent sees dashboard comments by itself.** It receives each open comment with your next message, once per session, whichever worktree it works in, and again after an edit, in Claude Code and Codex. You no longer have to tell it to look.
- **Approve a task on the dashboard.** **✓ Approve** on the page of an implemented task asks once and names results that are not fresh; **Undo approval** takes it back. An open `[BLOCKING]` finding prevents it, there and with `superra task update` or `superra task status cascade`. The agent hears of it with your next message and commits the changed file.
- **An approved task says who checked it:** the researcher, a separate reviewer or the agent only. The task file keeps it as `approved_by`, and `superra task update` and `superra task status cascade` set it with `--approved-by`. Tasks approved earlier show no note.

### Changed

- **The documentation follows one project from start to finish.** The [Quickstart](docs/site/01-quickstart/task.md) begins with onboarding, goes through planning, doing and integrating the work, and introduces the dashboard where you need it. Two pages are for daily use: [the dashboard on one page](docs/site/02-dashboard/task.md) and [reproduction, from raw data to results](docs/site/03-reproduction/task.md). A [reference](docs/site/09-reference/task.md) covers every control, the exact rules for Build, Accept and Stop, adding a Stata, R, Python or Julia script, sharing with a coauthor, phones and settings. The other pages have new numbers, so old bookmarks such as `#/03-utility-skills/01-task-tree` no longer open.
- **Stopping a build no longer marks its steps failed.** A stopped step keeps its earlier result when its outputs are untouched, and reads `stale` when they changed. A result left by a stop that changed an output cannot be accepted.
- **A step reads `stale` when its last run did not write one of its outputs.** Until now the old file passed as `fresh`. Later steps do not run on it. [Four ways out](docs/site/09-reference/02-build-accept-stop/task.md): correct the script, take the file off `outs`, accept the result with a reason, or add `may_skip: true` to that output for a program such as `latexmk` that skips an unchanged file. The rule applies from each step's next run, so the upgrade itself changes no state.
- **Run check always runs the check,** also when it has passed or was accepted. `superra repro build <task>#<check>` does the same.
- **Build says what it will do and what it did.**
  - Its panel lists the steps that will run, those that may run, and the longest it should take, going by the last runs. **Only this step** and **Run again anyway** are under **More**.
  - If a wrong definition would stop the build, its panel names the definition before you start.
  - After a failure it names the step and shows the end of its output, or names the input that was edited while the step was running or the output that does not exist. A build that ran nothing says so and names the file it needs.
  - With **Only this step** or `--only`, and after a check that passed while an earlier step could not run, it names the earlier steps that are still not fresh. `superra repro build --dry-run` does the same.
  - A stopped or failed run no longer replaces the recorded run time.
- **Switch worktrees from a phone.** The header names the worktree you are in; tap it to choose another. The list no longer changes while you are choosing, and a page on a removed worktree still offers the others.
- **The dashboard server stays up for 12 hours** after the last tab closes, instead of five minutes, and always while a build runs. An open page also follows builds started or stopped in a terminal, and shows within a few seconds that a script, input or output of a step was edited, wherever the file is. Edits to tasks, comments and attachments show as soon even when macOS does not report them. The first launch after an update replaces the server left from the older version when the new one would run with the same options and remote access. Otherwise it leaves that server running and says how to update it.
- **Agents read Zotero PDFs directly.** Mistral conversion is now only for scans and layouts that cannot be read, and the converted file is attached to the Zotero item for reuse.
- **The Zotero script needs Python 3.11 or later**, because pyzotero 1.18 does.
- **The dashboard reader is easier to scan.**
  - **Subtasks** follows Results.
  - Selecting a file loads its preview without a click on **Preview**. Hover, keyboard focus or a half-second touch hold gives a quick look.
  - Mixed file lists group files by type. A changed file names the affected file and saved run when known.
  - The Status key opens on hover or focus.
  - On phones, Graph opens with the map filling the screen.
  - Build progress and results show in Tree and Graph alike. A lost status check retries without starting a second build.
  - Task and step references use the same [cards](docs/dashboard-cards.md) everywhere: a task shows its review status and its steps show their state.
- **The dashboard and `superra repro status` use one word per state.** The [Status key](docs/dashboard-cards.md#keep-the-same-identity-across-forms) lists them.
  - **stale** means the step itself changed. **affected** means only an earlier step did, and the step names it. Both read `stale` before.
  - A check gives a verdict: **passed**, **failed**, **stale**, **affected** or **accepted**. An accepted result no longer reads `fresh`.
  - **fresh** is the one word for a result that still matches its code and data. The dashboard and the commands also said "current" and "up to date" before. The filter group **Up to date** is now **No rebuild needed**.
  - `superra repro status --json` keeps its states, and saved filter links keep working.
  - Tasks, steps and checks differ in shape and label on the map, in lists and in the text. Names wrap instead of being cut off.
  - Each task and the page header count what is not fresh, as in `3/3 tasks approved · 1 stale, 4 affected`.
  - A file page lists every check that reads the file, with its verdict. An output of an `unverified` step reads `unverified`, not `fresh`.
  - `superra task read`, `superra task frontier` and `superra repro explain` print the same words.
  - **What this needs** and **What this affects** replace **Filter to dependencies** and **Explore downstream**.
- **Large task trees cost less.** On a generated 1,000-task project, the check after a `task.md` edit takes about a quarter of the CPU time it did, and `superra task check` about half. Comparing a wildcard input only with the outputs near its folder then cut the first from 2.2 to 0.4 s, the second from 1.5 to 0.7 s, and `superra repro status .` from 4.4 to 1.1 s.
- **`superra` is the only way to run the task commands.** `superra` commands and their options are unchanged.
  - `task_read.py`, `task_query.py` and the other `task_*.py` command scripts, `plan_migrate.py` and `wrapper_resolver.py` no longer run on their own; each stops with an error naming the replacement. If a project script calls one, call `superra task …` or `superra wrapper …` instead, with `--root` in place of `--plan-root`.
  - `plan_dashboard.py` still runs directly, and its `generate` command and `superra repro` still accept `--plan-root`.
  - Python code that imports these modules needs the new names: `walk_tree`, `validate_tree`, `autodetect_task_root` and `resolve_task_root_arg` replace the ones with `plan`.

### Fixed

- **Sibling tasks are listed in one order.** The dashboard sidebar could change order after the reproduction graph loaded, and `superra task tree --json` could disagree with `superra task tree`. All now follow `depends_on`, then folder name. A file that one task reads from another no longer moves either task.
- **The dashboard snapshot workflow works outside the superRA repository.** `superra dashboard artifact setup` now installs a GitHub workflow that runs the project's own `superRA/superra`. Run the setup command again to replace an older copy.
- **`superra dashboard --root X export` exports X.** A `--root` before `export` or `stop` was ignored, and the command used the tree it found itself.
- **A page follows the worktree you switched to.** New tasks, edited files and builds from a terminal did not show there until you reloaded the page.
- **A comment on a list, a table or a formula keeps its place.** `superra task read` could show it as orphaned although nobody had edited the text. Comments saved earlier keep the old anchor. The page also keeps a comment beside its paragraph when text is added above it.
- **Subtasks no longer vanish from the dashboard sidebar.** Saving a parent task closed its open branches while their arrows still read as open, so the task you were reading could disappear. Branches now stay as you left them, and tasks hidden by a filter stay hidden.
- **The sidebar stays on the task you are reading.** Tasks, attachments and edits above its row no longer push the row out of view. Opening a task, clearing a filter or showing the sidebar again brings the row back, with the tasks around it. If you scroll elsewhere in the sidebar, an update leaves you there.
- **A task saved together with its parent shows its new title and status at once.** The sidebar and the task's page could keep the old ones until the next save.
- **The page of the project's top task shows its title.** It was headed "root", or kept an old title after a change.
- **The page stays where you are reading.** Pictures, tables and PDFs that load after a jump or after an agent's edit no longer push the text away.
- **Saving a task no longer resets its graph:** the selected step, the zoom, the open groups and the enlarged view stay.
- **A task's graph no longer loses a press or keyboard focus.** A click or key pressed while the dashboard refreshed its data was dropped, and a redraw took focus off the fold buttons.
- **A shared dashboard file no longer reveals where the project sits on your computer.** An export carried the project's full path in the page, its links and its step logs. Paths now start at the project folder, a declared input kept elsewhere appears as declared, and any other path is cut to its file name, in text and Office attachments too. See [what an export holds](docs/site/09-reference/04-share/task.md#before-you-send-it). Exports you have already sent keep their paths; export again to replace them.
- **An exported dashboard drops the controls that need your computer.** The **VS Code** button is gone, **Open file** appears only when the export links to a repository, embedded attachments offer **Download** instead of an **Open** that browsers block, and a link to a file outside the export is plain text.
- **An export says when it left an image out.** An image over the export's size limits showed as a broken picture.
- **An edit to a parent task survives a status update.** The hook could overwrite text saved in a parent `task.md` while it was recomputing that parent's status.
- **A `task.md` that is not valid UTF-8 no longer crashes the hook.** The other files in the same call are still checked.
- **On Linux, a new task appears in an open dashboard at once.** The page could miss a `task.md` written right after its folder, until another file changed.

### Removed

- **Support for the `skills/task-system` folder name.** The `superRA/superra` wrapper and the task hook now find only `skills/task-tree`. Projects need no change; update the plugin if it still has the old folder.
- **The `handoff-doc` skill,** which only redirected. Use `superRA:task-tree` for the task-file contract and `superRA:communicate` for writing.
- **`GEMINI.md`,** which pointed to a file that no longer exists. superRA is tested in Claude Code and Codex.
- **The `result-protection` skill is now part of `reproducibility`.** Its gates are in [protect-and-completion.md](skills/reproducibility/references/protect-and-completion.md#protect) and its drift-test standards in [drift-test-quality.md](skills/reproducibility/references/drift-test-quality.md). Ask for `superRA:reproducibility` where you named the old skill.

## [0.6.0] - 2026-12-02

### Added

- **A step can depend on a glob, such as `data/raw/*.csv`.** The step reads only the files the glob matches, so a new `.DS_Store`, LaTeX `.aux`, or log file in the folder no longer makes it stale. `*` stays inside one folder, `**` spans folders (`out/**/*.parquet`), and no wildcard matches a hidden file. A step that writes a matching file feeds the step that reads the glob, and the edit reminder fires only for matching files. `task check` now warns when a step depends on a whole folder and suggests a glob; a folder that another step writes as its output is exempt. Changing a folder dep to a glob makes its step stale once. A dep containing `[` is now read as a glob: write a literal `[` in a dep as `[[]`.
- **Explore a file from the dashboard.** Select a task or step to see its inputs and outputs beside it. Choose a file to highlight its connections on the project map and see its writers and readers in the reading pane. Widely used files group readers by task and let you search the full list. New file selections show both directions. Existing links preserve their saved direction. A separate control expands a task in place. Selected details stay in the reading pane while you move around the graph.
- **The dashboard traces a task's or step's dependencies.** Selecting a task or step in the Graph fades everything outside its upstream and downstream, and the step count and **Status key** above the graph cover only that set, for example `Dependencies of Merge: 14 of 120 steps · ◐3 ○1 ✕1`. A step follows the files it reads and writes; a task also follows `depends_on`. **Filter to dependencies** turns the set into a filter chip; several anchors union, each Upstream, Downstream, or Both.
- **Preview a data table in the dashboard.** A file's page shows up to 50 rows and 24 columns of a CSV, Parquet, Arrow IPC, Feather V2, or Stata file in a table that scrolls both ways and keeps its header in view, with each column's type under its name. Binary formats give their schema types; CSV types are inferred from the shown rows, and values such as `0040` stay as written. A separate process reads the file under time and memory limits, so a large or compressed file cannot stall the dashboard, and a preview that reaches a limit keeps the columns and rows it read. Parquet, Arrow, and Feather previews use PyArrow and Stata previews pyreadstat, installed through `uv` from locked versions on first use.
- **Regenerated figures keep their bytes, so a rerun that changes nothing visible no longer cascades.** `superra repro build` now cleans each step's declared PDF outputs before recording them, removing the creation dates, producer names, and document IDs that made every saved figure differ. Fonts, links, and descriptive metadata such as Title stay. A `normalize` key under `reproduction:` in `superRA/config.yaml` maps other file globs to a project cleaner command, or turns cleaning off (`"*.pdf": off`). `superra repro normalize <targets-or-files>` cleans figures regenerated by running a script directly; a step whose content is unchanged returns to `fresh`. Changing a cleaner marks stale the steps whose outputs it applies to. Steps also run with a fixed `SOURCE_DATE_EPOCH`, which matplotlib and pdfTeX honor. The PDF cleaner runs through `uv`; without it the build warns and leaves the files as written. Running `normalize` on outputs built before the upgrade changes their bytes once: build or accept the steps it marks stale.

### Changed

- **Proofread is a distinct manuscript editing mode.** Ask for a proofread to fix errors and update stale numbers while keeping approximations that still hold. Ask for a polish to improve readability, a draft for new prose, or a review for findings. You decide what the paper claims and how strongly it says it. The skill loads for `.tex` by default and for publication-quality writing in other formats. [Academic writing guide](docs/site/05-domain-skills/03-academic-writing/task.md)
- **Bundled scripts install locked package versions.** Each script that needs packages ships a lock with hashes, so `uv run --script` installs the versions the maintainers tested, whatever the package index serves that day. A fixed cutoff date in each script keeps a user-level `exclude-newer` from rewriting the lock. The same lock rule covers development scripts that install dependencies.
- **Tasks, steps, and files read the same in the dashboard's Tree and Graph layouts.** One reader shows every record in both, with Back, **Connections** (the sibling tasks a task depends on or feeds, with the files between them), and a **Subtasks** list, which replace the `depends:` pill and the grid of child cards. Every task, step, and file the reader names opens its record, and Back retraces the path. Switching layout keeps the record and the reading position, and older links still open the layout they name.
- **The dashboard says why a step is not fresh in linked sentences.** The step reader, the task's step table, and the explain hover card list every cause, such as "`data/panel.parquet` changed since this step last ran" or "Stale because upstream step `build-panel` is stale", and each file and step named opens its record. A step's changed inputs and outputs are tagged, and an `unverified` step says whether its file is online-only, not on disk, or unreadable. A file's page has a **Freshness** section: whether the file changed since each reader last ran, its writer's state and causes, and a Build menu for each step that is not fresh. The CLI's reason strings are unchanged.
- **Every step, file, and task the dashboard names shows its kind and state.** Each renders as a chip that opens its record: a step leads with its state glyph, a file with its type shape coloured by its state, a task with a bar in its status colour. A file's state says whether a build would redo it: an output takes its writer's state only when a build would rewrite it, so the output of an `unverified` step that still matches its record reads `fresh`. Step links in task text render the same way; commands keep button styling.
- **The task, step, and file pages share one layout, and a file's content loads on request.** Each page opens with a kind label, the title, the path, and the record's state, then one row of actions in one button style, and its sections share one heading style. A file's page holds a preview slot under the actions that loads text, an image, a PDF page, or table rows only when you click **Preview**, so opening the page reads nothing from the file. Freshness names the writer and each reader once, replacing the separate Written by and Read by lists. In the narrow Graph reader the step table stacks, so names and paths no longer break mid-word.
- **A filter bar replaces the dashboard's Filter dialog.** Each active filter is a chip under the header, shared by Tree and Graph: task status (`is` or `is not`), step state, `In` and `Not in` subtrees, and dependency anchors. A step matches the state its Graph card shows, so a step stale only through its producer matches `stale`. The two subtree lists combine, so "under A but not A/b" is one filter. **+ Filter** searches facets, values, tasks, and steps in one box, and each value in an editor shows its count under the other active filters. Every Tree row opens a filter menu by right-click, its `⋯` button, Shift+F10, or long-press on touch, where it opens as a bottom sheet. Filter URLs saved under the dialog still load.
- **`superra repro` hashes new and changed files on several threads.** A file not yet in the hash cache was read on one thread at about 2 GB/s, slower than an internal SSD delivers, so the first `status` in a checkout, and a `status` or `accept` after a large rebuild, waited on one core. Those files are now hashed on up to eight threads, one per core: over eight 1 GB files already in memory, a first `status` fell from 3.9 seconds to 0.6. A first read from disk gains less, since the drive then sets the pace. Hashes and records are unchanged. Set `SUPERRA_HASH_THREADS=1` to hash on one thread, for example on a spinning or network drive.
- **A build no longer stops when one step needs a file that is not on this machine.** `superra repro build` ran nothing when any step it had to run read an online-only or absent file, including stale steps that never touched that file. Such a step is now `blocked`: the build lists its files and their sizes first, leaves the step as it is, runs the other steps on its existing outputs, and exits 1. A step built on a blocked producer's outputs reads `stale` through that producer while the producer is itself `stale`, `missing`, or `failed`. A blocked step whose last run failed still skips the steps below it. The dashboard's Build menu counts blocked steps in its estimate.
- **Reproduction records live inside `superRA/`.** A new project keeps its lock at `superRA/.repro/lock.json`, its acceptance records under `superRA/.repro/acceptance/`, and each machine's hash cache, logs, and hook state in `superRA/.repro/local/`, which ignores itself in git. superRA no longer adds files or a `.gitignore` line at the project root. An existing project keeps working unchanged with `repro-lock.json`, `repro-acceptance/`, and `.superra-repro/` at its root. `superra repro migrate` moves all three (`--dry-run` lists the moves) and stales no step. Migrate once every coauthor has this release: an older superRA finds no records in `superRA/.repro/`.
- **New task-level cycles are refused.** A loop at a task boundary, over `depends_on` and file edges together, makes the graph very hard to trace even though builds run. `task dep add`, `move`, `create`, and `update` now refuse an edit that creates one or pulls another task into one, and a new `guard-task-cycles` hook denies the same edit made directly to a `task.md`. An existing cycle reads as a `task check` warning and blocks nothing, builds included. A `depends_on` against the file flow is one of these loops, so its former warning is gone.

### Removed

- **The `guard-foreign-checkout` hook is gone.** It asked before an agent edited a `task.md` or wrote git history in another checkout, but missed code edits and most shell writes, and confining a session to its directory is the agent runtime's job. Codex: if you trusted the superRA bundle through `/hooks`, you may need to trust it again.

### Fixed

- **The dashboard's reproduction graph no longer waits on hashing.** The status request re-hashed every changed file before it answered, so the graph could take minutes to appear while a build rewrote large outputs. It now answers within about a second with the last known states and a "Checking changed files…" note, then updates when the check ends. While a build rewrites files, one check runs at a time, so a changed file is read once rather than by several overlapping checks. A status computation also reads the acceptance records once, not once per step, and the graph and status are sent compressed.
- **Switching worktrees closes the previous worktree's live updates.** The dashboard left the old event stream open after a switch, so the previous worktree's summary and reload events kept reaching the page, and its watcher kept running.
- **The dashboard loads each payload once.** Opening a page started the worktree's watcher, which told the page to reload, so a single tab fetched the sidebar, graph, and status twice and redrew the graph. The watcher now asks a newly opened page to reload only when the task tree changed while nothing watched it, and a page whose connection drops, as when the server restarts, reloads when it reconnects. The worktree list runs `git` once per worktree instead of twice.
- **The reproduction hash cache no longer grows without bound.** The hash cache kept an entry for every file ever hashed, so a project that deletes and regenerates outputs carried them all; one cache reached 32 MB, 98% of it for deleted files, and every `status` loaded it. Saving the cache now drops entries whose file is gone, keeps what another process saved in the meantime, and replaces the file in one step, so a reader never meets half of it. Two saves at the same moment take turns, so neither loses the other's new hashes.
- **`repro accept` no longer re-reads every file from disk.** It hashed each selected step's declared files four to six times, so accepting many steps over large data took minutes and printed nothing until the end. `accept` now reuses the hash cache `status` keeps: a file whose size and modification time are unchanged costs one `stat`, and a call that hashes for more than 10 seconds reports its progress on stderr. `build` reuses the cache the same way when it records a step. An online-only file is accepted when this machine already holds its hash.
- **A refused build names the process holding the build lock.** A second `build` or `accept` refused with "another reproduction build or acceptance mutation is running" and nothing more, so a forgotten background build looked like a stale lock. The message now names the holding process.
- **`repro build --dry-run` no longer reports a false `dependency cycle`.** A dry run gave up on a step named before its producer in a chain of steps.
- **`task move` re-points hard-coded task paths.** A move rewrites `superRA/<task-path>` literals in `## Reproduction` declarations, in other task-tree Markdown, and in tracked source files such as `Code/`, so steps and scripts stop naming a directory that no longer exists. Logs, JSON, data files, and the lock keep the path they recorded, and paths into other projects are left alone. The move lists the project files and the steps it changed.
- **Dashboard file links with `..` open again.** On the dashboard's own machine, clicking a task-body link such as `../../output/fig.png` returned "Access denied" even when the file sat inside the project.
- **Links in an attachment page reach project files.** A link in a rendered attachment that points outside the task's `attachments/`, such as `../../../output/fig.png`, did nothing; it now opens like the same link in a task body.
- **The task hook no longer stalls after a merge on a large tree.** When several `task.md` files changed in one step, as in a merge, checkout, `git pull`, or other agents' edits, the hook rolled up parent statuses by re-reading the whole tree once per leaf task. On a 450-task tree that call took 39 seconds, and six agent sessions watching the tree spent 1,127 CPU-seconds on it together. Rollup now reads the tree once, and one hook call parses each task file once: the same merge takes under a second, and the six sessions a median 14 CPU-seconds. A call slower than 2 seconds appends its per-phase timings to `slow-calls.log` in the machine's reproduction state folder (`superRA/.repro/local/`, or `.superra-repro/` until `migrate`). Past 5 seconds a call skips validation and reproduction reminders and names `superra task check` and `superra repro status .` to run them instead. The hook's folder scans skip `venv` and `site-packages` folders.

## [0.5.1] - 2026-11-01

### Added

- **Interactive HTML pages as task attachments.** Ask an agent for an interactive explorer and it writes a self-contained HTML file under the task's `attachments/`, generated from the saved results and linked from `## Results`. Each page leads with its main point and keeps exact values and method behind hover or toggles. The dashboard shows it inline in the task, one plot per embed sized to a phone screen, with an interactive figure in place of its PNG; only an explorer with linked views opens in the reading pane. Each runs in a sandboxed frame that follows the dashboard's theme, and the standalone export carries it. On request, an agent with an artifact-publishing tool publishes the same file. The showcase study gains an alpha explorer for its 25 portfolios; see [communicate](docs/site/06-utility-skills/05-communicate/task.md).

## [0.5.0] - 2026-10-04

The reproduction release: task-declared build steps that superRA runs itself, content-based reruns, reviewed acceptance, and a dashboard for inspecting how research outputs are produced. Coming from 0.4.1, read [Upgrading from 0.4.1](#upgrading-from-041) first.

### Added

#### Reproduction graph

- **Reproduction sections register producers and checks.** A task's `## Reproduction` section declares steps with their `deps` and `outs`. `superra repro build` reruns the steps whose inputs changed and records each successful build in the committed `repro-lock.json`; `status`, `explain`, `impact`, `accept`, `revoke`, and `dag` complete the command set.
- **superRA runs builds itself.** `repro build` runs steps as subprocesses in dependency order, `-j N` at a time. A failed step skips its descendants; Ctrl-C, SIGTERM, or SIGHUP stops running steps and records them failed.
  - `status` and `build` decide freshness by one rule: SHA-256 content hashes with no size cap, and a rerun that regenerates identical bytes leaves its consumers fresh.
  - Freshness follows symlinked directories, and a sidecar-tracked saved input counts as verified when its bytes match its producer's record.
  - `status .` and `build . --dry-run` run in about 0.2 s and 0.4 s on a 14-step project.
  - Editing unrelated tasks or unused configuration during a build leaves its running steps alone; a change to a selected step's command or input bytes keeps its result from being recorded as a success.
- **Builds include the producer chain.** `repro build` and `repro status` require a target: a task path with its descendants, `task#step`, or `.` for every registered step. They also take in the steps that produce the targets' inputs, back to the external inputs, so naming the final result brings it current. A build skips fresh steps and prints the added producers it will run, with their last durations.
  - `--only` restricts a command to the targets and uses files from producers outside them as they sit on disk. `--force` reruns the targets only.
  - `status` exits 3 when the selected steps are fine but a producer behind them is `stale`, `missing`, or `failed`, and names it. Under `--only`, `--json` lists those producers as `behind`.
- **The lock merges cleanly.** `repro-lock.json` writes each step's entry on one line, separated by blank lines, so a git merge takes each entry whole from one side and cannot mix two builds into a false `fresh`. A conflicted lock still reads: entries the two sides disagree on are dropped and their steps read `missing`; the next build rewrites the lock without markers. `semantic-merge` gives the resolution.
- **No command downloads a file.** An online-only file (Dropbox, Google Drive, Box, OneDrive, or iCloud through File Provider, or a legacy Dropbox placeholder) is never opened to check it. Its step reads `unverified` unless this machine has already hashed the file; the lock records each file's size, so a File Provider file whose size changed still reads as changed. `build` never runs an `unverified` step and uses its outputs as they are, and `status` exits 0 over it while listing its files with their sizes.
  - **Download gate.** A build that would run a step reading a file not on this machine, online-only or absent with no producer, runs nothing. It lists the files with their sizes and names `--only` as the way to build the rest.
- **A check that passed at these inputs elsewhere reads `fresh`**, with the reason `passed at these inputs in lock <rev> on <platform>; not run here`. A local failure still wins.
- **Reviewed reuse.** `repro accept <targets> --reason '…'` records why current results stand without executing anything, including first registration and outputs from interactive runs; `--dry-run` previews. Valid acceptance reads as `fresh` and preserves the last actual run. Forced verification executes its selected steps; acceptance never claims a step ran again.
  - **Acceptance records are one portable file per step,** `repro-acceptance/<step>.json`. Branches that accept different steps merge cleanly, and two clones with different data roots or user names write byte-identical records. A record that does not parse disables only its own step, with a warning.
  - `accept` skips steps already fresh and never rewrites an unchanged record.
  - Revoking a producer's acceptance leaves a downstream record valid; `status` reports the consumer stale while the producer is not fresh.
- **`explain` states the facts the stale rule acts on.** Every lock or git source states its relation to HEAD (HEAD's version, N commits behind, or on another branch). Graph errors on the explained steps are listed and make `explain` exit 1. A file several steps read prints once. A task view prints diff excerpts only with `--diff`. A history cache in `.superra-repro/history.json` makes a repeat call run no `git log`.
- **`impact` lists the steps a change would stale,** including a `superRA/config.yaml` change: one line per affected step with its last recorded duration and why it is affected. `--json` gives the structured output.
- **`.superra-repro/` stays on its machine.** superRA sets Dropbox's ignore flag on the folder, so another machine's in-progress run cannot mark a step failed here. Deleting the folder stales no step.
- **Reproduction errors block only the builds they touch.** Planning commands and the frontier keep working, with the errors noted on stderr. `build`, `accept`, and `status` refuse on an error in a selected step's own task, a step cycle through a selected step, or project-wide configuration. `build --dry-run` reports a step whose input is missing as `cannot run`.
- **Parents retain their steps.** A task can own build steps and child tasks; adding a child preserves existing step identities and freshness. Archived subtrees leave the active graph, with warnings for their downstream consumers.

#### Reproduction in the agent workflow

- **The `reproducibility` skill carries the everyday path and routes the rest.** `SKILL.md` defines the model (producer chain, saved input, external input), lists the core commands, and holds the gate for recording a result. Each other situation loads one reference: designing the graph, completion and Protect, the stale rule (rerun or accept), diagnosis, and adoption.
- **The Skill-Load Manifest loads `reproducibility`** for any task that plans, produces, changes, records, or reviews a result computed by code. Interactive self-review walks every loaded skill's gates.
- **The completion gate covers every step and asks before costly reruns:** `status .`, the stale rule, then `status .` again. It passes when every step reads `fresh`, by execution or acceptance, except steps reported to the researcher: those the stale rule left stale, and every `unverified` step. A tree with no steps passes only when no result rests on retained code. A subagent facing a costly rerun returns `DONE_WITH_CONCERNS` with the question in `## Results`.
- **Protect asks which inputs are external.**
- **The edit hook names the steps an edit stales:** edits through any tool, paths built from `${VAR}` variables, and files inside declared directory dependencies. A new script beside registered ones draws a softer reminder.

#### Onboarding

- **The `onboarding` skill brings an existing project into superRA,** even one without git. The agent writes a task tree and a reproduction graph for the work already done, touching nothing outside `superRA/` until the researcher approves. It then offers git, with a `.gitignore` that keeps data out, and an optional rerun in an isolated worktree that checks each result against its original before merging back.
  - Session start and `superplan` offer onboarding to any project with code, data, or results but no `superRA/`. A legacy `PLAN.md` project enters the same skill, which runs the migration.
  - `superra task create` creates the first task in a `superRA/` that holds only the wrapper.

#### Dashboard

- **A Graph layout beside Tree** maps the project's tasks, their reproduction steps, and the file edges between them. Tree and Graph share task selection, search, the reader, comments, and attachments.
  - The graph opens at 80% on the selected task or step; Fit and Project overview fit it on request. Expanding one task level exposes its own steps and child groups; selecting or expanding a node does not change scope.
  - Arrows carrying only `depends_on` edges are dashed, and only step cycles and `depends_on` cycles are marked as cycles. A task whose declaration has an error gets a red outline and a link to its finding.
  - Step cards show each step's reported state and its own evidence; Tree rows count their task's steps by state.
- **Build from the page.** Each task and step card has a **Build** button that shows the command and a time estimate from past runs, then runs it. Hovering a step that is not fresh shows why. A server exposed with `--host` lets any browser that reaches it start these builds.
- **Hovering a file link previews the file:** its size and date, plus the first lines of a text file, an image, or a PDF's first page. This covers a step's inputs and outputs and file links in task text. Images and PDFs over 2 MiB show only their size, and nothing extra loads until you hover.
- **A browser on another machine opens files inside the dashboard.** A phone, or a computer reaching an exposed `--host` server, gets a reading-pane view of the file instead of a `vscode://` link it cannot follow. The browser on the dashboard's own machine still opens files in their default application, now even under `--host 0.0.0.0`, because the check is per browser rather than per bind.
- **Files behind a symlink in the project, and outside paths a `## Reproduction` step declares, can be viewed and opened.** A path containing `..` is refused.

#### Hooks

- **`guard-foreign-checkout` asks before writing into another checkout.** An Edit, Write, or `apply_patch` on a `task.md`, or a git history command, aimed at a checkout other than the session's own prompts for approval, including through `..` paths. Worktrees of the session's own repository pass. Other shell writes (`sed -i`, a heredoc, `python3 -`) are not checked. On Codex the shell side is best-effort, and a runtime that does not honor `ask` allows the action.

### Changed

#### Task tree

- **Only `depends_on` decides readiness; file edges show as inputs.** A task is ready once its `depends_on` prerequisites, own or inherited, are `implemented`, `approved`, or `revise`. File edges between steps order builds and appear in `task read` and `task frontier` as inputs whose producer is `stale`, `missing`, or `failed`; they never gate.
  - A `depends_on` that runs against the file flow is a warning. Only step cycles and `depends_on` cycles are errors; a loop that appears only when file edges are grouped by task is not.
  - `task create`, `move`, `dep add`, and archive transitions print each task they take off the frontier.
- **`task check` adds the `reproduction` and `links` categories and caps its output.** `reproduction` validates the graph and flags files that `## Results` links but no step produces or reads; `links` checks Markdown citations of named steps. Text output lists at most 10 findings per category and severity and counts the rest; `--all` lists every finding.

#### Hooks

- **`task-hook` sees an edit made through any tool.** A `task.md` changed by a Bash heredoc, `sed -i`, or a script is validated and propagates parent status as an Edit does. The hook now also runs on `UserPromptSubmit` and before each Bash call (`PreToolUse`), only to record a baseline, so the first Bash edit is seen in any task tree the command reaches, including a worktree created before or during the session. A `task.md` edit reports warnings for the edited tasks only.
- **No task-file rewrites mid-merge.** During an unfinished merge, cherry-pick, revert, or rebase, or while an edited `task.md` has conflict markers, `task-hook` validates without writing and says so in one line. After resolving, run `superra task status propagate`.
- **Hook feedback is bounded:** at most 10 items per group, errors first, with a count of the rest and the command that lists them.

#### Planning

- **Planning no longer requires a `run_all.sh` pipeline file.** Planners name each artifact and its planned script in the producing task's `## Details`, and the implementer registers the step in `## Reproduction`.

#### Documentation site

- **Pages are renumbered from 01, and the four task-tree subpages are one page.** Old links such as `#/02-quickstart` or `#/04-utility-skills/01-task-tree/02-cli-commands` no longer resolve; the Quickstart is now `#/01-quickstart`. The README and Quickstart state that superRA is built and tested on macOS.

### Removed

- **The dashboard's kanban board and standalone `/dag` page.** The Graph layout replaces the DAG view.
- **`hooks/hooks-cursor.json`.** superRA ships no Cursor hook manifest.

### Fixed

- **A skill loaded just before a retry now satisfies `ensure-companion` and `ensure-communicate`.** Both read the session transcript, which records a skill load a few seconds late, so loading the companion and retrying at once was denied again in a loop.
- **`superra dashboard --host <LAN or Tailscale address>` keeps the server it starts.** The launcher now probes the requested interface, where before it probed loopback, declared a bind failure, and stopped the healthy server.
- **Dispatched agents can write to their assigned worktree.** Before dispatching into a worktree, the orchestrator probes a write; when the harness blocks it, the orchestrator registers the worktree root in the harness's writable roots rather than widening the sandbox.
- Dashboard sidebar is resizable by touch: the drag handle now shows on iPad and other coarse-pointer devices, in the pinned layout and on the open drawer, and the chosen width survives the drawer's width cap.
- Dashboard CSS/JS URLs carry a content hash, so a page reload after a server relaunch fetches the current assets instead of the hour-cached copy.

### Upgrading from 0.4.1

- **Upgrade every coauthor on a shared project together.** 0.4.1 has no `superra repro` and no reproduction checks, so a coauthor still on it cannot build, check, or accept the steps others register, and gets no reminder when an edit stales one.
- **Codex:** the hook manifest adds `guard-foreign-checkout` and two `task-hook` registrations. If you trusted the superRA bundle through `/hooks`, you may need to trust it again.

### Upgrading from the reproduction pre-release

Only if you ran superRA from the `skills/reproducibility` branch before 0.5.0; 0.4.1 users skip this section.

**Every coauthor upgrades before the first commit from steps 3 or 4 lands.** A pre-release superRA reads neither `repro-lock.json` nor `repro-acceptance/`, so for a coauthor who has not upgraded, every step reads stale or missing and no accepted step reads fresh.

1. Upgrade superRA on every machine that works on the project.
2. Run `superra task check`.
   - A leftover `tier:` key, in a section or a step, is a warning and is ignored. Tier never entered a step's hash, so existing builds stay fresh.
   - A leftover `env_probe` or `code_roots` key under `reproduction:` in `superRA/config.yaml` is also a warning and is ignored. Delete these keys when convenient.
3. Run a build. It writes `repro-lock.json` and prints the `git rm` that retires `pytask.lock` and `repro-builds.json`, which are read until then. Commit the lock and the removal, and delete the `.pytask/` directory.
4. The first `superra repro accept` converts `repro-acceptance.json` into one file per step under `repro-acceptance/` and deletes it. Commit both changes.

Retired since the pre-release:

- **Tiers.** `repro tier` and `repro` commands given `--tier` stop with an error naming task targets as the replacement. The `task tree --tier` filter and badge are removed.
- **pytask.** pytask and `pytask-parallel` are no longer dependencies, and the `_repro_hooks.py` plugin is gone. A lock's legacy probe fields are ignored on read.
- **Selection flags.** `--force-all` is removed. `--upstream` is a hidden alias for the default producer-chain selection, so `status X --upstream` exits 3, where it exited 1, when a producer behind the targets is not fresh.
- **Acceptance fields.** `accept --apply`, `--evidence`, and the `upstream` record field are removed; records no longer carry `actor`, `recorded_at`, or evidence paths.
- **The `external` state.** A step whose input no step produces and is absent now reads `unverified`; "external input" still names a file no step produces.
- **Graph modes.** The dashboard graph's search, trace, and scope modes are removed; their URLs open the full map.

### Release Prep

- Claude plugin, marketplace, and Codex plugin manifests are synchronized at `0.5.0` through `scripts/bump-version.sh`.

## [0.4.1] - 2026-08-19

### Changed

- `communicate` reworked: the standalone-report IO reference (`references/baseline-io.md`) is retired and its content folded into the remaining references; `rewrite.md` and `markdown.md` tightened.
- The `communicate` load requirement is stated more strictly in `communicate`, `using-superra`, and `main-agent.md`.

### Release Prep

- Version manifests bumped to `0.4.1` across the maintained Claude,
  marketplace, and Codex plugin metadata via `scripts/bump-version.sh`.

## [0.4.0] - 2026-08-18

The lean-workflow release. Roles become skills, review becomes a decision rather
than a schedule, interactive execution becomes the default, planning settles
decisions by grilling the researcher instead of collecting sign-offs, and
everything agents write is governed by one reporting contract.

### Changed

- **Interactive execution is now the default mode.** On a built tree the main agent works the frontier itself through the canvas loop — no `superimplement` load, no dispatch (`using-superra/references/interactive-mode.md`, `main-agent.md` §Execution Modes). `superimplement` is re-scoped as the explicitly-entered **autonomous** mode, loaded on researcher request or an accepted one-line recommendation; the agent recommends it when the frontier is broad, parallelizable, or context-heavy, and never switches silently.
- **Independent review is triggered, not scheduled.** Whoever orchestrates decides after a task completes, from the result's stakes and plausibility (`main-agent.md` §Deciding on Review): review on a researcher request, a planner high-stakes mark, an implementer concern, or a load-bearing result the evidence cannot settle; recommend-and-ask when the researcher is present. With no review, the orchestrating agent verifies the work itself and sets `approved`. `implemented` now means "approval decision still open," not "waiting for a reviewer." One thorough review of accumulated work at the INTEGRATE boundary remains the safety net. A commit landing `status: approved` records the tier and focuses the task was reviewed under, or that no independent pass ran.
- Implementer and reviewer are now **skills**, not dedicated agents. A dispatch prompt names `superRA:implement-task` or `superRA:review-task`; that skill pulls in `using-superra` and the manifest's stage and domain skills. A seat the main agent fills itself loads the same skill. One dispatch mechanism now serves Claude Code and Codex.
- **A review is an explicitly scoped pass.** Dispatch names a `Tier:` (`quick`, the default, or `thorough`) and a `Focus:` (`correctness` by default, plus `scope-fidelity` and `results-writing`); the reviewer records both. Verification is evidence-first — the committed diff, outputs, logs, and figures — and re-executing the work's code path is a bounded exception, not routine. Every finding carries a `file:line`, artifact path, or quoted line; findings are reported rather than pre-filtered, with severity adjudicated downstream. Re-review rounds report blocking findings only.
- **One severity vocabulary repo-wide.** CRITICAL/MAJOR/MINOR is retired in favor of `[BLOCKING]` / `[ADVISORY]` across task findings, every gated checklist, and planning review. The checklists were recalibrated in the same pass (294 → 259 blocking, 76 → 68 advisory), cutting duplication and verification scaffolding while keeping the domain-substantive gates — merge validation, look-ahead bias, proof verification — intact.
- The always-loaded **`communicate` skill** now governs human-facing writing, rewriting, distillation, and review. It leads with the answer or honest current state, reveals evidence and caveats before implementation details, and defaults to short nested pyramids. On-demand references cover sentence style, structural rewrites, friction audits, Markdown mechanics, figures, and standalone-report IO; academic manuscripts compose it with `academic-writing`.
- The academic-prose skill is now **`academic-writing`** (`superRA:academic-writing`); its protocol is unchanged.
- `report-in-markdown` is retired. Its render checker and Markdown references moved under `communicate` without changing checker behavior, and active callers now point to the new owner.
- Agents also carry a scope contract (`implement-task` §Work Defaults): deliver what was asked at the scope intended, and when the request seems mistaken, say so in a sentence and continue as asked rather than quietly narrowing or widening the work. Planners mark deliberately open-ended tasks in the objective; otherwise the artifacts the objective names are the scope.
- **Planners cut tasks by edit surface.** Children editing the same files or reloading the same context are one task, however many concerns it serves; the granularity self-review item now prescribes merging as well as splitting, and a shared edit surface is a merge finding rather than a `depends_on` finding. A task's fixed cost is its contract, results record, verdict, and researcher reading time — paid in every execution mode, not just when it is dispatched. Three or more tasks modifying one critical file is a re-cut signal. No numeric task-count caps.
- **The frontier no longer stalls behind deferred work.** A dependency counts as satisfied once its work product exists — `approved`, `archived`, `implemented`, or `revise`; only `not-started`, `in-progress`, and `postponed` block. A subtree whose children are all implemented or approved rolls up as `implemented`, so a branch dependency unlocks its dependents like a leaf does. Open `revise` tasks in the tree are the durable deferral record.
- **Skill prose is terse across the repo.** Every skill and reference was restyled to the register of the role skills — bolded imperative plus short elaboration, definition bullets, no rationale clauses — and `CLAUDE.md` now carries the style spec and the "Teach the Protocol, Don't Prescribe Each Action" gate that keeps new instruction lines from re-inflating it.
- **Planning grills; the domain approval gates are gone.** `superplan` puts every unsettled decision to the researcher in frontier-ordered rounds, each question carrying its recommended answer as the first option (`superplan/references/grilling.md`). Facts the environment holds are the agent's to read or explore; a fact only work can produce is a task boundary, split with `depends_on` and re-grilled when the evidence lands. The four domain planning sign-offs — econ-data-analysis's inventory presentation, theory-modeling's approval step, academic-writing's hard gate, slide-design's pre-decomposition recording — are replaced by a §Frontier Contributions list in each domain's planning reference. Grilling runs by default at standard and thorough depth, and on any request to grill, stress-test, or interrogate an idea.
- **`## Planner Guidance` is now `## Details`, and one test sorts the two body sections.** Binding content — what a reviewer rejects work against — goes in `## Objective`; everything else is information and goes in `## Details` (`task-tree/references/task-file-contract.md` §Task Anatomy). Because a task read injects an ancestor's objective and nothing else, that test also decides what a subtree inherits, and each skill classifies its own artifacts against it. Existing trees keep working: the old heading parses as `Details` indefinitely, with no warning and no file rewrite, and `superra task create` takes `--details` with `--guidance` as an alias.
- **Generic agent dispatches must state their model.** `agent-orchestration` owns one default call shape, `Agent(model: …, prompt: …)`, and `codex-instructions.md` maps it to Codex's `model` plus `reasoning_effort`; inheritance is not a choice. A shared `PreToolUse(Agent)` hook (`hooks/agent-model-guard`) denies a generic dispatch that omits those controls and tells the caller which argument to supply, passing named and specialized agents through untouched. It carries no model allowlist — each harness validates its own values. Claude Code enforcement is verified end to end; Codex CLI 0.147.0 starts `spawn_agent` without emitting `PreToolUse`, so the wiring follows the documented contract but that runtime bypasses it (`tests/hooks/codex-agent-model-live.sh`).
- **Hooks enforce the writing contract and the approval gate.** Markdown mutations through `Edit`, `Write`, Codex `apply_patch`, and supported Bash forms require `superRA:communicate` first (`hooks/ensure-communicate`), and every Markdown edit under a task tree gets one non-blocking reminder to apply it when the text is user-facing. Setting `status: approved` on a task whose `## Review Notes` still holds a `[BLOCKING]` finding is denied (`hooks/guard-task-approval`). The two Skill companion gates merged into one table-driven `hooks/ensure-companion`. All of them fail open on unreadable input.
- **Worktree data seeding is fast, precise, and loud.** `--mode seed` routes each managed root through a stat-only preflight: a clean fresh root is one wholesale `cp -c -R` instead of a subprocess per file (~0.3s vs ~15.5s on 2,000 files), directories holding cloud-placeholder files are rebuilt with per-file symlinks, and a mostly-placeholder root seeds per file and suggests annotating it `# data-sync:symlink` rather than switching behavior. Failures are listed per path on stderr and exit nonzero, replacing a swallowed `errors=N` counter that exited 0. Discovery gained a built-in denylist (venvs, caches, build dirs, harness-local state) that an explicit annotation overrides, and stops re-collecting symlinks git already tracks. `--from` now defaults to the worktree containing the caller, so the old "always pass `--from`" workaround is retired from the orchestration references.

### Removed

- The prototype agent files (`agents/implementer.md`, `agents/reviewer.md`), the generated Codex named agents (`.codex/agents/superra_*.toml`), the `codex-superra-setup` skill and its generator, and the canonical-role resolver (`using-superra/scripts/resolve_role.py`, `references/canonical-role.md`, `references/claude-instructions.md`).
- **Codex users who installed the named agents globally:** a session that finds the now-stale files (`~/.codex/agents/superra_*.toml`) deletes them with your confirmation (or remove them by hand: `rm -f ~/.codex/agents/superra_implementer.toml ~/.codex/agents/superra_reviewer.toml`). Nothing replaces them; the skills bundle carries the roles.

### Release Prep

- Version manifests bumped to `0.4.0` across the maintained Claude,
  marketplace, and Codex plugin metadata via `scripts/bump-version.sh`.

## [0.3.6] - 2026-08-02

### Changed

- Dashboard file links, task attachments (both their links and the reading
  pane's `Open` button), the task card's `Open` button, and the header `VS Code`
  button now open the file on the machine running the dashboard, in whatever
  application that machine already uses for the file type; the header button
  opens the active task's file in the VS Code window already holding that
  worktree, and `SUPERRA_EDITOR` points it at a fork. Opening is served by a
  loopback-only route, so an off-loopback `--host` bind, doc-mode, and
  standalone exports keep the previous `vscode://` links, as do modifier and
  middle clicks anywhere.
- The browser tab now names the page it is showing — the active task, or the
  attachment being read — followed by the worktree branch it lives in, so tabs
  of several worktrees of one repo are no longer identical. Doc-mode and
  standalone exports name the site or export in place of a worktree, which gives
  the published documentation site per-page titles.

### Release Prep

- Version manifests bumped to `0.3.6` across the maintained Claude,
  marketplace, and Codex plugin metadata via `scripts/bump-version.sh`.

## [0.3.5] - 2026-07-26

### Changed

- Tasks now keep retained task-local companion files in `attachments/`, with a
  documented lifecycle for reproduction, promotion, maturation, and
  consolidation.
- Live and standalone task-tree dashboards expose those attachments as a
  navigable, full-width reading surface for supported text, code, notebook,
  image, and PDF files.

### Release Prep

- Version manifests bumped to `0.3.5` across the maintained Claude,
  marketplace, and Codex plugin metadata via `scripts/bump-version.sh`.

## [0.3.4] - 2026-07-23

### Changed

- Execution modes are now two coherent modes instead of three mismatched
  presets ([PR #50](https://github.com/FuZhiyu/superRA/pull/50)). **subagent**
  (default, autonomous) routes through `agent-orchestration`, which owns the
  three seat structures; when the main agent fills a seat it runs that seat's
  role spec. **interactive** (the `direct` alias) has the main agent execute the
  task itself at high human cadence and ask before dispatching a reviewer. The
  `manual` preset is retired — main-fills-both is served by interactive with
  review deferred.
- The interactive canvas loop is self-contained (it loads no role specs) and now
  makes *keep the task updated* and *ask before review with a tool* required
  steps. Retroactive capture is reframed around its real trigger — writing up
  work already done — routed through the same loop. The generated direct-mode
  role mirrors are retired; the named Codex agents remain generated from the
  canonical role specs.
- The `superplan` SKILL.md spine was tightened (Depth Tiers rendered as a table);
  phase choreography and review gates remain owned by the spine.
- Economic-data work now assesses committed diagnostics and outputs first,
  re-executes when a discrepancy is suspected, limits fix iterations to the
  changed step and its downstream dependents, and presents headline findings
  visually unless a figure would not clarify them.
- Prose-specific test oracles were removed conservatively: authored instruction
  wording, labels, and layout are no longer regression contracts, while cheap
  mutation, status, schema, identity, ordering, and secret-exposure checks
  remain. The cleanup adds no live harness, network, or production testability
  infrastructure.

### Release Prep

- Version manifests bumped to `0.3.4` across the maintained Claude, marketplace,
  and Codex plugin metadata via `scripts/bump-version.sh`.

## [0.3.3] - 2026-07-22

### Changed

- Dashboard hardening from [PR #46](https://github.com/FuZhiyu/superRA/pull/46)
  now keeps live and standalone rendering on explicit per-worktree state, with no
  legacy module-global render state or export snapshot/restore path. The dead
  giant-tree routes and templates are gone, and the children dependency panel
  consumes structured JSON instead of parsing Mermaid source.
- Dashboard CSS and JavaScript are split into cacheable static assets for live
  mode and inlined into standalone exports. Live rendering no longer depends on
  network access for htmx or SSE because those libraries are served from the
  local vendor bundle; Google Fonts retain the existing system-font fallback.
- Frontend refreshes do less redundant work: sidebar filtering is debounced and
  runs in a single pass, children-panel caches invalidate when task titles
  change, and opening the worktree selector refreshes discovery without
  rebuilding unchanged options or causing visible flicker.

### Fixed

- Dashboard content now crosses one explicit trust boundary: task titles and
  previews display HTML literally, Markdown bodies retain supported HTML only
  through DOMPurify, and dynamic selectors and click targets safely handle
  punctuation in task content.
- Slow dashboard operations run off the event loop, parse failures surface as
  visible error state instead of stale content, slow SSE clients leave accurate
  connection bookkeeping, and watcher teardown remains bounded under repeated
  cancellation and abrupt disconnects.
- Relative Markdown images preserve the selected worktree query parameter, so
  `/files` returns bytes from the active worktree even when worktrees share a
  basename ([issue #47](https://github.com/FuZhiyu/superRA/issues/47)).
- Reconnecting after the last dashboard client disconnects rebuilds that
  worktree's cached task state and sends a worktree-scoped full reload. Offline
  edits appear immediately, while an already-live watcher emits no duplicate
  refresh ([issue #48](https://github.com/FuZhiyu/superRA/issues/48)).

### Release Prep

- Version manifests bumped to `0.3.3` across the maintained Claude,
  marketplace, and Codex plugin metadata via `scripts/bump-version.sh`.

## [0.3.2] - 2026-07-20

### Fixed

- Dashboard launch and reuse URLs retain the canonical URL-encoded worktree
  selector, including collision disambiguation, so a repository-shared server
  opens the worktree that invoked it.

### Removed

- Retired the unmaintained upstream Superpowers package, OpenCode plugin,
  Gemini extension manifest, changelog, and upstream-only documentation and
  tests. Version checks now cover the maintained Claude, marketplace, and
  Codex manifests only.

### Release Prep

- Version manifests bumped to `0.3.2` across the maintained Claude,
  marketplace, and Codex plugin metadata via `scripts/bump-version.sh`.

## [0.3.1] - 2026-07-11

### Fixed

- Dashboard watcher teardown is bounded across cooperative stop, task
  cancellation, and a detached-process fail-safe. Repeated abrupt SSE
  disconnects no longer leave orphaned, CPU-spinning dashboard processes, and
  embedded server threads cannot terminate their host process.

### Release Prep

- Version manifests bumped to `0.3.1` across package, Claude, Codex,
  marketplace, and Gemini extension metadata via `scripts/bump-version.sh`.

## [0.3.0] - 2026-07-01

### Breaking

- **Task tracking model replaced: the `superRA/` task tree supersedes `PLAN.md` / `RESULTS.md`.** A single flat plan/results pair is replaced by a filesystem hierarchy of self-contained `task.md` files, each with a planner-owned `## Objective` and an implementer-owned `## Results` (recursive at every level, including nested subtasks) — `superRA/` task files are now the primary researcher-facing results record, and the old separate `RESULTS.md` / `final-form.md` maturation path is gone. Dependencies are sibling-only; parent status rolls up from children automatically. A live dashboard (`superra dashboard`) — tree, DAG, and kanban views, multi-worktree support, SSE live-updating, exportable offline snapshot — replaces the flat file as the human-facing status view. Top-level tasks are unprivileged: a `superRA/task.md` umbrella is optional, added only when a shared objective genuinely spans every top-level task.

### Migration

- Existing projects on `PLAN.md` / `RESULTS.md` keep working: superRA detects a legacy `PLAN.md` without a `superRA/` tree at session start and offers to migrate it via `superra task migrate from-plan`.
- To stay on the previous model instead, pin the install to the frozen `v0.1.2` tag:
  ```bash
  claude plugin marketplace add FuZhiyu/superRA@v0.1.2
  claude plugin install superRA@superRA
  ```
- See the [superRA docs](http://fuzhiyu.me/superRA/) for full migration details.

### Added

- **`postponed` task status.** New value for `task.md` `status` frontmatter that parks a task off the dispatch frontier without deleting it: a `postponed` leaf never enters the frontier, and a `postponed` task is excluded from the dashboard completion-% denominator — both mirroring `archived`. It differs from `archived` in dependency satisfaction: `archived` lets dependents proceed, while `postponed` **blocks its dependents** until the task is resumed, so `task_check.py` warns when a task depends on a postponed sibling. An all-parked branch rolls up to `postponed` if any child is postponed (else `archived`). The dashboard gains a Postponed kanban column and status badge. Set by the orchestrator / researcher as a scope-deferral decision; resume by setting the status back to `not-started`.

### Release Prep

- Version manifests bumped to `0.3.0` across package, Claude, Codex, marketplace, and Gemini extension metadata via `scripts/bump-version.sh`. The minor bump (rather than a patch) marks this pre-1.0 breaking change.
- The Cursor plugin manifest (`.cursor-plugin/plugin.json`) was removed — Cursor plugin packaging is no longer maintained. Hook scripts keep their Cursor-compatible output branches.

## [0.2.0] - 2026-05-30

### Breaking

- **Workflow phase skills renamed to escape a namespace collision** with Claude Code's new Workflow tool / `/workflows`: `planning-workflow` → `superplan`, `implementation-workflow` → `superimplement`, `integration-workflow` → `superintegrate`. The skill directories, frontmatter `name` fields, and every cross-reference moved to the new ids; the generic PLAN → IMPLEMENT → INTEGRATE phase vocabulary is unchanged.

### Migration

- Any saved or scripted invocation must switch ids: `Skill(superRA:planning-workflow)` → `superRA:superplan`, `superRA:implementation-workflow` → `superRA:superimplement`, `superRA:integration-workflow` → `superRA:superintegrate`.
- Users who installed the named Codex agents globally should refresh them by rerunning the `codex-superra-setup` skill, since the generated agents were regenerated from the renamed sources.

### Release Prep

- Version manifests bumped to `0.2.0` across package, Claude, Cursor, Codex, marketplace, and Gemini extension metadata via `scripts/bump-version.sh`. The minor bump (rather than a patch) marks this pre-1.0 breaking change.

## [0.1.3] - 2026-05-02

### Added

- **Writing skill redesign.** `skills/writing/` reorganized around three working modes (Review / Polish / Draft) instead of superRA workflow phases, replacing the cloned Iron Law / Three Concurrent Disciplines framing with a single principle (Preserve substance, polish prose); load configuration is now the authority grant (light vs deep polish differ only by whether `structure.md` loads), inline directives default to TODO-as-task / DO-NOT-EDIT-as-hands-off, an intent-comment discipline (`% intent: …`) keeps paragraph purpose in-file across sessions, and reviewer-dispatch invariants now live in workflow skills only. Design rationale captured in `skills/writing/CLAUDE.md`.
- **Theory-modeling skill (alpha).** New domain vertical at `skills/theory-modeling/` for rigorous mathematical-modeling work: derivations, equilibrium setup, symbolic manipulation, proofs, comparative statics, and simple numerical verification. Composes with the existing PLAN → IMPLEMENT → INTEGRATE workflow without changes to workflow skills.
  - **Iron Law:** every symbol has a meaning, every assumption has a plain-language interpretation, every non-trivial derivation move has a one-sentence reason.
  - **Four-gate checklist** (Objects & Notation / Assumptions / Derivations / Verification & Rendering) walked at every implementation dispatch as the creation-time correctness floor. Gates 1 and 2 carry per-symbol and per-assumption ledger entries with explicit slot templates; falsification tests (Substitution test, Proof-deletion test) detect generic justifications.
  - **Stage-scoped references:** `references/planning.md` (Model Inventory / Assumption Map hard gate + Verification Plan), `references/integration.md` (readability layer for reader-ready output — objective-first rewriting, half-page mask test for local obviousness, cross-document coherence, refactor-survival), `references/integrate-drift-tests.md` (drift tests for symbolic identities and numerical baselines), `references/objective-first.md` (worked example + identification drills).
  - **Split:** `SKILL.md` is the creation-time correctness floor (load at every implementation dispatch); `references/integration.md` is the readability layer (load when polishing for a human reader).
  - **`skills/theory-modeling/CLAUDE.md`** records the high-level design choices for future contributors.

### Changed

- Routing surfaces (`skills/CATEGORIES.md`, `README.md`, `using-superra` skill inventory) updated to expose the new vertical.

### Release Prep

- Version manifests bumped to `0.1.3` across package, Claude, Cursor, Codex, marketplace, and Gemini extension metadata via `scripts/bump-version.sh`.
- Plan and results archived under `docs/plans/2026-04-22-theory-modeling-vertical-{plan,results}.md`. Design-choice synthesis lives in `skills/theory-modeling/CLAUDE.md`.

## [0.1.2] - 2026-04-24

Includes merged PRs since `0.1.1`: #18 `[codex] tighten Phase B upstream-intent contract`, #19 `[codex] clarify Codex superRA orchestration instructions`, #20 `[codex] generate direct-mode role refs from canonical agents`, #21 `Teach-the-protocol: resolver redesign + over-prescription audit + gated principle`, #22 `planning-workflow: include header fields in change-plan protocol`, plus this release branch.

### Added

- **Result protection utility.** Protect now routes `Stage: protection` to `result-protection`; drift tests remain the current/default protection mechanism.
- **Explicit Sync stage label.** Sync now has `Stage: sync` for generic sync author/reviewer agents using semantic-merge workflow mode references.
- **Generated direct-mode role references.** Codex direct mode now reads skill-owned role references generated from canonical agent specs.

### Changed

- **Integration workflow split:** Protect -> Sync -> Integrate -> Document -> Finish now separates key-result protection, semantic sync, and codebase-coherence refactor/review.
- **Refactor discipline:** `refactor-and-integrate` now focuses on minimum net diff, convention fit, utility reuse, Project Doc Audit walk-up, and caller-supplied Sync impact as context.
- **Teach-the-protocol gate:** Contributor guidance, workflow resolver behavior, role specs, and skill prose now enforce DRY / Necessity discipline for instruction-bearing changes.
- **Codex orchestration:** Codex guidance now makes named-agent dispatch and warm-agent lifecycle behavior explicit while keeping generated role artifacts in sync.
- **Planning changes:** The plan-change protocol now sweeps header fields after task-block edits so scope, output, and methodology stay current.
- **Docs and harnesses:** README, Mermaid workflow diagram, Codex adapter guidance, generated artifacts, and contract tests now align with Protection / Sync / Integrate terminology.

### Fixed

- Tightened the Phase B upstream-intent contract and retired legacy Phase B / Upstream Intent / merge-quality / refactor-owned drift-test surfaces in favor of semantic-merge, result-protection, and refactor-and-integrate ownership boundaries.
- Reduced duplicated dispatch and direct-mode instructions by keeping generated artifacts tied to canonical agent sources.

### Release Prep

- Version manifests are bumped to `0.1.2` across the then-supported plugin metadata.
- Plan and results are archived under `docs/plans/2026-04-24-semantic-sync-integration-redesign-{plan,results}.md`.

## [0.1.1] - 2026-04-22

### Added

- **Three autoload hooks** that keep the superRA skill-load state coherent without requiring the user or the agent to remember it manually:
  - **`autoload-superra`** (`UserPromptSubmit`) — soft reminder. Detects "superRA" (and case/spacing variants like `super RA`, `super-ra`, `Super_RA`) in the user's message and, if `superRA:using-superra` has not been invoked this session, injects an `additionalContext` reminder telling Claude to load the master skill before responding.
  - **`ensure-using-superra`** (`PreToolUse:Skill`) — hard enforcement. When Claude invokes any `superRA:*-workflow` skill and `superRA:using-superra` is not yet loaded, blocks the `Skill` call with `permissionDecision: deny` and a reason directing Claude to load the master skill first and retry.
  - **`ensure-agent-orchestration`** (`PreToolUse:Skill`) — same pattern as above, gating independently on `superRA:agent-orchestration`.
- **Hook test suites.** Per-hook stdin-synthesis drivers (16 vectors each, 48 total) under `tests/hooks/test-{autoload-superra,ensure-using-superra,ensure-agent-orchestration}.sh` covering happy path, suppression after companion-load, trigger-boundary cases, JSON-special characters, fail-open on missing transcript, and deny-reason JSON round-trip. A CLI-driven end-to-end driver (`tests/hooks/test-e2e-cli.sh`, 6 scenarios) validates registration + wiring against the live `claude` CLI on Haiku for ~\$0.27 per run.
- **README §Hooks** table extended to list all six registered hooks.

### Fixed

- **Version drift across plugin manifests.** The then-supported plugin metadata, including a leftover upstream Superpowers manifest, was synchronized at 0.1.1 via `scripts/bump-version.sh`.

### Notes

- All three new hooks follow the existing extensionless-bash convention with a three-way platform-output branch (`CURSOR_PLUGIN_ROOT` / `CLAUDE_PLUGIN_ROOT` / fallback) matching `merge-guard` / `exit-plan-mode` / `ask-user-question-logger`. Reminder text and deny reasons are JSON-escaped via `python3 json.dumps` before splicing into the payload, so inner `"` or `\` cannot invalidate the JSON.
- Scenario S4 of the CLI e2e suite passes opportunistically (it relies on Haiku obeying an in-prompt countermand against the autoload reminder); the disposition path if a future model regresses S4 is documented inline in the test's docstring. The deny logic itself is fully covered by the stdin-synthesis unit tests.
- Plan + results for this change: `docs/plans/2026-04-21-superra-autoload-hooks-{plan,results}.md`.
