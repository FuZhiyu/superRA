---
title: "literature-review"
status: not-started
depends_on:  []
---

## Objective

`literature-review` finds, screens, reads, and synthesizes papers on a question. The papers and what each one says stay in your Zotero library; the question, the search log, and the synthesis stay in a task file. Any later session, or a coauthor, can resume the review, check a claim against its page, or reuse a paper for another review.

## Say what each paper should answer

> "Review the estimates of the price elasticity of demand for US stocks. For each paper I want the estimate, the horizon, the sample, and the identification."

- **The reading questions adapt the review to its purpose.** Ask for the claim and how your work differs in a related-work section, or for values, units, and samples when choosing calibration targets.
- **The agent tests your inclusion rule on about five papers** and shows you the borderline ones before it screens the rest.

## Follow progress in Zotero

Each review gets a Zotero collection with three subcollections: `To screen`, `Kept`, and `Dropped`.

- **You can re-sort papers yourself.** The next session works from wherever you put them.
- **Each paper gets one note per review:** answers to your reading questions with a quote and page, or the reason it was dropped.
- **Two tags record who read a paper.** `read-agent` means an agent read the full text. `read` is yours, and agents never touch it.
- **Papers that are irrelevant from the abstract stay out of your library.** The search log lists them so they are not proposed again.

## Set your own preferences

Write them in the review's task, or in a parent task or your project instructions to cover several reviews: "tag papers I have read `done`", "add a one-line summary to every note", "only published papers".

Set up Zotero access first: [zotero-paper-reader](#/07-utility-skills/07-zotero-paper-reader). Without Zotero, the notes go to Markdown files in the review task's `attachments/` folder. Full protocol: [literature-review](skills/literature-review/SKILL.md).
