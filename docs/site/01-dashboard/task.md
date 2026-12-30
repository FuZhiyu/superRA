---
title: "The Dashboard on One Page"
status: not-started
depends_on: []
---

## Objective

Ask the agent to "open the dashboard". It opens in your browser and updates itself while you work. It shows two things.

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
| 1 | See how far the project is and whether any result is out of date | The line under the project title |
| 2 | Find a task, step or file, or show only some of them | **Find**, or the key `/`; **Filter** has choices such as **Awaiting review** and **Needs a rebuild** |
| 3 | Switch between reading and tracing | **Tree** and **Graph** |
| 4 | Read a task | Click its row. **▸** shows its subtasks. |
| 5 | Edit the task yourself, or send it to a coauthor | **Open `task.md`**; **Share**, described below |
| 6 | See only the work a task depends on, or the work that depends on it | **What this needs** and **What this affects** |
| 7 | Ask for a change to a paragraph | Move the mouse over it and click **+**. The agent sees your comment with the next message that you send it. Click **Resolve** when it is done. |
| | Approve a finished task | **✓ Approve** on its page, then **Approve** once more. **Undo approval** takes it back. [More](#/04-reference/01-controls-and-marks) |
| 8 | Look up a mark or color | **Status key**, or the [reference](#/04-reference/01-controls-and-marks) |
| 9 | Show the steps inside a task | The arrow at the right of the task's card |
| 10 | See what a step reads and writes | Click its card, then click a file to look inside it |
| 11 | See why a result is out of date | The sentence under the step's name |
| 12 | Bring a result up to date | **Build** or **Accept**, explained on [the next page](#/02-current-results) |

**To find the script behind a figure,** click the figure in a task's results. Its page names the step that made it. Hold the mouse over a file, task or step for a quick look.

## Send a copy, or read on your phone

**Share** saves a task as one web page that opens in any browser.

- **Before you send it, look for confidential data and unpublished results.** It holds the text, figures, attached files and the last lines that each script printed.
- **The receiver can only read it:** no comments, no builds and no updates. After more work, [send a new file](#/04-reference/04-share).

**On a phone,** you can use the dashboard while your computer is on. First read [the warning about restricted data and the setup](#/04-reference/05-phone). Then ask the agent for "a private dashboard link".

## The words beside a task and a step

A task's status says **how far the work has come**.

| Status | Meaning |
|---|---|
| **not-started**, **in-progress** | Waiting, or being worked on |
| **implemented** | Done, and waiting for a review or your approval. **Tasks that depend on it can already start.** |
| **revise** | Sent back with comments |
| **approved** | Finished. The note beside it says who checked the task: the researcher, a separate reviewer or the agent only. |
| **postponed** | Set aside for now. To set a task aside, ask the agent to postpone it. **Tasks that depend on it wait** until you resume it. |

A step's state says **whether its result is current**, such as **fresh** or **stale**. The two are separate: in the pictures the analysis task is approved, yet one of its steps is stale after the edit.
