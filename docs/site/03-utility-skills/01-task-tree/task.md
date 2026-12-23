---
title: "task-tree"
status: not-started
depends_on:  []
---

## Objective

The task tree keeps your project's state — what each task is for, how far it got, and what it found — in files under `superRA/` instead of the chat. Git versions it with your code, so a fresh session, a coauthor, or you a week later resumes from the files. The dashboard is how you read and steer it; this site is one.

[Open the example study's dashboard →](showcase-analysis-tree.html)

## Ask in plain language

The agent maintains the tree; you rarely touch a command.

| Say | You get |
|---|---|
| "superra, plan this analysis" | The work broken into a tree of tasks for you to review |
| "open the dashboard" | The live view of the tree in your browser |
| "what can I start now?" | The **frontier**: unfinished tasks whose prerequisites are met |
| "what's blocking the merge?" | An answer read from recorded state, not guessed |
| "drop this task" / "park this task" | The task set to `archived` / `postponed` |
| "which results does this edit affect?" | The steps of the reproduction graph that would go stale |

## Each task is a directory holding a `task.md`

Nesting a directory nests the task. There is no database: the tree is plain Markdown beside your code.

```text
my-project/
├── code/  data/               # your project, laid out as before
└── superRA/
    ├── superra                # the command wrapper the agent writes on first use
    ├── task.md                # optional: conventions every task inherits
    └── showcase-analysis/
        ├── task.md            # parent: status computed from its children
        ├── 01-data/task.md
        ├── 02-analysis/
        │   ├── task.md
        │   └── attachments/   # figures and scripts only this task uses
        └── 03-writeup/task.md
```

- **`depends_on` decides order.** It names the sibling tasks that must finish first; number prefixes such as `01-` only set display order.
- **A parent's status is computed from its children,** never set by hand.

### The task file holds the goal you agree on and the results the agent writes

```markdown
---
title: "Filter Sample"
status: not-started
depends_on:
  - 01-sample-design
---

## Objective

Drop observations before 2000 and require non-missing returns.

## Results

### Key Findings
- Retained 3.8 M of 4.7 M rows after applying filters.
```

Frontmatter has three fields — `title`, `status`, `depends_on` — and the tooling drops any other key.

| Section | Written by | Holds |
|---|---|---|
| `## Objective` | Planner, with you | The binding goal, constraints and required validations. Mark exploratory work as open-ended. |
| `## Details` | Planner and implementer, optional | The planner can suggest a method in prose. The implementer replaces it with the method used, including unexpected steps and executable checks. |
| `## Reproduction` | Implementer, optional | Legacy step list. It can coexist with `repro` fences in `## Details`. |
| `## Results` | Implementer | Findings, links to evidence and reasons for material departures from the proposed method. [INTEGRATE](#/04-workflows/03-integrate) later distills them. |
| `## Review Notes` | Reviewer | Open findings while the task is at `revise`; the review's depth and any open advisories once `approved`. |

- **Subtasks inherit every ancestor's full `## Objective`.** Put a shared rule — a sample definition, a naming convention — on the lowest task it governs. When the rule already lives in `CLAUDE.md` or a data README, write one line pointing there instead of copying it.
- **Steer by rewriting in place.** Edit the objective to say what it should be now, with no strikethroughs or "Update:" lines; git keeps the history. Widening a finished task's objective reopens it.

Every field and section rule is in the [task-file contract](skills/task-tree/references/task-file-contract.md).

### A task keeps its own supporting files in `attachments/`

A **companion file** is a file one task needs to produce, check, or explain its own results, and nothing else reads: the exploratory script behind a finding, a notebook, a figure, a one-off validation. It lives in the task's `attachments/` folder and travels with the task, so the evidence for a result sits beside the result without cluttering your project.

- **Every companion is recorded.** The task’s `## Results` links to the committed file and any step that made it. Output that exists only in a live session, with no saved script, is not kept.
- **A companion becomes a project file once something else uses it.** When another task or the pipeline needs it, the agent moves it to the project's usual path and updates the links.
- **At integration, each companion is kept, moved with the task that absorbs its results, or dropped** once superseded; a file supporting a protected result is never dropped.

Two other kinds of file sit outside the task: scratch from a quick check stays outside `superRA/` and uncommitted, and pipeline code, data other tasks read, and promised deliverables live at the project's usual paths.

The rules are in [task-companion-files.md](skills/using-superra/references/task-companion-files.md).

## Status shows where each task stands

Agents move each leaf task through implementation and review:

```text
not-started → in-progress → implemented → approved
                                        ↘ revise → implemented → approved
```

- **`implemented`** means done with approval still open — a review is running or deferred. **`revise`** means a reviewer sent it back with findings.
- **`archived`** drops a task and its subtree from the active tree; **`postponed`** parks it and blocks its dependents until you set it back to `not-started`.
- **A parent's status summarizes its children's.** Archived and postponed children are left out. The parent is `approved` when every child is approved, and `revise` when any child is in `revise`. Otherwise it is `implemented` once every child is done, `in-progress` once any child has started, and `not-started` before that. When a task's status changes, every task above it updates.
- **The frontier is what to work on next:** unfinished leaf tasks whose prerequisites are `implemented`, `approved`, or `revise`. Being ready says nothing about whether a task's inputs are current; that is the reproduction graph's job.

The exact rollup and frontier rules are in the [task-file contract](skills/task-tree/references/task-file-contract.md#effective-dependencies).

## The dashboard is a live view of the tree

Ask the agent to "open the dashboard"; it starts a local server and refreshes as agents edit the tree. One server serves every git worktree of the repo, one per tab.

### Tree view: read tasks and their results

![The live Tree view mid-study: the data task approved, the analysis task implemented with its review decision open, the writeup in progress, and the analysis task's objective with its math in the reading pane. Each row counts its build steps by state.](../../01-quickstart/attachments/showcase-tree.webp)

- **The sidebar is the task hierarchy** with status pills: green `approved`, yellow `implemented`, red `revise`, blue `in-progress`, grey `not-started`. Each row counts its reproduction steps by state.
- **The reading pane renders the task file** — math, tables, embedded figures — and its attachments.
- **Details** shows step cards beside the methods they implement. Expand **YAML declaration** to inspect the source.
- **Reproduction** maps the task’s part of the project graph. **Show in graph** and **Show step card** move between a step and its place in the method.
- **Link a declared file** with ordinary Markdown such as `[monthly estimates](../../out/estimates.csv)` relative to the task file. Hover over the chip for a quick look, or click it to see the steps around the file. A cloud marks an online-only file, which a preview never downloads.
- **Search and filters** narrow both views by text, task status, step state, subtree, or dependencies. Right-click a row to filter from it. The address bar tracks the selection and filters, so a copied link restores them.

### Graph view: see what produces what

![The live Graph view after an edit to 02_analysis.py: build-panel reads fresh, estimate-test-plot reads stale with a hover card naming the changed file, and check-grs-headline reads stale through it. Task and step cards carry Build buttons; the analysis task's figures fill the reading pane.](../../01-quickstart/attachments/showcase-graph.webp)

- **Select a task or step** to see its inputs and outputs beside it on the map. The reading pane opens its record. Expand a task to see its children and steps.
- **Choose a file** to highlight the steps around it on the map. The reading pane shows its state, a preview, the step it is an output of, the checks that read it with their verdicts, and the steps it is used by.
- **What this needs** and **What this affects** appear on every task, step and file. Each filters Tree and Graph to that side. On a stale step, **What this affects** shows the steps marked `affected`.
- **Select an arrow** to see the files passed between steps in the reading pane.
- **Hover a step that is not fresh** to see why; select it for its inputs, outputs, last run, and any acceptance reason.

### Steer and act from the live page

- **Pin a comment.** The `+` beside any block of a task opens a comment — a correction, question, or constraint. The next agent on that task sees it inline when it reads the task; resolve it once addressed.
- **Open files.** On your own machine, **Open** launches a file in its default application. Links and file chips open it in the reading pane. **VS Code** opens the task’s `task.md` (set `SUPERRA_EDITOR`, for example to `cursor`, for a VS Code fork).
- **Build.** Every task and step has a **Build** button that brings its result up to date, running earlier steps first. Before it starts, it lists the steps that will run, those that may run, and the longest it should take, going by the last runs.
  - A check has **Run check** instead, which always runs it.
  - **Stop** ends the build. A step whose outputs were untouched reads as it did before, and one whose outputs changed reads `stale`.
  - After a failure, the page names the step and shows the end of its output.
- **Accept.** On a stale step, **Accept** lists every file that changed and keeps the result once you write a reason, without a rerun. An `affected` step links to its cause instead.
- **Follow a figure to its source.** Click a figure or table in a task to open its page, with what it needs one click away.

### Open the dashboard from another device

**A normal launch can make the dashboard available on Tailscale.** The local URL still works. When the host is connected to Tailscale and [Serve](https://tailscale.com/docs/features/tailscale-serve) can verify its HTTPS route, superRA also prints a private HTTPS URL. Only the host owner's Tailscale account can pair a browser. Tagged devices without a user identity cannot pair.

1. On the host, run `./superRA/superra dashboard` from the project in a private terminal. It keeps serving for 12 hours after the last tab closes; add `--keep-alive` to remove the limit. After a superRA update, a launch replaces the running server only when the new one would run with the same options and the same remote access; otherwise it leaves that server running and prints the command that replaces it. The host must stay awake.
2. Connect your other device to Tailscale with the same account and open the printed HTTPS link within five minutes. The browser pairs automatically and removes the token from the address bar. Bookmark the resulting dashboard URL. Safari needs site storage and service workers. Pairing worked in the iOS simulator. A physical iPhone remains untested.

**Open a task directly.** Ask the agent for a private dashboard link to that task. Each handoff uses a fresh pairing link when Tailscale is available. To make one yourself, run `./superRA/superra dashboard --no-open --route '#/01-sample'` in a private terminal. Replace the quoted fragment with the part of the dashboard address beginning with `#/` to open a particular file or graph selection.

**Keep the link private.** It works once and can remain in terminal scrollback or clipboard history. A launch from a terminal prints a fresh link, even when the server is already running, and each new link cancels the previous unused token. Other output, such as a pipe or a file, carries only the dashboard URL unless the launch adds `--link`, which agents use to send you a link in a private conversation. For manual pairing, run `./superRA/superra dashboard pair` in a private terminal and enter the token on the pairing page. For a foreground server on a custom local port, use `dashboard pair --port PORT`.

**Pairing lasts seven days** across normal dashboard restarts. Replacing the checkout requires a new pairing. Opening another link in the same browser consumes it without extending access. Use **Sign out**, or run `./superRA/superra dashboard browsers` and then `./superRA/superra dashboard revoke ID`. Use `revoke all` to cancel every pairing and pending token for that dashboard.

**Pair only browsers you trust.** A paired browser can read files, including linked directories and declared external inputs, download exports, post comments and run builds with your host privileges across enabled worktrees. Desktop Open and VS Code stay local. Keep that HTTPS hostname and port dedicated to this dashboard, even while stopped. Other services on the exact same origin can read browser storage. Restrict access to the port with [tailnet grants](https://tailscale.com/docs/features/access-control/grants) as an additional precaution.

**To keep a dashboard local**, run `./superRA/superra dashboard --local`. This also withdraws the remote route on a running server for the rest of its lifetime. Stop the background server with `./superRA/superra dashboard stop` and launch normally to re-enable automatic serving. An explicit non-loopback `--host` serves the unauthenticated dashboard directly. Avoid it for remote access.

If the link is missing, check Tailscale login, MagicDNS, HTTPS certificates and `tailscale serve status`. An occupied or reserved port, unavailable CLI or ambiguous identity keeps the dashboard local. The launcher leaves existing routes alone. It never enables Funnel. Worktrees share one server. If the original worktree disabled Serve, stop the server and relaunch from the enabled worktree. Stop a running server before changing its lifetime.

### Set user defaults and project overrides

Both `~/.config/superra/config.yaml` and `superRA/config.yaml` use the same YAML format. To disable automatic serving by default, put this in the user file.

```yaml
dashboard:
  tailscale: "off"
```

**Project values override user values.** Setting `dashboard.tailscale` to `auto` in a project enables automatic serving there even with `off` in the user file. An omitted value inherits the user setting. Without either setting the default is `auto`. An explicit `--local` takes precedence over both files.

The same rules apply to `reproduction`. Nested mappings merge by key. A project list replaces the user list, and a project variable replaces its inherited source (environment or shell). The first matching output cleaner wins, with project patterns checked first. Keep secrets out of both files. Commands appear in results and exports.

### Share a snapshot as one HTML file

Say "export the dashboard to a file I can send". The export holds the tree, task bodies, math, images, and graph, and opens in any browser with no superRA install, server, or repo; it has no Build, Open, or comment controls.

- **The file does not say where the project sits on your computer.** Paths inside the project start at the project folder. A declared input kept elsewhere appears as declared, such as `${DATA}/prices.csv`. Any other path is cut to its file name, as in `…/prices.csv`. This covers task bodies, step logs, error messages, and text and Office attachments. A figure, PDF, data file, or zip that visibly names a folder on your computer is left out with a note.
- **Some traces can remain.** Check for them before sharing with someone who should not see your folder names:
  - a path inside compressed data, such as the text of a PDF, or drawn in a picture;
  - your user name or a folder name written on its own, as in `ls -l` output or `name@host:`;
  - a relative path that leaves the project and names a folder, such as `../../My Lab/study/x.csv`;
  - part of a path that breaks across lines, or whose folder names contain spaces or brackets when the folder is no longer, or never was, on this computer.
- **Everything else in a task body, a step log, and an attachment is in the export.** On a public project, keep subject IDs, private group names, and query results out of all three.
- **To publish one per push,** `./superRA/superra dashboard artifact setup` installs a GitHub Actions workflow that uploads each branch's export.

## The reproduction graph shows which results are still current

Each **step** runs a command to build an output or check a result. superRA records what each step read and wrote at its last successful run. The Graph view connects steps wherever one reads a file another writes.

- **A step is `fresh` while its files and command match its last run.** Any change — your edit, a coauthor's pull, a hand rerun — makes it `stale`, and the steps that use its outputs `affected`. Other states mark a step never built (`missing`), a failed last run (`failed`), or a file this machine cannot check, such as an online-only Dropbox file (`unverified`).
- **The state is separate from workflow status,** so an `approved` task can hold a stale step.
- **Nothing reruns until you or the agent asks.** The agent rebuilds cheap steps, asks before costly ones, and can accept a result without rerunning when the diff cannot move it, such as a comment-only edit.

**To find where a change starts,** look for the filled cards marked `stale`. A white card marked `affected` names the step that affects it, and reruns only if rebuilding that step changes its inputs. The [card guide](docs/dashboard-cards.md#keep-the-same-identity-across-forms) explains every mark.

The [reproducibility page](#/03-utility-skills/02-reproducibility) walks through an edit to the example study, what a build runs, and when a result is accepted; the [`reproducibility`](skills/reproducibility/SKILL.md) skill owns when to register, rerun, or accept a step.

## The few commands worth knowing

Everything runs through the committed wrapper `./superRA/superra`. The agent runs the rest of the command set for you, and a [hook](#/05-hooks) validates the tree after every agent edit.

```bash
./superRA/superra dashboard                                  # start the live view, or reuse a running one
./superRA/superra dashboard stop                             # shut it down
./superRA/superra dashboard export --output dashboard.html   # write a shareable snapshot
./superRA/superra repro status .                             # every step's state
./superRA/superra repro build <task> --dry-run               # what a build would run, and its last cost
```

- **Edit a field directly; restructure through the agent.** Fix an objective, or drop or park a leaf by setting its status, in its `task.md`. To move or rename a task, ask the agent: `task move` carries the directory and repairs links, hard-coded task paths, and dependencies.
- **Every command and flag** is in [commands.md](skills/task-tree/references/commands.md); the full skill is [`task-tree`](skills/task-tree/SKILL.md).
