# superRA

> ⚠️ **Beta.** superRA updates often; please [report bugs](https://github.com/FuZhiyu/superRA/issues). **Upgrading to 0.5.0:** coauthors on a shared project upgrade together ([Upgrading](#upgrading)).

**superRA turns AI agents into research assistants whose work you can see, steer, and reproduce.** It brings a plan–implement–integrate workflow, domain discipline, and a reproduction graph that traces every table and figure to the code that made it. A live dashboard ties them together: every task, decision, and result is a committed file, so you see where the work stands and which results are current. It runs on Claude Code and Codex.

**[📖 Documentation](http://fuzhiyu.me/superRA/)** · **[Explore an example project →](http://fuzhiyu.me/superRA/showcase-analysis-tree.html)**

![The Graph view of an asset-pricing study after one edit to the analysis script. The analysis step is marked stale, the steps that use its files are marked affected, and the step's page stands beside the graph.](docs/site/01-dashboard/attachments/graph-after-edit.webp)

*The dashboard after one edit to the script that estimates the models. That step is stale, and the three results that depend on it are affected.*

## Why superRA?

Research is exploratory, rarely testable in advance, and judged by people, so the researcher has to stay in the loop. Agent work makes that hard because it lives in the chat, not in a record. The reasoning vanishes when the session ends, the project's stage is invisible, and nothing logs which script and inputs produced each result, so no one can tell whether a table still comes from the current code and data.

Frameworks such as [Superpowers](https://github.com/obra/superpowers) target software, where unit tests verify the work and the goal is to take the human out of the loop. superRA keeps you in it: the project lives where you and the agent both see it.

## What you get

- **[A dashboard for the whole project.](http://fuzhiyu.me/superRA/#/01-dashboard)**
  - **Persistent history.** Each task's objective, decisions, results, and reviews are committed files. Any session or coauthor resumes from them; one exported HTML file shares them.
  - **Task management.** A task tree with status, dependencies, and what is ready next. Pin a comment to a task to steer it.
  - **The project's stage at a glance.** Status rolls up the tree: planned, in progress, awaiting your call, done.
- **[Know which results are current.](http://fuzhiyu.me/superRA/#/02-current-results)** Each table and figure traces to the script that made it, in Stata, R, Python, Julia or any other language. After an edit, the dashboard marks which results are out of date. You decide whether to rebuild them or to accept them with a reason.
- **[An agent that works with you.](http://fuzhiyu.me/superRA/#/05-workflows)** It edits the task file with you as a live canvas, pauses for feedback, and asks before spending on a review. Autonomous runs on request.
- **Discipline as the work goes.** [Domain skills](http://fuzhiyu.me/superRA/#/06-domain-skills) for data analysis, theory, writing, slides, and literature reviews; independent review where it earns its cost; an integration step that lands the work as clean, protected code.
- **Quality-of-life utilities.** [Utility skills](http://fuzhiyu.me/superRA/#/07-utility-skills) that find, read, save, and cite papers in Zotero, convert PDFs to Markdown, merge branches by intent, and sync data across worktrees.

## Get started

superRA is built and tested on macOS. Linux should mostly work; Windows is untested. Some conveniences, like the dashboard's open-in-app links and cheap copy-on-write data copies, are macOS-specific.

### Claude Code

Requires Claude Code v2.1+:

```bash
claude plugin marketplace add FuZhiyu/superRA
claude plugin install superRA@superRA
```

Restart Claude Code, then in a project ask:

```text
Use superRA to onboard this project and show me the dashboard.
```

Onboarding builds a task tree and reproduction graph for the work already there, and changes nothing outside `superRA/` until you approve. For new work, the [Quickstart](http://fuzhiyu.me/superRA/#/03-quickstart) runs one study end to end.

To update later:

```bash
claude plugin marketplace update superRA
claude plugin update superRA@superRA
```

For Codex setup and a local-clone install (to track or modify superRA itself), see [`docs/README.codex.md`](docs/README.codex.md). Any other harness that supports skills and subagents installs the same plugin sources.

### Upgrading

**Before using [steps in Details](skills/task-tree/references/task-file-contract.md#reproduction-section)**, upgrade all coauthors. Earlier versions skip those builds and checks. Until everyone upgrades, keep using `## Reproduction`.

**0.5.0:** upgrade every coauthor on a shared project together. An older superRA has no `superra repro`, so a coauthor still on it cannot build, check, or accept the reproduction steps others register. On Codex, you may need to trust the superRA bundle again through `/hooks`. If you ran the reproduction pre-release, also follow its [migration steps](RELEASE-NOTES.md#upgrading-from-the-reproduction-pre-release).

**Older projects:**

- **0.4.0** retired the dedicated role agents for role skills. A Codex session that finds stale `~/.codex/agents/superra_*.toml` files deletes them with your confirmation.
- **Pre-0.3** `PLAN.md` / `RESULTS.md` projects are detected at session start and offered onboarding, which migrates them (`superra task migrate from-plan`).

## Contributing

Design principles, DRY / composability rules, skill-design patterns, and the extension path for adding a new domain vertical live in [`CLAUDE.md`](./CLAUDE.md). Read it before modifying skills, hooks, or harness adapters.

## Upstream

superRA started as a fork of [Superpowers](https://github.com/obra/superpowers) by [Jesse Vincent](https://blog.fsck.com). The upstream project provides the plugin infrastructure, skill system, and several general-purpose skills that superRA inherits and extends.

## License

MIT License — see the `LICENSE` file for details.
