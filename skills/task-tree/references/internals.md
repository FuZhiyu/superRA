# Task Tree Internals

Load when modifying the task-tree skill itself — scripts, data layer, hooks, migration logic.

## Setup: the `superra` CLI

Bootstrap and end-user invocation: `SKILL.md §CLI Setup`. Contributor run forms (local checkout): `CLAUDE.md §Local Task-Tree CLI Development`.

**Never run bare `uv run superra` from a research project.** There is no `superra` console entry, and `uv run` without `--script` provisions that project's environment. Use the wrapper or the bootstrap form in `SKILL.md §CLI Setup`.

## Data Layer: `_task_io.py`

All scripts share `_task_io.py` as the data layer:

### Task dataclass

```python
@dataclass
class Task:
    path: str           # relative path from task root (empty string for root)
    dir_path: Path      # absolute path to the task directory
    title: str
    status: str         # not-started | in-progress | implemented | revise | approved | archived | postponed
    depends_on: list[str]
    body: str           # full body text after frontmatter
    objective: str      # extracted from ## Objective
    results: str        # extracted from ## Results
    decisions: str      # extracted from ## Decisions (legacy)
    revision_notes: str # extracted from ## Revision Notes
    review_notes: str   # extracted from ## Review Notes
    children: list[Task]
```

Key properties:
- `is_leaf` — True when `children` is empty
- `is_root` — True when `path` is empty
- `slug` — last component of `path`
- `effective_status()` — returns own status for leaves, rolled-up status for branches

### Core functions

| Function | Purpose |
|---|---|
| `parse_frontmatter(text)` | Parse YAML frontmatter and body from task.md text. Returns `(dict, body_str)`. |
| `parse_body_sections(body)` | Split body on `## ` headers into `{section_name: content}`. Fence-aware: `## ` lines inside a ``` ``` ``` / `~~~` block are body content, not headers. |
| `serialize_frontmatter(fm)` | Serialize frontmatter dict back to YAML (without `---` delimiters). Field order is fixed. |
| `parse_task(path)` | Parse a `task.md` file into a `Task` object. Tolerates an unknown status (warns, preserves raw value); strict status validation lives in `task check`. |
| `write_task(task)` | Write a `Task` back to disk, preserving body content. Atomic: temp file + `os.replace`, so concurrent readers never see a half-written file. |
| `walk_tree(task_root)` | Recursively walk the task root, return root `Task` with populated children. |
| `resolve_path(task_root, task_path)` | Resolve a relative task path to its directory. Rejects paths that escape the root. |
| `compute_status(task)` | Roll up status from children. Excludes parked (archived/postponed) children; an all-parked branch rolls up to `postponed` if any child is postponed, else `archived`. |
| `collect_all_tasks(root)` | Flatten the tree depth-first (excluding root). |

### Effective dependency snapshot

`_repro.build_graph()` parses once, resolves configuration once, infers file edges, and calls pure `_task_dependencies.compose()`. `Graph.dependencies` owns effective edges, evidence, active task paths, per-parent boundary graphs, `depends_on` validation, ordering, readiness (`logical` edges), and task inputs (`files` edges, archived producers included). Its `findings` hold dependency findings only; `Graph.findings` adds reproduction findings. `Graph.steps` contains active steps; `Graph.archived_steps` retains excluded declarations. `Step.dependency_origins` records each dependency's `script`, `declared`, `include` (with entry path), or `environment` origins.

Each graph indexes steps by name and task. `Graph.outputs` indexes resolved output declarations, retaining collisions. `covering` returns an exact path and enclosing outputs, `below` returns strict descendants, and `matching` handles both directions and globs. Step ordering and cycle detection use an explicit stack in `_task_dependencies`. Status follows parent order and reuses the first entry for each name through `StatusReport.by_name`. A cycle witness follows sorted names. At each task boundary, `order_tree` ranks each batch of ready siblings alphabetically and places unresolved siblings last.

The serialized `dependencies` object carries `valid`, `complete`, `tasks`, `edges`, `boundaries`, `archived_tasks`, and `findings`. Boundary node IDs are `task:<path>` and `step:<name>`. Each edge retains an `evidence` list: inferred records carry actual owner paths, producer/consumer step names, and `via`; logical records carry the authored declaration. Graph semantics are defined in [the task-file contract](task-file-contract.md#effective-dependencies).

`_task_snapshot.py` adapts filesystem/state operations. Mutation preflight builds the current and the edited in-memory tree without resolving variables, refuses new `depends_on` errors, and prints new dependency warnings and tasks leaving the frontier. `step_states` runs one status pass per command over the steps it reports; `task_inputs` joins those states to file edges for `task read` and `frontier_rows`. Parsing never imports reproduction or runs configured shell commands. Structural tree JSON computes `effective_depends_on` from `depends_on` alone. Unreadable tasks remain parse-error nodes so a partial tree cannot advertise readiness. Hook relevance/reconciliation uses unresolved graph inspection.

### Validation suite: `_task_validate.py`

`_task_status.py` supplies status values, rollup decisions and the approval rule to both I/O and validation. The parser warns on an invalid status and `task check` reports an error using the same message.

| Function | Purpose |
|---|---|
| `validate_frontmatter(task)` | Validate status enums, title non-empty, list types. Returns list of warning strings. |
| `validate_revision_notes(task)` | Warn when a task past `implemented` still carries a `## Revision Notes` section. A note is legitimate on `not-started`, `in-progress`, and `revise` — a fresh note on `revise` is the prescribed planner-to-implementer handoff. |
| `validate_review_notes(task)` | Warn when an `approved` task retains a `[BLOCKING]` item in `## Review Notes`. |
| `validate_tree(task_root)` | Walk the entire task tree, run all validations at each level. Returns aggregated prefixed warnings. |

### Enum constants

```python
VALID_STATUSES = ("not-started", "in-progress", "implemented", "revise", "approved", "archived", "postponed")
```

### Child ordering

`_walk_children` sorts children **topologically** by `depends_on` via Kahn's algorithm (`_topological_sort`), so traversal order respects the dependency DAG, alphabetical on ties. On detected cycles the remaining tasks fall back to alphabetical order.

### YAML parsing

The frontmatter parser handles:
- Scalar values (plain and quoted)
- Inline lists: `[a, b, c]`
- Multi-line lists with `  - item` continuation lines
- Tilde (`~`) as null

No YAML library — the parser is minimal and purpose-built.

