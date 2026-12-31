# Task Tree Internals

Load when changing the task-tree scripts, hooks or record formats, or when migrating an older project. The dashboard has its own file: [dashboard-internals.md](dashboard-internals.md).

- [Module map](#module-map)
- [Data layer](#data-layer-_task_iopy) — parsing, [dependency snapshot](#effective-dependency-snapshot), [YAML](#yaml-parsing)
- [Hook architecture](#hook-architecture)
- [Migration](#migration-plan_migratepy)
- [Reproduction records](#reproduction-records) — formats on disk
- [Reviewed reuse execution](#reviewed-reuse-execution) — how a build uses them

## Module Map

`cli.py` defines every command's options and calls the module that does the work; `repro_run.py` defines its own for `superra repro`. Besides those two, only `plan_dashboard.py`, `task_hook.py`, `normalize_pdf.py` and the dashboard's worker processes run as scripts.

| Concern | Owner |
|---|---|
| Parse, write and walk task files; move rewrites | `_task_io.py` |
| Status values, rollup, the approval rule, who can check | `_task_status.py` |
| Finding shape, `OUTPUT_CAP`, tree validation | `_task_validate.py`; `task_check.py` is the command |
| Dependency composition, readiness, cycles | `_task_dependencies.py` (pure); `_task_snapshot.py` adapts it to files and step states |
| User and project settings, the YAML subset | `_config.py` |
| Step declarations and the reproduction graph | `_repro.py` |
| Hashes, node identities, target selection | `_repro_evidence.py` |
| Step freshness | `_repro_state.py` |
| Code that a step loads and does not list | `_repro_loads.py`, for `task check`, the hook and the dashboard |
| Record locations; the move between them; paths, locks and atomic writes | `_repro_layout.py`; `_repro_migrate.py`; `_repro_store.py` |
| Acceptance and receipts | `_repro_records.py` (read, write, validate), `_repro_acceptance.py` (capture, review, revoke, impact) |
| Saved inputs outside a build, build guards | `_repro_scope.py` |
| Evidence behind `explain` | `_repro_provenance.py` |
| Which steps a build runs | `build_plan.py`, shared by the runner and the dashboard estimate |
| Task comments on disk | `_comments.py` |
| Approve and Undo on the dashboard, and what the agent hears of them | `_approval.py` |
| Changed-file detection; which checkout a path belongs to | `_edit_detect.py`; `_checkout_scope.py` |
| What the hook has told a session; the notices with a user's message | `_hook_markers.py`; `_hook_notices.py` |
| Finding the installed scripts | `wrapper_resolver.py`, which renders both `superRA/superra` and `hooks/task-hook` |

Tests sit beside the scripts and in `scripts/tests/`, named for the module they cover. Hook gate tests are under `tests/hooks/`.

## Data Layer: `_task_io.py`

- **Reads tolerate, checks refuse.** A tree walk keeps an unknown status as written and an unreadable `task.md` as a parse-error node. `task check` reports both.
- **`attachments/` is opaque.** Every walk and task-path mutation skips it and rejects a symlinked task directory, `task.md` or path component. Iterate task files with `iter_task_markdown_files`, never a recursive glob.
- **Pass `task_root` to every parse.** A bare parse infers the root and gives a different path under a nested `--root`.
- **Write through `write_task` or another atomic replace.** The dashboard and concurrent hooks read these files at any moment.
- **Children come back in `depends_on` order,** ties and cycles alphabetical. Every listing keeps this order; file edges never change it.

### Effective dependency snapshot

`_repro.build_graph()` parses the tree and configuration once, infers file edges, and calls `_task_dependencies.compose()`. The rules it applies are in the [task-file contract](task-file-contract.md#effective-dependencies).

- **`Graph.dependencies`** — readiness (`logical` edges), task inputs (`files` edges, archived producers included), task-level cycles. Its `findings` hold dependency findings only; `Graph.findings` adds reproduction findings.
- **Archived tasks** — their steps move to `Graph.archived_steps`.
- **Index lifetime** — a graph builds its step and output indexes once, so finish the declarations before linking.
- **Serialized boundaries** — node IDs are `task:<path>` and `step:<name>`; each edge keeps its `evidence` list.
- **Shell variables** — parsing, mutation preflight and the hooks never run a configured `shell:` command.
- **Structural JSON** — `task tree --json` takes `effective_depends_on` from `logical` edges only, and gives null while the declarations are incomplete.

### YAML parsing

`_task_io.py` parses frontmatter itself: scalars, inline and block lists, `~` as null. `_config.py` parses the reproduction [YAML subset](task-file-contract.md#the-yaml-subset), whose accepted text must read as `pyyaml` reads it, except that a date (`1994-01-01`) and a sexagesimal (`12:30`) stay strings.

## Hook Architecture

The manifests `hooks/hooks.json` (Claude Code) and `hooks/hooks-codex.json` select what runs. These entries read or write task files:

| Event | Entry | Can block |
|---|---|---|
| PreToolUse | `guard-task-approval`: `status: approved` beside a `[BLOCKING]` note, or with an old or second `approved_by` | Yes |
| PreToolUse | `guard-task-cycles`: an edit that adds a [task-level cycle](task-file-contract.md#effective-dependencies) | Yes |
| PreToolUse | `ensure-communicate`: a main-thread Markdown edit before `communicate` is loaded | Yes |
| UserPromptSubmit, PreToolUse:Bash | `task-hook`: seeds the edit baseline | No |
| UserPromptSubmit | `task-hook` → `_hook_notices.py`: shows approvals changed on the dashboard and open comments new to the session | No |
| PostToolUse | `task-hook` → `task_hook.py`: reconcile, checks and reminders | No |

**Gates** share payload parsing, responses and edit reconstruction in `hooks/gate_common.py`.

- **Cycle gate** — covers `Edit`, `Write` and `apply_patch`, is off during an unfinished merge, rebase, cherry-pick or revert, and passes whatever it cannot reconstruct. A loop that lands is a `task check` warning, repeated once per session to a task inside it.
- **Approval gate** — also covers Bash, and refuses an approval it cannot reconstruct when the file on disk holds a blocker or, for Bash, an `approved_by` from an earlier approval.

**`task_hook.py`** always exits 0. One call runs in this order:

1. **Detect.** `_edit_detect.detect` compares the watched files with the session's baseline, so an edit through any tool counts. It never infers a change from the command text.
2. **Structural Bash.** A command that names a task root and moves, copies, removes or makes a path reconciles the whole tree. A same-parent rename first gets the `depends_on` and Markdown-link rewrites of `task move`; tracked source files stay unrewritten. A cross-parent move or a delete only warns.
3. **Process each changed file** (`_process_paths`) — Markdown reminder and render check, removal of an `approved_by` that no longer counts, there and on the parents, rollup and validation, then the reproduction reminders and the unlisted-code warnings.
4. **Detect again** when the hook wrote a task file, discarding the result, so its own writes never read as an edit.

Invariants across those phases:

- **One tree read** — every phase and graph build takes the tree from `_tree`. The rollup updates the shared tree as it writes; after any other write to a task file, call `_hook_wrote()`.
- **Watched set** — Markdown, scripts and `config.yaml` under the task root, plus the declared inputs of registered steps, minus step outs. The list is recomputed only when a `task.md` or `config.yaml` changes.
- **Detection stops at the session's own repository,** any worktree included. A file the tool call names, or a structural Bash command, is reconciled wherever it is.
- **Conflicted trees are read-only.** During an unfinished merge, rebase, cherry-pick or revert, or with conflict markers in the edited file, the hook validates without writing.
- **State** — `hook-baseline/<session>.json`, `hook-markers/<session>/<digest>` and `slow-calls.log` in the [state folder](#layout). A payload without a session ID uses an hourly key. The `implemented` coverage reminder is keyed to the task, and clears when the task leaves that status.
- **Comments** — the notice reads the task roots of the session anchor and the payload `cwd`, and marks each comment by its text and its last reopening, those past the cap included. The marks are kept in the state folder and in the git folder, which all worktrees share, so a comment is told once per repository. It quotes what a person wrote under the author's name, never as the hook's own instruction. A comments file that is not JSON (the hook has no `pyyaml`), cannot be opened or is online only is named instead.
- **Size** — approvals and comments of one message share `NOTICE_CAP`, and the newest that fit are shown.
- **Approvals** — the dashboard logs each change in `approvals.json` in the state folder, with the status in the last commit. A change is told only while the task has the status it set and no commit has touched the status since. An open session is compared with the status it knew, a new one (no baseline yet, so the notice runs before the baseline is seeded) with the last commit. An agent's edit or `superra task update` that sets another status drops the task's log (`forget`), and nothing is told during an unfinished merge or rebase.
- **Time budget** — a call past `TIME_BUDGET_SECONDS` skips validation and reminders and names the commands that run them. Rollup and the second detection still run.
- **Payload** — feedback goes only in `hookSpecificOutput.additionalContext`. Codex rejects a top-level copy, and needs `{}` where Claude Code gets silence.
- **A new check** caps its output with `_capped`, takes its graph from `_hook_graph` so no `shell:` command runs, and, when the budget can skip it, has an entry in `_SKIPPED_COMMANDS`.
- **Codex coverage** — its shell interception is incomplete; Bash coverage there is best effort.

**Regenerate `hooks/task-hook`** with `superra wrapper render-hook --output hooks/task-hook`; never hand-edit it.

## Migration: `plan_migrate.py`

### From legacy PLAN.md + RESULTS.md to superRA/

```bash
superra task migrate from-plan --plan-md PLAN.md --results-md RESULTS.md --output superRA
```

The output directory must be empty, apart from the `superra` wrapper. Text before the first task becomes the root `task.md`; each task becomes `NN-slug/task.md`.

**The parser skips what it does not recognize, without a warning.** Before migrating, check that `grep -c '^### Task [0-9]*:' PLAN.md` equals the number of tasks, then normalize the rest:

| Source | Required form | Otherwise |
|---|---|---|
| Task heading | `### Task N: Title` | The task is absorbed into the one before it |
| Results heading in RESULTS.md | `## Task N: Title`, same numbers | The text joins the previous task's results, or is lost when there is none; a section whose first line says "Not started" is skipped |
| Dependencies | `**Depends on:** Task 1, Task 3` or `*(none)*` | An unknown reference is dropped |
| Status | `**Integration status:**`, else `**Review status:**`, else checkboxes | `not-started` |
| Checkboxes | `- [x]` or `- [ ]` exactly | `[~]` and `[-]` are not counted |

Checkboxes give `implemented` when all are checked and `in-progress` when some are.

**Migrate by hand** when the plan has no numbered tasks, is mostly nested prose, or holds three tasks or fewer: `superra task create` each task, then fill it from the [template](../SKILL.md#task-file-format).

### Upgrade from v1 to v2 format

```bash
superra task migrate upgrade                   # ## Steps → ## Objective; drops the repeated # Title
superra task migrate upgrade-status --dry-run  # review_status / integration_status → status
```

Both can run again safely. `upgrade-status` takes `integration_status`, then `review_status`, then `status`, and removes any `## Workflow Status` section.

## Reproduction records

Agent-facing summary: [task-file contract §Records](task-file-contract.md#records).

### Layout

`_repro_layout.py` decides where records sit. This file writes the task-root paths.

| | Task root (default) | Project root (until `superra repro migrate`) |
|---|---|---|
| Lock, committed | `superRA/.repro/lock.json` | `repro-lock.json`, or `pytask.lock` with `repro-builds.json` |
| Acceptance, committed | `superRA/.repro/acceptance/` | `repro-acceptance/`, or `repro-acceptance.json` |
| State folder, per machine | `superRA/.repro/local/` | `.superra-repro/` |

- **Task-root records win; otherwise any root-level record keeps the whole project in the root layout.** The state folder follows the records, so an older superRA sharing the checkout reads the same state. Leftover root-level records are never read, and every command warns until they are removed.
- **`superRA/.repro.migrating/` marks a migration in progress.** While it exists, `compute_status`, `explain` and `mutation_lock` refuse. A reader calls `RunnerPaths.settled` before and after its work; `mutation_lock` checks again once it holds the lock, and refuses if the records moved.
- **Create the state folder through `self_ignore`,** which keeps it out of git and Dropbox. The CLI creates it for any tree with steps; the dashboard's read routes never do.
- **A check stamp's lock ID stays `.superra-repro/stamps/<step>.stamp`** in both layouts; `Step.stamp` is the file.
- **The task root's `.repro/` and `.repro.migrating/` are never part of a dependency** that a directory or glob covers, in either layout. A `.repro` folder elsewhere is hashed like any other.
- **Lock history covers both locations** in either layout.

### The lock

Each step's last successful build, one line per step entry, so that two branches changing one entry always conflict. In a lock with conflict markers, only the entries on which the two sides differ are dropped; their steps read `missing` until rebuilt.

| Field | Binding |
| --- | --- |
| `version` | `2`; `1`, one key per line, still reads |
| `steps.<name>.spec` | Step definition hash: declared half, `:`, resolved half |
| `steps.<name>.deps`, `.outs` | Logical path → content hash; a sidecar-tracked out hashes its sidecar, a check step's out is its stamp |
| `steps.<name>.built_on` | `platform` (OS and CPU architecture) |
| `steps.<name>.sizes` | Optional. Logical path → bytes, of the out itself for a sidecar-tracked out; none for a directory |

- **Freshness reads `spec`, `deps` and `outs`.** `sizes` can only make an online-only file read changed, never matching.
- **A build drops entries of steps no longer declared,** but none while any task's declaration fails to register.
- **Hash cache** — `hashes.json` in the state folder maps an absolute path to `[size, mtime_ns, sha256]`. Status, builds and acceptance share it, so a rewrite that keeps both size and mtime goes unseen. `loads.json` beside it keeps what each code file loads by the same rule, until `_repro_loads.py` itself changes.

### Acceptance records

One file per step, sealed by its `id`. A record whose `id` does not match, after a line merge for example, is set aside with a warning.

| Field | Binding |
| --- | --- |
| `id` | SHA-256 of the canonical JSON record excluding `id` |
| `basis` | `reviewed`; the only accepted value |
| `lock` | SHA-256 of the preceding successful lock entry's `deps` and `products`; `null` when the runner has never built the step |
| `state` | Reviewed `deps` (the `<step>::spec` node included) and `products` hashes; `outputs` only when actual output fingerprints differ from `products`, as with a sidecar |
| `boundary_inputs` | Saved inputs at acceptance: logical path, producer, and actual digest |
| `reason`, `reviews` | Required overall rationale and optional per-node notes |

- **Two checkouts accepting one state write identical bytes.** Keep resolved paths, user and host names, and times out of the record.
- **An acceptance covers only what is on disk and valid:** no graph error in the selection, no missing input or output, no failed last run, no stopped one that changed an out.
- **The legacy `repro-acceptance.json` ledger** (`version: 1`) reads with its `baseline.lock` bound as `lock`.

### Successful receipts and saved-input baselines

`baselines/<step>.json` in the state folder records what a successful run read and wrote: output digests, the step definition, small UTF-8 dependency snapshots, and `boundary_inputs` read from producers outside `execution_scope`.

- **A receipt counts only while its state matches the lock entry.**
- **Snapshots stay local.** They never enter a committed record or a status payload.
- **An absent producer sidecar does not block a consumer:** the dependency reads `saved-input:<digest>` until the consumer runs again. The producer's own outs still need their sidecars.

### Build guards

`BuildGuard` aborts a run when the selected steps' definitions, resolved paths or artifact ownership change under it. Unrelated tasks, statuses, prose and unused settings can change freely. Acceptance is stricter: it refuses when any declaration or setting in the tree changed, and rechecks its files immediately before writing.

### Explain sources and history

`_repro_provenance.py` names every known state that holds a changed file's hash: a lock revision, a git revision, the local receipt, the acceptance, or a Dropbox conflicted copy. It searches local and remote-tracking branches without fetching, under the caps at the top of the module, resolves only changed nodes, and hashes nothing outside the checkout.

## Reviewed reuse execution

`repro_run.py` runs steps in dependency order, on threads under `-j`.

- **One rule decides freshness.** A build checks each step with `compute_status` as it starts, with the whole selection as `scope`, the rule `status` reports. `build_plan.plan` applies it to one status, for the dry run and the dashboard's Build panel.
- **`fresh`, a valid acceptance included, and `unverified` skip unless forced.** Any other step first needs every input on disk, not online-only.
- **Success is recorded last:** verify the outs, capture the receipt, then write the lock entry. A dependency that changed during the run fails the step. Running supersedes the step's acceptance. A stop with the outs untouched restores the earlier run record and acceptance.
- **An unwritten out lives only in the run record,** `runs/<step>.json` in the state folder. The lock entry and the receipt stay those of the last complete run, so the state is local to the checkout.
  - `unwritten` — the logical paths. `_file_marks` compares each file's times, size and inode before the command and right after it, ahead of the cleaners.
  - `owed` — those of them that restoring the inputs of the last complete run does not clear, because a run on these inputs, or a failed forced one, speaks against that run. `lock` is the digest of its lock entry. The rule stands above `UNWRITTEN_KEYS` in `_repro_records.py`.
- **Two locks** — `mutation_lock` excludes other processes that build, accept, revoke, normalize or migrate; `RECORD_LOCK` serializes record writes among one build's threads.
- **Parallel hashing names only files the serial code will hash** (`HashCache.warm`), so it adds no reads for a never-built step.
