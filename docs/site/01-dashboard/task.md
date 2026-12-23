---
title: "The Dashboard on One Page"
status: not-started
depends_on: []
---

## Objective

Ask the agent to "open the dashboard". It opens in your browser and updates itself while you and the agent work.

The dashboard shows two kinds of things.

- A **task** is one piece of the research, such as "build the monthly panel". Its page holds the goal, the method with its steps, the results, and any smaller tasks inside it.
- A **step** is one script that superRA can run for you. It reads files, its **inputs**, and writes files, its **outputs**. A **check** is a step that tests a result and writes no file.

**Tree** lists the tasks, for reading. **Graph** draws the steps, with an arrow wherever one step uses a file that another wrote.

![Tree view, with numbers 1 to 7 on its main parts.](attachments/tree-numbered.webp)

*Tree view of the example study, just after an edit to `02_analysis.py`. To enlarge a picture, click the line below it, then scroll it sideways.*

<details><summary>Show the Tree picture at full size</summary>
<div style="overflow-x:auto"><img src="attachments/tree-numbered.webp" alt="Tree view at full size, with numbers 1 to 7." width="1360" style="max-width:none"></div>
</details>

![Graph view, with numbers 8 to 12 on its main parts.](attachments/graph-numbered.webp)

*Graph view of the same study, with the edited step selected.*

<details><summary>Show the Graph picture at full size</summary>
<div style="overflow-x:auto"><img src="attachments/graph-numbered.webp" alt="Graph view at full size, with numbers 8 to 12." width="1360" style="max-width:none"></div>
</details>

| | You want to | Where |
|---|---|---|
| 1 | See how far the project is and whether any result is out of date | The line under the project title |
| 2 | Find a task, step or file, or show only some of them | **Find**, or the key `/`; **Filter** beside it has ready-made choices such as **Awaiting review** and **Needs a rebuild** |
| 3 | Switch between reading and tracing | **Tree** and **Graph** |
| 4 | Read a task | Click its row |
| 5 | Edit the task yourself, or send it to a coauthor | **Open `task.md`** opens its file; **Share** saves the task as one web page that opens anywhere |
| 6 | See only the work a task depends on, or the work that depends on it | **What this needs** and **What this affects** |
| 7 | Ask for a change to a paragraph | Move the mouse over it and click **+**. The agent sees your comment when it next reads the task. Nobody is notified, so tell the agent to look. Click **Resolve** when it is done. |
| 8 | Look up a mark or color | **Status key** |
| 9 | Show the steps inside a task | The arrow at the right of the task's card |
| 10 | See what a step reads and writes | Click its card, then click a file to look inside it |
| 11 | See why a result is out of date | The sentence under the step's name |
| 12 | Bring a result up to date | **Build** or **Accept**, explained on [the next page](#/02-current-results) |

To find the script behind a figure, click the figure in a task's results. Its page names the step that made it. The small labels in the text are links to tasks, steps and files. Hold the mouse over a file for a quick look.

**To move around,** click **▸** beside a task to show its subtasks. **← Back** returns to the page you had open before. In Graph, drag to move, **−** and **+** to zoom, and **Fit** to see everything. **Clear** ends a filter.

## The words beside a task and a step

A task's status says **how far the work has come**.

| Status | Meaning |
|---|---|
| **not-started**, **in-progress** | Waiting, or being worked on |
| **implemented** | Done, and waiting for a review or your approval |
| **revise** | Sent back with comments |
| **approved** | Finished |

A step's state says **whether its result is current**: **fresh** (or **passed**, for a check) when it is, and another word, explained on the next page, when it is not. The two are separate. In the pictures the analysis task is approved, yet one of its steps is stale, because the script was edited after the approval.

Every control and mark is in the [reference](#/04-reference/01-controls-and-marks).
