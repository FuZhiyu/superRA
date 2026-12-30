---
title: "Quickstart: Your First Workflow"
status: not-started
depends_on:  []
---

## Objective

This tutorial follows one small study through a full PLAN → IMPLEMENT → INTEGRATE cycle: you plan a few tasks, run and review one, look at the results on the dashboard, and add the finished work to your project. [Install superRA](#/) first.

### Before you start

- **Keep the project in git,** the program that saves the history of your files. It lets you and the agent try things and return to an earlier version. The agent can set it up.
- **Work on a branch,** a parallel line of the history, because the agent saves many small changes as it goes. This is recommended, not required. With `git worktree` you can keep several copies of the project and let an agent work in one of them in the background; [worktree-data-sync](#/07-utility-skills/06-worktree-data-sync) keeps the data in those copies the same.
- **Say `superra` in your request.** With that word, the agent follows the steps described here instead of improvising.
- **For a project that already has code and results,** ask "Set up superRA for this project and show me the dashboard" instead. The agent follows the [onboarding](skills/onboarding/SKILL.md) skill: it describes the existing work as tasks, records which script makes which result, and offers to rerun the project in a separate copy to confirm that it reproduces. It stops after each stage for your approval and changes nothing outside `superRA/` until you agree.

This walkthrough uses Claude Code. In Codex only the installation and the way you invoke agents differ ([Codex notes](docs/README.codex.md)).

### A typical workflow

The example is a small asset-pricing study on public data: estimate the CAPM and the Fama-French three-factor model on Ken French's 25 portfolios sorted by size and book-to-market, then run the Gibbons-Ross-Shanken (GRS) joint test to ask whether either model prices the cross-section.

#### Superplan

Tell Claude what you want to work on in plain language and ask it to `superplan`. (Don't use your harness's built-in `plan` mode; ask for `superplan` instead.)

```text
Using superRA, superplan an asset-pricing study on public Ken French data:
download the factors and the 25 size-B/M portfolios, estimate CAPM and the
Fama-French 3-factor model, and run the GRS joint test. Keep it to a handful
of tasks, and wait until I have read them.
```

Claude looks at the project and proposes three tasks: build the panel, run the regressions and the GRS test, and write up the result. Each task becomes a small file, `task.md`, in the `superRA/` folder, saved in git. The agents read and write these files as they work, so a new session, or you next week, can see what was planned, what is done and what is left.

The agent asks you about decisions it cannot settle from the project, with a recommended answer to each question. It then shows you the tasks and waits, because the request above says so. Without that sentence, it shows you the tasks and starts on them. You read them on the [dashboard](#/01-dashboard).

Here is this study right after planning: three tasks, none of them started. Open it and click a task to read the objective the planner wrote. Read the objectives; if anything is off, leave a comment on the dashboard. The agent sees it with your next message.

[Open the study right after planning →](showcase-after-planning.html)

#### Implement

Now run a task. Ask Claude to work it:

```text
Work @superRA/showcase-analysis.
```

The agent does the task with you. It records the results in the task's file, saves its work in git, and stops often for your comments. When a task is done, it asks whether to run an independent review now, later or not at all, and recommends how deep the review should be.

An **independent review** is done by a second agent that reads only the saved files, the changes and the outputs. An agent that checks its own work repeats its own blind spots: if it dropped half the sample, it may report that everything looks fine. A second reader is more likely to notice a bad merge, a wrong aggregation or an output that cannot be reproduced. Ask for one on a result that matters, or when the agent itself is unsure. How each agent works is in the [implement-task](skills/implement-task/SKILL.md) and [review-task](skills/review-task/SKILL.md) skills.

For a large project with many tasks that can run side by side, ask for `superimplement`. The agent then works without stopping and gives the tasks and reviews to helper agents.

The results of the panel task look like this in its file:

```text
## Results

Built the baseline monthly panel end-to-end from public Ken French data.
The registered step build-panel produces it from the committed raw CSVs
and is fresh in superRA/.repro/lock.json.

- data/ff_panel.parquet: 758 months × 29 columns, indexed by month-end date
  over 1963-07 → 2026-08. Columns: Mkt-RF, SMB, HML, RF plus the 25 portfolio
  excess-return series.
- Merge: 1:1 inner join on the month index, 1202 → 1202 rows, 0 unmatched.
  No within-sample month gaps; no missing values over the baseline sample.
- Factor magnitudes match published scales — market premium 0.602%/mo,
  market volatility 4.46%/mo — so downstream regressions start from clean data.
```

Open this study partway through. The panel task is `approved`, the regression task is `implemented` and waits for a review or your approval, and the writeup is `not-started`. Click the implemented task to see the results already written:

[Open the study partway through →](showcase-mid-implement.html)

#### Read the results

As each task lands, the agent takes up the next one whose prerequisites are done, and you can follow on the dashboard. When every task is approved, the study is ready for the last phase:

[Open the finished study →](showcase-analysis-tree.html)

Click a task to read its objective and its results in place. The [regression task](showcase-analysis-tree.html#/02-analysis) holds the math, the tables, the figures and the verdict of the GRS test. These files are the lasting record. A new session or a coauthor can continue from them without the chat.

The study has three steps that write files and two checks:

| Step or check | What it does |
|---|---|
| Build the monthly portfolio panel | Turns the two downloaded Ken French files into the panel |
| Compare CAPM and FF3 across 25 portfolios | Runs the regressions and the GRS test, and draws the figures |
| Create the interactive alpha explorer | Makes a figure you can explore in the browser |
| Verify the model comparison (check) | Fails if the headline GRS result stops holding |
| Verify the interactive exhibit (check) | Fails if the interactive figure stops matching the estimates |

[Which results are current](#/02-current-results) follows an edit to the second one, from the mark on its card to Build or Accept. The published study here is an offline copy, so you can look at its graph but not build it.

#### Superintegrate

The last phase brings the finished work into your project so that the results stay correct and can be reproduced later. Ask Claude to `superintegrate`. It goes through five stages:

1. **Protect.** You choose which results to keep, and whether a written record is enough or a **drift test** should also guard the result. A drift test is a check that fails when a number moves outside a range that you agreed.
2. **Sync.** If a coauthor changed the project in the meantime, the agent merges both sets of changes by what each was meant to do, instead of line by line.
3. **Mature and consolidate.** One agent writes the lasting record and tidies the tasks. A second agent checks it and lists the cleaning up that the code needs.
4. **Integrate.** You read that list with the finished record. After your approval, the agent carries it out and verifies the results again.
5. **Finish.** The work is merged into the main branch, directly or through a pull request.

The full procedure is in [superintegrate](skills/superintegrate/SKILL.md).

#### Change the plan at any time

A surprise in the results, or a referee's question later, sends the work back to planning, and only the tasks that the change touches are reopened. Say what you want in plain language. To add a task:

```text
Using superplan, add a task under showcase-analysis for a robustness check
on the post-2000 subsample, depending on the regression task.
```

To change what a task should do:

```text
Using superplan, update the regression task to also report Newey-West
standard errors.
```

### Where to go next

- [The dashboard on one page](#/01-dashboard) and [which results are current](#/02-current-results), if you have not read them yet.
- [Workflows](#/05-workflows): each phase in detail, and what you decide in it.
- [Domain skills](#/06-domain-skills): what the agent checks in data analysis, theory, writing, slides and literature reviews.
