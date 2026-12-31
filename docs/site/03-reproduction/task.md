---
title: "Reproduction: From Raw Data to Results"
status: not-started
depends_on: []
---

## Objective

A result is **reproducible** when anyone with the project and its raw data can rebuild it by running the recorded scripts in order. The agent keeps that record for the tables and figures in your project, and the dashboard uses it to answer three questions:

- Where does this number come from?
- Which results does this edit touch?
- Does this table still match the code and data on disk?

## How superRA records your work

**Each script becomes a step.** A step names one script, the files that it reads (its **inputs**: data, and any other script that it loads) and the files that it writes (its **outputs**). A **check** is a script that tests a result and either passes or fails. The example study has three steps and two checks. The first step belongs to the study's data task, and all the others belong to its analysis task:

| Step | Reads | Writes |
|---|---|---|
| Build the monthly panel | Two CSV files from Ken French's library | The panel, `ff_panel.parquet` |
| Compare CAPM and FF3 | The panel | The estimates, the GRS table and four figures |
| Create the interactive explorer | The estimates | A page to click through |
| *Check* the model comparison | The GRS table | Nothing |
| *Check* the interactive explorer | The page and the estimates | Nothing |

**The files link the steps.** The first step writes the panel and the second reads it, so superRA knows their order without being told. Together, the steps form the **reproduction graph**. It starts from files that no step writes, which are your raw data. The dashboard marks them **external**.

![The panel's page. In the graph, two raw data files and a script lead into the first task, which writes the panel, and an arrow leads on to the analysis. Beside it are the first rows of the panel.](../02-dashboard/attachments/file-page.webp)

*The panel, selected in the graph. On the left are the raw data and the script that it was built from, and on the right its first rows.*

**superRA remembers the content of every file.** After a successful run, it saves a *fingerprint* of each input and output, a short code that changes whenever the content does. Comparing the fingerprints with the files on disk shows what has changed since that run. They are saved with the project, so a coauthor who has the same files sees what you see.

**It watches only the files that a step lists.** If a listed script runs one that is not, as when `analysis.do` runs `helpers.do`, the step's page shows a warning. Ask the agent to add the file to the step. A data file that is not listed gives no warning, and superRA does not notice when it changes, so ask the agent to add that too.

**The agent adds a step for each script that it keeps.** Your own scripts stay as they are, in Stata, R, Python, Julia or any other language; ask the agent to add them or [do it yourself](#/09-reference/03-add-a-script).

## Trace a result back to its data

1. **Click a table or figure in a task's results.** Its page shows, under **Output of**, the step that wrote it.
2. **Click What this needs, then Graph.** Only the tasks and steps that lead to this file stay in view.
3. **Follow the arrows back** to the files marked **external**, your raw data. Click any file or step on the way to look inside it.

## One edit, followed through the example study

Every step shows a word that says whether its results still match the code and data. Suppose someone adds a comment line to `02_analysis.py`:

![The example study in Graph view: one green step, one amber step, and three white ones after it.](../02-dashboard/attachments/study-after-edit.webp)

*The panel's step is fresh, the edited one is stale, and the steps and checks that depend on it are affected.*

| Word | Color | Meaning | What to do |
|---|---|---|---|
| **fresh** | Green | Nothing has changed since the step last ran, neither in it nor in the steps before it. | Nothing |
| **passed** | Green | The same, for a check. | Nothing |
| **accepted** | Green | Someone kept the result without running the step again, and gave a reason. It counts as fresh. | Nothing |
| **stale** | Amber | Something in this step changed: its script, an input, its command or an output. | Build or accept it |
| **affected** | White, amber edge | Nothing in this step changed, but an earlier step is not fresh. | Deal with the earlier step first |

The old tables and figures are still there after the edit, but may no longer match the code.

**Who runs what:** the dashboard runs a step only when you press a button. The agent also rebuilds steps that take up to about a minute, and asks you before a longer one.

**Before you edit a script,** ask the agent, "Which results would change if I edit `02_analysis.py`?"

## Build: run it again

Click **▶ Build** on a step or a task. A panel lists what will run, including any earlier step that is not fresh, and how long each took last time. Click **Build** in the panel to start. Each script writes over its old files. **The build goes on if you close the page or the browser.**

- **If the new outputs are identical to the old ones,** the affected steps become fresh without running. That is what happens in the example, because a comment changes no number.
- **If an output is different,** the steps that read it become stale. Build them next, or build the whole task to run them all in order. Steps that are fresh are skipped.

## Accept: keep the result without running it

Use **Accept** when you know that the change cannot alter the result and a run would take long.

<img src="../02-dashboard/attachments/accept-panel.webp" alt="The Accept panel, with the added comment line and a box for the reason." width="360">

*The panel shows the lines that changed and asks why the result still holds.*

Your reason is saved with the project. The step shows **accepted** with your reason, so everyone sees that it was not run again, and the affected steps become fresh. A later change makes it stale again.

## Other cases

Click a heading to open it. Every other case is in [the exact rules](#/09-reference/02-build-accept-stop).

### Run only one step, test again, or stop a build
<!-- superra:fold -->

| You want to | Do this |
|---|---|
| Run a step that you edited while an earlier script is still half edited | **Only this step**, under **More** in the Build panel. It uses the earlier outputs as they are, and the step shows **affected** afterwards, because the earlier step is still not fresh. |
| Test a result again | **Run check**. It always runs the check itself, even when nothing has changed. |
| End a build that takes too long | **Stop**. A step that had begun to change its files shows **stale** afterwards. If the agent started the build, tell the agent. |

### When a script fails or does not write a file
<!-- superra:fold -->

**If a script stops with an error,** its step shows **failed**. The error text is on the step's page, under **Run log**. Later steps that need its outputs did not run. Fix the script and build again.

**If a script ends without an error but does not write one of its outputs,** its step shows **stale**, because the file on disk is an old one. The step's page names the file and lists what you can do.

### When data files are not on this computer
<!-- superra:fold -->

This happens on a coauthor's computer or a new one.

| Word | Meaning | What to do |
|---|---|---|
| **missing** | An output of this step is not on this computer. The steps that read it are stale, because one of their inputs is gone. | Build the step, if its own inputs are here |
| **unverified** | A raw data file that this step reads is not on this computer, so superRA cannot check the result. Later steps keep their state. | Get the file. Until then, a build does not run this step. |
