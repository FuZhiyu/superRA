---
title: "Controls and Marks"
status: not-started
depends_on: []
---

## Objective

This page lists every control and mark on the dashboard, by area of the screen. The [dashboard on one page](#/01-dashboard) introduces the ones you use every day.

## The top of the page

| Control | What it does |
|---|---|
| The line under the title | Counts the approved tasks, then the results that need attention, as in `3/3 tasks approved · 1 stale, 3 affected` |
| **⎇** list | Switches between copies of the project. It appears only when git keeps several working copies of it (*worktrees*). |
| **VS Code** | Opens the current task's file in VS Code. It works only on the computer that runs the dashboard. |
| **Find** | Searches titles, task text, steps and files. The keys `/` and Ctrl-K (Cmd-K on a Mac) open it. Arrow keys move, Enter opens, Escape closes. |
| **Filter** | Shows only part of the project, as listed further down. While filters are on, the button shows how many. |
| **Tree**, **Graph** | Switch the view and keep the open page |
| **Hide sidebar** | In Tree, gives the whole width to the page you are reading |
| **Details** | In Graph, hides or shows the page beside the graph |
| **◑** | Switches between light and dark colors |

While a build runs, and after it ends, a message appears under this row. [Build, Accept and Stop](#/04-reference/02-current-build-accept-stop) explains it.

The page updates itself when a task, a script, a data file or a comment changes, usually within a few seconds. The browser tab is named after the open page. The web address records the page, the view and the filters, so a copied address brings them back.

## The task list

- **Click a row** to open the task. The arrow **▸** shows its subtasks.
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
| **Task status**, **Step state** | The statuses or states you tick. **only** keeps one and drops the others. For a status, **is not** leaves out the ones you tick. |
| **Task subtree** | A task and its subtasks (**under**), or everything else (**not under**) |
| **Dependencies of a task or step**, **of a file** | What it needs, what it affects, or both |

Click an entry in the bar to change it, or its **×** to remove it. Two different filters narrow each other. Two values of the same filter add up. A task that is shown faintly does not match; it is there to show where a match sits. If a filter hides the task you are reading, a note above it says so.

## A task's page

| Control | What it does |
|---|---|
| **← Back**, and the path beside it | Return to the page before, or go to a task above this one |
| **Open `task.md`** | Opens the task's file in the program you use for such files. In a copy published on GitHub, the button is **GitHub** and opens the file there. |
| **Share** | Saves this task and its subtasks as [one web page](#/04-reference/04-share) |
| **What this needs**, **What this affects** | Filter the project to the work before or after this task |
| **▶ Build** | Brings the task's results up to date, including earlier steps in other tasks that they depend on |
| **Dependencies** | Lists the tasks and files on either side |
| A section's heading | Folds or unfolds the section |
| **Reproduction** | A small graph of the task's own steps, with their inputs and outputs. **−**, **+** and **Fit** change its size. **Enlarge** opens it over the page, and Escape closes it. |
| **Command**, on a step in the text | Shows what superRA types to run it. **Show in graph** finds the step in the small graph. |
| **YAML declaration** | Shows the lines in the task file that define the step |
| **Subtasks** | Lists the tasks inside this one |

**Comments.** Move the mouse over a paragraph, table or figure and click **+**. **Comment** or Ctrl-Enter (Cmd-Enter on a Mac) saves it, and Escape cancels. A saved comment can be edited, or marked **Resolve** once dealt with. **Delete** removes it at once, without a further question. The number beside a section's heading counts its open comments. Comments are saved in the project beside the task, with the name git uses for you. If the paragraph is rewritten, the comment stays at the same place in the section.

**Links in the text.** A small label with an icon stands for a task, step or file, and shows its current state. Click it to open the page. Hold the mouse over a file for a quick look.

**Files shown inside the text.** The agent can place a PDF, a table or an interactive page in the text itself. **Expand** enlarges it, and **Open in new tab** and **Download** do what they say.

## A step's page

It names the task, the state and the reason for that state, then lists the command, the outputs and the inputs. An arrow under an output leads to the steps that use it.

| Control | What it does |
|---|---|
| **▶ Build**, or **▶ Run check** | [Runs the step](#/04-reference/02-current-build-accept-stop) if it is out of date, after any earlier step that needs it. A check always runs. |
| **Accept** | Keeps a stale result without running it. The button is absent when [Accept is not allowed](#/04-reference/02-current-build-accept-stop). |
| **Go to its cause** | On an affected step, opens the earlier step that is out of date |
| **View declaration** | Shows the lines that define the step |
| **Copy command** | Copies the command, to run it yourself |
| **Parameters**, **Declared command** | The settings passed to the script, and the command as written in the task file. They appear only if the step has them. |
| **Show … more**, **View all** | Shows the rest of a long list of files or steps |
| **Run log** | What the script printed when its last run failed |
| **Run & evidence** | When it last ran, what it printed, and the reason if it was accepted |

## A file's page

Click a file, or a figure or table in a task's results. The page shows a preview, the step it is an **Output of**, the checks that read it, and the steps it is **Used by**.

- **Tables** (CSV, Stata, Parquet, Arrow, Feather) show up to the first 50 rows and 24 columns. A quick look shows five by five.
- **PDF files** have arrows for the pages. LaTeX tables appear as tables. Pictures, code, Markdown, notebooks and web pages also have a preview.
- **Open file** opens it in the program you use for that kind of file. When you open the dashboard from another device, the button shows the file in the page instead.
- **Technical details** holds the fingerprints superRA compares.
- **Download** saves a copy of an attachment. **Retry** loads a preview again after it failed.

A **cloud** marks a file that Dropbox, iCloud or a similar service keeps online only. superRA never downloads it.

## The graph

- **Click** a task or step to open its page. Its inputs and outputs appear beside it, and the cards it is directly linked to stay bright. **Click a file** to follow it, or an **arrow** to list the files it carries.
- **The arrow button on a task** shows or hides the steps inside.
- **Hold the mouse** over a step that is not current to read why.
- **▶** appears on a step you point at or select, and starts a build.
- **Move and zoom:** drag to move; pinch or Ctrl-scroll, or use **−** and **+**, to zoom. **Fit** shows everything. **Overview** also folds the tasks and removes the filters. After a click on the graph, the arrow keys move it, `0` fits it, and `c` centers the selected card.
- **Drag the bar** between the graph and the page to change their widths.
- **Clear filters and reveal** appears when a filter hides the card you selected.
- **Files** hides or shows arrows by the type of file they carry.
- **Open in Tree** opens the same page in Tree, and **Locate in graph** moves the graph to the selected card. On a phone, **Back to graph** returns from the page.
- **A count of errors or warnings** appears above the graph when a step is defined wrongly, for example when two steps write the same file. Click it for the list, and ask the agent to repair it. Steps with an error cannot be built.

## Marks and colors

A round mark belongs to a step and a square one to a check. **Status key**, above the graph, shows them all with the number of steps in each state.

<img src="../../01-dashboard/attachments/status-key.webp" alt="The Status key: a table of the marks, what each word means and what to do about it." width="560">

*The Status key for the example study after the edit. The highlighted rows are the states that occur in it.*

- **A card filled with color** shows its own state: green when it is current, amber when something in it changed, red when it failed. **A white card with an amber edge** has not changed itself and is affected by an earlier step.
- **A moving outline** marks a step that is running. **A red border** marks a card with an error.
- **A solid line** is a file that one step writes and another reads. **A dashed line** links two tasks where one must wait for the other but reads none of its files. **Cycle** on a card means that tasks or steps wait for each other in a loop, which the agent has to remove.
- **The time on a card** is how long the last run on this computer took.
- **Three kinds of card:** a large white frame is a task, a card with a colored left edge is a step, and a card with round corners is a check.
- **Beside a file,** `→ 2` means that two steps read it, `final` that no step does, `external` that no step writes it, and `script` that it is code. **changed** means that it differs from the last run, **new input** that the step did not read it then, and **no saved run** or **no saved version** that superRA has nothing to compare it with.

| Task status | Color | Meaning |
|---|---|---|
| **not-started** | Gray | Waiting |
| **in-progress** | Blue | Being worked on |
| **implemented** | Yellow | Done, with a review or your approval still open |
| **revise** | Red | Sent back with comments |
| **approved** | Green | Finished |
| **postponed** | Blue-gray | Set aside. Tasks that wait for it stay blocked. Its steps stay in the graph and can still be built. |
| **archived** | Pale gray | Dropped. Tasks no longer wait for it, and its steps leave the graph. |

[Task files and statuses](#/07-utility-skills/01-task-tree) explains who sets a status and how a parent task gets its own.
