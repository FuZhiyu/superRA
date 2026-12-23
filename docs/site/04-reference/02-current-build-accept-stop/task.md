---
title: "Build, Accept and Stop: The Exact Rules"
status: not-started
depends_on: []
---

## Objective

[Which results are current](#/02-current-results) follows one edit through the example study. This page covers every case.

## When a result is current

A step is current when all of these are the same as in its last successful run:

- its script and every other input it lists,
- its command and settings,
- its outputs.

superRA compares the **content** of the files. Opening, copying or syncing a file changes nothing. Any changed character counts, even in a comment. If you undo a change exactly, the step is current again.

**Only listed files count.** If a script reads a file that the step does not list, superRA does not notice when that file changes. The same holds for a new version of Stata or of a package. For Julia, scripts brought in with `include` are found automatically. In other languages, list the helper files.

A result that you accept also counts as current.

A step's state is separate from the task's status. An approved task can hold a stale step, because a file can change after the approval.

## Every state

| State | Meaning | What you can do |
|---|---|---|
| **fresh** | Current. For a check, the word is **passed**. | Nothing is needed |
| **accepted** | Someone kept the result with a reason, without running it | Run it if you doubt the reason |
| **stale** | Its script, an input, its command or an output changed | Build or Accept |
| **affected** | Nothing in it changed, but an earlier step is out of date | Deal with the step it names first |
| **never run** | The step is new | Build |
| **missing** | An output is not on this computer | Build |
| **failed** | The last run stopped with an error, or the check did not hold | Read the run log, repair, build again |
| **unverified** | This computer cannot check one of its files, because the file is absent, online only, or unreadable | Get the file |
| **running** | A build is running it now | Wait, or Stop |
| **unknown** | The dashboard could not read the state | Reload the page. If the word stays, ask the agent to run `superra repro status`. |

## What an event does

| What happened | What you see |
|---|---|
| You replace a data file with a new version | Every step that reads it is stale |
| You edit an output by hand | The step that wrote it is stale, and so are the steps that read it |
| You delete an output | The step that wrote it is missing, and the steps that read it are stale |
| A raw data file is absent, but the outputs made from it are here | The step that reads it is unverified, and later steps keep their state |
| You restore the old script after a failed run | The step is fresh again. If you then change something else, it reads failed until a run succeeds. |
| A coauthor changes a script and builds, and you pull the script, the outputs and the record | The step is fresh for you too |
| You open the project on a new computer | Steps whose files are all in git are current. Steps with an output kept outside git read missing. |

The record is the file `superRA/.repro/lock.json`, which is saved in git with the project. This is how your coauthors see the same states as you.

## Build

**Build never starts by itself.** Its button opens a panel that lists the steps that **will run**, the steps that **may run** if the files they read change, and the longest the build should take, going by the last runs. The **Build** button inside the panel starts it.

| You build | What runs |
|---|---|
| A step | Any earlier step that is out of date, then this one if it needs to run |
| A task | The same, for all steps of the task and its subtasks |
| A result that is already current or accepted | Nothing |
| A check, with **Run check** | Earlier steps that are out of date, then always the check itself |

A later step runs only if the files it reads really changed. When an earlier step writes the same content as before, the build passes over the steps after it. On another computer, the same script can write a file with small technical differences, for example because a package has another version. The later steps then run as well.

![The Build panel on a stale step: the step that will run, the expected time, the Build button, and More.](../../01-dashboard/attachments/build-panel.webp)

*The Build panel on the edited step of the example study.*

**More** holds two choices. Pick one, read the new list, then press **Build**.

- **Only this step** (or task, or check) leaves earlier steps alone and uses their files as they are. If an earlier step is out of date, the result will still read affected afterwards.
- **Run again anyway** runs the step even if it is current.

**While it runs,** you can close the page or leave it; the build goes on. The page also shows a build that the agent or a terminal started. Only one build runs at a time.

**When it ends,** the message says how many steps ran. After a failure it names the step and shows the end of its output, which is also under **Run log** on the step's page. The full text is in the folder `superRA/.repro/local/logs/`. Steps that depend on the failed one do not run. Steps that do not depend on it still do. The message disappears after any later run, or when a step it covers changes state. **Dismiss** removes it sooner.

## When a file is not on this computer

- **A step that must run but lacks a file is left out.** The panel and the message name the step and the file. The rest of the build uses the outputs that are already here.
- **If the step's own output is absent too,** it reads missing, and it still cannot be built until you get the raw file.
- **If nothing can run,** the **Build** button in the panel is gray.
- **superRA never downloads a file** that Dropbox, iCloud, OneDrive, Box or Google Drive keeps online only. Download it in that program, or ask the agent, which tells you the size first.
- **A check that could not run has not passed.** The message says that it did not run.

## Accept

Accept a result when you have read the change and know that it cannot alter the result, or when you have already run the same code yourself, for example in an open Stata session. **Accept** is offered on a stale step. Its panel lists every changed file, shows the changed lines when it can, and requires a reason.

- **Nothing runs.** The step reads **accepted**, and steps that were affected only by it are current again.
- **The reason is saved in the project,** under `superRA/.repro/acceptance/`, and shown on the step's page.
- **It lasts until a file, the command or an output changes again.** The step is then stale.
- **If a file changes while the panel is open,** nothing is accepted. The panel lists the changes again and keeps your reason.
- **To take it back,** ask the agent, or build with **Run again anyway**.

Accept is refused, or not offered, in these cases:

| Step | Instead |
|---|---|
| affected | **Go to its cause**, and build or accept that step |
| failed | Repair the script and build |
| stopped after it began to change an output | Build |
| a check that has never run | Run the check |
| a step that has never run | Build, or ask the agent to accept outputs that you already have |

## Stop

**Stop** ends the running script. A stopped build is not a failure.

- Steps that had finished keep their new results.
- A stopped step that had not changed any output goes back to the state it had.
- A stopped step that had begun to change an output is stale. Its files may be half written, so it cannot be accepted. Build it again.

## The same from a terminal

The agent uses these commands, and so can you, from the project folder:

```bash
./superRA/superra repro status .                          # the state of every step
./superRA/superra repro impact code/clean_returns.do      # what an edit would affect
./superRA/superra repro build 02-analysis --dry-run       # list what would run
./superRA/superra repro build 02-analysis                 # build (--only, --force: see More)
./superRA/superra repro explain 02-analysis               # where each change came from
./superRA/superra repro accept 02-analysis --reason 'Only a comment changed'
./superRA/superra repro revoke 02-analysis                # take back an acceptance
```

`.` means the whole project, a name such as `02-analysis` a task, and `02-analysis#check-grs-headline` one step. All options are in the [command list](skills/task-tree/references/commands.md#reproduction). The full definition of a change is in the [task-file rules](skills/task-tree/references/task-file-contract.md#what-invalidates-a-step).
