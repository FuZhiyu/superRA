"""Render-integrity checker for markdown that targets the superRA dashboard.

The dashboard renders task markdown with markdown-it + markdown-it-texmath
configured `delimiters: 'dollars'` (single source of truth: base.html, the
`md.use(texmath, { engine: katex, delimiters: 'dollars' })` line). Three
classes of authoring mistake render as broken output with no error:

  1. Display `$$ … $$` blocks not blank-line separated from surrounding text.
     A non-blank text line directly above the opening `$$` leaves a paragraph
     open, and the block is swallowed into that paragraph instead of rendering
     as a standalone display block.
  2. TeX-only operator macros (\\diag, \\cov, \\E, …) that KaTeX does not
     define and renders as an error. They must be written \\operatorname{...}.
  3. An inline `$ … $` span split across a hard line break. The inline regex
     matches with `.` and no dotAll flag, so a span cannot close on a later
     line; the whole span renders as raw literal text. Detected as an odd
     number of unescaped inline `$` on a single line (`$$` runs and `\\$`
     currency escapes excluded before counting parity).

This module is stdlib-only and importable. The detection logic lives here and
nowhere else; both the self-diagnose CLI (check_markdown.py) and the PostToolUse
hook call `check()`. It scans line-by-line with regex rather than parsing
markdown, so it is fast on the hook's hot path and carries no dependencies.
"""

from __future__ import annotations

import os
from pathlib import Path
import re
from typing import NamedTuple
from urllib.parse import quote


class Issue(NamedTuple):
    line: int  # 1-based
    rule: str
    message: str


# KaTeX-undefined operator macros. Each must be written as \operatorname{name}.
# Single named set so the list is trivial to extend.
TEX_ONLY_MACROS = (
    "diag",
    "cov",
    "var",
    "corr",
    "Cov",
    "Var",
    "E",
    "plim",
    "argmin",
    "argmax",
    "sgn",
    "tr",
    "rank",
)

# \macro not already followed by an alphabetic char (so \var does not match
# \variance) and not part of \operatorname. word boundary on the tail.
_MACRO_RE = re.compile(
    r"\\(" + "|".join(re.escape(m) for m in TEX_ONLY_MACROS) + r")(?![A-Za-z])"
)

_FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})")
# A standalone display-math fence line: only `$$` (optionally with surrounding
# whitespace), nothing else on the line.
_STANDALONE_DD_RE = re.compile(r"^\s*\$\$\s*$")


def _strip_inline_code(line: str) -> str:
    """Replace inline `code` spans with spaces of equal length so math inside
    documentation backticks is not flagged, while column counts are preserved."""
    out = []
    i = 0
    n = len(line)
    while i < n:
        if line[i] == "`":
            # Count the run of backticks opening the span.
            j = i
            while j < n and line[j] == "`":
                j += 1
            ticks = line[i:j]
            close = line.find(ticks, j)
            if close == -1:
                # Unterminated span: leave the rest as-is.
                out.append(line[i:])
                i = n
            else:
                span_end = close + len(ticks)
                out.append(" " * (span_end - i))
                i = span_end
        else:
            out.append(line[i])
            i += 1
    return "".join(out)


def _inline_dollar_odd(scan: str) -> bool:
    """True if `scan` has an odd number of unescaped inline `$` delimiters.

    `scan` must already have inline `code` spans stripped. `$$` runs are
    consumed as display markers (not inline `$`) and `\\$` escapes as literal
    currency, so only genuine inline `$…$` delimiters count toward parity."""
    i = 0
    n = len(scan)
    count = 0
    while i < n:
        c = scan[i]
        if c == "\\":
            i += 2  # skip the escaped char (\$ currency, \\ literal backslash)
            continue
        if c == "$":
            if i + 1 < n and scan[i + 1] == "$":
                i += 2  # display marker, not an inline delimiter
                continue
            count += 1
        i += 1
    return count % 2 == 1


_FILE_SPAN = re.compile(
    r"`((?:(?:\.{1,2}/)+|[\w@+-][\w.@+-]*/)(?:[\w@+-][\w.@+-]*/)*"
    r"[\w@+-][\w.@+-]*\.[a-zA-Z0-9]{1,10})"
    r"(?:(?:#L|:)([1-9]\d*)(?:-L?([1-9]\d*))?)?`"
)


def _citation_target(path: str, source: Path, root: Path) -> str | None:
    """Resolve one unambiguous project file by metadata alone."""
    bases = (source.parent,) if path.startswith(("./", "../")) else (source.parent, root, root.parent)
    matches = set()
    for base in bases:
        candidate = Path(os.path.normpath(base / path))
        if not candidate.is_relative_to(root.parent):
            continue
        try:
            # Stop at symlinks before inspecting anything outside the project.
            current = root.parent
            for part in candidate.relative_to(root.parent).parts:
                current = current / part
                if current.is_symlink():
                    return None
            if candidate.is_file():
                matches.add(candidate)
        except (OSError, RuntimeError):
            continue
    if len(matches) != 1 or source in matches:
        return None
    return quote(os.path.relpath(matches.pop(), source.parent).replace(os.sep, "/"))


