---
title: "reproducibility"
status: not-started
depends_on: []
---

## Objective

superRA tells you which tables and figures still come from the code in your repo. Each task declares the commands that produce its results, and superRA records what each command read and wrote at its last successful run. After you edit a helper, pull a coauthor's fix, or rerun part of the analysis by hand, any result whose files changed shows as out of date, along with everything downstream of it.

Ask the agent in plain language:

```text
Which results does this edit to the panel builder affect?
Rebuild the GRS table.
What is out of date, and how long would it take to rebuild?
Accept the panel as it is; I checked the row counts against last week's run.
```

The agent lists the affected steps with their last run times, rebuilds what is cheap, and asks you before a costly rerun.

## A result is current when its files match its last run

A **step** runs one command. A build can write output files. A check tests its inputs and reports whether it passed, with no declared outputs. Both show their current state on the dashboard.

| State | Meaning |
|---|---|
| `fresh` | Inputs, definition (the command and any declared parameters), and outputs match the last successful run. A check in this state reads `passed`. |
| `accepted` | You or the agent kept the current result with a reason, without a run |
| `stale` | This step changed: an input, an output, or the definition |
| `affected` | Nothing in this step changed, but an earlier step is out of date. The line names that step. |
| `missing` | An output is gone. A step never built reads `never run`. |
| `failed` | The last run exited non-zero; the status line names the log |
| `unverified` | This machine cannot check one of its files without downloading or obtaining it; a build never runs it |

- **Content decides, timestamps never do.** A Dropbox re-sync or a `touch` leaves a step fresh; restoring a file's original bytes restores freshness.
- **Any byte change makes the step stale, even an edited comment.** Whether it needs a rerun is your call or the agent's (see *Accepting a result* below).
- **A stale step affects every step that uses its outputs** until it is rebuilt. When the rerun writes byte-identical output, those steps are fresh again without running.
- **An external input is a file no step produces,** such as a vendor download or a frozen data release. Replacing it makes every step that reads it stale.
- **Your coauthors see the same states.** The content hashes live in `superRA/.repro/lock.json`, committed with the work. Outputs kept out of git read `missing` in a fresh clone until built.

