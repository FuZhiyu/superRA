# Dashboard Internals

Load when changing the dashboard's server, page, offline export or remote access. [Card and interaction rules](../../../docs/dashboard-cards.md) own what a reader sees and does; [user instructions](../../../docs/site/09-reference/task.md) own how to run it.

- [Module map](#module-map)
- [Server and worktrees](#server-and-worktrees)
- [Who may do what](#who-may-do-what) and [remote access](#remote-access)
- [Live updates](#live-updates)
- [Reproduction status and builds](#reproduction-status-and-builds)
- [Page state](#page-state)
- [File previews](#file-previews) and the [attachment data path](#attachment-data-path)
- [Offline export](#offline-export)

## Module Map

| Server module | Owns |
|---|---|
| `plan_dashboard.py` | The app, page, task and comment routes, and the function behind each `dashboard` command |
| `_dashboard_state.py` | Settings, cached worktree trees, connected pages |
| `_dashboard_launch.py` | Finding, starting and stopping the background server |
| `_dashboard_access.py` | Which requests may open files, comment or build |
| `_dashboard_render.py` | HTML fragments, static assets, the search index |
| `_dashboard_live.py` | Event stream, file watchers, idle shutdown |
| `_dashboard_repro.py`, `dashboard_jobs.py` | Graph, status and build routes; the build process |
| `_dashboard_files.py`, `_artifacts.py`, `_data_preview.py` | Project files; task attachments; table samples |
| `_dashboard_export.py`, `_dashboard_redact.py`, `dashboard_artifact_workflow.py` | Offline export; the paths it rewrites; the GitHub workflow that publishes one |
| `dashboard_remote.py`, `dashboard_tailscale.py`, `dashboard_auth.py`, `pairing/` | Serve listener; route guard; grants; browser side of pairing |

**Read `_dashboard_state` values through the module,** never as imported names: a copy misses later changes.

| Client script | Owns |
|---|---|
| `dashboard.js` | Theme, layout switch, router, open task; runs last |
| `dashboard-live.js`, `dashboard-stream.js` | Data source and active worktree; the shared worker holding the event stream |
| `dashboard-tree.js`, `dashboard-find.js` | Sidebar; filters, row menu and search |
| `dashboard-repro.js`, `dashboard-graph.js` | Meaning of graph and status (state, causes, files, lineage, URL state); drawing |
| `dashboard-reader.js`, `dashboard-build.js` | Reader records, step cards and **What changed**; build menu |
| `dashboard-markdown.js`, `dashboard-files.js`, `dashboard-tables.js` | Markdown and links; previews and embeds; LaTeX tables |
| `dashboard-comments.js` | Comments and their badges |
| `dashboard-approval.js` | The open task's status, who checked it, Approve and Undo |
| `dashboard-outline.js` | Task folds, tab preferences and [Contents](../../../docs/dashboard-cards.md#task-headings-and-contents) |

`_CLIENT_SCRIPTS` in `_dashboard_render.py` joins them into one script, in load order. Functions can call across files; a value set at load is ready only for later files. A script or library served on its own needs its own entry in `_STATIC_ASSET_TYPES` or `_VENDOR_ASSET_TYPES`, and in the export.

## Server and Worktrees

- **One server per repository.** Its port (8100–8999, the next free one on a collision), PID and log follow the git common directory. A launch reuses the server that `/healthz` identifies as this repository's. It replaces one of an older version only when options and remote access would stay the same and no worktree has a build running.
- **Every request names its worktree with `?wt=`;** without it, the launch worktree answers. There is no server-side switch. The client adds the selector with `wtUrl()`, and never rewrites the list while its picker may be open.
- **One `WorktreeState` per worktree, refreshed in place,** so handlers and the watcher hold the same object.
- **The server exits after 12 hours without an `/events` connection** and never during a build, unless `--keep-alive`. Only the stream's own teardown may unregister a client, or the count goes wrong.
- **Stop a watcher through its event,** not by cancelling the task.

## Who May Do What

| Surface | Requirement |
|---|---|
| Pages, tree and graph | The listener itself: loopback, or a paired browser |
| Project files | `_project_path`: a path walked down from the project root, symlinks followed, or one the reproduction graph declares; `..` is refused |
| Post a comment, approve, sample a table, watch embeds, build | Same-origin JSON and a trusted `Host` (`_same_origin_json`) |
| Edit, resolve or delete a comment | Trusted `Host` and no cross-site `Sec-Fetch-Site` (`_same_origin_headers`) |
| Open a file on the host | Same-origin JSON from a browser on this machine, never in doc mode or a paired browser (`_is_local_viewer`) |

- **A new route is open to paired browsers.** Resolve its worktree with `resolve_worktree`, which applies the remote policy; deny it in `dashboard_auth.py` to keep it local.
- **The local listener is unauthenticated.** On its default bind it refuses forwarded requests and non-loopback hosts, so a proxy cannot expose it.
- **Trusted `Host`** — loopback, an IP literal, this machine's names, the `--host` name, or one in `SUPERRA_DASHBOARD_HOSTS`.
- **Active content never gets the dashboard's origin.** `/files/` sends HTML and XML sandboxed without `allow-same-origin`; attachments follow their [own policy](#attachment-data-path). Decide by media type, not suffix.
- **An SSH port-forward looks local,** so Open runs on the server's machine.

## Remote Access

1. **Bind.** The Serve supervisor starts only after the local listener wins its port, on a separate loopback listener.
2. **Publish.** `dashboard_tailscale.py` reserves one HTTPS origin per repository under `~/.local/state/superra/` and never reassigns it, because a browser's service worker outlives the route. Its guard process holds the backend port until the route is gone.
3. **Pair.** `login.js` removes the one-use token from history and restores the `#/…` fragment before redeeming it. `worker.js` keeps the grant in IndexedDB and adds it to same-origin requests. The host stores only hashes.
4. **Check.** `dashboard_auth.py` verifies the owner header, the HTTPS authority and, on writes, the origin. It rechecks the grant while a stream is open.

- **Keep writes in `cors` mode in the worker;** WebKit otherwise sends `Origin: null`.
- **Fetch previews from the page, not a sandboxed frame,** which can bypass the worker.
- **A checkout replaced at the same path must pair again** (`grant_scope`). Worktrees are rechecked on every request and stream.

## Live Updates

A worktree's watcher runs while it has a client. A client registers before the watcher starts.

| Event on `/events` | Sent when | Page |
|---|---|---|
| `task:<path>` | One `task.md` or `comments.yaml` changed | Swaps the sidebar row, reloads the open task |
| `full-reload` | Tasks were added or removed, or the watcher restarted on a changed tree | Refreshes sidebar and reader in place; a deleted selection falls back to its nearest ancestor |
| `repro-updated` | The lock, a step's run record, a task-root acceptance, settings, a declaration, a file a step declares, or a task's title, status or `depends_on` changed; or a slow status finished | Refetches graph and status, one read at a time; events close together share a read |
| `artifacts:<path>` | An attachment changed | Carries the new manifest |
| `embed-channel`, `embeds` | The stream opened; an embedded file changed | Subscribes; reloads only that embed |
| `summary-updated` | The stream opened, or the tree changed | Updates the title |

- **In the state folder the watcher follows only the run records and `last-run.json`.** Status checks rewrite the rest.
- **The system can leave a change unreported,** so every `FILE_CHECK_INTERVAL` the watcher compares modification times and sizes: task and comment files, attachments, acceptance records and settings (`_tree_marks`). A late report of a change the clients have is dropped.
- **Declared files are polled,** since they can lie anywhere: every 1.5 s their sizes and times are compared with what the last status read found (`stamps`). Each changed file refreshes the page at once. A later change to the same file waits 5 s, or ten times the last status read if that is longer. The check opens no file.
- **The lock sits outside a root-layout task tree and is replaced by rename,** so the watcher rearms on it.
- **Local tabs share one stream per worktree and asset version** through the shared worker, leaving HTTP/1.1 connections for content. Paired tabs keep their own stream, so the service worker can authenticate it.
- **An embed subscription carries a revision.** `POST /api/embeds` replaces the list only for a newer one.

## Reproduction Status and Builds

**Payloads.** `/api/repro/graph` holds declarations, edges, `file_matches`, each step's `unlisted` code and all findings; `/api/repro/status` holds step states and log tails. Each fact travels once, and the client derives task edges from `step_edges`. Neither route creates runner state.

**Status is one computation per worktree.** `_repro_status_within_budget` shares it between requests.

- **Slow** — a request past `REPRO_STATUS_BUDGET` returns the previous result with `refreshing: true`; `repro-updated` announces the finish.
- **Stale** — call `_invalidate_repro_status` whenever runner state moves; a request joins only a computation of the current generation.
- **Overtaken** — `known` in the build poll, and in a status that a run record overtook, states every step at one moment from saved hashes, opening no declared file; `unknown` where they do not tell. `reproSettle` shows it instead of a status whose read began (`read_at`) before a run last started or ended, until a later read answers.
- **Stuck** — one computation reads at a time, so a read that never returns blocks later ones in that worktree until the server restarts.

**Graph cache.** `_repro_graph` reuses a build for `REPRO_GRAPH_TTL` seconds, keyed on task files, settings, the state folder and root-level records. The window stays short because environment variables are in no key.

**A build outlives the server.** `dashboard_jobs.py` runs in its own process group with the login shell's environment.

- **Running** — the mutation lock decides, after a short grace period for a job just started. `dashboard-build.json` in the state folder tracks the page's own job.
- **Outcome** — `dashboard-result.json`, accepted only with the matching launch ID. It holds the state each step of the build had at the end. `outdated` in the poll (a later run started, by `last-run.json`) or `outdated_build` in the status (a state differs) hides the message, as does **Dismiss**, which the browser stores per worktree.
- **Stop** — sends the displayed job ID; the server signals only a live job with that ID.
- **Accept** — `/api/repro/accept` calls `accept_targets`, as the CLI does. `/api/repro/accept/preview` reads the files as they are, lists every change, and returns a token for that state; a save with any other state is refused.
- **Client** — retry a status read, never a launch. A read with no answer after `REPRO_READ_LIMIT_MS` is dropped and the next one starts. Each worktree keeps its own pending request and job.
- **Estimate** — `/api/repro/estimate` plans from the last complete status and reads no file; `only=1` also compares the target's saved inputs, which no full status does.

## Page State

- **`activePath` drives the page.** `setActive()` is the one entry point; sidebar, breadcrumb and body derive from it.
- **`_openNavPaths` holds the open sidebar branches,** not the rows: a live update replaces rows with folded ones, and updates overlap. Redraw sidebar rows inside `holdSidebar`, which keeps the active row in place.
- **The URL is `#/<task-path>`,** plus `file=` or `attachment=`, `anchor=`, and `repro=`, a JSON object with layout, expansion, selection, filters, hidden file types and open file. Default state stays out. Viewport and reader preferences live in browser storage.
- **Tree and Graph are layouts of one record.** `showView` replaces the history entry rather than adding one.
- **Older links still load:** `normalizeWorkspaceFilters` accepts the v0.5 filter shape.
- **One mapping per meaning** — `reproChannels` for a step's marks, `reproFileState` for a file's, `reproReasonParts` for causes, `reproLineage` for dependency sets, `reproRef` for inline references. Render through them on every surface.
- **`reproLineage` walks the full graph,** so a filtered-out task never breaks a chain. A step anchor follows file edges; a task anchor starts from its subtree and also follows `depends_on`. Only the dependency filter uses it: a selection lights direct connections (`reproDirectContext`).
- **Files match by resolved path.** `file_matches` links a declared dependency to the outputs it reads through an alias, folder or glob; display keeps each declared name.

## File Previews

- **`peekRecord` decides what opens a hover preview,** for files, tasks, steps and equations alike. Write a task or step reference's spoken words with `recordNoteName` or `setRecordNote`, so no tooltip shows beside it.
- **`/api/file-peek` costs one stat and at most 4 KiB per file,** or a capped listing for a folder. An online-only file answers from the stat alone, and no surface requests its bytes.
- **Table samples** (`/api/data-preview`) read CSV in process. Other formats go to a locked `uv` worker, one at a time, under the budgets at the top of `_data_preview.py`. A disconnect frees the worker.
- **Every reuse of a cached preview rechecks availability, size and modification time.**
- **LaTeX** converts in a disposable worker, and DOMPurify filters its HTML. Failure shows the source.
- **Embeds load near the viewport,** each kind in its own queue. Unmounting cancels the request.

## Attachment Data Path

`_artifacts.py` owns discovery, containment, media types, watcher ownership and packing. Only files under a task's `attachments/` are listed or readable; `ArtifactLimits` caps files, manifest and bytes, and a manifest names what it left out.

| Route | Serves |
|---|---|
| `/api/artifacts?task=` | The manifest |
| `/api/artifact?task=&path=` | One file; HTML and XML always download |
| `/api/artifact-frame?task=&path=&theme=` | HTML inline, under the frame policy |

**HTML runs only in an opaque origin.** `HTML_FRAME_SANDBOX`, `HTML_FRAME_CSP` and `HTML_THEME_SCRIPT` reach the live route and, through the page's `HTML_FRAME` global, the export's `srcdoc` frame, where they precede every byte of the page.

- **Parent to frame** — `{type: "superra-theme", theme}`.
- **Frame to parent** — `{type: "superra-height", height}`, trusted only from that frame's own window, and clamped.
- **Embed slots come from `placeEmbed` alone;** `renderMarkdown` strips slot markers from authored text.

## Offline Export

- **One template.** `base.html` runs in standalone mode with the sidebar, tasks, attachment manifests, graph and status embedded. `standaloneFetch` in `dashboard-live.js` answers `fetch` from that map, keyed by the URL before `wtUrl`. A route the page adds needs an embedded answer, a stub there, or a hidden control.
- **It reads only embedded bytes.** Attachments and table samples have separate budgets; figures in task bodies have none. PDF.js and the LaTeX renderer ship only when an attachment needs them.
- **It names no folder on the sender's computer.** Pass new embedded content through `Redactor`: `tree` before rendering, `data` for payloads, `file` for bytes. Build the graph from the unredacted tree, or every rewritten step reads as changed. In the page, `PROJECT_ROOT` is empty and `RESOLVED_ROOT` starts at the project.
- **Exports are explicit.** Only `superra dashboard export` and the page's Share button make one; no hook or task command does.
- **The GitHub workflow** (`superra dashboard artifact setup`) replaces its branch's previous artifact. Keep the slug rule in `dashboard_artifact_workflow.py` and in the workflow template equal.
