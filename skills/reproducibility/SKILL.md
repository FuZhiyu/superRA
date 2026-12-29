---
name: reproducibility
description: Register and verify task-declared reproduction graphs, and protect key results with permanent documentation, drift tests, or other checks. Use when planning, producing, changing, recording, or reviewing retained results that depend on executable steps, choosing how to protect or guard a result, writing or reviewing drift tests or validation scripts, adopting reproduction, deciding external inputs at Protect, or judging whether to rerun or accept a stale result.
---

# Reproducibility

Every retained result reruns from committed code through a graph of declared steps. After any change, the graph shows which results are out of date, and [the stale rule](references/rerun-or-accept.md#the-stale-rule) decides whether to rerun, accept, or report each one.

## The Graph

- **A step runs one command** with inputs (`deps`) and any outputs (`outs`). Place new [build and check declarations](../task-tree/references/task-file-contract.md#reproduction-section) beside the method in `## Details`.
  - **Producer** — a step whose `outs` include another step's `deps`.
  - **External input** — a dep no step produces: a licensed data extract, a frozen upstream artifact, a hand-curated file. The researcher agrees which inputs are external.
- **A step is `fresh` when its deps, definition (command and `params`), and outs still match the hashes recorded at its last successful run** in the committed `superRA/.repro/lock.json`. A step accepted with `superra repro accept` is also `fresh`, without rerunning. A step whose last run [did not write an out](../task-tree/references/task-file-contract.md#what-invalidates-a-step) is `stale`.
  - **Words `status` prints for the same states** (`--json` keeps the state): `passed` — a `fresh` check; `accepted` — `fresh` by acceptance; `affected` — `stale` only because a producer is `stale`, `missing`, or `failed`; `never run` — `missing` and never built.
  - Any byte change makes a step stale, even an edited comment that cannot move the result. The stale rule, not the hash, decides whether it needs a rerun.
- **A step is `unverified` when this machine cannot check one of its files without downloading or obtaining it:** online-only and not yet hashed here, unreadable, or an absent external input. `build` never runs it and uses its outputs as they are.

## Selecting Steps

Every command acts on the steps its targets select:

- a task path — that task's steps and its subtasks' steps;
- `task#step` — one step;
- `.` — every step in the tree.

**`build` and `status` also take in the targets' producer chain:** the step that writes each file a selected step reads, the steps that write its deps, and so on back to the external inputs. Suppose `03-table` reads `panel.parquet`, which a step in `02-merge` writes: `build 03-table` first rebuilds `panel.parquet` when its producer is stale.

- **Name the task or the final result, not each stale step.**
- **`--only` restricts a command to its targets.** A file written by a step outside them is a saved input, used as it sits on disk. Use `--only` when another session is editing a producer in this worktree.

## Commands

| Command | Does |
|---|---|
| `superra task check` | Validates step declarations, checks for cycles, and names code that a step loads and does not list. |
| `superra repro status <targets>` | Each selected step's state, the producers behind them that are not `fresh`, and `outside readers`: how many steps in other tasks read its outs. |
| `superra repro build <targets>` | Runs the `stale`, `missing`, and `failed` steps among the targets and their producers. A check named as `task#step` always runs. `--dry-run` lists what would run and how long each step last took. |
| `superra repro explain <target>` | For each changed hash, what changed and the command to run next. |
| `superra repro impact <path...>` | Which steps a change to these paths would make stale, and how long each last took. |
| `superra repro accept <targets> --reason '...'` | Records the current results as reviewed, without running anything. |

Other flags: `superra repro <command> --help`.

## Recording a Result

`[BLOCKING]` **Record a result in `## Results` only after `superra repro status <targets>` shows every selected step `fresh`, `passed`, or `accepted`.** A selected step reading `unverified` fails this gate, though `status` exits 0.

1. **Produce the result through the graph:** `superra repro build <targets>`.
   - **Outputs regenerated outside `build`, such as by an interactive run:** clean them with `superra repro normalize <targets or paths>` before recording or committing them, then [accept](references/rerun-or-accept.md#accept) any step still not `fresh`.
2. **In `## Results`, link to the [steps](../task-tree/references/task-file-contract.md#step-references) and [artifacts](../communicate/references/markdown.md#file-references) supporting each finding.** Name external inputs, give each check’s outcome and distinguish runs from acceptances. For `--only`, name the saved inputs. Report any `unverified` producer boundary printed by `status`.
3. **Commit the changed records under `superRA/.repro/` with the work.**

## Where to Go Next

| Load | When |
|---|---|
| [designing-the-graph.md](references/designing-the-graph.md) | Writing or registering retained code, including drift tests and validation scripts; planning, moving, or retiring steps. |
| [rerun-or-accept.md](references/rerun-or-accept.md) | A step is not `fresh`, including an input that `task read` or `task frontier` flags before you build on it. |
| [protect-and-completion.md](references/protect-and-completion.md) | The IMPLEMENT completion check, `Stage: protection`, or choosing or changing how a key result is protected. |
| [drift-test-quality.md](references/drift-test-quality.md) | Writing, refreshing, or reviewing a drift or regression test. |
| [diagnosing.md](references/diagnosing.md) | A state you did not expect. |
| [adoption.md](references/adoption.md) | Adopting reproduction: a whole existing project, or a first one-task trial. |
| [online-only-files.md](references/online-only-files.md) | A file a step reads or writes is online-only on this machine (Dropbox, Google Drive, Box, iCloud), or you are about to download one. |
