---
title: "Which Results Are Current"
status: not-started
depends_on: []
---

## Objective

Each time a step runs without an error, superRA records the exact content of the files it read and wrote. The result is **current** as long as two things hold: nothing in the step has changed since, and no earlier step that it depends on is out of date.

## One edit, followed through the example study

The study builds a panel of portfolio returns, compares two asset pricing models, and checks the headline result. Someone then adds a comment line to `02_analysis.py`. Within a few seconds the dashboard shows this:

![The example study in Graph view: one green step, one amber step, and three white ones after it.](../01-dashboard/attachments/study-after-edit.webp)

*Arrows run from the step that writes a file to the steps that read it. The amber card is the step whose script was edited.*

| Word | Meaning | Here |
|---|---|---|
| **fresh** | The outputs match the current code and data. A check reads **passed**. | The panel, which comes before the edit |
| **stale** | Something in this step changed: its script, an input, its command or an output. | The analysis, whose script was edited |
| **affected** | Nothing in this step changed, but an earlier step is out of date. | The two checks and the interactive figure |

Nothing has run. The old tables and figures are still there, and superRA tells you that they may no longer match the code. You now decide what to do with the stale step. The affected steps depend on it, so leave them until then.

## Build: run it again

**Build** first shows which steps will run and how long they took last time. The second **Build** button starts them.

- If the new outputs are identical to the old ones, the affected steps after it become fresh without running, unless another step still holds them back. That happens here, because a comment changes no number.
- If an output is different, the steps that read it become stale. Build them next, or build the whole task to run them all in order.

Building a later step also runs any earlier step that it depends on and that is out of date. On a check, the button reads **Run check**.

**Stop** ends a build that takes too long. A step that had already begun to change its files is then stale. Build it again. **Stop** appears only for a build that you started on the dashboard. To stop one that the agent started, tell the agent.

If a script stops with an error, the step reads **failed**, and the dashboard shows the last lines that the script printed. Fix the script and build again.

## Accept: keep the result without running it

Use **Accept** when you know that the change cannot alter the result. It saves you a run that might take hours.

<img src="../01-dashboard/attachments/accept-panel.webp" alt="The Accept panel, with the added comment line and a box for the reason." width="360">

*The panel shows the lines that changed and asks why the result still holds.*

Your reason is saved with the project. The step reads **accepted**, which tells everyone that it was not run again. The affected steps after it become fresh, unless another step still holds them back. If one of its files changes later, the step is stale again.

## Before you edit

Ask the agent, "Which results would change if I edit `02_analysis.py`?" It lists the steps and how long they take. The agent rebuilds quick steps itself and asks you before a slow one.

Other states, such as a file that is not on this computer, are in [the exact rules](#/04-reference/02-current-build-accept-stop).