The reproduction YAML subset ([contract](task-file-contract.md#the-yaml-subset)) reads every accepted text to the values `pyyaml` would, except for two resolvers it drops: a timestamp-shaped scalar (`1994-01-01`) becomes a date under `pyyaml` and a sexagesimal (`12:30`) an integer, where the subset keeps both as strings.

## Hook Architecture

`task_hook.py` handles PostToolUse. The approval, cycle and communication gates share PreToolUse payloads, paths and responses in `hooks/gate_common.py`. The two task gates also share edit reconstruction. Harness manifests under `hooks/` select the gates.

**Approval gate.** `guard-task-approval` denies edits that leave `status: approved` with `[BLOCKING]` in Review Notes, including patches that move the file. An unreconstructable patch or recognized Bash mutation that sets approval also fails when the existing notes carry a blocker.

**Cycle gate.** `guard-task-cycles` denies an `Edit`, `Write`, or Codex `apply_patch` on a `task.md` whose result adds a [task-level cycle](task-file-contract.md#effective-dependencies), by overlaying the reconstructed text on the tree (`edit_adds_cycles`) and comparing before with after. An edit that leaves step declarations, `depends_on`, and archival alone builds no graph. The gate stays off during a merge, rebase, cherry-pick, or revert, and fails open on anything it cannot reconstruct or parse, including moves and edits to tasks whose declarations do not parse; Bash edits land too. Whatever lands surfaces as the warning, which the PostToolUse hook gives once per session to a task inside the loop or owning a step in it.

**Edit detection.** Every `Edit`, `Write`, `apply_patch`, and `Bash` call runs one consumer sequence (`_process_paths`) over the union of the paths the tool call supplies and the files `_edit_detect.detect` finds changed on disk, so an edit made through a Bash heredoc, `sed -i`, or `git checkout` is handled like an Edit. The command text is never parsed for what changed.
- **Watched set** — every `.md`, common script (`_edit_detect.SCRIPT_SUFFIXES`), and `config.yaml` under the task root, plus the file deps, scripts, and Julia include closures of registered steps, minus step outs (`_repro_watch`). Two kinds of directory are scanned on every call, skipping hidden, scratch, and environment (`venv`, `site-packages`; `_task_io.SKIP_DIRS`) folders and empty past `MAX_DIR_FILES`: each declared directory or glob dep, where any changed or new file it covers counts, and the directory of each registered script outside the task root, where only a new file with a configured runner's suffix (`runner_suffixes`) counts.
- **Baseline** — `superRA/.repro/local/hook-baseline/<session-or-hour-key>.json` maps each watched path to `(size, mtime_ns, sha256)`; a file is changed when its hash differs, and a file above `HASH_MAX_BYTES`, past `HASH_BUDGET_BYTES` hashed in one call, or online-only, is compared by stat alone. An online-only directory is never listed. The session's first event seeds silently; a `UserPromptSubmit` event only seeds, so an edit in the first tool call is still seen where the harness sends one. A `PreToolUse:Bash` event seeds only the roots that command reaches with no baseline yet, such as a worktree created mid-session, so its first Bash edit is seen. Writes are atomic (`os.replace`), so concurrent hook processes read a whole baseline; a lost update can only repeat a reminder. `superRA/.repro/local/.gitignore` holds `*`. Baselines older than a week are pruned at seed time.
- **Graph cost** — the reproduction graph is rebuilt for the watched list only when the baseline is seeded or a `task.md` / `config.yaml` changed; otherwise the cached list is statted. A file newly added to that list is seeded, not reported.
- **Which trees** — the task root beside or above the session anchor (`_checkout_scope.session_anchor`, not the payload `cwd`, so a `cd` into another checkout cannot make it the session's own), each tool-supplied path, the payload `cwd`, and each absolute path the Bash command names (an agent in a sibling worktree addresses it by absolute path); the upward walk stops at a repository top. A root holding more than `MAX_TREE_FILES` watched files is treated as mis-resolved and ignored. A root in a foreign checkout is dropped, since detection leads to a reconcile that rewrites task files: membership is `_checkout_scope.is_foreign`, so every worktree of the session's own repository stays in reach and another repository does not. It costs one `git rev-parse --git-common-dir` per checkout, paid only when a candidate root sits outside the anchor.
- **Own writes** — detection runs before any reconcile; once a reconcile ran, the hook runs detection once more and discards the result, absorbing the ancestor-status rollups it wrote.
- **Structural Bash** — a command that references `superRA` or `.plan` and contains a filesystem-mutating verb (`mv`, `git mv`, `rm`, `rmdir`, `cp`, `mkdir`) additionally gets the whole-tree reconcile and the rename cascade below, which need the command's semantics.
- Detection fails open: any error is silence. Codex's matcher covers `apply_patch`; `task_hook.py` also accepts `tool_name: "apply_patch"` payloads.
- **Slow calls** — a call slower than `SLOW_CALL_SECONDS` appends one JSON line to `superRA/.repro/local/slow-calls.log` (event, tool, changed-path count, exclusive milliseconds per phase, phases skipped), rotated to `slow-calls.log.1` past `SLOW_CALL_LOG_BYTES`. Past `TIME_BUDGET_SECONDS` the call skips validation, implemented-coverage reminders, and reproduction reminders and says so in one line naming `superra task check` and `superra repro status .`; rollup, marker clearing, and the own-writes detection still run. Logging and timing fail open.

**Reconcile.** On a match the hook runs `validate_tree` and `propagate_parent_status`, each in its own try/except, never blocking, always exit 0. A `task.md` edit reports validation warnings for the edited tasks only; a structural Bash command reports the whole tree. Either way errors come first and at most `OUTPUT_CAP` lines are listed, then a count pointing to `superra task check --all`. While the checkout has an unfinished merge, cherry-pick, revert, or rebase, or an edited `task.md` has conflict markers, the hook validates only: no propagation, rename cascade, or link rewrite, and one line says so.

**Communicate reminder and render-integrity check.** Every changed `.md` under a task root emits one non-blocking reminder to apply `superRA:communicate` when the text is user-facing. The same files run through `_markdown_integrity_feedback` (imports `check()` from `communicate/scripts/md_integrity.py`): findings (display `$$` blocks not blank-line separated, TeX-only KaTeX macros) merge into that payload, capped at `OUTPUT_CAP` across all files with a count pointing to `check_markdown.py`, followed by a line telling the agent to load `communicate`. Checker failure is swallowed and never breaks the hook.

**Reproduction reminder.** `_reproduction_reminder` locates the task tree from the edited file. The detector and reminder share `_HookInputs`, which groups dependencies by resolved path and glob base. A task rewrite clears the per-call graph and its indexes. Matching resolves literal and environment variables, skips shell resolvers, and excludes task files and generated outputs. A script under the task root can trigger a reminder without an owner. A new script beside registered scripts gets a softer reminder. A tree without reproduction settings or declarations stays silent.

- **Frequency.** Markers under `superRA/.repro/local/hook-markers/<session-or-hour-key>/<path-digest>` suppress repeats per file and session. Without a session ID the key changes hourly. Editing a task with step declarations clears markers for its steps’ dependencies.
- **Cost.** Above `REPRO_REMINDER_CAP` files the hook reports a count and skips run histories. Each detailed reminder shows up to `OUTPUT_CAP` owners and affected steps, reads durations only for displayed steps and points to `superra repro impact` for the rest.

**Reproduction reminder at `implemented`.** When a `task.md` edit leaves a leaf at `status: implemented`, `_implemented_coverage_reminder` reports the generated-looking files its `## Results` links that no step produces or reads (`references/task-file-contract.md` §Validation, same rule as the `task check` warning), pointing at `superRA:reproducibility`. Its marker key is the task rather than the session, cleared whenever the task is not `implemented`, so the reminder follows the transition rather than the session. Cheap gates — status, leaf, a link in `## Results` — run before any graph build, and that build uses `_hook_graph` like the edit reminder. An out or dep still carrying an unresolved `${VAR}` is matched on its literal tail, found as a run of whole path segments, so a variable-rooted directory (`${OUT}/estimates`) covers the files under it and a declaration that is only a variable covers everything.

**Same-parent rename auto-cascade.** On a same-parent `mv`/`git mv` rename (`_detect_same_parent_rename`: two-operand move, no flags, same parent, differing slug, both inside a task root, destination is a task), the hook runs `superra task move`'s task-tree maintenance via the shared `_task_io` core, leaving tracked source files to `task move` — cascading sibling `depends_on` (`cascade_depends_on_rename`) and re-pointing relative Markdown links and root-relative task paths in task-tree Markdown (`compute_move_link_rewrites`) before reconcile, so `validate_tree` sees a coherent tree. Cross-parent moves, task deletes, and merges are ambiguous post-hoc state with no clean from→to: they warn via normal dangling-dependency validation rather than auto-mutating.

**Dashboard.** The hook does not regenerate the dashboard. Only `superra dashboard export` writes a static file.

**Feedback payload.** Communicate reminders, validation warnings, and non-fatal reconcile failures go into a PostToolUse JSON payload under `hookSpecificOutput.additionalContext`, with `hookEventName: "PostToolUse"`. Do not also emit a top-level `additionalContext`: Codex validates PostToolUse output against the event-specific shape and rejects that legacy sibling field. No-feedback paths stay silent for Claude-compatible invocations and emit `{}` when Codex requests parseable empty hook JSON.

**Hook shim.** `hooks/task-hook` is the stable shell entry point the manifests invoke — a **generated** file embedding the same source-resolution chain as the task-tree wrapper, forwarding stdin to `scripts/task_hook.py`. Both render from `scripts/wrapper_resolver.py`; regenerate the committed shim with `superra wrapper render-hook --output hooks/task-hook` rather than hand-editing it.

**Lenient parse, strict check.** `parse_task()` warns on an invalid status enum and preserves the raw value (never crashes a tree walk). `task check` (`check_status_validity`) reports an invalid enum as `[ERROR]`.

**Codex coverage.** Codex shell interception is incomplete — `Bash` coverage is best-effort, not an enforcement boundary.

## Migration: `plan_migrate.py`

### From legacy PLAN.md + RESULTS.md to superRA/

```bash
superra task migrate from-plan \
  --plan-md PLAN.md --results-md RESULTS.md --output superRA
```

The migrator:
1. Parses `PLAN.md` task blocks (delimited by `### Task N:` headings)
2. Extracts frontmatter fields from task-block metadata (status, review notes, steps)
3. Matches `RESULTS.md` sections to tasks by heading
4. Creates the directory hierarchy with `task.md` files

### Parser Expectations and Preparation

The migration script uses strict regex patterns. Normalize a non-conforming PLAN.md before migration, or migrate it by hand.

**Task block detection** — `TASK_BLOCK_RE`:

```
^###\s+Task\s+(\d+):\s+(.+?)$
```

Only `###` headings with the exact `Task N: Title` pattern are recognized; `##`/`####`, unnumbered, and colon-less tasks are invisible to the parser.

**Results section detection** — `RESULTS_SECTION_RE`:

```
^##\s+Task\s+(\d+):\s+(.+?)$
```

Matches `## Task N: Title` headings in RESULTS.md. Task numbers must correspond to those in PLAN.md. Sections whose first line contains "Not started" are skipped.

**Field extraction** — `FIELD_RE` dictionary of patterns, each matching a bold-label line:

| Field | Pattern | Notes |
|---|---|---|
| `depends_on` | `**Depends on:** <value>` | Comma-separated `Task N` refs or `*(none)*` |
| `review_status` | `**Review status:** <value>` | Legacy source field; normalized to lowercase and mapped to unified `status` |
| `integration_status` | `**Integration status:** <value>` | Legacy source field; same normalization and mapping |

Missing fields default to empty/none.

**Status inference** — `_compute_status_from_steps`:

The migrator maps the legacy `(status, review_status, integration_status)` triple to a single `status` field:

1. If `integration_status` is set and non-`~` → use as `status` (most recent lifecycle event)
2. Else if `review_status` is set and non-`~` → use as `status`
3. Else infer from checkboxes: `- [xX]` (checked) and `- [ ]` (unchecked, exactly one space). All checked + none unchecked → `implemented`; mixed → `in-progress`; none checked → `not-started`

Variants like `- [~]`, `- [-]`, or `- [X ]` (extra space) match neither pattern and are invisible, so status inference goes wrong.

**Dependency resolution** — `_parse_depends_on` splits on commas, then `migrate` matches each `Task N` reference to the corresponding slug via `task_num_to_slug`. Unresolved references (e.g. `Task 5` when only Tasks 1–4 exist) are silently dropped.

**Header extraction** — everything before the first `### Task N:` heading becomes the root task's body.

**Slugification** — `slugify()` lowercases, strips non-word characters, replaces whitespace/underscores with hyphens, and truncates to 60 characters. Directory names are `NN-slug` (zero-padded task number prefix).

### Preparing a legacy PLAN.md for migration

**Quick check — does the script see your tasks?**

```bash
grep -c '^### Task [0-9]*:' PLAN.md
```

If the count does not match the number of tasks in the file, the PLAN.md needs normalization or manual migration.

**Normalization checklist** (for files that diverge from the parser expectations above):

1. Renumber task headings to `### Task 1: Title`, `### Task 2: Title`, etc.
2. Fix heading levels — tasks must be `###` (not `##` or `####`).
3. Add missing metadata fields with safe defaults: `**Depends on:** *(none)*`.
4. Standardize checkboxes to `- [x]` (done) or `- [ ]` (not done) — markers like `[~]` or `[-]` are not recognized.
5. If RESULTS.md exists, ensure headings match: `## Task N: Title` with the same numbering.

**Normalization vs manual migration:** badly diverging structure (no numbered task headings, deeply nested prose, ≤3 tasks) migrates faster by hand:

1. Create `superRA/` and its root `task.md` (or use `superra task create` for children).
2. For each logical task, create a child directory and write `task.md` directly — see `SKILL.md §Task File Format` for the template.
3. Run `superra dashboard` to launch the dashboard.

### Upgrade from v1 to v2 format

```bash
superra task migrate upgrade
```

Converts `## Steps` (checkboxes) to `## Objective` (prose), removes redundant `# Title` headings. Idempotent.

### Consolidate legacy status fields

```bash
superra task migrate upgrade-status
```

Consolidates the legacy `review_status`/`integration_status` fields into the single `status` field (precedence: `integration_status` > `review_status` > existing `status`). Supports `--dry-run` to preview changes.

## Dashboard: `plan_dashboard.py`

The dashboard is a live-updating server (FastAPI + SSE), not a static HTML file.

```bash
superra dashboard                                                       # installed plugin (via the task-tree wrapper)
uv run --script skills/task-tree/scripts/plan_dashboard.py dashboard   # local checkout (loose script)
superra dashboard --foreground                                          # block in this terminal
superra dashboard stop                                                  # stop the background server
```

The wrapper's `dashboard` subcommand routes straight to `plan_dashboard.py` via `uv run --script`; against a local checkout use the loose `plan_dashboard.py dashboard …` form for live-source edits. `plan_dashboard.py` passes its arguments to the parser in `cli.py`, which calls back into its functions.

**Lifecycle.** `superra dashboard` starts or reuses one detached server per repository. Its PID, log and port key live under the git common directory. `--foreground` runs it in the terminal. `superra dashboard stop` stops the background server. The server exits after five continuous minutes without a live `/events` connection. Heartbeats detect dropped clients.

**Remote access.** [Pairing and opt-out](../../../docs/site/03-utility-skills/01-task-tree/task.md#open-the-dashboard-from-another-device) cover the operator commands. [The shared reader](../scripts/_config.py) merges user and project settings for both dashboard and reproduction. Project keys win. [Impact analysis](../scripts/_repro_acceptance.py) tracks the source of reproduction settings. [Cache invalidation](../scripts/_edit_detect.py) watches both files. Dashboard settings leave step signatures unchanged. `--local` disables Serve for the running process. `--keep-alive` disables idle shutdown. `--link` makes the launch print a pairing link to output that is not a terminal; the detached server never receives the request.

**Serve lifecycle.** [The supervisor](../scripts/dashboard_remote.py) starts only after the default local listener wins its bind. [The transport](../scripts/dashboard_tailscale.py) verifies the node owner, reserves the repository's HTTPS origin under owner-only state and checks the foreground Serve route. Its guard holds a duplicate socket until the mapping disappears. [The authentication gate](../scripts/dashboard_auth.py) verifies the owner header and HTTPS authority on the separate backend. It checks write origins and rechecks grants during event streams. [The dashboard](../scripts/_dashboard_state.py) filters worktree discovery and checks checkout identity and policy on requests and live streams.

**Browser isolation.** [The pairing page](../scripts/pairing/login.js) removes the one-use token from browser history and restores the requested dashboard fragment before redeeming the token for a seven-day grant stored by the [service worker](../scripts/pairing/worker.js) under the exact origin. The host keeps credential hashes. The worker restricts requests to that origin, rejects redirects and uses CORS mode on writes to preserve WebKit’s Origin header. [The parent page](../scripts/templates/dashboard-files.js) fetches protected previews because sandboxed frames can bypass the worker.

**Local binding.** The local listener binds loopback (`127.0.0.1`) by default and is unauthenticated — it serves project files (`/files/{path}`), the full task tree (`/export`), disk-writing comment routes, and the build route that runs the tree's declared commands. `/files` serves any file whose guessed media type is `text/html` or ends in `xml` under `Content-Security-Policy: sandbox` without `allow-same-origin`, so a project page cannot pass those routes' same-origin gate: comment create takes same-origin JSON (`_same_origin_json`), and comment edit, resolve, and delete take a trusted `Host` plus a same-origin `Sec-Fetch-Site` (`_same_origin_headers`). A trusted `Host` (`_is_trusted_authority`, shared with the build routes) is loopback, an IP literal, one of the machine's own names, the `--host` name, or a name listed in `SUPERRA_DASHBOARD_HOSTS`; the page shows a refused comment write's reason. Pass `--host 0.0.0.0` only to deliberately expose it on a trusted LAN. `/files`, `/api/file-peek`, and `/api/open` share one readable set (`_project_path`): paths reached by walking down the project tree, following its symlinks, plus paths the reproduction graph declares outside it and anything inside those; a path with a `..` segment is refused.

**Reading files.** Declared file chips and cards open the dashboard’s file reader. Ordinary links to project files and task attachments open the reading pane (`?file=` or `?attachment=`). The optional `anchor` preserves a Markdown heading or a source location such as `L42`. A standalone export reads bundled attachments in the pane and keeps editor or repository links for files outside the export. HTML attachments use a sandboxed frame. Project previews use `GET /api/file-peek` and `/files/`, with a 4 KiB head for text over the preview limit.

**Opening files locally.** Explicit **Open** actions can hand files to the OS default application through `POST /api/open`. The header’s **VS Code** button opens the active task in the window holding its worktree. `SUPERRA_EDITOR` overrides the `code` executable. A modifier or middle click follows the control’s link. Both the page and the endpoint check `_is_local_viewer`. Outside doc mode, the peer and Host must both be loopback or the address the connection arrived on. Serve requests count as remote. The default local listener refuses forwarded requests. An SSH port-forward looks local, so an Open action can run on the server’s machine.

**File hover preview.** Pointer hover or keyboard focus for 300 ms requests `GET /api/file-peek` (one stat plus at most 4 KiB). A local table requests a five-row, five-column sample from `POST /api/data-preview` with `hover: true`. Other files show metadata, a text head, an image or a PDF’s first page. Leaving aborts the hover requests. A disconnect signals the binary reader to stop. Each tab caches the 20 most recently used table samples up to 5 MiB of encoded payload. A hit by worktree and path skips the delay and rechecks availability, size and modification time before display. Images and PDFs load only under the attachment preview limit; pdf.js (`vendor/pdf*.mjs`) is imported on the first PDF preview and a render stops after 3 s. Touch input never opens the card. An online-only file or folder (`is_online_only`) is answered from the stat alone, with `online_only` and the size `SF_DATALESS` knows; the hover card and the in-page file view show that note and never request `/files/` for it.

**Task DAG navigator.** Tree and Graph share search, the filter bar, task/step selection, the reader, comments, and attachments. Tree prioritizes reading with a hideable sidebar; Graph prioritizes the map with hideable details. Board is removed. The DAG projects the dependency snapshot through independently folded task containers. Its hash state stores layout, filters (**Filter bar** below), expansion, selection, unticked file types (`types`), and the file open in the details pane (`file`; both under **Files in the graph** below); older map state (`roots`, `mode`, `tier`) normalizes to the full project map; worktree-local state retains viewport and reader preferences. It is rendered client-side from two read-only routes: `/api/repro/graph` (the `_repro.graph_to_dict` shape) and `/api/repro/status` (the `compute_status(...).to_dict()` shape without `findings`, plus a per-step `log_tail` the dashboard adds so the node detail panel needs no third route). Each fact travels once: the graph's `dependencies` carries only `tasks`, `archived_tasks`, and the `depends_on` edges as `logical`, and the client derives task-level grouping from `step_edges`; findings travel only in the graph payload. The client fetches both once; the standalone export embeds the same project-wide graph and state snapshot. Reading either route never creates `superRA/.repro/local/` — only `superra repro` does; without `tomllib` to read a legacy `pytask.lock` the status payload carries `unavailable` and every step reads `unknown`. A build is cached per worktree for two seconds under the tree's task-file and `config.yaml` mtimes, so the request pair the view opens with resolves `reproduction.vars` once; the window stays short because the environment those vars read is in no signature.

**One reader.** `#task-preview` renders every task, step, and file record the same way in both layouts; only the layout's `dag-mode` class sizes it beside the map, and `#dag-reader-controls` (**Locate in graph**, **Open in Tree**) shows only in Graph.

- **Title bar.** A sticky bar holds Back, the breadcrumb, and the Graph-only controls. Back is `history.back()` for a task, **Back to task** for a step, and **Back** or **Back to file** for a file; the breadcrumb's active crumb opens the owning task while a step is read.
- **Connections and Subtasks.** `reproDrawConnections` lists upstream and downstream siblings with the files and `depends_on` declarations between them. `renderSubtasks` uses the active task’s live sidebar rows, excluding archived children. The same disclosure follows Results or, if absent, the end of the body.
- **Links.** Each task, step, and file the reader names, outside the record's own heading and code blocks, is a `data-rp-action` control that opens that record in the same reader and layout.
- **Layout switch.** `showView` replaces the history entry instead of pushing one, so Back retraces records across a switch; a history step keeps the current layout and rewrites the URL to name it, while a page load or a followed hash link applies the URL's `layout`. The passage at the top of the reader (`readerAnchor`) stays in view across the reflow.
- **Anatomy.** Each reader and the explain hover card open with `readerHeadHTML`: a kind label (Task, Build step, Check step, File), the title, the task path, step name, or file path in mono, and the record's state — the workflow badge, the `reproChannels` state pill, or the file state below. One row of `.reader-btn` commands follows. The reader's own sections share one heading style, with a count where a section lists records and one chevron on every disclosure; a task's markdown sections keep document typography. The [dashboard card spec](../../../docs/dashboard-cards.md) defines the reader and graph variants.
- **Reference chips.** `reproRef` renders inline step, file and task references as a `button.ref` chip that opens its record: a step leads with its state glyph, a file with the graph's type icon in its state ink and then its leaf name (full path in `title`), a task with a short bar in its workflow-status ink and then its title. A file chip also carries the strongest change tag any status entry records for it, and the cloud when it is online-only. Record lists (Freshness rows, Inputs and Outputs, Subtasks) lead each row with the same marker, and Markdown citations retain their labels as step or file chips (`proseStepRef`, `setProseFileState`). Commands stay buttons.
- **File state.** `reproFileState` says whether a build would redo a file. A declared output takes the first writer state that rewrites it (`failed`, `missing`, `stale`); otherwise it reads `unverified` when a status entry reads the file `unknown`, else `fresh`. An external input stays neutral unless a status entry names it changed or it is missing. An exact match on the resolved output path identifies the writer’s evidence key. Each link keeps its declared name. If a sidecar is missing, the file preview still checks the output.

**Filter bar.** One chip per active filter sits under the header, with the result count (`k of N tasks · m of M steps`), and **Clear**; the bar shows only while a filter is active, and the header’s **Filter** button opens the picker and counts the chips. Facets AND together, values within a facet OR, and dependency anchors union.

- **Facets.** Task status (`is` / `is not`, values grouped Open, In review, Done, Shelved); step state, matched on the reported state a Graph card shows, so a step stale only through its producer matches `stale`; task subtree, two independent lists with one chip each, `In` (under some root, when any is set) and `Not in` (under none), whose editor switch picks the list the checkboxes edit; and one chip per dependency anchor. Under a dependency filter the root is context unless it owns a member step. In Tree a task matches the step-state facet when it owns a step in a selected state that also passes the dependency filter; Graph drops steps outside the selected states. Step states and anchors wait for the graph; until then the bar reads "graph unavailable".
- **Filter picker.** One popover (`workspacePopOpen`) serves the search, the facet editors, and the dependency picker. Empty, it lists the facets and quick filters (Active work, Awaiting review, Needs a rebuild, Hide shelved); typed, it groups matching status values, step states, tasks (`in`, `⇡`, `⇣`, `⇅`), and steps (`⇡`, `⇣`, `⇅`). Enter applies a task's `in` or a step's `⇅`; Shift+Enter anchors a task with `⇅`. The picker sets Up / Down / Both, then lists the task tree with each task's steps for picking without typing.
- **Faceted counts.** `workspaceFacetCounts(facet)` counts each value under every other active facet (`workspaceTaskMatches(path, task, skip)`; the subtree editor skips only the list it edits), so a count predicts toggling that value; zero-count values stay listed, dimmed.
- **Tree-row menu.** Right-click, the row's `⋯` (overlaid on hover or focus; in the row's flow with a 44px hit area on coarse pointers), Shift+F10 or the Menu key, or a 500 ms long-press that a 10 px move or a scroll cancels. Items add an `In` / `Not in` chip, an anchor in one direction, or open the task; the root has no dependency items. A touch-opened menu is a bottom sheet; the input, not the viewport, decides. **Hide this subtree** adds to `Not in`; **Show only this subtree** adds to `In` and keeps `Not in`.
- **Hash.** `filters` stores only active facets: `{status: {neg, values}, steps, scope: {in, out}, lineage: [{task | step | file, direction}]}`. Legacy hashes load: `statuses` becomes the status facet, a shared `lineage.direction` applies to every anchor, a `hidden` list becomes `Not in`, and a `tasks` selection becomes the single `In` or `Not in` list matching the same tasks (`workspaceScopeFromSelection`); an unselected parent of a selected child shows as context.

Search finds tasks, steps, declared files and task text. Choosing a file highlights its connections on the map and opens the file reader. Selecting a task or step preserves navigation contents; switching layouts retains selection, filters, and the open document. The map opens at 80% on the selected step or task, or fitted when the whole map fits at 80% or more; **Fit** and **Project overview** fit it on request, and overview also clears filters and collapses groups. `depends_on`-only arrows are dashed, and only step cycles and `depends_on` cycles are marked as cycles. A task whose declaration has an error is outlined with a link to its finding. Each visible endpoint pair has one arrow with all evidence. Step citations and shared URLs follow [Step references](task-file-contract.md#step-references).

**Dependency lineage.** `reproLineage(graph, anchors, direction)` computes the upstream and downstream sets of task and step anchors on the full graph, so a task hidden by other filters never breaks a chain. A step anchor follows step file edges only. A task anchor starts from its subtree and also follows `depends_on`: an edge declared on a task covers its subtree, as `Dependencies.prerequisite_edges` reads it, and a task it reaches joins with its subtree. The one function serves three uses:

- **Dependency filter.** New file anchors start in Both directions. A task or step anchor starts Downstream. Each chip exposes Upstream, Both and Downstream. `workspaceLineage` unions the transitive sets within each direction group. The project graph and Tree apply those sets alongside the other filters. Saved directions survive reloads.
- **Selection highlight.** Selecting a step or a non-root task fades cards and wires outside its dependency set (both directions); a folded task stays lit when it contains a member. `reproApplySelection` restyles in place after each draw and selection, so selection runs no layout; it also owns the selected step's outline and its direct-edge `is-lit` wires.
- **Selection.** `reproScopeHTML` labels the selection and shows a fraction for a subset. Hover, keyboard focus or tap opens **Status key** with counts for those visible steps. At phone widths Graph starts with the map and opens the reader on selection or a step or file link. Phone visibility is independent of the saved desktop preference.

**Files in the graph.** The live and exported graph payloads include `file_matches`. Python matches resolved dependencies to individual outputs through `Graph.outputs`, retaining their logical names. `reproFiles()` memoizes writers and readers by logical path. A matched output can supply a dependency through an alias or a covering directory without appearing as a child file. Only strict descendants and files matched by a glob appear as members. `reproEdgeCarries` restricts each wire to its writer’s outputs. `REPRO_FILE_TYPES` maps extensions to Data, Figure, Text, Code or Other and treats extensionless paths as folders.

- **Task and step files.** A selected graph card shows inputs and outputs beside it. The task reader groups files that cross the task boundary. `reproPortOwner` counts an input when no step inside the task writes it, and an output when a step outside reads it or no step reads it. Long lists expand in the reader, leaving neighboring graph cards accessible.
- **Step reader.** `reproFileGroups` groups each side by type in declaration order. `reproFileList` folds only ordinary rows beyond a limit, leaving exceptions and the selection visible. The five graph slots prioritize the selection and exceptions. `reproPortHTML` links the writer or first reader. A `+N` opens the file for the rest. Rows keep the folder and availability. **Run & evidence** holds dependency origins, sidecars and diagnostics.
- **File exploration.** Selecting a declared file highlights its endpoints and wires in the current project map. The file reader reads header, actions, Preview, then Freshness (**Causes** below), which names the writer and every reader once; a folder or glob adds its declared files. An explicit dependency filter narrows the graph. Small sets show individual steps. Large sets group by task, with a bounded initial list and search across collapsed groups. Explicit directions and scope filters control which connections are visible. Following a step highlights the focused file in its original position. The underlying lineage walks upstream from the writers and downstream from the readers for transitive exploration.
- **Preview.** Selecting a file loads its [preview in place](../../../docs/dashboard-cards.md#file-preview-in-the-reader) in Tree and Graph. Online-only and absent files show a note without requesting content. In an export, `exportedFilePdf` resolves a declared file to a bundled PDF attachment, including in a subtree. Other project files have no offline preview. `mountReaderPreview` reuses the pending request or loaded view for the same worktree, logical file and resolved path. `readerLoadPreview` rechecks availability, size and modification time on refresh. `fitReaderPreview` measures the reader and header as they resize. PDF.js renders the current page in the reader, capped at 2048 pixels per edge. Attachments and project files share this renderer. Only a multi-page document keeps its PDF worker for paging. The export includes the compressed renderer and worker only when it includes a previewable PDF attachment. Hover cards cache first-page thumbnails. Text previews highlight by extension (`FILE_PEEK_LANGUAGES`).
- **Table preview.** `POST /api/data-preview` takes same-origin JSON from a trusted `Host` and returns up to 50 rows and 24 columns of a CSV, Parquet, Arrow IPC, Feather V2, or Stata file, with each column's type: the schema's for a binary format, inferred from the shown rows for a CSV, whose cell text stays as written. `_data_preview.py` reads a CSV's first 256 KiB in process. A binary file goes to one worker process at a time, the locked `data_preview_arrow.py` (PyArrow) or `data_preview_stata.py` (pyreadstat) run through `uv`, under read, address-space, CPU, response-size, wall-clock, and resident-memory budgets (the constants at the top of `_data_preview.py`). A worker stopped by its read or allocation budget returns the schema and the rows it decoded. An online-only file answers 409 unread.
- **Wire.** Clicking a wire opens its evidence in the persistent reader and lists the files it carries as the same rows (`reproEdgeFilesHTML`); a wire naming a folder lists the members its writer puts there.
- **Type filter.** The **Files** menu unticks file types; `reproTypeFilter` drops their file edges before layout, so a wire goes once every file on it is unticked. A wire naming a folder has the types of the declared members its writer puts there (`reproEdgeTypes`), or Folder without any; the menu counts it under each.
- **Step card.** A graph node shows the step title or name, names its first Code input and counts the rest.

**Card channels.** `reproChannels` maps a status entry to two channels. The left border, glyph, and label carry the reported `status`. The fill carries `local_status`: the state's tint when the two agree, the bare card surface when the staleness is inherited (label `stale · upstream`), and the `--rp-hatch` stripes when the step's own state is `unverified` because a file is online-only here (label `unverified · online-only`, or a cloud tag beside the name when the label names another state). An `unverified` step whose external input is not on disk, or whose file is unreadable, reads `unverified · not on disk` or `unverified · unreadable`, without stripes (`reproUnverifiedCause`). Graph cards, Tree step rows, the task’s step cards, the step panel, and the explain card all render through it. Task cards, and a line under each Tree row, count steps per reported state (`reproRollup`) and hatch when every step is hatched. The step panel identifies a matching local run when an upstream change affects the step. It marks online-only files with their sizes. Dashed borders stay reserved for check steps and dashed wires for `depends_on`, so neither channel uses them.

**Causes.** `reproReasonParts` distinguishes local changes from those of an upstream step. File outcomes compare with the saved run. After a review expires the status payload marks `review_changed` when `changes` compare with the review instead. Boundary inputs keep their own comparison. `reproCausesHTML` links the step and file references on cards and in the reader. The first `REPRO_CAUSE_CAP` causes are visible. A file’s **Freshness** section shows its source and uses. `reproFileReaderGroups` distinguishes a comparison from a missing, unavailable or unexamined file, a reviewed difference and a new input. Each use keeps its comparison. Above `FILE_NEIGHBOR_CAP`, up to that many exceptional uses appear before searchable task groups. On a live page, opening **Technical details** requests the current and differing recorded hashes. The reader offers no accept or revoke action.

**Automatic refresh.** The [watcher](../scripts/_dashboard_live.py) reparses edited tasks, including atomic replacements. A change in tree membership or a reconnect refreshes the sidebar and reader in place. The reader keeps collapsed sections and scroll position and defers replacement during comment entry. A deleted selection falls back to its nearest surviving ancestor.

`repro-updated` invalidates the graph and status for changes to the lock, reproduction settings, declarations or task metadata used by the graph. The watcher follows the first lock creation and subsequent replacements by rename. It ignores machine-local reproduction state written by status checks.

**Embedded files.** Attachment manifests refresh embedded PDFs, tables and HTML. Each live stream accepts a list of active image and project file paths at `POST /api/embeds`. The local shared worker combines tabs within a worktree. A revision identifies the current list. The server subscribes to native file events and rechecks missing paths and symlink targets once a second. A changed version reloads only its embeds. Hidden tabs release their files. Standalone exports open no stream.

**Status route.** `/api/repro/status` shares one computation per worktree (`_repro_status_within_budget`). A request waits `REPRO_STATUS_BUDGET` for it; past that it answers with the previous payload, or an empty step list, plus `refreshing: true`, and the computation emits `repro-updated` when it ends. That late result answers requests outright for `REPRO_STATUS_LATE_TTL`, so the refetch it causes starts no new computation. A computation that fails after its request stopped waiting is kept as an `unavailable` result for the same window. The watcher, the build routes, and a build-state poll that sees a build end bump the worktree's generation (`_invalidate_repro_status`); a request joins only a computation of the current generation. Only one computation per worktree reads at a time (`_StatusSlot.reading`): a newer one starts when the reader ends, and one superseded while it waited never reads but answers with the newest run's result. A read that never ends therefore holds back every later computation for that worktree until the server restarts. The graph and status payloads are gzip-compressed for a client that accepts it.

**Graph actions.** The live server and standalone export join the client scripts in `_CLIENT_SCRIPTS` order through `_asset_bytes` in [_dashboard_render.py](../scripts/_dashboard_render.py). The same bytes determine the asset version. Documentation and standalone pages hide the controls.

- **Estimate.** `GET /api/repro/estimate?target=…` prices the default producer chain, `--only` and `--force` from the graph and status captured together in the worktree’s last completed read. `build_plan.py` shares selection, scheduling candidates and unavailable-input checks with the runner. A missing saved input blocks the entire `--only` selection. Otherwise the menu separates definite work from consumers that rerun only if upstream outputs change. It ignores late responses after a menu closes or the worktree or data changes.
- **Launch and stop.** Both POST routes require same-origin JSON and a trusted host. `/api/repro/build` validates the target and starts `dashboard_jobs.py` in its own process group with the login shell’s environment. The child invokes the runner with the target after `--`. **Stop** sends the displayed job ID to `/api/repro/build/stop`. Under the start lock, the server checks `_job_alive` and rejects a mismatched ID before sending SIGTERM. The reaper recognizes SIGTERM after a matching Stop even if the runner exited before installing its handler. Older callers that omit the ID still address the active dashboard job.
- **Progress and outcome.** `GET /api/repro/build` checks the mutation lock and the startup grace period. It reports running steps by the lock holder’s PID. Tree and Graph share a status area. Each worktree keeps its pending request and tracked job across switches. A pending request blocks duplicate starts. Leaving a worktree retires its outstanding status read. A failed status check retries the read and leaves the outcome unknown. Only a live dashboard job offers Stop. In the worktree’s local state directory, `dashboard-build.json` identifies the launch. The child saves the runner’s structured summary, counts and bounded diagnostics in `dashboard-result.json`. Only a matching launch ID supplies the outcome. The log tail comes separately from `logs/dashboard-build.log`.
- **Explain.** `GET /api/repro/explain?target=&diff=` serves task, step or file evidence without creating runner state. A file’s `current_evidence` identifies the source of its current hash.

**Live connections.** All worktrees use the port derived from the git common directory (8100–8999, task root fallback outside Git, override with `--port N`). Each tab carries its own URL-encoded `?wt=` selector. An absent selector names the launch worktree. The [shared worker](../scripts/templates/dashboard-stream.js) pools local tabs by selector and asset version so long-lived event streams leave browser connections available for content requests. Paired remote sessions retain the authenticated service worker path. Browsers without shared workers use one stream per tab.

### Headless ensure-running and task URLs

`superra dashboard --no-open` guarantees a server is up without a browser: it reuses a healthy background server (reuse check reads the repo-scoped PID file) or starts one detached, then prints this worktree's scoped live URL.

A specific task's URL appends its task path in the hash to that emitted base:

- `<task-path>` — the task-root-relative locator, exactly the `superra task read` argument (no `superRA/` prefix), e.g. `data-preparation/merge`; empty for the tree root.
- Keep the emitted URL-encoded `?wt=` selector unchanged; it disambiguates colliding worktree basenames.

### GitHub Actions artifact sharing

Install the managed artifact workflow from the repository root:

```bash
superra dashboard artifact setup
```

Writes `.github/workflows/superra-dashboard-artifact.yml`; refuses to overwrite a non-superRA-managed workflow without `--force`. Options:

```bash
superra dashboard artifact setup \
  --branch main \
  --branch 'analysis/**' \
  --retention-days 14 \
  --task-root superRA \
  --output .superra-dashboard/dashboard.html
```

At runtime the workflow checks out the pushed branch, exports that branch's `superRA/` tree with `uv run --script skills/task-tree/scripts/plan_dashboard.py dashboard export`, passes a GitHub blob URL for the triggering commit as the export's file-link base, deletes older artifacts with the same branch-derived artifact name, then uploads the new HTML artifact. Artifact names are `superra-dashboard-<branch-slug>-<ref-hash>` by default; the hash prevents collisions between refs such as `feature/foo` and `feature-foo`.

Repo-access-gated by GitHub Actions artifact permissions, but not a hosted webpage: collaborators download the artifact from the workflow run and open the HTML locally.

**On-demand export.** A static `dashboard.html` comes only from an explicit `superra dashboard export` (including the workflow above) — neither the mutation scripts nor the PostToolUse hook write it. The live SSE server renders on demand without writing a file.

**Inline PDFs.** [PDF links](../../communicate/references/markdown.md#file-references) reuse the reader’s PDF.js renderer after checking the attachment manifest and live file availability. Each visible PDF draws one page. Unmounting cancels the request and releases its worker. **Embedded files** covers live refresh. Offline rendering uses only bundled bytes.

**Data table embeds.** A [Markdown embed](../../communicate/references/markdown.md#inline-small-tables-link-large-ones) loads the file reader’s sample within 240 px of the viewport. A separate queue serializes data requests. Removing the card aborts the request and releases the native reader. Exports sample direct Markdown links in tasks and Markdown attachments by looking up packed bytes. They reserve up to 2 MiB of sample JSON across 20 attempts. Project files outside attachments stay links offline.

**LaTeX tables.** File previews, hover cards and attachments use the same [renderer](../scripts/templates/dashboard-tables.js) as [Markdown embeds](../../communicate/references/markdown.md#inline-small-tables-link-large-ones). Embeds share HTML’s slot placement. The file inspector and hover cards reuse the text from `/api/file-peek`, fetching the full file only if the text is truncated and the source fits the 128 KiB limit. Attachment reads require the owner manifest. Exports include HaTeX only when a packed attachment has a `.tex` suffix.

A single queue runs a disposable worker per conversion with a five-second budget. DOMPurify filters the returned HTML before insertion. For unsupported input, oversized source, output above 2 MiB of HTML or more than 2,000 cells, previews show the source text. Inline embeds keep the source link and show an explanation.

**Attachment data path.** `_task_io.py` owns the structural rule: every task scan and task-path mutation treats `attachments/` as opaque and rejects symlinked task directories, `task.md` files, and task-path components before parsing or writing. Migrations consume its structural task-file iterator, not recursive globs. `_artifacts.py` owns task-scoped attachment discovery, containment, MIME/preview classification, watcher ownership, and standalone packing. Direct files beside `task.md` are neither listed nor readable through this API. Live clients list with `/api/artifacts?task=<path>` and read with `/api/artifact?task=<path>&path=attachments/<relative-path>`; `download=true` forces attachment disposition, and any file whose media type is `text/html` or ends in `xml` always downloads from that route, whatever its suffix. An HTML attachment renders only from `/api/artifact-frame?task=&path=&theme=`, inline under `Content-Security-Policy: sandbox <HTML_FRAME_SANDBOX>; <HTML_FRAME_CSP>` (constants in `_artifacts.py`), never with `allow-same-origin`, so the page runs in an opaque origin in the pane's iframe or a new tab. The route inserts `HTML_THEME_SCRIPT` after any leading BOM, whitespace, comments (ended where the HTML tokenizer ends them), and doctype, which sets `data-theme` from `theme` and follows the parent's `{type: "superra-theme"}` messages. The page's `HTML_FRAME` global carries the same three constants: the pane frame's `sandbox` attribute, and in a standalone export a `srcdoc` frame whose CSP `<meta http-equiv>` and theme script precede every byte of the page (`srcdocWithFramePolicy`). A file change swaps only the frame `src` (`?v=<mtime_ns>`). In task-tree markdown, a link to an HTML attachment titled `embed` leaves a slot (`placeEmbed`) that `hydrateEmbeds` fills with the same frame once the owner's manifest names a previewable page; a poster link's image stays as the fallback. Inside a frame, `HTML_THEME_SCRIPT` also posts `{type: "superra-height", height}`, the bottom of the body's in-flow content, and the parent sizes an embed frame from a report only when `event.source` is that frame's window and the height is a finite number, clamped between 120px and 80% of the window. On each owner manifest event, `refreshEmbeds` swaps a changed page's `src` in place, retries failed slots, and empties a slot whose page is gone. `renderMarkdown` strips slot markers from authored markup, so only `placeEmbed` makes slots. The project-file view of an `.html` file stays a text peek. Default ceilings are 512 returned files, 256 KiB of manifest metadata, and 4,096 visited directory entries per task, 2 MiB per live preview, 2 MiB per standalone file, and 20 MiB total raw standalone bytes. Manifests name truncation and export-omission reasons; exports include a commit-pinned repository URL when the caller supplies one.

## Reproduction records

Agent-facing summary: [task-file contract §Records](task-file-contract.md#records).

### Layout

`_repro_layout.py` decides where the records sit; the paths in this file are the task-root ones.

- **Task root (default):** `superRA/.repro/lock.json`, `superRA/.repro/acceptance/`, and this machine's state in `superRA/.repro/local/`, which holds its own `.gitignore` and Dropbox's ignore flag.
- **Project root:** any of `repro-lock.json`, `repro-acceptance/`, `repro-acceptance.json`, `pytask.lock`, or `repro-builds.json` there keeps the records at the root. Their state is `.superra-repro/` with its `.gitignore` line, whatever else exists, so an older superRA sharing the checkout reads the same run records and stamps.
- **`superra repro migrate`** renames all three into the task root. It takes the lock of the state folder a writer would lock now, making that folder if need be, and of the other one when it exists; a folder is never made only for its lock where a reader would take it for the state. Under those locks it checks everything that can refuse before anything changes (a task-root record that differs from its root-level or ledger copy, an unreadable or unconvertible legacy ledger, two state folders when root-level records move). It stages copies of the records in `superRA/.repro.migrating/`, publishes them in one rename when `superRA/.repro/` does not exist yet, moves the state, and only then removes the root-level originals. The staging folder stays from the first change to the last. While it exists `compute_status`, `explain`, and the mutation lock refuse, and the first two refuse again if the layout changed while they ran (`RunnerPaths.settled`, `migrating`), so nothing reads or writes across two layouts. An interrupted run keeps the marker and leaves originals equal to what is published; a rerun finishes the move, or only clears the marker when the move was already whole.
- **State follows the records:** once the records are in the task root, the next `superra repro` command moves a root-level `.superra-repro/` there under the mutation lock, so never while a build runs.
- **Paths resolved before a move are refused:** `mutation_lock` rechecks the layout before it creates anything and again once it holds the lock, so a build or acceptance that started before a `migrate` exits with "run it again" instead of writing a second lock. It also checks that the file it locked is still the one at that path, since a migration moves or removes it.
- **No task root given** (the hooks, `step_durations`): the `superRA/` or legacy `.plan/` that holds tasks, as the runner discovers it; else the one that exists.
- **A check stamp's lock id stays `.superra-repro/stamps/<step>.stamp`** in both layouts; `Step.stamp` is the file. Moving the state therefore stales no check.
- **Root-level records beside task-root ones** are never read. Every `superra repro` command warns, and the graph carries a warning finding that `task check` and the dashboard show, until they are removed; `migrate` moves in the acceptance records that do not clash.
- **The project's own `.repro/`, and a migration's staging folder beside it, are never part of a dependency,** in either layout, since a branch switch can leave one beside root-level records: directory deps skip it, and globs skip every dot-folder. A `.repro` folder anywhere else is hashed like any other.
- **Every writer that may create the state folder calls `self_ignore`,** which sets Dropbox's ignore flag and then writes the `.gitignore`.
- **`explain` searches the lock at both locations** in either layout, since another branch may have built on the other one.
- **The dashboard's graph cache is keyed on the state folder and on the root-level leftovers,** because a check step's stamp path is fixed when the graph is built and a leftover is a graph finding. The watcher does not see a root-level record appear, so an open page shows the finding at its next graph fetch.

### The lock

`superRA/.repro/lock.json` records each step's last successful build. `build` writes a step's entry atomically as the step succeeds and rewrites it only when a field changes; a failed or skipped step keeps its entry. A real build drops the entries of steps no longer in the tree, active or archived, and drops none while any task's declaration fails to register.

Each step's entry is one line, keys sorted inside, steps in name order with a blank line between entries. Git merges whole lines, so an entry both branches changed always conflicts instead of line-merging into a mix no build produced; the blank lines let changes to neighbouring entries merge cleanly. A lock holding conflict markers reads as every entry on one side or identical on both, dropping the entries the sides disagree on so their steps read `missing`; any real build rewrites it without markers. A version `1` lock, one key per line, still reads, and any real build rewrites it in this layout. Lock history reads both.

| Field | Binding |
| --- | --- |
| `version` | `2` |
| `steps.<name>.spec` | The step definition hash: declared half, `:`, resolved half |
| `steps.<name>.deps`, `.outs` | Logical path → content hash; a sidecar-tracked out hashes its sidecar, and a check step's out is its stamp |
| `steps.<name>.built_on` | `platform` (OS and CPU architecture) |
| `steps.<name>.sizes` | Logical path → file size in bytes, of the out itself for a sidecar-tracked out; a directory has none. Optional: an entry written without it still reads |

Freshness reads `spec`, `deps`, and `outs`; `sizes` only lets an online-only file not in the hash cache read changed, never matching. `built_on` feeds `explain`'s environment comparison and the check-elsewhere status reason.

**Hash cache.** `superRA/.repro/local/hashes.json` maps an absolute path to `[size, mtime_ns, sha256]`. `HashCache.flush` runs only when a new hash is waiting: it merges the entries another process saved since the load, drops each entry whose file is gone, and replaces the file by rename. The merge, sweep, and rename run under an `fcntl` lock on `hashes.json.lock`; a save that waits `SAVE_LOCK_WAIT` without getting it goes on unlocked, as a save by an older plugin always does. Only a file whose real path lies inside the project is dropped; one outside it, behind a link that leaves it, in an online-only folder, or failing with an error other than "not found" keeps its entry, since a missing file and an unmounted drive look alike.

A root-level project without `repro-lock.json` reads the pytask engine's `pytask.lock` and `repro-builds.json`, converted in memory; a build record's platform joins its entry only when its `lock_id` still names that entry. Older normal-output locks supply successful output hashes without source snapshots; older sidecar locks supply only sidecar hashes.

### Acceptance records

One file per step, `superRA/.repro/acceptance/<step>.json`, so branches that accept different steps merge without conflict. Two branches that accept one step both rewrite its `id` line, so their records conflict, or line-merge into one whose `id` no longer seals it; either way the record is set aside with a warning.

| Field | Binding |
| --- | --- |
| `id` | SHA-256 of the canonical JSON record excluding `id` |
| `basis` | `reviewed`; the only accepted value |
| `lock` | SHA-256 of the preceding successful lock entry's `deps` and `products`; `null` when the runner has never built the step |
| `state` | Reviewed `deps` (the `<step>::spec` node included) and `products` hashes; `outputs` only when actual output fingerprints differ from `products`, as with a sidecar |
| `boundary_inputs` | Saved inputs at acceptance: logical path, producer, and actual digest |
| `reason`, `reviews` | Required overall rationale and optional per-node notes |

A record holds no resolved path, user or host name, or time; git records who committed it and when. Two checkouts accepting the same state write identical bytes. A record whose `id` does not match is set aside like one that does not parse.

A reviewed record establishes or replaces the current baseline, including never-built producers and changed outputs. It binds the preceding successful lock if any, the reviewed input/product/output state, and the bytes of every input from another step's outputs, including a producer accepted in the same call. A current reviewed baseline hashes the actual outputs even without a successful receipt; it does not claim those bytes were executed. Invalid graphs, missing inputs/products, and unsuccessful executions cannot be covered.

The legacy `repro-acceptance.json` ledger (`version: 1`, a `steps` mapping, records with `baseline`, `evidence`, `upstream`, `recorded_at`, and `actor`) is read with its `baseline.lock` bound as above.

### Successful receipts and saved-input baselines

Successful receipts live in gitignored `superRA/.repro/local/baselines/<step>.json`. After product verification, the runner records full output digests, the dependency/product state, the resolved step definition, and UTF-8 dependency snapshots of at most 128 KiB each and 1 MiB per step. `execution_scope` names the frozen selected steps; `boundary_inputs` records consumed artifacts from out-of-scope producers, their logical/resolved paths, actual digests, producer identities, and successful-output provenance when available. Dependencies and saved-input bytes must remain unchanged through execution. A receipt supports a baseline only when its recorded state matches the successful lock. Raw source snapshots remain local and never enter a committed record or status payload; absent historical source text and execution logs remain unavailable.

An absent upstream sidecar does not block an existing artifact: the dependency retains an explicit `saved-input:<digest>` baseline until the consumer executes again, and newly available metadata alone does not invalidate unchanged bytes. Producer products still require their declared sidecars. Reviewed acceptance checks actual output and saved-input digests; unchanged sidecar text cannot establish equality.

### Build guards

Build guards compare the selected commands/specifications, resolved paths, and relevant artifact ownership. Unrelated task creation, active status changes, prose, and unused configuration edits do not abort a run. Full graph validation applies at invocation start; changes to the selected contract prevent inconsistent success evidence. Acceptance rechecks declarations and cached hashes immediately before writing.

### Explain sources and history

`explain` diffs a git-tracked dependency from its blob history, an untracked one from a local snapshot, and otherwise names no known source. Each side of a row lists the states that hold its hash: a lock revision (introducing commit, author, and date), a git revision of a tracked file or `uncommitted`, the local receipt or snapshot, the acceptance, and a Dropbox conflicted copy beside the file; text prints the first.

Lock and tracked-file histories cover the same refs — local and remote-tracking branches and HEAD — without fetching: the newest 200 lock revisions and the newest 50 revisions of each tracked file, each on HEAD's history and again off it. One `git log` pass per call reads them, cached until HEAD or a branch tip moves; one call reads at most 64 MiB of historical versions, none over 16 MiB. Only changed nodes are resolved; nothing outside the checkout is hashed.

A row whose bytes came from a build (an output, or a produced input) reads the builder's `built_on` in the lock at the revision the row names, or in the working lock, and adds `env: same as lock builder` or `env: differs — <field>` (platform, or an `env_deps` path); with no `built_on`, nothing.

### Julia include closure

A `.jl` dep expands through `include` arguments of these forms: a string literal; `joinpath(@__DIR__, "…")` or `joinpath` of string literals; DrWatson's `projectdir("…")`, `srcdir("…")`, and `scriptsdir("…")`, also as the head of a `joinpath`; and `joinpath(<variable>, "…")` — a variable root resolves against the project root, then against the including file, keeping whichever is on disk and warning when both exist. Any other argument is reported and left to be declared by hand.

## Reviewed reuse execution

[_repro_records.py](../scripts/_repro_records.py) reads and writes per-step acceptance records, converts legacy ledgers and validates receipts. [_repro_acceptance.py](../scripts/_repro_acceptance.py) captures successful receipts and handles review, revocation and dependency impact. Current reviewed baselines can precede the first runner execution and bind saved-input bytes outside scope. Status applies acceptance before propagating selected upstream uncertainty; legacy records retain full-chain validation. Public step JSON exposes nullable `acceptance` details without adding a status enum.

[repro_run.py](../scripts/repro_run.py) runs the build itself. Steps are scheduled in dependency order over the selection's step edges, on a thread pool under `-j`; a failed step skips its descendants. Each step is checked with `compute_status` over the whole build selection, counting steps completed earlier in the run: `fresh` (including a valid acceptance) skips and keeps its lock entry; `unverified` skips unless forced; anything else, or a forced step, runs after its inputs are confirmed on disk, not online-only even when cached, and hashable here, and its acceptance is superseded. A dry run decides the same way and writes nothing.

A successful step's receipt is captured only after its declared outs are verified; dependency edits during execution fail the step. The step's lock entry is then written atomically under `RECORD_LOCK`, the in-process lock that also serializes acceptance-ledger rewrites from worker threads. Run records distinguish interrupted/pending work from success. A project-local process lock coordinates builds, accept, and revoke on POSIX systems; records use atomic replacement. Immediate hash and declaration rechecks detect edits from writers outside that lock, except a rewrite that keeps a file's size and mtime: the rechecks read the hash cache `status` uses. Status, impact, and explain remain engine-free.

**Parallel hashing.** [`HashCache.warm`](../scripts/_repro_evidence.py) hashes a batch's uncached files on `min(8, cores)` threads (`SUPERRA_HASH_THREADS` overrides; `1` is serial) once two or more total `PARALLEL_BYTES`. A pass ahead of serial code (`tree_hash`, `compute_status`, `current_state`, `preview`) names only files that code will hash: `status` reads nothing for a never-built step, and a directory walk ends at the first file it cannot hash. Two exceptions: the sidecar of a saved input or of a missing out, and the files in a batch with one that fails while being read.

## Script Inventory

**Data layer (not invoked directly):**

| Script | Purpose |
|---|---|
| `_artifacts.py` | Task-companion discovery, secure resolution, watcher ownership, MIME classification, and bounded standalone packing |
| `_task_io.py` | Core data layer — parse, write, walk, frontier, status rollup, body section parsing |
| `_task_validate.py` | Task validators and the shared `Finding` shape |
| `_task_status.py` | Status values, diagnostics, branch rollup and approval rules |
| `_task_dependencies.py` | Pure hierarchical dependency composition, provenance, cycles, task ordering and readiness |
| `_repro_acceptance.py` | Exact-state acceptance, successful receipts, impact, and mutation coordination |
| `_repro_scope.py` | Saved-input provenance, byte-level boundary evidence, and selected execution-contract guards |
| `_task_snapshot.py` | Mutation preflight and parent-step freshness adapters |
| `_repro.py` | Reproduction graph model — bounded YAML subset parser, step and `config.yaml` loading, variable resolution, Julia include closures, edge inference, validation findings |
| `_online_only.py` | Metadata-only checks for File Provider flags and legacy Dropbox placeholders, also used by worktree sync |
| `_repro_store.py` | Runner paths, process locks, atomic lock and run records |
| `_repro_evidence.py` | Hash cache, file availability, state nodes and step selection |
| `_repro_records.py` | Acceptance records, receipt validation and source signatures |
| `_repro_state.py` | Local step status, upstream propagation and status reports |
| `_repro_render.py` | CLI status, diagnostics and DAG rendering |
| `build_plan.py` | Shared build rules and menu estimates |
| `dashboard_jobs.py` | Worktree-local build processes and structured outcomes |
| `_repro_layout.py` | Where the lock, the acceptance records, and machine state sit — the task root, or the project root until migrated |
| `_repro_migrate.py` | `superra repro migrate` — moves root-level records and state into the task root |
| `_data_preview.py` | Bounded table previews for the dashboard — CSV in process, binary formats in one budgeted worker |
| `_comments.py` | Comment sidecar data layer — load, re-anchor, resolve, and full-block extraction |
| `_worktree_discovery.py` | Worktree discovery — enumerate git worktrees, identify those with a task root |
| `_dashboard_state.py` | Dashboard settings, cached worktree trees and connected pages. Other modules read these through the module, never through an imported copy |
| `_dashboard_access.py` | Which requests may open files, write comments or start builds |
| `_dashboard_render.py` | HTML fragments, page assets and the search index |
| `_dashboard_live.py` | Event stream, file watchers and idle shutdown |
| `_dashboard_repro.py` | Reproduction graph, step status and build routes |
| `_dashboard_files.py` | Project files and task attachments — serving, previewing, opening |
| `_dashboard_export.py` | Offline export |
| `_dashboard_launch.py` | Finding, starting and stopping the background server |

**Entry scripts:** `cli.py`, `plan_dashboard.py`, `repro_run.py`, `task_hook.py`, `dashboard_jobs.py` and the preview workers run on their own. The rest are modules that `cli.py` calls. `cli.py` defines every command's options, except those of `superra repro`.

| Script | Purpose |
|---|---|
| `cli.py` | Console entry point — defines the options of every command, calls the module that does the work, and hands `superra repro *` to `repro_run.py` |
| `task_read.py` | Context-aware task reading with ancestor chain, dependency status, unresolved comments, and a registered task's reproduction step states and derived task edges |
| `task_comment.py` | Read and resolve task comments: `list`, `list-tree`, `resolve` |
| `task_create.py` | Create a new task directory with template `task.md` |
| `task_update.py` | Update frontmatter fields on an existing task |
| `task_add_result.py` | Append a finding to a task's `## Results` section |
| `task_query.py` | Print the tree, the frontier and the dependency graph, as text or JSON |
| `task_link.py` | Add or remove sibling dependencies |
| `task_rename.py` | Move or rename a task directory; rewrites relative links and root-relative task paths, tracked sources included, and cascades/drops sibling `depends_on` (mechanics in `references/commands.md §Move / rename a task`) |
| `task_check.py` | Read-only diagnostic — validates status, dependencies, cycles, and (category `reproduction`) the build-graph contract; use `task status fix` to repair branch status fields |
| `repro_run.py` | `superra repro` — the build loop and the status/explain/impact/accept/revoke/dag commands |
| `plan_migrate.py` | Migrate from legacy PLAN.md/RESULTS.md or upgrade v1 -> v2 |
| `plan_dashboard.py` | Dashboard entry script — page, task and comment routes, and the functions behind each dashboard command (`generate` is the older name of `dashboard export`). The `_dashboard_*.py` modules hold the rest |
| `data_preview_arrow.py`, `data_preview_stata.py` | Locked preview workers `_data_preview.py` runs for Parquet, Arrow, and Feather, and for Stata |
| `dashboard_artifact_workflow.py` | Render and install the GitHub Actions artifact-sharing workflow |
| `task_hook.py` | PostToolUse hook — Communicate reminder, reconcile, render-integrity check, same-parent rename auto-cascade, reproduction-producer reminder |
| `wrapper_resolver.py` | Single-source resolution chain; renders the `superra` wrapper (`superra wrapper init`) and the `hooks/task-hook` shim (`superra wrapper render-hook`) |

**Test modules (collected by pytest from `skills/task-tree/scripts/`):**

| Module | Coverage |
|---|---|
| `test_task_tree.py` | Data layer, CLI scripts, migration, hooks, parser robustness, status model, tree validation |
| `test_dashboard.py` | Dashboard page, task and comment routes, templates, documentation mode and search |
| `test_dashboard_{export,files,launch,live,repro}.py` | The `_dashboard_*` module of the same name |
| `test_dashboard_worktrees.py` | Per-worktree dashboard state and the page following its worktree |
| `test_cli.py` | `cli.py` command surface — argument parsing, routing, end-to-end command flows |
| `test_multi_worktree.py` | Multi-worktree forest detection and per-worktree task-root resolution |
| `test_worktree_selector.py` | Worktree selector UI and live refresh |
| `tests/test_artifacts.py` | Companion discovery, secure APIs, watcher events, worktree/root variants, and bounded standalone packing |
| `tests/test_comments.py` | Comment surfacing on the agent read path (`_comments`, `task_read`, `task_comment`) |
| `test_task_dependencies.py` | Public command journeys for unified dependencies, archival, hierarchy, preflight and resolution |
| `test_task_cycles.py` | Task-level cycle detection, refusal in the CLI and edit gate, and rollup scope |
| `test_task_move_paths.py` | Task move path rewrites — root-relative task paths, step declarations, TeX arguments, URLs, other trees |
| `test_repro.py` | Reproduction graph model — YAML subset, section extraction, variables, include closures, edges, findings |
| `test_repro_acceptance.py` | Actual engine acceptance, baseline, concurrency, fan-out, and cascade scenarios |
| `test_repro_runner.py` | Runner — hash cache, status classification, target selection, build, rerun, and lock behavior |
| `test_repro_layout.py` | Record and state locations — root-level projects, `migrate`, state adoption, leftover root-level records |
| `test_repro_engine.py` | Build loop and the lock — scheduling, interruption, lock format and merges, legacy locks, freshness fixes |
| `test_repro_online.py` | File checks that never download — online-only and unreadable files, lock sizes, state precedence, the cascade origin |
| `tests/test_state_preservation.py` | Dashboard state preservation across reloads |
