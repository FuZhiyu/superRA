---
title: "Controls and Marks"
status: not-started
depends_on: []
---

## Objective

This page lists every control and mark on the dashboard, by area of the screen. The [dashboard on one page](#/02-dashboard) introduces the ones you use every day.

## The top of the page

| Control | What it does |
|---|---|
| The line under the title | Counts the approved tasks, then the results that need attention, as in `3/3 tasks approved · 1 stale, 3 affected` |
| **⎇** list | Switches between copies of the project. It appears only when git keeps several working copies of it (*worktrees*). On a phone or tablet, the name of the current copy stands beside the title; tap the title to open the list. If the copy you are looking at was removed, the list says **Not available** and offers the others. |
| **VS Code** | Opens the current task's file in VS Code. It works only on the computer that runs the dashboard. |
| **Find** | Searches titles, task text, steps and files. The keys `/` and Ctrl-K (Cmd-K on a Mac) open it. Arrow keys move, Enter opens, Escape closes. |
| **Filter** | Shows only part of the project, as listed further down. While filters are on, the button shows how many. |
| **Tree**, **Graph** | Switch the view and keep the open page |
| **Hide sidebar** | In Tree, gives the whole width to the page you are reading |
| **Details** | In Graph, hides or shows the page beside the graph |
| **◑** | Switches between light and dark colors |

While a build runs, and after it ends, a message appears under this row. [Build, Accept and Stop](#/09-reference/02-build-accept-stop) explains it.

The page updates itself when a task, a script, a data file or a comment changes, usually within a few seconds. The browser tab shows the name of the open task. The web address records the page, the view and the filters, so a copied address brings them back.

## The task list

- **Click a row** to open the task. The arrow **▸** shows its subtasks.
- **The list follows the task you are reading.** Opening a task from anywhere unfolds the tasks above it and scrolls to its row. When the page updates itself, open branches stay open and the row stays where it is.
- **The colored label** is the task's status. The marks after it count the results in the task that need attention. A small number counts open comments.
- **Attachments** holds the task's own files, such as figures.
- **Right-click a row,** or click its **⋯**, for a menu that shows only this part of the project, hides it, or shows what the task needs and affects.
- **The pin** keeps the list open. Without the pin, the list slides away until you move the mouse to the left edge. Drag the edge to change its width.
- **The keyboard works too:** arrow keys move, Enter opens.

## Filter

Filters apply to Tree and Graph alike. While one is on, a bar shows what is selected and how much matches, as in `1 of 4 tasks · 4 of 5 steps`. **Clear** removes every filter.

| Filter | Shows |
|---|---|
| **Active work** | Tasks that are not started, in progress, or sent back |
| **Awaiting review** | Tasks that are implemented but not approved |
| **Needs a rebuild** | Steps that are stale, missing, failed or never run, and the steps they affect |
| **Hide shelved** | Everything except archived and postponed tasks |
| **Task status**, **Step state** | The statuses or states you tick. **only** keeps one and drops the others; **all** and **none** tick or clear a group. For a status, **is not** leaves out the ones you tick. |
| **Task subtree** | A task and its subtasks (**under**), or everything else (**not under**) |
| **Dependencies of a task or step**, **of a file** | What it needs, what it affects, or both |

To find a filter faster, type in the box at the top of the list, for example a task's name. The signs beside a match mean: **in**, show only this part of the project; **⇡**, what it needs; **⇣**, what it affects; **⇅**, both.

You can use several filters together. With **Awaiting review** and **Needs a rebuild** both on, you see only tasks that wait for review and have a result to rebuild. If you tick both **stale** and **failed** under **Step state**, you see steps in either state.

Click an entry in the bar to change it, or its **×** to remove it. A task that is shown faintly does not match; it is there to show where a match sits. If a filter hides the task you are reading, a note above it says so.

## A task's page

| Control | What it does |
|---|---|
| **← Back**, and the path beside it | Return to the page before, or go to a task above this one |
| **Open `task.md`** | Opens the task's file in the program you use for such files. In a copy published on GitHub, the button is **GitHub** and opens the file there. |
| **Share** | Saves this task and its subtasks as [one web page](#/09-reference/04-share) |
| **What this needs**, **What this affects** | Filter the project to the work before or after this task |
| **▶ Build** | Rebuilds the task's results that are not fresh, after any earlier step in another task that they need |
| **✓ Approve**, **Undo approval** | Mark the task as checked by you, or take an approval back, as described below |
| **Dependencies** | Lists the tasks and files on either side |
| A heading in the text | Folds or unfolds its section. This tab remembers each choice. Subsections start open unless the author [marks one to start folded](skills/communicate/references/markdown.md#task-headings-and-folds). |
| **Contents** | Lists the headings in this task, even inside folded sections. The highlight follows your place. Choose a heading to jump there and open any folded parents. The up arrow returns to the task title. |
| **Reproduction** | A small graph of the task's own steps, with their inputs and outputs. **−**, **+** and **Fit** change its size. **Enlarge** opens it over the page, and Escape closes it. After a click on a step in it, **Show step card** leads to the step in the text, and **Clear** ends the selection. |
| **What changed** | Each file that changed since the last run, with the steps it reached and the lines that changed. It covers the subtasks too, and appears only if something changed. |
| **Command**, on a step in the text | Shows what superRA types to run it. **Show in graph** finds the step in the small graph. |
| **YAML declaration** | Shows the lines in the task file that define the step |
| **Subtasks** | Lists the tasks inside this one |

**Move around a long task.** If the list is hidden, select **Contents** above the task. The floating list closes when you choose a heading. On a wide page, **Pin** keeps it beside the text and **Unpin** lets it float again. Use ↑ and ↓ to move, Home and End to reach the first and last headings, Enter to jump and Escape to close.

**Comments.** Move the mouse over a paragraph, table or figure and click **+**. **Comment** or Ctrl-Enter (Cmd-Enter on a Mac) saves it, and Escape cancels. **Edit** changes a saved comment. **Resolve** marks it as dealt with; it stays under its paragraph, and **Unresolve** opens it again. **Delete** removes it at once, without a further question. The number beside a section's heading counts its open comments. Click the number on a folded subsection to read the first one. Comments are saved in the project beside the task, with the name git uses for you. If the paragraph is rewritten, the comment stays at the same place in the section.

**The agent receives your comments with your next message,** whatever that message is about. It is told the task, the start of the paragraph, the author and the text. Until you send a message, it does nothing about them. In one session it receives each open comment once, also when it moves to another working copy, and again if you change the text or open a resolved comment again. Resolved comments are left out. The agent says what it did about each comment and leaves **Resolve** to you. If many are new, it receives the newest, at most ten, with the number of the others and the command that lists them. If a comments file cannot be read, or is stored online only, for example in Dropbox, the agent is told which one. If git keeps several working copies of the project (*worktrees*), write the comment in the copy where the agent works.

**Approving a task.** Once a task is **implemented** and you have checked it, click **✓ Approve**. A panel says whether its results are fresh and names those that are not. You can approve it either way with a second click on **Approve**. **Undo approval** sets the task back to **implemented**.

- **An open review finding marked `[BLOCKING]` prevents approval.** The panel shows the finding. **Go to the review notes** opens the section even if you folded it.
- **If the task's file changes while the panel is open,** nothing is saved. The panel says so, and you decide again after reading the task.
- **A task with subtasks has no button,** because its status follows from theirs.
- **The agent is told once, with your next message,** unless your change is committed by then. It includes the changed files in its next commit. After **Undo approval**, it approves the task again only when you ask.

**Who checked an approved task** is written beside the word **approved**.

| Note | Meaning |
|---|---|
| checked by the researcher | A person approved it, here or by telling the agent |
| checked by a separate reviewer | An agent that did not do the work reviewed it |
| checked by the agent only | The agent that did the work checked it itself |
| No note | Nobody recorded who checked, as for tasks approved before superRA kept this, or the task has subtasks |

Unless the note already names the researcher, you can still click **✓ Approve** to put your own check on record.

**Links in the text.** A small label with an icon stands for a task, step or file, and shows its current state. Click it to open the page. Hold the mouse over it for a quick look:

- **A task** shows its status and how its Objective and Results begin.
- **A step** shows its purpose, its state and the reason for it, and what it reads and writes.
- **A file** shows its first rows, first lines or first page.

The cards in lists and the boxes in the graph give the same quick look.

**Equation numbers.** A number such as (3) or equation (3) in the text is a link when the same task has an equation with that number. Hold the mouse over it to see the equation, or click it to go there. The agent [numbers the equations](skills/communicate/references/markdown.md#math-renders-through-katex) it refers to.

**Files shown inside the text.** The agent can place a PDF, a table or an interactive page in the text itself. **Expand** enlarges it, and **Open in new tab** and **Download** do what they say.

## A step's page

It names the task, the state and the reason for that state, then lists the command, the outputs and the inputs. An arrow under an output leads to the steps that use it.

| Control | What it does |
|---|---|
| **▶ Build**, or **▶ Run check** | [Runs the step](#/09-reference/02-build-accept-stop) if it is not fresh, after any earlier step that needs it. A check always runs. |
| **Accept** | Keeps a stale result without running it. The button is absent when [Accept is not allowed](#/09-reference/02-build-accept-stop). |
| **Go to its cause** | On an affected step, opens the earlier step that caused it |
| **What this needs**, **What this affects** | Filter the project to the work before or after this step |
| **View declaration** | Shows the lines that define the step. **← Back to task** or **← Back to file** returns. |
| **Copy command** | Copies the command, to run it yourself |
| **What changed** | Each input or setting that differs from the last run, with the lines that changed. It appears only if something did. |
| **Parameters**, **Declared command** | The settings passed to the script, and the command as written in the task file. They appear only if the step has them. |
| **Show … more**, **View all**, **+1** | Show the rest of a long list of files or steps |
| **Run log** | What the script printed when its last run failed |
| **Run & evidence** | When it last ran, what it printed, and the reason if it was accepted |

## A file's page

Click a file, or a figure or table in a task's results. The page shows a preview, the step it is an **Output of**, the checks that read it, and the steps it is **Used by**.

- **What this needs** and **What this affects** filter the project to the steps before or after this file.
- **Tables** (CSV, Stata, Parquet, Arrow, Feather) show up to the first 50 rows and 24 columns. A quick look shows five by five.
- **PDF files** have arrows for the pages. LaTeX tables appear as tables. Pictures, code, Markdown, notebooks and web pages also have a preview.
- **Open file** opens it in the program you use for that kind of file. When you open the dashboard from another device, the button shows the file in the page instead.
- **Technical details** holds the fingerprints superRA compares.
- **Find a step or task…** searches a long list of steps that use the file.
- **On an attachment,** **Open** or **Open in new tab** opens it, **Download** saves a copy, and **Back to task** returns.
- **Retry** loads a preview again after it failed.

A **cloud** marks a file that Dropbox, iCloud or a similar service keeps online only. A step may need you to [get the file first](#/09-reference/02-build-accept-stop).

## The graph

- **Click** a task or step to open its page. Its inputs and outputs appear beside it, and the cards it is directly linked to stay bright. **Click a file** to follow it, or an **arrow** to list the files it carries. **Close connection** closes that list.
- **The arrow button on a task** shows or hides the steps inside.
- **Hold the mouse** over a step or a task's title for a quick look. For a step that is not fresh, it gives the reason. **What changed**, on the step's page, shows the lines.
- **▶ Build** on a task's card, and **▶** on a step you point at or select, open the [Build panel](#/09-reference/02-build-accept-stop).
- **Move and zoom:** drag to move; pinch or Ctrl-scroll, or use **−** and **+**, to zoom. **Fit** shows everything. **Overview** also folds the tasks and removes the filters. After a click on an empty part of the graph, the arrow keys move it, `+` and `-` zoom, `0` fits it, and `c` centers the selected card.
- **Drag the bar** between the graph and the page to change their widths.
- **Clear filters and reveal** appears when a filter hides the card you selected.
- **Files** hides or shows arrows by the type of file they carry.
- **Open in Tree** opens the same page in Tree, and **Locate in graph** moves the graph to the selected card. On a phone, **Back to graph** returns from the page.
- **A count such as `2 warnings` or `1 error`** appears above the graph when something needs attention. Click it for the list.
  - **A warning** points to something to check and does not block the other steps. The most common one names a raw data file that is not on this computer: "depends on …, which no step produces and which is not on disk". If the name and folder are right, nothing is wrong with the step, and you only need to [get the file](#/09-reference/02-build-accept-stop).
  - **An error** means that a step is defined wrongly, for example that two steps write the same file. Ask the agent to repair it. Until then, superRA refuses every build that includes a step of this task or needs its outputs, so also a build of the whole project. Other tasks can be built.

## Marks and colors

A round mark belongs to a step and a square one to a check. **Status key**, above the graph, shows them all with the number of steps in each state.

<img src="../../02-dashboard/attachments/status-key.webp" alt="The Status key: a table of the marks, what each word means and what to do about it." width="560">

*The Status key for the example study after the edit. The highlighted rows are the states that occur in it.*

| Color of a card | State |
|---|---|
| Green | **fresh**, **passed** or **accepted** |
| Amber | **stale** |
| White with an amber edge | **affected** |
| Red | **failed** |
| Gray | **missing** or **never run** |
| Purple | **unverified**. The words **not on disk** beside it mean that a raw data file is not on this computer. |

- **An orange outline** marks the card you selected. **Orange arrows** are the files that go into it and out of it; the other arrows and cards fade. **The label above the graph** names the selection, and may add how many steps and checks are highlighted, as in `2 of 5 steps and checks`.
- **A moving outline** marks a step that is running. **✕ 1 error** in red, on a task's card, means that one of its steps is defined wrongly.
- **A solid line** is a file that one step writes and another reads. **A dashed line** links two tasks where one must wait for the other but reads none of its files. **Cycle** on a card means that tasks or steps wait for each other in a loop, which the agent has to remove.
- **The time on a card** is how long its last successful run on this computer took.
- **Three kinds of card:** a large white frame is a task, a card with a colored left edge is a step, and a card with round corners is a check.

| Beside a file | Meaning |
|---|---|
| A small round or square mark, such as a half-filled amber circle | The state of the step that writes the file; the half-filled circle means that this step is stale. On a raw data file or a script, it means that the file itself has changed. A file without a mark needs no attention. |
| A circle with a line through it, or **Missing here** | On a raw data file: it is not on this computer. On an output: at least one output of the step that writes it is not here; the step's page names the file. |
| The name of a step, often cut short, as in `Build the mont…` | The step that writes this input. Click the file to open its page, which names the step in full. |
| `→ 2` | Two steps read it |
| `final` | No step reads it |
| `external` | No step writes it; it comes from outside the project's scripts |
| `script` | It is code |
| **changed** | It differs from the version of the last successful run |
| **no saved run**, **no saved version** | superRA has nothing to compare it with |

After an input is added to a step, its page says that the step definition differs from the saved run.

| Task status | Color | Meaning |
|---|---|---|
| **not-started** | Gray | Waiting |
| **in-progress** | Blue | Being worked on |
| **implemented** | Yellow | Done, with a review or your approval still open. Tasks that depend on it can start. |
| **revise** | Red | Sent back with comments |
| **approved** | Green | Finished, with a note that says who checked it |
| **postponed** | Blue-gray | Set aside for now. Tasks that depend on it wait. |
| **archived** | Pale gray | Dropped |

**When the next task can start.** Every task it depends on must be **implemented**, **revise** or **approved**; your approval is not required. A task that is **not-started**, **in-progress** or **postponed** makes the next one wait. An **archived** task does not, but superRA warns that the next one still depends on it.

**To set a task aside,** ask the agent to postpone it, or click **Open `task.md`** and write `postponed` after `status:`. To resume it, set it back to `not-started`.

[Task files and statuses](#/06-utility-skills/01-task-tree) explains who sets a status, how a parent task gets its own, and what happens to tasks that wait for a postponed or archived one.