def _file_citations(source: Path, lines: list[str], in_code: list[bool]) -> list[Issue]:
    if source.name != "task.md":
        return []
    source = Path(os.path.abspath(source))
    root = next((p for p in source.parents if p.name in ("superRA", ".plan")), None)
    if root is None or "attachments" in source.relative_to(root).parts:
        return []
    issues = []
    seen = set()
    prose = example = example_block = comment = False
    brackets = 0
    for idx, line in enumerate(lines):
        if in_code[idx] or not line.strip():
            brackets = 0
            example_block = False
            continue
        if comment or "<!--" in line:
            comment = line.rfind("<!--") > line.rfind("-->") or "-->" not in line
            continue
        if line.startswith("## "):
            prose = line[3:].strip() in {"Objective", "Details", "Guidance", "Results"}
        # Dashes directly under text can start another level-two section.
        if idx and lines[idx - 1].strip() and re.fullmatch(r" {0,3}-+\s*", line):
            prose = False
        if line.startswith("#"):
            brackets = 0
            example_block = False
            example = bool(re.search(r"\bexamples?\b", line, re.I))
            continue
        if re.search(r"\bexamples?\b|\be\.g\.", line, re.I):
            example_block = line.rstrip().endswith(":")
            continue
        if (not prose or example or example_block or "``" in line
                or line.startswith(("    ", "\t", ">"))):
            continue
        # Link labels may cross lines. Consume whole code spans so brackets
        # inside code cannot start a label.
        for span in re.finditer(r"(?<!\\)(?:`[^`]*`|\[|\])", line):
            if span[0] == "[":
                brackets += 1
                continue
            if span[0] == "]":
                brackets = max(0, brackets - 1)
                continue
            m = _FILE_SPAN.fullmatch(span[0])
            if brackets or not m:
                continue
            if re.search(r"\b(?:run|execute|invoke|launch|command)\s*:?\s*$", line[:span.start()], re.I):
                continue
            path, start, end = m.groups()
            href = _citation_target(path, source, root)
            if not href:
                continue
            if start:
                href += f"#L{start}" + (f"-L{end}" if end else "")
            if href not in seen:
                issues.append(Issue(idx + 1, "file-citation",
                                    f"For a clickable file citation use [{span[0]}]({href})."))
                seen.add(href)
    return issues


def check(text: str, *, source: Path | None = None) -> list[Issue]:
    """Return render-integrity issues for `text` (a whole markdown document).

    Math checks ignore code. With a task source, also suggest clickable file
    references for standalone inline paths in prose.
    """
    issues: list[Issue] = []
    lines = text.split("\n")

    # First pass: mark which lines are inside a fenced code block.
    in_fence = False
    fence_marker = ""
    in_code = [False] * len(lines)
    for idx, raw in enumerate(lines):
        m = _FENCE_RE.match(raw)
        if m:
            marker = m.group(1)
            if not in_fence:
                in_fence = True
                fence_marker = marker[0]  # ` or ~
                in_code[idx] = True
                continue
            # Closing fence must use the same marker char.
            if marker[0] == fence_marker:
                in_fence = False
                in_code[idx] = True
                continue
        in_code[idx] = in_fence

    def is_blank(i: int) -> bool:
        return 0 <= i < len(lines) and lines[i].strip() == ""

    # Second pass: per-line rules + collect standalone `$$` fence lines.
    dd_fence_lines: list[int] = []
    for idx, raw in enumerate(lines):
        if in_code[idx]:
            continue
        scan = _strip_inline_code(raw)

        for m in _MACRO_RE.finditer(scan):
            name = m.group(1)
            issues.append(
                Issue(
                    line=idx + 1,
                    rule="tex-only-macro",
                    message=(
                        f"\\{name} is undefined in KaTeX and renders as an error; "
                        f"write \\operatorname{{{name}}} instead."
                    ),
                )
            )

        if _inline_dollar_odd(scan):
            issues.append(
                Issue(
                    line=idx + 1,
                    rule="inline-math-line-break",
                    message=(
                        "inline $ span is unclosed on this line; if it "
                        "continues on the next line the whole span renders as "
                        "raw literal text (the inline regex cannot match across "
                        "a newline). Keep each inline $…$ on one line, or escape "
                        "a literal $ as \\$."
                    ),
                )
            )

        if _STANDALONE_DD_RE.match(scan):
            dd_fence_lines.append(idx)

    # display-math-not-separated: a standalone `$$` fence whose adjacent
    # non-fence neighbor (above or below) is a non-blank text line. Pair the
    # fence lines into open/close blocks so we test the outward neighbors.
    flagged: set[int] = set()
    i = 0
    while i + 1 < len(dd_fence_lines):
        open_i = dd_fence_lines[i]
        close_i = dd_fence_lines[i + 1]
        # Line above the opening fence.
        if not is_blank(open_i - 1) and open_i - 1 >= 0:
            flagged.add(open_i)
        # Line below the closing fence.
        if close_i + 1 < len(lines) and not is_blank(close_i + 1):
            flagged.add(close_i)
        i += 2

    for ln in sorted(flagged):
        issues.append(
            Issue(
                line=ln + 1,
                rule="display-math-not-separated",
                message=(
                    "display $$ block touches a text line with no blank line "
                    "between; the block gets swallowed into the paragraph and "
                    "does not render as block math. Put a blank line above and "
                    "below the $$ fence (none inside the block)."
                ),
            )
        )

    # unbalanced-display-math: odd number of standalone `$$` fence lines.
    if len(dd_fence_lines) % 2 == 1:
        issues.append(
            Issue(
                line=dd_fence_lines[-1] + 1,
                rule="unbalanced-display-math",
                message=(
                    "odd number of standalone $$ fence lines; a display block "
                    "is likely unclosed."
                ),
            )
        )

    issues.sort(key=lambda it: (it.line, it.rule))
    if source is not None:
        issues.extend(_file_citations(source, lines, in_code))
    return issues
