---
name: zotero-paper-reader
description: "Use Zotero to find, read, save, organize, cite, or export academic papers. Use for paper lookup, library searches, adding papers by DOI or BibTeX, collections, tags, notes, attachments, and draft citation work."
user-invocable: true
---

# Zotero Paper Reader

Find, read, save, and cite papers in a Zotero library via pyzotero. Defaults to the Zotero Desktop local API; falls back to the Zotero Web API when local Zotero is unavailable.

## Access Model

**Run the bundled tool** with `uv run --script <skill-dir>/scripts/zotero_tool.py`, where `<skill-dir>` is the directory containing this `SKILL.md` — substitute the real path. It detects the access mode automatically.

Load [`references/access-modes.md`](references/access-modes.md) for fallback rules, credential setup, or access-mode troubleshooting.

## Paper-Reading Workflow

Load [`references/paper-reading.md`](references/paper-reading.md) for exact invocations, JSON field names, disambiguation logic, parent-item hydration on full-text hits, and troubleshooting.

1. Search: `zotero_tool.py search "query"` — plain metadata search; `--fulltext` for indexed content (local or web).
2. Identify top-level item: inspect `data.itemType` on each hit; attachment hits from `--fulltext` need parent hydration via `data.parentItem`.
3. Choose: present concise metadata when multiple top-level papers match; ask the user only if the intended paper cannot be inferred.
4. Get PDF attachment key: `zotero_tool.py children ITEM_KEY` → find child with `data.contentType == "application/pdf"`.
5. Get PDF path: `zotero_tool.py pdf ATTACHMENT_KEY` → emits `{"source": ..., "path": ...}`.
6. Read the PDF directly, in page ranges: abstract and introduction first, then targeted sections. A scan or garbled layout: convert it per [`references/paper-reading.md`](references/paper-reading.md#step-6-read-the-pdf).

## Library Query Commands

| Goal | Command |
|---|---|
| List libraries (user + groups) | `libraries` |
| Metadata search (title/creator/year) | `search "query"` |
| Full-text search (indexed content; local or web) | `search "query" --fulltext` |
| Single item | `item ITEM_KEY` |
| Child items / attachments | `children ITEM_KEY` |
| Attachment full-text retrieval (one attachment) | `fulltext ATTACHMENT_KEY` |
| PDF path or download | `pdf ATTACHMENT_KEY` |
| All collections | `collections` |
| All tags | `tags` |
| DOI-to-key index | `doiindex` |
| BibTeX export + master-`.bib` sync | `bibtex --item-key KEY` (or `--query "text"` / `--doi DOI`) |
| Insert a citation into a draft + sync `.bib` | `cite --item-key KEY --tex FILE --bib PATH` (or `--markdown FILE`) |
| Render formatted references | `bibliography --item-key KEY` (default APA) |
| Health / access check | `health` |

All commands emit JSON. Add `--help` to any subcommand for parameter details.

**Targeting a library.** Commands default to the user's own library ("My Library"). For a group library, run `libraries` first to get the group ids, then pass `--library <group-id>` (or `--library group:<id>`) — e.g. `search "your query" --library <group-id>`. Works on `search`, `item`, `children`, `collections`, `tags`, `fulltext`, `doiindex`, `pdf`, `bibtex`, `cite`, and `bibliography`.

## Saving and Organizing

| Goal | Command |
|---|---|
| Papers in a collection, compactly | `list --collection "Review/Kept" [--recursive] [--tag T] [--without-tag T]` |
| Search paper text within a collection | `grep "regex" --collection "Review" --recursive` |
| Create collections | `create-collection "Review/Kept"` |
| Add papers | `add DOI ARXIV_ID ISBN --collection C --tag T --pdf` |
| Add a paper without an identifier | `add --bibtex FILE --collection C` |
| Attach a file or PDF | `attach ITEM_KEY --file F` (or `--url U`, `--open-access`) |
| Change tags | `tag ITEM_KEY... --add T --remove T` |
| Change collections | `move ITEM_KEY... --from C --to C` |
| Read notes | `notes ITEM_KEY...` |
| Create a note | `note ITEM_KEY --html FILE` |
| Replace a note | `note ITEM_KEY --html FILE --replace NOTE_KEY --version N` |
| Follow citations | `citations DOI`, `references DOI` (Semantic Scholar) |

- **First write:** tell the user to choose "Always Allow" in the Zotero dialog, then run `authorize`.
- **Let `add` fetch the metadata.** No identifier: download the BibTeX that the publisher or working-paper series provides. Check that the returned title, authors, and year are the paper you meant.
- **`add` returns `exists`:** the library copy was reused and filed. **`possible_duplicate`:** nothing was saved; compare the listed matches, then `move` the existing item or repeat with `--allow-duplicate`.
- **Leave the user's own tags, notes, and collections as they are** unless asked to change them.
- **Deleting is the user's job:** say what to delete.

## Citations & BibTeX

`bibtex`, `cite`, and `bibliography` generate citations from selected library items. Citekeys come from the researcher's **Better BibTeX (BBT)** by default, falling back to Zotero's built-in translator — with a key-mismatch warning — when BBT is unreachable. All three share the `--item-key` / `--query` / `--doi` selection flags, `--library` targeting, and the dedup-append `.bib` sync.

Load [`references/bibtex-citations.md`](references/bibtex-citations.md) for command examples, the full flag list (`--bib` / `--tex` / `--markdown` / `--marker` / `--style`), the BBT-vs-built-in key model and fallback semantics, JSON fields, and troubleshooting.

## Configuration

Web API credentials come from environment variables, else `Notes/.env`; they are never printed to the agent transcript. Web API mode needs `ZOTERO_LIBRARY_ID`, `ZOTERO_LIBRARY_TYPE` (default `user`), `ZOTERO_API_KEY`. Local reads need none; local writes use the key that `authorize` stores. Details in [`references/access-modes.md`](references/access-modes.md).

## Resources

- [`scripts/zotero_tool.py`](scripts/zotero_tool.py) — unified pyzotero command surface (pyzotero pinned via PEP 723 inline metadata)
- References — [`paper-reading.md`](references/paper-reading.md), [`access-modes.md`](references/access-modes.md), [`bibtex-citations.md`](references/bibtex-citations.md); load conditions in the sections above