The full list of what invalidates a step, including how Julia `include`s are followed, is in [the task-file contract](skills/task-tree/references/task-file-contract.md#what-invalidates-a-step).

## Example: an edit to the showcase panel builder

The [showcase study](#/06-showcase) starts with two committed Ken French CSVs. Follow the branch that produces and checks the model comparison.

```text
data/raw/*.csv  ->  build-panel       ->  estimate-test-plot        ->  check-grs-headline
external input      ff_panel.parquet      grs_results.csv, figures      kind: check
                    (01-data)             (02-analysis)                 (02-analysis)
```

Edit `01_build_panel.py` to start the sample in 1970 instead of July 1963:

| Step | State after the edit | `build showcase-analysis` |
|---|---|---|
| `build-panel` | `stale`: its script changed | reruns |
| `estimate-test-plot` | `affected` by `build-panel` | reruns on the new panel |
| `check-grs-headline` | `affected` by `build-panel` | reruns on the new GRS results |

Had the edit only fixed a comment, the three steps would read the same. Two ways end it:

- **Accept** the panel step, with the comment-only diff as the reason: all three return to `fresh`.
- **Rebuild** the panel: the new file is byte-identical, so the analysis and the check are skipped.

## Builds run only when asked

`status` reports states and never runs anything. `build` runs steps, and only when you or the agent asks.

- **Name the result you want; the build brings its inputs current first.** `build <target>` runs the steps that are not fresh among the target and the steps producing its inputs, back to the external inputs. A target is a task path (with its subtasks), one step as `task#step`, or `.` for the whole tree.
  - `--only` keeps the build to the target and uses upstream files as they sit on disk.
  - A check you name always runs, even when it has passed or was accepted.
- **Stopping a build is not a failure.** A stopped step reads as it did before when its outputs are untouched, and `stale` when they changed.
- **See the cost first.** `build --dry-run` lists what will run and what may run, with each step's last run time; `impact <file>` lists the steps a change to that file would make stale.
- **Nothing is downloaded.** superRA never opens an online-only file (Dropbox, Google Drive, Box, OneDrive, iCloud). A step that needs one is named and left as it is, the rest of the build runs on its existing outputs, and the agent asks you before downloading.

## Accepting a result instead of rerunning it

`accept` keeps steps current at their present files without running them. It requires a reason and writes one committed record per step under `superRA/.repro/acceptance/`. **Accept** on the dashboard writes the same record.

- **Use it** for an expensive result already produced from the same committed code, such as in an interactive session, or for a change you have read and know cannot move the result.
- **It never claims a run.** `status` reads `accepted` with your reason and keeps the last actual run on record.
- **It lapses** as soon as an input, an output, or the definition changes again.
- **It is refused** after a failed run, or a run stopped after it changed an output.

The agent accepts on its own only when the diff proves the change cannot move a result (a comment, whitespace, a logging line). Otherwise it rebuilds cheap steps, asks you before costly ones, and leaves a script private to one task's `attachments/` stale and tells you. The rule is in [rerun-or-accept.md](skills/reproducibility/references/rerun-or-accept.md).

## Read a check beside the method it tests

In the [showcase analysis](superRA/showcase-analysis/02-analysis/task.md), one step writes a table comparing two models. A second step checks the headline finding. Here is a shortened example.

````markdown
## Details

Use the GRS test to assess whether all 25 pricing errors are jointly zero.
Verify that the test rejects both models at 1%, that FF3 has a smaller GRS statistic
and that its mean absolute pricing error is at most half of CAPM’s.

```repro
name: check-grs-headline
title: "Verify the model comparison"
kind: check
runner: uv
script: superRA/showcase-analysis/analysis/check_grs.py
deps:
  - superRA/showcase-analysis/data/grs_results.csv
```

## Results

The test rejects both models. FF3’s mean absolute pricing error is
44% of CAPM’s. See the [estimates](../data/grs_results.csv) and
[headline check](#step-check-grs-headline).
````

Each top-level `repro` fence in `## Details` declares one step. The table in `deps` connects this check to the build that writes it.

- Keep `name` stable for links and builds. The optional `title` and `description` explain the step on the dashboard. Editing either leaves the build signature unchanged.
- `runner: uv` names a command template in `superRA/config.yaml`, here `uv run --script {script}`; the script counts as an input automatically.
- `deps` lists the other inputs. A build lists its outputs in `outs`. A `kind: check` step omits `outs` and reruns when its inputs change.

**Existing tasks still work.** Keep the `steps:` list in a single `yaml` block under `## Reproduction`, even alongside new fences. Declare each step once. Upgrade all coauthors before using `repro` fences because older versions ignore them. See the [full syntax and build example](skills/task-tree/references/task-file-contract.md#reproduction-section).

## Guard a key result

A refactor can pass every test while a headline coefficient slides from 0.42 to 0.31. At the [Protect stage](#/04-workflows/03-integrate) the agent proposes what to keep and how to guard it; you choose for each key result.

- **Permanent documentation** — the result recorded in its permanent home. Often enough on its own.
- **Plus a drift test** — a check step that reads the saved output and fails when the value leaves a tolerance. Worth it for a headline number.
  - Tolerances follow the quantity: a basis-point spread and a t-statistic get different bands, each with a stated reason.
  - Each test is proven to fail when the protected value is perturbed.

**A failing drift test waits for you.** Later integration runs the drift tests, and a failure blocks until resolved. If the result really moved, that is a research decision; the agent updates the expectation only after you make it.

You can also ask at any time: "pin the spread in `analysis/term-structure` and guard it, tolerance 1 bp".

## Commands

The agent runs these; you can run them through `./superRA/superra` to inspect or drive the graph:

```bash
./superRA/superra repro status .                                  # every step's state
./superRA/superra repro impact superRA/showcase-analysis/analysis/01_build_panel.py
./superRA/superra repro build showcase-analysis --dry-run         # what would run, and its last cost
./superRA/superra repro build showcase-analysis/02-analysis --only  # the analysis alone, on the panel as it is
./superRA/superra repro explain showcase-analysis/01-data         # what changed, and what to run next
./superRA/superra repro accept showcase-analysis/01-data --reason 'Comment-only edit; diff reviewed'
```

The [dashboard](#/03-utility-skills/01-task-tree) graph view shows each step's state and last run. Flags are in [commands.md](skills/task-tree/references/commands.md#reproduction); when to register, rerun, or accept a step is in the [reproducibility skill](skills/reproducibility/SKILL.md).
