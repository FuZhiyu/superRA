---
title: "task-tree"
status: not-started
depends_on:  []
---

## Objective

A task is a folder with one text file, `task.md`. Tasks can contain tasks, so the project forms a **task tree** in the `superRA/` folder, saved in git beside your code. This page describes those files. [The dashboard on one page](#/01-dashboard) shows how to read them in the browser.

## Ask in plain language

The agent maintains the tree; you rarely touch a command.

| Say | You get |
|---|---|
| "superra, plan this analysis" | The work broken into a tree of tasks for you to review |
| "open the dashboard" | The [dashboard](#/01-dashboard) in your browser |
| "what can I start now?" | The **frontier**: unfinished tasks whose prerequisites are met |
| "what's blocking the merge?" | An answer read from recorded state, not guessed |
| "drop this task" / "park this task" | The task set to `archived` / `postponed` |
| "which results does this edit affect?" | The [steps](#/02-current-results) that would become stale |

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

- **`depends_on` decides order,** both of the work and in every listing. It names the sibling tasks that must finish first; number prefixes such as `01-` only break ties.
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

Frontmatter has four fields — `title`, `status`, `approved_by`, `depends_on` — and the tooling drops any other key. `approved_by` appears only on an approved task.

| Section | Written by | Holds |
|---|---|---|
| `## Objective` | Planner, with you | The binding goal, constraints and required validations. Mark exploratory work as open-ended. |
| `## Details` | Planner and implementer, optional | The planner can suggest a method in prose. The implementer replaces it with the method used, including unexpected steps, and declares the [scripts that superRA can run](#/04-reference/03-add-a-script). |
| `## Results` | Implementer | Findings, links to evidence and reasons for material departures from the proposed method. [INTEGRATE](#/05-workflows/03-integrate) later distills them. |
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

- **`implemented`** means done, with approval still open because a review is running or was put off. **`revise`** means a reviewer sent the task back with findings.
- **`approved`** comes with `approved_by`, which says who checked the task: `researcher`, `reviewer` or `agent`. You can [approve a task on the dashboard](#/04-reference/01-controls-and-marks) or tell the agent that you approve it.
- **`archived`** drops a task and its subtasks. Tasks no longer wait for it, and its steps leave the graph.
- **`postponed`** sets a task aside. Tasks that depend on it wait until you set it back to `not-started`. Its steps can still be built.
- **A parent's status summarizes its children's.** Archived and postponed children are left out. The parent is `approved` when every child is approved, and `revise` when any child is in `revise`. Otherwise it is `implemented` once every child is done, `in-progress` once any child has started, and `not-started` before that. When a task's status changes, every task above it updates.
- **The frontier is what to work on next:** unfinished leaf tasks whose prerequisites are `implemented`, `approved`, or `revise`. Being ready says nothing about whether a task's inputs are current; the [state of its steps](#/02-current-results) does.

The exact rollup and frontier rules are in the [task-file contract](skills/task-tree/references/task-file-contract.md#effective-dependencies).

## Changing a task yourself

- **Edit a field directly.** Fix an objective in its `task.md`, or set a task's status to `archived` or `postponed`. A [hook](#/08-hooks) checks the tree after every edit the agent makes.
- **Ask the agent to move or rename a task.** It moves the folder and repairs the links, paths and dependencies that mention it.
- **Commands** for the tree are in [commands.md](skills/task-tree/references/commands.md); those for the [dashboard](#/04-reference/06-settings) and for [builds](#/04-reference/02-current-build-accept-stop) are in the reference. The full skill is [`task-tree`](skills/task-tree/SKILL.md).
