# superRA

> ⚠️ **Beta.** superRA updates often; please [report bugs](https://github.com/FuZhiyu/superRA/issues). **Upgrading to 0.5.0:** coauthors on a shared project upgrade together ([Upgrading](#upgrading)).

**superRA turns AI agents into research assistants whose work you can see, steer and reproduce.** You and the agent plan, carry out and finish the work together. The project lives in files that both of you read and edit, and a live dashboard lets you follow the work and step in at any point. superRA runs on Claude Code and Codex.

**[📖 Documentation](http://fuzhiyu.me/superRA/)** · **[Explore an example project →](http://fuzhiyu.me/superRA/showcase-analysis-tree.html)**

![The dashboard on an asset-pricing study, just after an edit to the analysis script. On the left, the graph of its scripts, with one step marked stale and those after it marked affected. On the right, the analysis task with its goal and its buttons.](docs/site/02-dashboard/attachments/workspace.webp)

*The dashboard after one edit to the script that estimates the models. That step is **stale**, and the three results that depend on it are **affected**.*

## Why superRA?

**superRA is designed to keep you in the loop.** Research is exploratory, can rarely be tested in advance, and is judged by people. Frameworks such as [Superpowers](https://github.com/obra/superpowers) target software, where unit tests verify the work and the goal is to take the human out of the loop. In research, the sample, the specification and the reading of a result remain your decisions, and you answer for them.

**Agents make it hard to stay in the loop.** Their work lives in the chat. The reasoning vanishes when the session ends, the stage of the project is invisible, and nothing logs which script and inputs produced each result. They write more code than anyone reviews. They can drop half the sample before a regression and report that everything looks good.

**superRA puts the project where you and the agent both see it.** Every goal, decision, result and review is a file in the project. The dashboard is built for you to act on them: read the plan and shape it, comment on any paragraph, see which tables an edit has made stale, and approve what you have checked.

## What you get

- **[An agent that works with you.](http://fuzhiyu.me/superRA/#/04-workflows)** It asks you about decisions that the project does not settle, works on the task file with you, and pauses for feedback. You choose which results a second agent reviews and which ones you keep. It runs on its own when you ask for that.
- **[A dashboard for the whole project.](http://fuzhiyu.me/superRA/#/02-dashboard)** It shows every task with its goal, results, status and dependencies. A comment that you pin to a paragraph reaches the agent with your next message. A new session or a coauthor resumes from the same files, and one exported HTML file shares them.
- **[Results that you can trace and rebuild.](http://fuzhiyu.me/superRA/#/03-reproduction)** superRA records which script read which data to make each table and figure, in Stata, R, Python, Julia or any other language. After an edit, you see which results are stale, meaning that they may no longer match the code and data. You then rebuild them, or accept them with a reason.
- **[Data and exhibits that you can look into.](http://fuzhiyu.me/superRA/#/02-dashboard)** Preview data sets, tables, PDFs and figures beside the script that made them, and ask for interactive exhibits when a fixed figure is not enough.
- **[Discipline as the work goes.](http://fuzhiyu.me/superRA/#/05-domain-skills)** Domain skills for data analysis, theory, writing, slides and literature reviews tell the agent what to check, so that a merge that duplicates rows is caught at the step that caused it.
- **[Tools for the daily work.](http://fuzhiyu.me/superRA/#/06-utility-skills)** They find, read, save and cite papers in Zotero, convert PDFs to Markdown, merge branches by intent, and keep data in sync across worktrees.

## Get started

You need git and [uv](https://docs.astral.sh/uv/). superRA is built and tested on macOS. Linux should mostly work; Windows is untested. Some conveniences, like the dashboard's open-in-app links and cheap copy-on-write data copies, are macOS-specific.

**Claude Code,** version 2.1 or later:

```bash
claude plugin marketplace add FuZhiyu/superRA
claude plugin install superRA@superRA
```

**Codex:**

```bash
codex plugin marketplace add FuZhiyu/superRA
codex plugin add superra@superra
```

In Codex, then run `/hooks` and trust the superRA hooks. [`docs/README.codex.md`](docs/README.codex.md) has the details, and how to install from a local clone to track or modify superRA itself. Any other harness that supports skills and subagents installs the same plugin sources.

Start a new session in a project you already have, and ask:

```text
Set up superRA for this project and show me the dashboard.
```

The agent describes the existing work as tasks and records which script makes which result. It changes nothing outside `superRA/` until you approve. The [Quickstart](http://fuzhiyu.me/superRA/#/01-quickstart) continues from there and takes one study from the plan to the finished results.

### Updating

```bash
claude plugin marketplace update superRA      # Claude Code
claude plugin update superRA@superRA

codex plugin marketplace upgrade superra      # Codex
codex plugin add superra@superra
```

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
