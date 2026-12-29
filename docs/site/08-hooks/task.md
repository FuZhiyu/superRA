---
title: "Hooks"
status: not-started
depends_on:  []
---

## Objective

superRA's hooks run in the background of every agent session: they remind the agent of the right skill, block a few unsafe actions, and keep the task tree consistent after edits. They install with the plugin; you never call them.

## What you may notice

- **A blocked action the agent retries**, after loading a missing skill or fixing the input (the "Blocks" rows below).
- **Nothing else.** Reminders go to the agent, not to you.

## Hook reference

| Hook | Fires on | Effect | Claude Code | Codex |
|---|---|---|:---:|:---:|
| **autoload-superra** | A prompt mentioning superRA or a phase name | Reminds the agent to load `using-superra`. | Yes | Yes |
| **ensure-companion** | A call to `superplan`, `superimplement`, or `superintegrate` | Blocks until the phase's companion skills are loaded. | Yes | — |
| **ensure-communicate** | A main-agent Markdown write | Blocks until `communicate` is loaded. Subagents are exempt. | Yes | Yes |
| **agent-model-guard** | A generic subagent dispatch | Blocks unless the dispatch names a model (and, on Codex, a reasoning effort). | Yes | Yes |
| **guard-task-approval** | A `task.md` edit | Blocks `status: approved` while the task's review notes still hold a `[BLOCKING]` finding, or if `approved_by` would still name who checked it last time. | Yes | Yes |
| **guard-task-cycles** | An Edit, Write, or `apply_patch` on a `task.md` | Blocks an edit that adds a loop between tasks. Existing loops only warn. | Yes | Yes |
| **merge-guard** | `git merge`, `rebase`, or `cherry-pick` | Reminds the agent to use [semantic-merge](#/07-utility-skills/03-semantic-merge). | Yes | Yes |
| **task-hook** | Each message you send | Shows the agent the [open comments](#/04-reference/01-controls-and-marks) on the dashboard that it has not seen in this session, and the tasks that you approved there or whose approval you undid. Removes an `approved_by` that a change of status left behind. | Yes | Yes |
| **task-hook** | Any edit or shell command | Validates edited tasks and updates parent status; reminds the agent to follow `communicate` after Markdown edits under `superRA/`; names the [steps](#/02-current-results) an edit makes stale. | Yes | Yes (shell coverage best-effort) |
| **exit-plan-mode** | Leaving Claude Code plan mode | Suggests turning the plan into a `superRA/` task tree. | Yes | — |
| **codex-plan-stop** | The end of a Codex plan-mode turn | Same suggestion, for Codex. | — | Yes |

Sources live in [hooks/](hooks/), wired by [hooks/hooks.json](hooks/hooks.json) (Claude Code) and [hooks/hooks-codex.json](hooks/hooks-codex.json) (Codex).

## Installing

- **Claude Code:** installing the plugin installs the hooks.
- **Codex:** set `[features].plugin_hooks = true` in `~/.codex/config.toml` if your build has plugin hooks off, then run `/hooks` and trust the superRA bundle.

Full setup is on the [Welcome page](#/) and in [`docs/README.codex.md`](docs/README.codex.md).
