---
title: "literature-review"
status: not-started
depends_on:  []
---

## Objective

`literature-review` finds, screens, reads and synthesizes papers on a question. The review task holds the question, search log and synthesis. Zotero holds the papers and the evidence for each claim, so you or a coauthor can resume the review and check a finding against its source.

## Say what each paper should answer

> "Review the estimates of the price elasticity of demand for US stocks. For each paper I want the estimate, the horizon, the sample and the identification."

- **Choose reading questions that fit your purpose.** For related work, ask what each paper claims and how your work differs. For calibration, ask for values, units and samples.
- **The agent tests your inclusion rule on about five papers** and shows you the borderline cases before it screens the rest.

## Follow progress in Zotero

Each review gets a Zotero collection with three subcollections called `To screen`, `Kept` and `Dropped`.

- **You can move papers between subcollections.** The next session starts from where you put them.
- **Each paper gets one note per review.** The agent backs each answer with a quote and page number. For a dropped paper, the note gives the reason.
- **Two tags record who read a paper.** `read-agent` means an agent read the full text. `read` is yours, and agents never touch it.
- **Papers ruled out by title or abstract stay out of your library.** The search log lists them so the agent can skip them next time.

## Set your own preferences

Write preferences in the review task. To apply them across reviews, put them in a parent task or your project instructions.

> "I tag papers I have read `done`. Include only published papers and start each note with a one-line summary."

See [zotero-paper-reader](#/06-utility-skills/07-zotero-paper-reader) to set up Zotero access. Without Zotero, the agent saves Markdown notes in the review task's `attachments/` folder. The [literature-review skill](skills/literature-review/SKILL.md) gives the full procedure.
