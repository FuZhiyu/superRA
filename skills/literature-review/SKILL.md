---
name: literature-review
description: "Find, screen, read, and synthesize academic papers on a question, keeping a record that can be resumed and checked. Use for literature reviews, related-work and survey sections, what is known about a topic, whether an idea has been done, collecting estimates or calibration values across papers, tracing the papers around a key paper, and updating an earlier review. For looking up, reading, or citing one paper, use zotero-paper-reader instead."
user-invocable: true
---

# Literature Review

Zotero holds the papers and what each one says. One review file holds the question, the rules, the search log, and the synthesis.

**Load `zotero-paper-reader`** for every Zotero command. Zotero unavailable: see [§Without Zotero](#without-zotero).

## The Record

**Review file** — the superRA task that owns the review; outside superRA, a Markdown file with the same sections.

- `## Objective`: the question, the inclusion rule, the reading questions, and the Zotero library and collection.
- `## Results`: the synthesis, the comparison table, and the search log.

**Zotero** — one collection per review, in the user's own library unless they name a group.

| Fact | Home |
|---|---|
| Relevance to this review | subcollection `To screen`, `Kept`, or `Dropped` |
| An agent read the full text | tag `read-agent` |
| The researcher read it | the researcher's own tag, default `read`; agents never set or remove it |
| What the paper says for this review, or why it was dropped | one child note per paper and review |

- **Relevance belongs to the review, not the paper:** never mark a paper irrelevant with a tag.
- **`read-agent` does not answer a new review's reading questions.** A paper without a note for this review still needs reading.
- **Researcher preferences win over these defaults:** the review file, a parent task, or project instructions may rename a tag, change the note, or add a screening step.

## Scope

**Agree on the scope with the researcher before searching.** The reading questions are what each paper must answer, and they adapt the review to its purpose:

- **Related work:** the paper's claim, its evidence, and how our work differs.
- **Parameter values:** the estimate, its units and uncertainty, the sample, and the identification.
- **Methods survey:** the assumptions, the data needed, and the known failures.

## Search and Screen

1. **Start from the library:** search its metadata and full text for papers the researcher already has.
2. **Search the web and follow citations** backward and forward from the key papers. Treat a remembered paper as a lead until its own page is found.
3. **Log every search:** date, source, exact query, and papers found and kept. Skip candidates already in the log or in the review's collections.
4. **Screen on title and abstract.**
   - Clearly irrelevant: one line in the log with the DOI and the reason; leave it out of Zotero.
   - Plausible: add it to `To screen`.
5. **Test the inclusion rule on about five papers first.** Show the researcher the borderline calls, then screen the rest.
6. **Decide each paper in `To screen`:** move it to `Kept`, or to `Dropped` with a note giving the reason.

**Stop searching** when new queries and citation links return only papers already screened, or at the limit the researcher set.

## Read

Read the full text of each kept paper, write its note, then tag it `read-agent`.

```html
<h1>Review: REVIEW NAME</h1>
<p>Version read: NBER working paper, March 2019. Read by: agent, 2026-01-15.</p>
<h2>READING QUESTION</h2>
<p>ANSWER. "SHORT QUOTE" (p. 14, Table 3)</p>
```

- **Quote and page for every claim and number.**
- **Separate "found no effect" from "not reported".**
- **Record the version read;** published and working-paper estimates can differ.
- **No full text:** answer from the abstract, write "abstract only" in the note, leave `read-agent` off, and list the paper for the researcher to obtain.

**Many papers:** give parallel agents separate papers. Each writes its own papers' notes and tags; only the main agent edits the review file.

## Synthesize

Write `## Results` from the notes:

- **Answer first,** organized by finding or disagreement, not paper by paper.
- **Comparison table:** one row per kept paper, one column per reading question.
- **Coverage:** which sources, languages, dates, or paywalled papers the search could not reach.
- **Kept and dropped lists,** each paper with its DOI link and drop reasons, copied from Zotero when the review closes.

## Checks

- `[BLOCKING]` Every cited paper was found at its source, and its DOI matches the title, authors, and year.
- `[BLOCKING]` Every claim about a paper traces to a quote and page in its note, and says what the quote says.
- `[BLOCKING]` Every abstract-only paper is labeled where the synthesis uses it.
- `[ADVISORY]` The search log is enough to rerun the search, and the coverage limits are stated.

**Reviewing:** open the PDFs for the claims that carry the conclusion, plus a sample of the rest, and check each quote on its page.

## Without Zotero

Keep one Markdown note per paper, with the same content, in a folder beside the review file. Record `status: to-screen | kept | dropped` and `read-agent: true` in its frontmatter, and collect the papers' BibTeX, downloaded from the publisher or working-paper series, in one `.bib` file.
