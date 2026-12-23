---
title: "superRA Documentation"
status: not-started
depends_on: []
---

## Objective

<!-- This task tree is the doc source: each node's ## Objective body is one rendered page,
exported to static HTML by the task-tree dashboard in doc-mode (docs/build_site.sh) and
deployed to GitHub Pages. This root node renders as the site's landing (welcome) page.

Docs-tree authoring contract — the binding rules for every page under docs/site/.
Source-only: HTML comments do not render, so this contract never appears on the site;
doc-page authors inherit it via `task read` of any node under this root.

- Source location: docs/site/. Doc sources are committed; the generated site HTML is
  CI-built by docs/build_site.sh (GitHub Actions on push to main) and never committed.
- Frontmatter: each node uses `title` only. `status` and `depends_on` stay at their
  scaffold defaults (`not-started`, `[]`); doc-mode hides them at render time.
- Page body: the page content lives under `## Objective` (the section the export renders
  as the page). Use `## ` subheadings within a page for structure — doc-mode renders every
  `## ` section as a plain heading. Do not add `## Results` / `## Review Notes` to doc
  nodes; those are task-workflow sections, not doc content.
- Ordering: numeric directory prefixes (01-, 02-, ...) set display order; they are
  display-only (doc nodes carry no real dependencies). Number each level
  contiguously from 01-; the welcome content lives on this root node.
- Cross-page links: hash links #/<path> where <path> is the doc-tree-relative node path,
  e.g. [the domain skills](#/06-domain-skills); a nested page uses its full directory
  path, e.g. #/06-domain-skills/01-econ-data-analysis. The export's nav already
  shows the descent, so link a page to its parent only where the prose hands the reader
  back up, not on every page by rote.
- Repo-file links: to cite a skill/agent/source file as authority, write a normal
  repo-relative link target; the build re-bases it to the GitHub blob URL at the built
  ref via --repo-file-base (see docs/build_site.sh). Never hardcode full GitHub URLs.
- Sibling exports: pages link to the showcase HTML exports by relative basename;
  docs/build_site.sh passes --doc-local-link for each so those links stay relative
  instead of being rebased.
- Figures/screenshots: committed under docs/site/<page>/attachments/ and embedded with
  ![caption](attachments/<file>); the export base64-inlines images, so node-relative
  paths are correct. A crop of the screen uses <img src alt width=...> with its real
  width on the screen, because Markdown images show at their pixel size. Prefer a live mermaid diagram over a raster where a diagram suffices.
- Public-repo hygiene: all examples use placeholder or hypothetical research content —
  no personal data, real group names, real paths, or private query results.
- Authority, not paraphrase: doc pages teach the human journey and link to the canonical
  skill/agent file for behavior detail; they never become a second authority for
  agent-facing behavior.
-->

superRA helps you do empirical and theoretical research with an AI agent: a program such as Claude Code or Codex that reads your files, writes code and runs it on your computer.

- **It keeps the project in files instead of the chat.** What each piece of work is for, how it was done and what it found are saved beside your code. A new session, a coauthor, or you next month can pick up from there.
- **It knows which tables and figures are out of date.** It records which script and data produced each result. When one of them changes, the results that depend on it are marked.

You see both on the **dashboard**, a page in your web browser.

![Part of the graph: the step that runs 02_analysis.py is marked stale, and arrows lead to a step and a check that are marked affected.](01-dashboard/attachments/graph-after-edit.webp)

*Part of an example study after one line of `02_analysis.py` was edited. The step that runs this script is marked **stale**. The step and the check that use its results are marked **affected**. Nothing runs again until you ask.*

[Open the example study →](showcase-analysis-tree.html)

## Works with Stata, R, Python and Julia

superRA starts your scripts with the programs already on your computer. Any language that can run a script from the command line works, and one project can mix several. The agent writes the short setting that each language needs. [Add your own script](#/04-reference/03-add-a-script) has an example for each.

## How a project proceeds

1. **Plan.** You describe the question. The agent splits the work into tasks, shows them to you, and starts on them. Tell it to wait if you want to correct them first. You can also correct a task later.
2. **Work.** The agent does a task, writes the results into its file, and stops for your comments. You can ask a second agent to review the result.
3. **Finish.** You choose which results to keep. The agent writes them up and tidies the code.

You can start at any point and go back when the question changes. [Workflows](#/05-workflows) has the details.

## Start

You need [Claude Code](https://docs.claude.com/en/docs/claude-code) 2.1 or later, [git](https://git-scm.com), which keeps the history of your files, and [uv](https://docs.astral.sh/uv/), which runs the dashboard. superRA is built and tested on macOS. Linux should mostly work, and Windows is untested.

Type these two lines in a terminal:

```bash
claude plugin marketplace add FuZhiyu/superRA
claude plugin install superRA@superRA
```

Restart Claude Code in a project you already have, and ask:

```text
Use superRA to onboard this project and show me the dashboard.
```

The agent describes the existing work as tasks and records which script makes which result. It changes nothing outside a new `superRA/` folder until you approve. For Codex, see its [setup notes](docs/README.codex.md).

## Read next

Read these two pages for daily use: [the dashboard on one page](#/01-dashboard), then [which results are current](#/02-current-results).

| You want to | Go to |
|---|---|
| Try a complete study from question to write-up | [Quickstart](#/03-quickstart) |
| Look up a button, a mark or an exact rule | [Reference](#/04-reference) |
| See what the agent checks in data work, theory, papers, slides and literature reviews | [Domain skills](#/06-domain-skills) |
| Use your Zotero library, convert PDFs or merge a coauthor's changes | [Utility skills](#/07-utility-skills) |
