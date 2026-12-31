---
title: "Reproduction: From Raw Data to Results"
status: not-started
depends_on: []
---

## Objective

A result is **reproducible** when anyone with the project and its raw data can rebuild it by running the recorded scripts in order. superRA keeps that record for the tables and figures in your project, and uses it to answer three questions:

- Where does this number come from?
- Which results does this edit touch?
- Does this table still match the code and data on disk?

## How superRA records your work

**Each script becomes a step.** A step names one script, the files that it reads (its **inputs**, both data and code) and the files that it writes (its **outputs**). The example study has three steps and two checks:

| Step | Reads, besides its script | Writes |
|---|---|---|
| Build the monthly panel | Two CSV files from Ken French's library | The panel, `ff_panel.parquet` |
| Compare CAPM and FF3 | The panel | The estimates, the GRS table and four figures |
| Create the interactive explorer | The estimates | A page to click through |
| *Check* the model comparison | The GRS table | Nothing: it passes or fails |
| *Check* the interactive explorer | The page and the estimates | Nothing: it passes or fails |

**The files link the steps.** The first step writes the panel and the second reads it, so superRA knows their order without being told. Together, the steps form the **reproduction graph**. It starts from files that no step writes, which are your raw data. The dashboard marks them **external**.

![The panel's page. In the graph, two raw data files and a script lead into the first task, which writes the panel, and an arrow leads on to the analysis. Beside it are the first rows of the panel.](../02-dashboard/attachments/file-page.webp)

*The panel, selected in the graph. On the left are the raw data and the script that it was built from, and on the right its first rows.*

**superRA remembers the content of every file.** After a successful run, it saves a *fingerprint* of each input and output, a short code that changes whenever the content does. Comparing the fingerprints with the files on disk shows what has changed since that run. They are saved in git with the project, so a coauthor with the same files sees the same states.

**It watches only the files that a step lists.** If your script loads another script that is not listed, such as `helpers.py`, the step's page shows a warning; ask the agent to list it. Otherwise a later change in it goes unnoticed. An unlisted data file gives no warning. Only Julia files read with `include` are found without listing them.

**The agent keeps the record for you.** It adds a step for each script that it keeps. Your own scripts stay as they are, in Stata, R, Python, Julia or any other language; you can ask the agent to add them or [do it yourself](#/09-reference/03-add-a-script).

**A current result can still be wrong.** The record shows that a table matches its code and data. Whether the code is right is for checks, reviews and your own reading.

## One edit, followed through the example study

A result is **current** if nothing in its step has changed since it last ran successfully or was accepted, and no earlier step is out of date. Suppose someone adds a comment line to `02_analysis.py`:

![The example study in Graph view: one green step, one amber step, and three white ones after it.](../02-dashboard/attachments/study-after-edit.webp)

*An amber card is a stale step. The white cards after it depend on its files.*

| Word | Meaning | Here |
|---|---|---|
| **fresh** | The outputs match the current code and data. A check reads **passed**. | The panel |
| **stale** | Something in this step changed: its script, an input, its command or an output. Or its last run did not write an output. | The edited analysis |
| **affected** | Nothing in this step changed, but an earlier step is out of date. | The two checks and the interactive figure |

The old tables and figures are still there, but may no longer match the code. Deal with the stale step first.

**Who runs what:** the dashboard runs a step only when you press a button. The agent rebuilds quick steps itself and asks you before a slow one.

**Before you edit a script,** ask the agent, "Which results would change if I edit `02_analysis.py`?"

## Build: run it again

**Build** first shows which steps will run and how long they took last time. The second **Build** button starts them, earlier steps that are out of date included. **The build goes on if you close the page or the browser.**

- **The new outputs are identical to the old ones:** the affected steps become fresh without running, as here, where a comment changes no number.
- **An output is different:** the steps that read it become stale. Build them next, or build the whole task to run all in order.

## Accept: keep the result without running it

Use **Accept** when you know that the change cannot alter the result and a run would take long.

<img src="../02-dashboard/attachments/accept-panel.webp" alt="The Accept panel, with the added comment line and a box for the reason." width="360">

*The panel shows the lines that changed and asks why the result still holds.*

Your reason is saved with the project. The step reads **accepted**, so everyone sees that it was not run again, and the affected steps become fresh. A later change makes it stale again.

## Other cases

Click a heading to open it. Every other case is in [the exact rules](#/09-reference/02-current-build-accept-stop).

### Run only one step, test again, or stop a build
<!-- superra:fold -->

| You want to | Do this |
|---|---|
| Run a step that you edited while an earlier script is still half edited | **Only this step**, under **More** in the Build panel. It uses the earlier outputs as they are, and reads affected afterwards. |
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
