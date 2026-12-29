---
title: "Build, Accept and Stop: The Exact Rules"
status: not-started
depends_on: []
---

## Objective

[Which results are current](#/02-current-results) follows one edit through the example study. This page covers every case.

## When a result is current

A step is current when all of these hold:

- **Nothing in the step has changed since its last successful run, or since someone accepted its result.** This covers its script and every other input it lists, its command and settings, and its outputs.
- **Its last run wrote every output that the step lists,** or someone accepted the result afterwards.
- **No earlier step that it depends on is out of date.**

superRA compares the **content** of the files. Opening, copying or syncing a file changes nothing. Any changed character counts, even in a comment. When a step writes a PDF, superRA first removes the dates inside it, so an identical figure counts as identical. If you undo a change exactly, it no longer counts as a change.

**Only listed files count.** If a script reads a file that the step does not list, superRA does not notice when that file changes. A new version of Stata or of a package is not noticed either. [Add your own script](#/04-reference/03-add-a-script) shows how to list a file.

- **Unlisted code gives a warning.** If a script loads another script that the step does not list, the step's page names both files and shows the line to add. superRA looks for Python `import`, R `source`, Stata `do`, `run` and `include`, and `source` in a shell script, also in the scripts that are loaded. It sees only a path that can be read from the text of the script. It follows a Python `import` only where it can tell that Python looks for the file, for example in the script's own folder. A Python `import` inside a function counts only in a script that the step's command names, because in a loaded file the function may never run. superRA does not look inside a notebook, or at a script that a shell script starts as a program: list such files yourself. The warning does not change the step's state.
- **An unlisted data file gives no warning.**
- **Julia needs no list for** `include`. superRA watches the files that a script reads this way, if the path is written out in the script.

## Every state

These words describe a step. The [status of its task](#/01-dashboard) is separate.

| State | Meaning | What you can do |
|---|---|---|
| **fresh** | Current, as defined above. For a check, the word is **passed**. | Nothing is needed |
| **accepted** | Someone kept the result with a reason, without running it | Run it if you doubt the reason |
| **stale** | Its script, an input, its command or an output changed, or its last run did not write an output | Build, or Accept unless a stopped run changed an output. If an output was not written, read **When a run does not write an output** below first. |
| **affected** | Nothing in it changed, but an earlier step is out of date | Deal with the step it names first |
| **never run** | The step has never finished a run | Build |
| **missing** | An output is not on this computer | Build, if its inputs are here |
| **failed** | The last run stopped with an error, a listed output did not exist after it, or an input or the step's own description was edited while it was running. For a check: it did not hold. | Read the reason under the step's name and the run log. Repair what is wrong and build again. |
| **unverified** | This computer cannot check one of its files, because an input that no step makes is absent, or because a file is online only or unreadable | Get the file |
| **running** | A build is running it now | Wait, or Stop |
| **unknown** | The dashboard could not read the state. It also appears for a few seconds after a build was cut off, for example because the computer restarted. | Wait a moment, then reload the page. If the word stays, ask the agent to run `superra repro status`. |

## What an event does

**A changed file makes the steps that read it stale.** If an output is deleted, the steps that read it are stale too. Steps further along, whose own files are unchanged, are **affected**. For example, if you edit the panel by hand, the regressions that read it are stale, and the check on the regression table is affected.

**A raw data file that is not here is a different case.** No step makes it, and without it superRA cannot compare. The step that reads it is **unverified**, not stale, and later steps keep their state. If something else in the step changed as well, it is stale, and you still need the file to build it.

**A failed step reads failed until a run succeeds.** Correct the cause and build again. If you undo the change that caused the failure instead, the earlier state often returns at once. When it does not, for example because the failed run had already changed an output, build the step again. A failed check always has to be run again.

superRA keeps a record of each run: which files the step read and wrote, and for each a *fingerprint*, a short code that changes when the content does. The record is the file `superRA/.repro/lock.json`, which is saved in git with the project. Your coauthors therefore see the same states as you, as long as their copies of the files are the same. A failed run is noted only on the computer where it ran; elsewhere the step reads stale. A run that did not write an output is also noted only there; elsewhere the state follows from the files.

| What happened | What you see |
|---|---|
| You replace a data file with a new version | Every step that reads it is stale |
| You edit an output by hand | The step that wrote it is stale, and so are the steps that read it |
| You edit an input while the step is running | The step reads failed, because superRA cannot tell which version the script read. Build it again. |
| A script ends without an error, but a file listed under its outputs does not exist | The step reads failed. Correct the script or the list, and build again. |
| A script ends without an error, but does not write one of its outputs, so that an old copy stays in place | The step reads stale, and later steps do not run. The next section lists what you can do. |
| You delete an output | The step that wrote it is missing, and the steps that read it are stale |
| A coauthor changes a script, builds, and shares the script, the outputs and the record through git | Once you have received them, the step is fresh for you too, if your copies of its other inputs are the same |
| You open the project on a new computer | Steps whose files are all in git read as they did when they were last saved there. A step whose output is kept outside git reads missing, and the steps that read this output are stale, because their input is absent. Build the step that makes it. Steps that lack only a raw data file read unverified. |

## When a run does not write an output

A script can end without an error and still not write one of its files, for example because it passed over an error. The file on disk is then from an earlier run and may be wrong. The step reads **stale**, its page names the file, and the steps after it do not run on the old file: they read **affected**.

**Written is enough; the content can be the same.** A script that writes the same numbers again has written the file, and so has one that copies a file with its old date. A folder counts as written when the run wrote at least one file in it, or when no file is left in it.

**Undoing your last edit can make the step fresh again,** but not if a run with the earlier files left the output unwritten too.

There are four ways out:

| If | Do this |
|---|---|
| The script should have written the file | Correct the script and build again |
| The script no longer makes the file | Take the file off the outputs of the step |
| The file is right as it is | **Accept** the result with a reason |
| The program skips an unchanged file on purpose, as `latexmk` does | Add `may_skip: true` to that output, as in [Add your own script](#/04-reference/03-add-a-script) |

## Build

**Build never starts by itself.** Its button opens a panel that lists the steps that **will run**, the steps that **may run** if the files they read change, and the longest the build should take, going by the last runs. The **Build** button inside the panel starts it.

| You build | What runs |
|---|---|
| A step | Any earlier step that it depends on and that is out of date, then this one if it still needs to run |
| A task | The same, for all steps of the task and its subtasks |
| A result that is already current or accepted | Nothing, unless you pick **Run again anyway** under **More** |
| A check, with **Run check** | Earlier steps that are out of date, then always the check itself |

An affected step runs only if the files it reads really changed. When an earlier step writes the same content as before, the build passes over the steps after it. On another computer, the same script can write a file with small technical differences, for example because a package has another version. The later steps then run as well.

<img src="../../01-dashboard/attachments/build-panel.webp" alt="The Build panel on a stale step: the step that will run, the expected time, the Build button, and More." width="360">

*The Build panel on the edited step of the example study.*

**More** holds two choices. Pick one, read the new list, then press **Build**. A check has only the first, because **Run check** always runs it.

- **Only this step** (or task, or check) leaves earlier steps alone and uses their files as they are. If an earlier step is out of date, the result will still read affected afterwards.
- **Run again anyway** runs the step even if it is current.

**While it runs,** you can close the page or leave it; the build goes on. **Log**, in the message at the top, shows the command and one line for each step, during the build and after it. Only one build runs at a time in a project folder.

The page also shows that a build is running when the agent or a terminal started it. That build has no **Stop** and no **Log** on the page. When it ends, the states change and no message appears.

**When it ends,** the message says how many steps ran. After a failure it names the step and shows the end of its output. If the script itself ended without an error, the message gives the reason instead, for example that an input was edited during the run. If a step did not write one of its outputs, the message names the step and the file. On the step's own page, the reason stands under the step's name and the output under **Run log**. The full text is in the folder `superRA/.repro/local/logs/`. Steps that depend on such a step do not run. The others still do. The message stays until a later run starts, a step that it covers changes state, or you press **Dismiss**.

## When a file is not on this computer

- **A step that must run but lacks a file is left out.** The panel and the message name the step and the file. The rest of the build uses the outputs that are already here.
- **If the step's own output is absent too,** it reads missing, and it still cannot be built until you get the raw file.
- **If nothing can run,** the **Build** button in the panel is gray.
- **superRA never downloads a file** that Dropbox, iCloud, OneDrive, Box or Google Drive keeps online only. Download it in that program, or ask the agent, which tells you the size first.
- **A check that could not run has not passed.** The message says that the check did not run, which file it needs, and how many earlier steps ran.

## Accept

Accept a result when you have read the change and know that it cannot alter the result, or when you have already run the same code yourself, for example in an open Stata session. **Accept** is offered on a stale step, but not after a stopped run that had begun to change an output. Its panel lists every changed file, shows the changed lines when it can, and requires a reason.

- **Nothing runs.** The step reads **accepted**, and steps that were affected only by it are current again. If an earlier step is out of date, the accepted step reads affected until you build or accept that one too.
- **The reason is saved in the project,** under `superRA/.repro/acceptance/`, and shown on the step's page.
- **It lasts until a file, the command or an output changes again.** The step is then stale.
- **If a file changes while the panel is open,** nothing is accepted. The panel lists the changes again and keeps your reason.
- **To take it back,** ask the agent, or build with **Run again anyway**.

Accept is refused, or not offered, in these cases:

| Step | Instead |
|---|---|
| affected | **Go to its cause**, and build or accept that step |
| failed | Repair the script and build |
| missing an input or an output | Get the input if it is absent, then build |
| stopped after it began to change an output | Build |
| a check that has never run | Run the check |
| a step that has never run | Build, or ask the agent to accept outputs that you already have |
| any step, while a build runs | Wait until the build ends |

## Stop

**Stop** ends the running script. It appears only for a build that you started on the dashboard. To stop one that the agent started, tell the agent. A stopped build is not a failure.

- Steps that had finished keep their new results.
- A stopped step that had not changed any output still has its earlier result, and its state follows from its files as usual. For example, you build a table, and superRA first rebuilds the panel that the table reads. You press **Stop** while the table runs. If the numbers in the panel changed, the table is stale. If they did not, the table is as before: it ran because its own script had changed, so it still reads stale.
- A stopped step that had begun to change an output is stale. Its files may be half written, so it cannot be accepted. Build it again, or put the old output back, for example from git.
- A step that had never finished a run still reads never run, even if it left a half-written file.

The message names each stopped step and the state it has now.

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
