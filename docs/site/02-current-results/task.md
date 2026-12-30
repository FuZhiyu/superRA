---
title: "Which Results Are Current"
status: not-started
depends_on: []
---

## Objective

A result is **current** if nothing in its step has changed since it last ran successfully or was accepted, and no earlier step is out of date.

## One edit, followed through the example study

The study builds a panel of portfolio returns, compares two asset pricing models, and checks the results. Someone adds a comment line to `02_analysis.py`, and the dashboard shows this:

![The example study in Graph view: one green step, one amber step, and three white ones after it.](../01-dashboard/attachments/study-after-edit.webp)

*Arrows run from the step that writes a file to the steps that read it. An amber card is a stale step.*

| Word | Meaning | Here |
|---|---|---|
| **fresh** | The outputs match the current code and data. A check reads **passed**. | The panel |
| **stale** | Something in this step changed: its script, an input, its command or an output. Or its last run did not write an output. | The edited analysis |
| **affected** | Nothing in this step changed, but an earlier step is out of date. | The two checks and the interactive figure |

The old tables and figures are still there, but may no longer match the code. Deal with the stale step first.

**superRA watches only the files that a step lists.** If your script loads another script that is not listed, such as `helpers.py`, the step's page shows a warning; ask the agent to list it. Otherwise a later change in it goes unnoticed. An unlisted data file gives no warning. Only Julia files read with `include` are found without listing them.

**Who runs what:** the dashboard runs a step only when you press a button. The agent rebuilds quick steps itself and asks you before a slow one.

**Before you edit a script,** ask the agent, "Which results would change if I edit `02_analysis.py`?"

## Build: run it again

**Build** first shows which steps will run and how long they took last time. The second **Build** button starts them, earlier steps that are out of date included. **The build goes on if you close the page or the browser.**

- **The new outputs are identical to the old ones:** the affected steps become fresh without running, as here, where a comment changes no number.
- **An output is different:** the steps that read it become stale. Build them next, or build the whole task to run all in order.

## Accept: keep the result without running it

Use **Accept** when you know that the change cannot alter the result and a run would take long.

<img src="../01-dashboard/attachments/accept-panel.webp" alt="The Accept panel, with the added comment line and a box for the reason." width="360">

*The panel shows the lines that changed and asks why the result still holds.*

Your reason is saved with the project. The step reads **accepted**, so everyone sees that it was not run again, and the affected steps become fresh. A later change makes it stale again.

## Other cases

Click a heading to open it. Every other case is in [the exact rules](#/04-reference/02-current-build-accept-stop).

### Run only one step, test again, or stop a build
<!-- superra:fold -->

| You want to | Do this |
|---|---|
| Run a step that you edited while an earlier script is still half edited | **Only this step**, under **More** in the panel. It uses the earlier outputs as they are, and reads affected afterwards. |
| Test a result again | **Run check**. It always runs the check itself, even when nothing has changed. |
| End a build that takes too long | **Stop**. A step that had begun to change its files is then stale. If the agent started the build, tell the agent. |

### When a script fails or does not write a file
<!-- superra:fold -->

**If a script stops with an error,** its step reads **failed**. The error text is on the step's page, under **Run log**. Later steps that need its outputs did not run. Fix the script and build again.

**If a script ends without an error but does not write one of its outputs,** its step reads **stale**, because the file on disk is an old one. The step's page names the file and lists what you can do.

### When data files are not on this computer
<!-- superra:fold -->

This happens on a coauthor's computer or a new one.

| Word | Meaning | What to do |
|---|---|---|
| **missing** | An output of this step is not on this computer. The steps that read it are stale. | Build the step, if its own inputs are here |
| **unverified** | A raw data file that this step reads is not on this computer, so superRA cannot check the result. Later steps keep their state. | Get the file. Until then, a build does not run this step. |
