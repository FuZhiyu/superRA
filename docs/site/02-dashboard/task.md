---
title: "The Dashboard on One Page"
status: not-started
depends_on: []
---

## Objective

The dashboard is where you follow the work and step in: read a result, comment on it, approve it, or have it run again. Ask the agent to "open the dashboard". It updates itself while you both work, and shows two things.

- A **task** is one piece of the research, such as "build the monthly panel". It holds the goal, the method, the results, and smaller tasks.
- A **step** is one script that superRA can run for you. It reads files, its **inputs**, and writes files, its **outputs**. A **check** is a script that tests a result and writes no file. Checks are counted separately, as in "3 steps, 2 checks".

**Tree** lists the tasks, for reading. **Graph** draws the steps and checks, with an arrow wherever one uses a file that another wrote. Other pages call it the *reproduction graph*.

![Tree view, with numbers 1 to 7 on its main parts.](attachments/tree-numbered.webp)

*Tree view of the example study, just after an edit to `02_analysis.py`.*

<details><summary>Full-size picture</summary>
<div style="overflow-x:auto"><img src="attachments/tree-numbered.webp" alt="Tree view at full size, with numbers 1 to 7." width="1360" style="max-width:none"></div>
</details>

![Graph view, with numbers 8 to 12 on its main parts.](attachments/graph-numbered.webp)

*Graph view of the same study, with the edited step selected.*

<details><summary>Full-size picture</summary>
<div style="overflow-x:auto"><img src="attachments/graph-numbered.webp" alt="Graph view at full size, with numbers 8 to 12." width="1360" style="max-width:none"></div>
</details>

| | You want to | Where |
|---|---|---|
| 1 | See how far the project is and whether any result is stale | The line under the project title |
| 2 | Find a task, step or file, or show only some of them | **Find**, or the key `/`; **Filter** has choices such as **Awaiting review** and **Needs a rebuild** |
| 3 | Switch between reading and tracing | **Tree** and **Graph** |
| 4 | Read a task | Click its row. **▸** shows its subtasks. |
| 5 | Edit the task yourself, or send it to a coauthor | **Open `task.md`**; **Share**, described below |
| 6 | See only the work a task depends on, or the work that depends on it | **What this needs** and **What this affects** |
| 7 | Ask for a change to a paragraph | Move the mouse over it and click **+**. The agent sees your comment with the next message that you send it. Click **Resolve** when it is done. |
| | Approve a finished task | **✓ Approve** on its page, then **Approve** once more. **Undo approval** takes it back. [More](#/09-reference/01-controls-and-marks) |
| 8 | Look up a mark or color | **Status key**, or the [reference](#/09-reference/01-controls-and-marks) |
| 9 | Show the steps inside a task | The arrow at the right of the task's card |
| 10 | See what a step reads and writes | Click its card, then click a file to look inside it |
| 11 | See why a result is stale | The sentence under the step's name |
| 12 | Make a result fresh again | **Build** or **Accept**, explained on [the next page](#/03-reproduction) |

## Look inside the data and the results

**Hold the mouse over a file, task or step** for a quick look. A data set shows its first rows with the type of each column, a task the start of its objective and results, and a step its inputs and outputs.

<img src="attachments/quick-look.webp" alt="A quick look at the monthly panel: its state, its path, and the first five rows and columns." width="440">

**Click a file, figure or table** to open its page. It shows a larger preview, the step that wrote the file, and the steps and checks that use it. From a figure you can therefore go back to its script, to the data that the script read, and on to the raw files.

| Kind of file | Preview |
|---|---|
| Data in CSV, Stata, Parquet, Arrow or Feather format | The first 50 rows and 24 columns |
| LaTeX table | The finished table |
| PDF | One page at a time |
| Picture, notebook, code, Markdown or web page | The file as you would read it |

**Results can hold interactive exhibits.** Ask for one when a fixed figure is not enough, as in "make an interactive explorer of these alphas". It appears in the task's results, beside the text that it supports, and still works in a copy that you share. A script makes it from the saved estimates, so you can trace it and see when it is stale, like any other figure. [More on interactive exhibits](#/06-utility-skills/05-communicate)

![An interactive grid of 25 portfolio alphas in the results of the example study, with one portfolio selected.](attachments/interactive-exhibit.webp)

*In the example study, a click on a portfolio compares the two models. [Try it](showcase-analysis-tree.html#/02-analysis).*

## Send a copy, or read on your phone

**Share** saves a task as one web page that opens in any browser.

- **Before you send it, look for confidential data and unpublished results.** It holds the text, figures, attached files and the last lines that each script printed.
- **The receiver can only read it:** no comments, no builds and no updates. After more work, [send a new file](#/09-reference/04-share).

**On a phone,** you can use the dashboard while your computer is on. First read [the warning about restricted data and the setup](#/09-reference/05-phone). Then ask the agent for "a private dashboard link".

## The words beside a task and a step

A task's status says **how far the work has come**.

| Status | Meaning |
|---|---|
| **not-started**, **in-progress** | Waiting, or being worked on |
| **implemented** | Done, and waiting for a review or your approval. **Tasks that depend on it can already start.** |
| **revise** | Sent back with comments |
| **approved** | Finished. The note beside it says who checked the task: the researcher, a separate reviewer or the agent only. |
| **postponed** | Set aside for now. To set a task aside, ask the agent to postpone it. **Tasks that depend on it wait** until you resume it. |

A step's state says **whether its result still matches the code and data**, such as **fresh** or **stale**. The two are separate: in the pictures the analysis task is approved, yet one of its steps is stale after the edit.
