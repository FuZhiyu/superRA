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
- Folds: a case that most readers will not meet can start folded. Put it under a `### `
  heading with the fold hint from skills/communicate/references/markdown.md. What every
  reader needs stays in view; `## ` sections never fold.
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

superRA helps you do empirical and theoretical research with an AI agent, a program such as Claude Code or Codex that reads your files, writes code and runs it.

- **It keeps the project in files instead of the chat.** The goal, method and findings of each piece of work are saved beside your code. A new session, a coauthor, or you next month can pick up from there.
- **It knows which tables and figures are out of date.** It records which script and data produced each result. When one of them changes, the results that depend on it are marked.

You see both on the **dashboard**, a page in your browser.

![Part of the graph: the step that runs 02_analysis.py is marked stale, and arrows lead to a step and a check that are marked affected.](01-dashboard/attachments/graph-after-edit.webp)

*Part of an example study after one line of `02_analysis.py` was edited. The step that runs this script is **stale**; the step and the check that use its results are **affected**. The dashboard marks them but runs nothing by itself.*

[Open the example study →](showcase-analysis-tree.html)

## Use your own Stata, R, Python and Julia scripts

superRA runs them with the programs already on your computer.

**To add [a script you already have](#/04-reference/03-add-a-script), ask the agent to put it on the graph.** The agent records its input files, its output files and the command that runs it. The script first reads **never run**. Build it once, or, if you trust the outputs you already have, ask the agent to accept them.

## How a project proceeds

1. **Plan.** You describe the question. The agent splits the work into tasks, shows them to you, and starts on them. Tell it to wait if you want to correct them first.
2. **Work.** The agent does a task, writes the results into its file, and stops for your comments. You can ask a second agent to review the result.
3. **Finish.** You choose which results to keep. The agent writes them up and tidies the code.

You can [go back](#/05-workflows) to any of these when the question changes.

## Start

You need [Claude Code](https://docs.claude.com/en/docs/claude-code) 2.1 or later, [git](https://git-scm.com), which keeps the history of your files, and [uv](https://docs.astral.sh/uv/), which runs the dashboard. superRA is tested on macOS. Linux should mostly work; Windows is untested.

Type this in a terminal:

```bash
claude plugin marketplace add FuZhiyu/superRA
claude plugin install superRA@superRA
```

Restart Claude Code in a project you already have, and ask:

```text
Set up superRA for this project and show me the dashboard.
```

The agent describes the existing work as tasks and records which script makes which result. It changes nothing outside a new `superRA/` folder until you approve. For Codex, see its [setup notes](docs/README.codex.md).

## Read next

For daily use, read [the dashboard on one page](#/01-dashboard), then [which results are current](#/02-current-results). The [Quickstart](#/03-quickstart) takes you through a complete study. Buttons, marks and exact rules are in the [reference](#/04-reference).
