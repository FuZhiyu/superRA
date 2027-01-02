---
title: "Quickstart: Your First Workflow"
status: not-started
depends_on:  []
---

## Objective

This page takes one project from the first request to finished results and shows you the dashboard along the way. The steps are the same in Claude Code and Codex. [Install superRA](#/) first.

Two habits help throughout:

- **Say `superra` in your request.** With that word, the agent follows the workflow instead of improvising.
- **Use git, and work on a branch.** Git is the rope in climbing: it lets you explore boldly and catches you when things go south. superRA is built around it, and the agent commits often. To move several lines of work forward at once, use `git worktree`; [worktree-data-sync](#/06-utility-skills/06-worktree-data-sync) keeps the data in the copies the same.

## Bring in a project you already have

Open a session in the project and ask:

```text
Set up superRA for this project and show me the dashboard.
```

The agent goes through the project one stage at a time and stops after each one for your approval. It changes nothing outside a new `superRA/` folder until you agree.

1. **The work so far becomes tasks.** Each task states what the work was meant to achieve and what it found. You read them on the dashboard, and can edit, comment on or delete any of them.
2. **Your scripts become a graph.** The agent records what each script reads and writes, so that superRA knows which script made which result. Stata, R, Python and Julia scripts stay as they are and run with the programs on your computer.
3. **The project goes under git,** if it is not there yet.
4. **A test run, if you want one.** The agent reruns the project in a separate copy to see whether it reproduces your results.

After that, continue with your next question as described below. The full procedure is in the [onboarding](skills/onboarding/SKILL.md) skill.

## Plan new work

The rest of this page follows a small asset-pricing study on public data: estimate the CAPM and the Fama-French three-factor model on Ken French's 25 portfolios sorted by size and book-to-market, then run the Gibbons-Ross-Shanken (GRS) joint test to ask whether either model prices the cross-section. You can start such a study in an empty folder.

Describe the work and ask for `superplan`, not for the plan mode of Claude Code or Codex:

```text
Using superRA, superplan an asset-pricing study on public Ken French data:
download the factors and the 25 size-B/M portfolios, estimate CAPM and the
Fama-French 3-factor model, and run the GRS joint test. Keep it to a handful
of tasks, show me the dashboard, and wait until I have read them.
```

The agent looks at the project and asks you about the decisions that it cannot settle, each with a recommended answer. It then splits the study into three tasks: build the panel, run the regressions and the GRS test, and write up the result. Without the last few words of the request, it would show you the tasks and start on them.

[Open the study right after planning →](showcase-after-planning.html)

**On the dashboard,** the **Tree** view lists the tasks with their status, here **not-started**. Click a task to read its goal. If you want something added or done differently, move the mouse over the paragraph and click **+** to leave a comment. The agent receives it with your next message and updates the task.

![A comment being written under the goal of the regression task, asking for Newey-West standard errors.](../02-dashboard/attachments/comment.webp)

You can also edit the text yourself, or tell the agent in the chat. Each task is a plain text file in the `superRA/` folder.

## Do the tasks together

When you are happy with the plan, point the agent at it:

```text
Work @superRA/showcase-analysis.
```

The agent does the first task, writes the results into the task's file, commits, and stops often for your comments. It then takes up the next task whose prerequisites are done.

[Open the study partway through →](showcase-mid-implement.html)

**On the dashboard,** the page updates while the agent works. In the study above, the panel task is **approved**, the write-up is **not-started**, and the regression task is **implemented**: done, and waiting for you. Click it to read the results. They can include interactive exhibits, such as the [grid of alphas](showcase-analysis-tree.html#/02-analysis) in the finished study.

**Look inside any file.** In your own project, hold the mouse over a data set to see its first rows, and click a figure or table to see the script and the data behind it.

**You decide when a task is finished.** Press **✓ Approve** on its page, or ask for an **independent review** first. A second agent then reads only the committed files, the changes and the outputs. An agent that checks its own work repeats its own blind spots: if it dropped half the sample, it may report that everything looks fine. Ask for a review of any result that you will build on. [How deep it goes](#/04-workflows/02-implement) is your choice too.

**Hand over when you trust the plan.** Ask for `superimplement`, and the agent works through the tasks without stopping, with helper agents for the work and for the reviews. You can follow it on the dashboard. A comment that you leave there reaches the agent with your next message.

## Trace and rebuild the results

For each script that it keeps, the agent records which files the script reads and which it writes. superRA uses this record to link every table and figure to its script, its data and the raw files, and to show what has to run again after an edit.

[Open the finished study →](showcase-analysis-tree.html)

**On the dashboard,** press **Graph**. Each card is a **step,** one script with the files that it reads and writes, or a **check,** which tests a result. An arrow leads from the step that writes a file to those that read it.

![Part of the graph: the step that runs 02_analysis.py is marked stale, and arrows lead to a step and a check that are marked affected.](../02-dashboard/attachments/graph-after-edit.webp)

*After one line of `02_analysis.py` is edited, the step that runs it is **stale**, and the step and the check that use its results are **affected**.*

superRA marks the results and leaves the choice to you: **Build** runs the scripts again, and **Accept** keeps the result when you know that the change cannot alter it. [From raw data to results](#/03-reproduction) explains the idea and follows this edit to the end. The study linked above is an offline copy, so you can look at its graph but not build it.

To know in advance, ask:

```text
Which results would change if I edit 02_analysis.py?
```

## Bring the finished work into your project

When the tasks are approved, ask the agent to `superintegrate`. You decide twice:

1. **Which results to keep, and how to protect them.** A written record is often enough. For a headline number, add a **drift test,** a check that fails when the number moves outside a range that you agreed.
2. **How the code is tidied.** By then, the agent has merged what your coauthors changed in the meantime and written the lasting record. You read that record with a list of proposed changes to the code.

After your approval, the agent makes the changes, verifies the results again, and merges the work or opens a pull request. The page on [integrating](#/04-workflows/03-integrate) goes through it stage by stage.

## Change course at any time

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

## Where to go next

- **For daily use:** [the dashboard on one page](#/02-dashboard) and [reproduction, from raw data to results](#/03-reproduction).
- **For your part in each phase:** [workflows](#/04-workflows).
- **For what the agent checks** in data analysis, theory, writing, slides and literature reviews, see [domain skills](#/05-domain-skills).
