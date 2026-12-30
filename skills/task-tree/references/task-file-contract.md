# Task File Contract

Load for the `task.md` contract: frontmatter, body sections, status/dependency mechanics, inherited context rendering, results shape, stale-content cleanup, figure embedding.

Tree-design judgment — objective writing, splitting, placement, durable homes, update-task lifecycle, context distillation, retroactive tree creation — lives in `skills/superplan/references/task-tree-design.md`.

## Tree Shape

`superRA/` holds top-level tasks as direct subdirectories, each with its own `task.md`. An umbrella `superRA/task.md` is optional — add one only when a shared `## Objective` / `### Context` spans every top-level task, per `task-tree-design.md` §Context Distillation's lowest-ancestor rule. It is an ordinary task, not a privileged one.

"Top-level" describes position (no parent), not scope — such a task may be leaf or branch, narrow or broad, like any nested task.

Files retained in a task directory are not task nodes — placement and the `attachments/` task-discovery exception in `skills/using-superra/references/task-companion-files.md`.

## Task Anatomy

Every `task.md` — top-level, branch, or leaf — uses the same frontmatter and body sections. The tree is recursive: a task frames its own subtree; an umbrella task frames the whole project only because its subtree is everything.

**Start each major section with `## ` at the left margin.** The frontmatter `title` names the task. For nested headings and default folds, follow [Task headings and folds](../../communicate/references/markdown.md#task-headings-and-folds).

**Put binding requirements, including required validations, in `## Objective`.** A reviewer rejects work that violates them. Descendants inherit only ancestor objectives (§Context Inheritance).

The frontmatter field set is **closed**: `title`, `status`, `approved_by`, `depends_on`. Any other key is discarded the next time a CLI mutation rewrites the file (including ancestor-status rollups) — put custom metadata in a body section.

- **`status`** — task-local validity marker. Values: `not-started`, `in-progress`, `implemented`, `revise`, `approved`, `archived`, `postponed`. Co-owned across the dispatch lifecycle: implementer owns transitions up to `implemented` (including `revise` → `implemented` on fix rounds); reviewer owns `implemented` → `revise`, `implemented` → `approved`, and `approved` → `revise` when integration review surfaces issues in a previously approved task. Independent review is triggered, not scheduled — when none runs, the orchestrating agent sets `implemented` → `approved` on its own verification. Replan transitions — flipping a widened `approved` task to `revise`, resetting downstream dependents — are planner judgment, owned by `superplan/references/task-tree-design.md` §Objective rewrites on scope expansion. `archived` and `postponed` are orchestrator/researcher scope decisions, not dispatch verdicts: `archived` removes the task and its subtree from the active dependency graph, with downstream warnings; `postponed` parks the task off the frontier and blocks its dependents until resumed (set back to `not-started`). Review-only trees (e.g. writing-workflow review lanes) skip the implementer states — tasks go from `not-started` straight to `revise` or `approved` as the reviewer sets them.
- **`approved_by`** — who checked an `approved` leaf, set in the same edit as the status: `researcher` (approved it in the dashboard or in chat), `reviewer` (an agent that did not do the work), `agent` (its own check only). A weaker check never replaces a stronger one. It goes when the status changes, and a parent never has one. Two lines count as none; absent means not recorded.
- **`depends_on`** — sibling directory names, sibling-only; parent status rolls up from children automatically. Dependent siblings are ordered peers, not inherited context — read a dependency's `## Results` only when the downstream objective needs it.
- **`## Objective`** — planner-owned: the task's goal plus any scoped `### Context` / `### Conventions` / `### Constraints` its subtree inherits. Implementers read it but do not rewrite it.
- **`## Details`** — optional, shared, nonbinding. The planner supplies relevant context, surveys and a proposed method. The implementer keeps the actual method and its executable steps together (§Reproduction Section).
- **`## Results`** — implementer-owned findings record. See §Results Shape.
- **`## Revision Notes`** — temporary update delta: what changed, why, how significant (trivial/mechanical vs. substantive). Planner- or orchestrator-authored on an objective rewrite (`task-tree-design.md` §Objective rewrites on scope expansion); the implementer removes it once incorporated, in the same commit that sets `status: implemented` (`implement-task` §Execution) — whether or not review follows.
- **`## Reproduction`** — optional legacy step declarations (§Reproduction Section).
- **`## Review Notes`** — reviewer-owned. Present while any item remains: open `[BLOCKING]` findings at `revise`, or the tier/focus header and any un-actioned `[ADVISORY]` items at `approved`. A task may sit at `revise` with deferred findings while the orchestrator advances dependent work.
- **`## Sync Impact`** — temporary, integration-phase-only. Added by the sync author during `superintegrate` Sync to tasks whose post-sync diff needs task-specific context; removed at Integrate closeout. Format owned by `semantic-merge/references/workflow-sync-author.md`.

## Context Inheritance

`superra task read <path>` renders the task with its ancestor chain, including each ancestor's full `## Objective` and nested `### Context` / `### Conventions` / `### Constraints` — that is how a scoped subsection reaches every descendant's agent. What a subsection carries, and when to point rather than distill: `skills/superplan/references/task-tree-design.md` §Context Distillation.

## Hierarchy Management Commands

The mutation command surface — `task create`, `task rename`, `task dep add/remove`, bulk status ops, the move/rename cascade rules — lives in `references/commands.md`. Single-field edits, including `status`, go through direct edit per `using-superra/SKILL.md` §Task Interface.

## Stale Content Checklist

Common stale content to replace in place (never strike through or append "Update:"):

- Objectives or `## Details` still describing an abandoned method.
- Results sections now incorporated into the current approach.
- Review items confirmed fixed on re-review.
- Sibling task objectives that assume an earlier approach which has since changed.
- Task `## Objective` or `## Results` descriptions superseded by a later task — rewrite in place to the latest shape; see `## Revision Notes` above for when to add one.
- Dated decision ledgers — a "Decisions" section, or a "per user decision `<date>`" note on a rule. A researcher decision enters a task file by rewriting the owning objective or constraint to its current state; date and deliberation stay in git.

## Results Shape

Each task's `## Results` matures through two stages.

### Two-Stage Lifecycle

- **Stage 1 — Dev log (IMPLEMENT phase).** `## Results` is the live, agent-facing findings record. A line belongs only if a future reader needs it to use, reproduce, or trust the result — the inclusion test mirrors the objective's rejection test in `task-tree-design.md` §Writing Objectives and Details. Detail that clears the test sits low in the pyramid or behind a link; anything a linked artifact, commit, or upstream task already carries is pointed at, not restated (`communicate`). Re-implementation replaces a task's results; it never appends history.
- **Stage 2 — Permanent record (INTEGRATE Mature & Consolidate).** After Protect selects results, documentation homes, consolidation dispositions, and protection mechanisms: create the user-facing documentation and result files first, then distil each touched task's `## Results` to a disposition below and apply the structural fold owned by `skills/superplan/references/consolidation.md`. Ordering and record verification: `superintegrate/references/mature-consolidate.md`.

### Maturation Disposition Menu

Stage-2 distillation picks one disposition:

- **Mature** — default for key or substantive results. Synthesize the findings into the agreed user-facing document or result file at its project-appropriate durable home, then leave a concise reader-facing account in the durable task linking the permanent artifact and any retained task-local evidence. A short retained subsection suffices when a full narrative would overstate minor work.
- **Trim-to-pointer** — the task's own output *is* a document (report, rendered note, manuscript section): reduce `## Results` to a one-line pointer, so the document stays the single source of truth rather than a summary that duplicates it and drifts.
- **Drop** — Protect selected the result for omission, or the task is a minor fix not worth surfacing as an outcome: trim heavily or drop `## Results`.

When the consolidation fold removes a task's directory (Merge or Flatten), its distilled results move into the **target** task's `## Results` at the chosen level — a one-line note, a short subsection, or folded into the target's narrative. Nothing is left behind in the deleted directory.

**Guardrail:** results selected to keep at Protect are never dropped. Permanent documentation, result files, and matured task results form the protected record; selected automated checks supplement it.

### Subsection menu

Most results are a few lines under `## Results` with no subsections. Add one only when it carries a takeaway the inclusion test keeps — the default for every entry below is to omit it.

| Subsection | Add when |
|---|---|
| `### Key Findings` | more than one finding a researcher would quote or act on needs separating from the surrounding narrative |
| `### Row Counts / Sample` | a downstream task or reviewer must reconcile against the sample the work produced |
| `### Figures and Tables` | the task produced a [figure or table](../../communicate/references/markdown.md#file-references) a reader needs to see |
| `### Notes` | a caveat, data quirk, or decision changes how the result is read |
| `### Notation & Assumptions Ledger` | theory-modeling tasks — required by `theory-modeling/SKILL.md`; tasks introducing nothing record "None." |

`superra task result add --finding` is the exception: it appends under a `### Key Findings` heading, creating it when absent, since it needs a fixed insertion anchor rather than parsing hand-written prose. Results assembled by direct edit — the usual path — follow the menu.

### Section Ownership

Implementer and reviewer duties on `## Results` live in the role skills (`superRA:implement-task`, `superRA:review-task`); orchestrator parent-rollup and disposition duties in `superimplement` and `superintegrate/references/mature-consolidate.md`. Beyond those: the planner creates `task.md` with an empty or placeholder `## Results`; a standalone author owns everything.

Any `## Results` riding higher than the task that produced a finding — a parent rollup, a monitoring summary, the matured narrative — links down to the owning task rather than copying the finding up the tree. A rollup is strictly shorter than the children it covers.

### Figure Embedding

Commit figures to `attachments/` beside `task.md`. Follow [Figures](../../communicate/references/markdown.md#figures) for PDF and image links.

## Effective Dependencies

**Author only logical prerequisites in `depends_on`.** The effective graph combines them with the consumed-output edges inferred from reproduction steps. Removing a logical declaration leaves any inferred edge intact.

**Validate at every task boundary.** Nodes are direct child task groups and the containing task's own steps; edges inside one collapsed child stay internal. `depends_on` cycles and step cycles are errors. Any other loop at a boundary, over `depends_on` and file edges together, is a **task-level cycle**: a warning naming the loop. An edit that creates one or pulls another task into one is refused; nothing else is, so an existing cycle blocks no edit, frontier, or build. A parent's setup step → child task → parent's report step is valid; adding a child preserves existing step identities and hashes.

**Only `depends_on` gates readiness.** Active prerequisites at `implemented`, `approved`, or `revise` satisfy the gate; `not-started`, `in-progress`, or `postponed` block. A group's prerequisites apply to its descendants. File edges never gate: `task frontier` and `task read` report each input whose producer is `stale`, `missing`, or `failed` — file, producer, and state — then one line asking for the stale-rule decision, with the `build --dry-run` and `explain` commands. A missing input fails only the build that reads it. Stale steps are listed by `repro status`, not the frontier.

**Exclude archived tasks and their subtrees from the active graph.** Their declarations stay for downstream warnings. Their consumed artifacts become saved inputs: available files remain usable, and a missing one blocks the consumer's build, which names its archived producer. Archival creates no blocking dependency or cycle.

**Reproduction errors block only the builds they touch, never planning.** `repro build` and `accept` refuse, and `status` exits non-zero, on an error in a selected step's owning task, a step cycle through a selected step, project-wide configuration, or a failed declaration of a step producing a file a selected step reads. A broken variable touches only the steps that use it. A malformed declaration registers nothing. A build warns when an external input might be its output. Frontier, read, and tree edits proceed with inputs unknown. A `depends_on` error or unparseable task makes `task frontier` fail and never blocks a build; mutation preflight refuses only an edit that adds one. Invalid declarations stay readable with their findings.

## Reproduction Section

**File edges order builds** independently of prose order and `depends_on`. For registration and retirement see [designing the graph](../../reproducibility/references/designing-the-graph.md).

**Each top-level fence labeled exactly `repro` in `## Details` registers one step.** Start the fence at the left margin and put one YAML mapping directly inside it. Wrap examples in longer outer fences.

````markdown
## Details

Match monthly returns to firm identifiers.

```repro
name: build-panel
cmd: julia --project=. Code/build_panel.jl
deps: [Code/build_panel.jl, data/crsp_monthly.parquet]
outs: [results/panel.parquet]
```

Verify that each firm appears at most once per month.

```repro
name: check-panel
kind: check
cmd: julia --project=. test/check_panel.jl
deps: [results/panel.parquet, test/check_panel.jl]
```
````

**Legacy `## Reproduction`** accepts exactly one fenced `yaml` block containing a `steps:` list of the same mappings. Both formats work alone or together. Moving a mapping between formats leaves its identity and build signature intact. Declare each step once.

### Step references

Cite a step with `[build-panel](../data/task.md#step-build-panel)`, relative to the citing file; use `[build-panel](#step-build-panel)` within its own task. The fragment's name must match a step declared in the target task. `task check --category links` validates these citations.

Keep the step name stable when reordering or editing its command. Task moves rewrite relative links; a step rename also requires updating its citations. Citations do not create execution dependencies.

A shared dashboard link uses `#/<task-path>?step=<name>` with its worktree selector intact.

### Step keys

| Key | Value |
|---|---|
| `name` | Slug, unique across the active graph. Archived name/output conflicts are diagnostic only and cannot replace an active producer. |
| `title`, `description` | Optional nonempty strings. Give the step a short display title and describe its purpose in one sentence. Both are excluded from the build signature. |
| `cmd` | Shell string, run from the project root. Mutually exclusive with `runner`. |
| `runner` + `script` | Expands a runner template from config; the script is added to `deps` automatically. |
| `deps` | Files, globs, or directories the step reads. With `cmd`, list the script here. A glob (`data/raw/*.csv`, `out/**/*.parquet`) reads the files it matches: `*` stays inside one folder, a whole `**` segment spans any depth, and no wildcard matches a leading dot; quote a glob that starts with `*` or `[`, and write a literal `[` as `[[]`. A glob that matches no file reads as missing. A directory dep hashes every file in it, `.DS_Store` and build leftovers included. A glob or directory dep reads every out that matches or lies inside it, so each producing step gets an edge. |
| `ignored_deps` | Files, globs, or directories of code that the step loads and that cannot change its result. Each clears its unlisted-code warning, for the code it alone loads too. Excluded from the build signature. |
| `outs` | Files or directories the step writes, never globs. A directory out owns every file inside it, so a downstream `deps` entry below that directory infers the edge; no other step's out may lie inside it. |
| `kind` | `build` (default) or `check`. A `check` step declares no `outs`. It reruns when its deps change. |
| `params` | Flat mapping hashed into the step's definition. |

Per-out options go in a nested block item:

```yaml
outs:
  - "${OUT}/intermediate.arrow"
  - path: "${OUT}/very_large.arrow"
    sidecar: "${OUT}/very_large.arrow.sha256"
  - path: paper/paper.pdf
    may_skip: true
```

**`may_skip: true`** exempts the out from [the written rule](#what-invalidates-a-step), as for a PDF from `latexmk`. Excluded from the build signature.

**`sidecar`** — within the selected producer chain, the runner hashes the sidecar instead of the out, so a hand-edit of the out goes unnoticed until the sidecar is rewritten. A saved input and an accepted output are hashed by their actual bytes.

### Project config

Project-wide reproduction settings live under the `reproduction:` key of `superRA/config.yaml`. Top-level keys of that file are namespaced by concern, so later configuration moves in beside `reproduction:` rather than into a second file.

```yaml
reproduction:
  vars:
    DATA: Data/derived
    OUT:
      shell: "Code/output_root.sh"
    SCRATCH:
      env: PROJECT_SCRATCH
  runners:
    julia: julia --project=. {script}
```

| Key | Value |
|---|---|
| `vars` | Name → a literal, `env: NAME`, or `shell: "…"`. Evaluated once per invocation. |
| `runners` | Name → command template containing `{script}`. |
| `env_deps` | Optional paths added to every step's deps. Default environment-file handling belongs to [reproducibility](../../reproducibility/references/diagnosing.md#environment-changes). Machine-specific files — sysimages, caches — never belong here. |
| `normalize` | File glob → output cleaner, applied after a step succeeds and before its outs are recorded: `builtin:pdf` (strips PDF dates, producer names, and document IDs; runs through `uv`), a shell command run from the project root with `{path}` replaced by the file (else appended) that rewrites it in place, or `off`. First match wins; a glob without `/` matches the file name, one with `/` the declared path, where `*` also crosses `/`. The default `"*.pdf": builtin:pdf` follows the configured entries, so `"*.pdf": off` disables it and `"*": off` disables every cleaner. A failing command fails the step; a PDF the built-in cleaner cannot rewrite (encrypted, signed, no `uv`) is left as written with a warning. |

`${VAR}` interpolation applies to `cmd`, `deps`, `outs`, `script`, and `env_deps`. **Every node keeps its variable-form path as its id** alongside the resolved path.

### What invalidates a step

- **Changed content, never a timestamp.** A step reruns when the SHA-256 of a dep, an out, or its definition — `cmd` or the expanded runner, `params`, the resolved command text, the `normalize` cleaners that apply to its outs — differs from its lock entry. `touch` and an mtime-only change, such as a Dropbox re-sync, rehash without invalidating; restoring a file's original bytes restores freshness.
- **A changed root** invalidates through changed content or resolved command text; relocation to identical bytes preserves freshness.
- **An external input** is hashed like any dep: a redelivered extract restales its consumers.
- **An `env_deps` file** that changes invalidates every step.
- **A Julia `.jl` dep** expands to every file it reaches through a statically resolvable `include`, so a helper edit invalidates its consumers without being listed. Each included file keeps the path as written, below the project root or a `${VAR}` directory. An `include` that does not resolve, or reaches a file outside both, is reported for hand declaration.
- **An out the last run did not write** makes the step `stale` though the command succeeded, and later steps in that build are skipped. Four exits: a corrected script and a new run; removing the out from `outs`; `may_skip: true` on it, for a command that skips an unchanged file on purpose; an acceptance, for a file that is right as it is.
  - Written in that run counts, whatever the content or date: the same bytes again, `cp -p`. One file written inside a directory out is enough, as is a directory left empty.
  - Restoring the inputs of the last complete run clears it only when no run on those inputs left the out unwritten.
- **Identical output stops the cascade.** A rerun that regenerates its outs byte for byte, after the `normalize` cleaners, leaves its descendants fresh. Steps run with `SOURCE_DATE_EPOCH=315532800` unless the environment sets it, so tools that honor it stamp a fixed date.
- **A failed forced rerun** stays `failed` until a successful retry, which the next build attempts even with unchanged inputs.
- **A stopped or killed run** keeps the step's earlier evidence when its outs are untouched. Once an out changed, the step reads `stale` until it is rebuilt or the earlier out is restored.

### The YAML subset

Both declaration formats and `config.yaml` use the same bounded YAML subset.

- **Accepted:** block mappings, block lists, inline lists of scalars, plain and quoted scalars, `#` comments.
- **Rejected:** anchors, aliases, tags, multi-line (literal or folded) scalars, inline mappings, duplicate keys, tab indentation.
- **Rejected here, accepted by `pyyaml`:** an unpaired `'` or `"` inside a plain scalar (`cmd: echo don't` — quote the whole scalar); an escaped `\"` inside a double-quoted scalar; any escape outside `\n`, `\t`, `\r`, `\\`, `\/`, `\0`, including `\uXXXX`.

Inline lists are flow context, where YAML reserves `{`, `}`, `[`, `]`, and `,`: quote a `${VAR}` path there (`deps: ["${OUT}/panel.parquet"]`) or use a block list. Both parsers reject the unquoted form.

### Validation

Findings come back in the `Finding` shape shared with `task check`, under the `reproduction` or `dependency` category.

**`[ERROR]`**

- **Text** — prose outside the fence in `## Reproduction`, a `repro` fence without a single step mapping, or YAML outside the subset.
- **Names and outs:** a missing or non-slug `name`; a duplicate active step name; two active steps declaring the same out; one step's out inside another step's directory out.
- **Step shape:** a step that declares neither `cmd` nor `runner` + `script`; a `kind` other than `build` or `check`; a `check` step with outs; a `deps`, `ignored_deps`, or `outs` value that is not a list; an `outs` entry that is neither a path nor `path:` with an optional `sidecar:` or `may_skip:`; a `may_skip` other than `true` or `false`; a `*` or `?` in `outs`, `sidecar`, or `script`; a `params` value that is not a flat mapping.
- **Dependencies:** step cycles, unresolved logical prerequisites, or incomplete task parsing.
- **Keys and config:** an unknown section, step, or `reproduction:` key; a `runner` the config does not define; a runner template without `{script}`; an unknown `${VAR}`.

**`[WARNING]`** — a dep that neither exists on disk nor is produced by a step; a declared dep that is a folder on disk and lies in no step's out (name the files or a glob); a glob no step produces that matches no file; an archived or postponed prerequisite; a task-level cycle; an `include` that could not be resolved or lies outside the project root and every `${VAR}` directory; a retired key, which is ignored: `tier:` in a section or step, `env_probe` or `code_roots` under `reproduction:`.

**Unlisted code** — an advisory `[WARNING]` that changes no state, one per step, when its command or script loads a project code file that no `deps` entry covers. Clear it with the lines it prints, under `deps` or `ignored_deps`.

- Covers Python imports, R `source`, Stata `do`/`run`/`include`, and shell `source`, followed through the files they load. A Python import inside a function counts only in a script that the command names.
- Follows a Python import only where superRA can tell that Python looks: the script's folder, `PYTHONPATH`, `sys.path`, a `.pth` file of the environment, and for a `pytest` command the folder of a `conftest.py` and `pythonpath`.
- Not covered: a path the text does not give, such as one built at run time; a name that matches no project file; a notebook's code; a script that a shell script starts as a program.

**Unregistered results artifact** — an advisory `[WARNING]` that never blocks, one per file, when a task's `## Results` links a file on disk that looks generated (a data or exhibit extension, or a `.tex` inside a directory some step writes into) and that no active step declares as an out and no step reads as a dep. Silent for a tree with no step declarations or `reproduction:` config, for prose and source links, and for scratch paths.

An out that has never been built is runner state, reported as `missing` by `repro status`, not a check finding — a fresh clone of a correctly declared tree checks clean.

### Records

`superra repro` writes these; never hand-edit them. Formats: [internals.md §Reproduction records](internals.md#reproduction-records).

| Path | Git | Holds |
|---|---|---|
| `superRA/.repro/lock.json` | committed | Each step's last successful build: definition, dep, and out hashes and file sizes by variable-form path, and the platform it ran on. |
| `superRA/.repro/acceptance/<step>.json` | committed | The step's reviewed acceptance: reviewed hashes, saved-input digests, reason, optional per-node notes. |
| `superRA/.repro/local/` | ignored by git and Dropbox, one per checkout | Hash cache, logs, successful-build receipts, check stamps, `explain`'s history index. |

**A reviewed acceptance makes its step `fresh`** until anything it recorded changes: an input, a saved input's bytes included, the definition, or an output. While a file it recorded cannot be checked here, the step reads `unverified`, not invalid. It can precede the step's first build. It changes no task status, lock entry, or check stamp; a check is accepted only over its previous successful run with an unchanged stamp.

- **A bad record disables only itself.** An acceptance record that does not parse or validate — a merge conflict, a hand edit — is set aside with a warning; its step reads as not accepted until `accept` or `revoke` replaces it.
- **Records at the project root still work:** `repro-lock.json`, `repro-acceptance/`, and `.superra-repro/` are used in place until `superra repro migrate` ([commands.md §Reproduction](commands.md#reproduction)).
- **A legacy `repro-acceptance.json` ledger still validates.** The first `accept` converts it into per-step files and removes it; commit both changes.
