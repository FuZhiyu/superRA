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
  e.g. [the domain skills](#/05-domain-skills); a nested page uses its full directory
  path, e.g. #/05-domain-skills/01-econ-data-analysis. The export's nav already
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

**superRA turns AI agents into research assistants whose work you can see, steer and reproduce.** You and the agent plan, carry out and finish the work together. The project lives in files that both of you read and edit, and a live dashboard lets you follow the work and step in at any point. superRA runs on Claude Code and Codex.

[Explore an example project →](showcase-analysis-tree.html)

![The dashboard on an asset-pricing study, just after an edit to the analysis script. On the left, the graph of its scripts, with one step marked stale and those after it marked affected. On the right, the analysis task with its goal and its buttons.](02-dashboard/attachments/workspace.webp)

## Why superRA?

**superRA is designed to keep you in the loop.** Research is exploratory, can rarely be tested in advance, and is judged by people. Frameworks such as [Superpowers](https://github.com/obra/superpowers) target software, where unit tests verify the work and the goal is to take the human out of the loop. In research, the sample, the specification and the reading of a result remain your decisions, and you answer for them.

**Agents make it hard to stay in the loop.** Their work lives in the chat. The reasoning vanishes when the session ends, the stage of the project is invisible, and nothing logs which script and inputs produced each result. They write more code than anyone reviews. They can drop half the sample before a regression and report that everything looks good.

**superRA puts the project where you and the agent both see it.** Every goal, decision, result and review is a file in the project. The dashboard is built for you to act on them: read the plan and shape it, comment on any paragraph, see which tables an edit has made stale, and approve what you have checked.

## What you get

- **[An agent that works with you.](#/04-workflows)** It asks you about decisions that the project does not settle, works on the task file with you, and pauses for feedback. You choose which results a second agent reviews and which ones you keep. It runs on its own when you ask for that.
- **[A dashboard for the whole project.](#/02-dashboard)** It shows every task with its goal, results, status and dependencies. A comment that you pin to a paragraph reaches the agent with your next message. A new session or a coauthor resumes from the same files, and one exported HTML file shares them.
- **[Results that you can trace and rebuild.](#/03-reproduction)** superRA records which script read which data to make each table and figure, in Stata, R, Python, Julia or any other language. After an edit, you see which results are stale, meaning that they may no longer match the code and data. You then rebuild them, or accept them with a reason.
- **[Data and exhibits that you can look into.](#/02-dashboard)** Preview data sets, tables, PDFs and figures beside the script that made them, and ask for interactive exhibits when a fixed figure is not enough.
- **[Discipline as the work goes.](#/05-domain-skills)** Domain skills for data analysis, theory, writing, slides and literature reviews tell the agent what to check, so that a merge that duplicates rows is caught at the step that caused it.
- **[Tools for the daily work.](#/06-utility-skills)** They find, read, save and cite papers in Zotero, convert PDFs to Markdown, merge branches by intent, and keep data in sync across worktrees.

## How it works

<div style="margin:1.4em auto;max-width:560px;">
<svg viewBox="0 0 560 324" style="width:100%;height:auto;font-family:var(--font-text);" role="img" aria-label="PLAN, IMPLEMENT, and INTEGRATE phase boxes in a vertical flow down to a finished state, with two dashed 'plan change' edges looping back from IMPLEMENT and INTEGRATE into PLAN.">
  <defs>
    <marker id="ra-loop" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0,0 L10,5 L0,10 Z" fill="var(--accent)"/></marker>
    <marker id="ra-down" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0,0 L10,5 L0,10 Z" fill="var(--text-mute)"/></marker>
  </defs>

  <path d="M 170 122 C 118 122, 114 46, 168 46" fill="none" stroke="var(--accent)" stroke-width="1.5" stroke-dasharray="5 4" marker-end="url(#ra-loop)"/>
  <path d="M 170 214 C 72 214, 72 34, 168 34" fill="none" stroke="var(--accent)" stroke-width="1.5" stroke-dasharray="5 4" marker-end="url(#ra-loop)"/>

  <line x1="356" y1="70" x2="356" y2="94" stroke="var(--text-mute)" stroke-width="1.5" marker-end="url(#ra-down)"/>
  <line x1="356" y1="162" x2="356" y2="186" stroke="var(--text-mute)" stroke-width="1.5" marker-end="url(#ra-down)"/>
  <line x1="356" y1="254" x2="356" y2="278" stroke="var(--text-mute)" stroke-width="1.5" marker-end="url(#ra-down)"/>

  <g>
    <rect x="170" y="6" width="372" height="62" rx="6" fill="var(--bg-card)" stroke="var(--border)"/>
    <rect x="171" y="14" width="3" height="46" rx="1.5" fill="var(--accent)"/>
    <text x="188" y="29" style="font-family:var(--font-display);font-size:17px;font-weight:700;letter-spacing:.02em;fill:var(--accent);">PLAN</text>
    <text x="188" y="47" style="font-size:13px;fill:var(--text-mid);">scope &middot; task decomposition</text>
    <text x="188" y="62" style="font-size:13px;fill:var(--text-mid);"><tspan style="font-family:var(--font-mono);font-size:11.5px;">superRA/</tspan> task tree</text>
  </g>

  <g>
    <rect x="170" y="98" width="372" height="62" rx="6" fill="var(--bg-card)" stroke="var(--border)"/>
    <rect x="171" y="106" width="3" height="46" rx="1.5" fill="var(--accent)"/>
    <text x="188" y="121" style="font-family:var(--font-display);font-size:16px;font-weight:700;letter-spacing:.02em;fill:var(--accent);">IMPLEMENT<tspan style="font-family:var(--font-text);font-size:11px;font-weight:400;fill:var(--text-mute);"> (per task)</tspan></text>
    <text x="188" y="139" style="font-size:13px;fill:var(--text-mid);">execute with you &middot; self-review</text>
    <text x="188" y="154" style="font-size:13px;fill:var(--text-mid);">independent review where it earns its cost</text>
  </g>

  <g>
    <rect x="170" y="190" width="372" height="62" rx="6" fill="var(--bg-card)" stroke="var(--border)"/>
    <rect x="171" y="198" width="3" height="46" rx="1.5" fill="var(--accent)"/>
    <text x="188" y="213" style="font-family:var(--font-display);font-size:16px;font-weight:700;letter-spacing:.02em;fill:var(--accent);">INTEGRATE</text>
    <text x="188" y="231" style="font-size:13px;fill:var(--text-mid);">Choose results &middot; Sync &middot; Mature record</text>
    <text x="188" y="246" style="font-size:13px;fill:var(--text-mid);">Review refactoring &middot; Execute &middot; Finish</text>
  </g>

  <rect x="298" y="282" width="116" height="36" rx="18" fill="var(--st-ok)" stroke="var(--st-ok-t)"/>
  <text x="356" y="305" text-anchor="middle" style="font-family:var(--font-display);font-size:14px;font-weight:600;fill:var(--st-ok-t);">finished</text>

  <rect x="88" y="75" width="60" height="15" fill="var(--bg)"/>
  <text x="118" y="86" text-anchor="middle" style="font-size:10.5px;font-style:italic;fill:var(--accent);">plan change</text>
  <rect x="44" y="118" width="60" height="15" fill="var(--bg)"/>
  <text x="74" y="129" text-anchor="middle" style="font-size:10.5px;font-style:italic;fill:var(--accent);">plan change</text>
</svg>
</div>

*Each box is a phase. The dashed lines show that a change of plan leads back to planning from any point.*

- **[Plan.](#/04-workflows/01-plan)** You describe the question. The agent asks about the open decisions, each with a recommended answer, and splits the work into tasks that you can read and change at any time.
- **[Implement.](#/04-workflows/02-implement)** The agent does each task with you, writes the results into the task's file, and asks whether you want an independent review.
- **[Integrate.](#/04-workflows/03-integrate)** You choose which results to keep and how to protect them. The agent merges the work into your project and writes the lasting record. It tidies the code once you have approved how.

Research is rarely this linear. Each phase also runs alone, and a surprise in the results or a referee's question leads back to planning, where only the tasks it touches are reopened.

## Get started

You need git and [uv](https://docs.astral.sh/uv/). superRA is built and tested on macOS. Linux should mostly work; Windows is untested.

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

In Codex, then run `/hooks` and trust the superRA hooks ([more on Codex](docs/README.codex.md)).

**Start a new session and follow the [Quickstart](#/01-quickstart).** It begins with a project that you already have, or with a new question, and shows you the dashboard along the way.
