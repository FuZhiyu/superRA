"""One bounded YAML dialect and precedence rule for user and project settings."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

CONFIG_FILENAME = "config.yaml"


class YamlSubsetError(ValueError):
    """Text outside the YAML subset the reproduction contract pins."""

    def __init__(self, message: str, line: int | None = None):
        self.line = line
        self.message = message
        super().__init__(f"line {line}: {message}" if line else message)


# Rejected value openers, mapped to the construct they start. Pinning them by
# first character is what keeps the subset bounded: anything a reader would have
# to guess at is refused rather than half-parsed.
_REJECTED_OPENERS = {
    "&": "anchors",
    "*": "aliases",
    "!": "tags",
    "|": "literal block scalars",
    ">": "folded block scalars",
    "{": "inline mappings",
    "}": "inline mappings",
    "?": "explicit keys",
    "%": "directives",
    "`": "reserved indicators",
    "@": "reserved indicators",
}

# Implicit scalar typing, matching PyYAML's YAML 1.1 resolvers so the two
# parsers agree on every value, not just on strings. Sexagesimals are the one
# resolver left out — they are unreachable from path, command, and param text.
_NULL_RE = re.compile(r"^(?:~|null|Null|NULL)$")
_BOOL_TRUE = {"yes", "Yes", "YES", "true", "True", "TRUE", "on", "On", "ON"}
_BOOL_FALSE = {"no", "No", "NO", "false", "False", "FALSE", "off", "Off", "OFF"}
_INT_RE = re.compile(
    r"^[-+]?(?:0b[01_]+|0x[0-9a-fA-F_]+|0[0-7_]+|0|[1-9][0-9_]*)$"
)
_FLOAT_RE = re.compile(
    r"^(?:[-+]?(?:[0-9][0-9_]*)\.[0-9_]*(?:[eE][-+][0-9]+)?"
    r"|[-+]?\.[0-9_]+(?:[eE][-+][0-9]+)?"
    r"|[-+]?\.(?:inf|Inf|INF)"
    r"|\.(?:nan|NaN|NAN))$"
)


def _resolve_plain(raw: str) -> Any:
    """Type a plain (unquoted) scalar the way PyYAML's implicit resolvers do."""
    if _NULL_RE.match(raw):
        return None
    if raw in _BOOL_TRUE:
        return True
    if raw in _BOOL_FALSE:
        return False
    if _INT_RE.match(raw):
        body = raw.replace("_", "")
        sign, digits = (body[0], body[1:]) if body[0] in "+-" else ("+", body)
        if digits.startswith(("0b", "0B")):
            value = int(digits[2:], 2)
        elif digits.startswith(("0x", "0X")):
            value = int(digits[2:], 16)
        elif len(digits) > 1 and digits.startswith("0"):
            value = int(digits, 8)
        else:
            value = int(digits)
        return -value if sign == "-" else value
    if _FLOAT_RE.match(raw):
        body = raw.replace("_", "")
        lowered = body.lower().lstrip("+-")
        if lowered == ".inf":
            return float("-inf") if body.startswith("-") else float("inf")
        if lowered == ".nan":
            return float("nan")
        return float(body)
    return raw


def _unescape_double(inner: str, line: int) -> str:
    escapes = {"n": "\n", "t": "\t", "r": "\r", '"': '"', "\\": "\\", "/": "/", "0": "\0"}
    out: list[str] = []
    i = 0
    while i < len(inner):
        ch = inner[i]
        if ch != "\\":
            out.append(ch)
            i += 1
            continue
        if i + 1 >= len(inner):
            raise YamlSubsetError("dangling backslash in a double-quoted scalar", line)
        nxt = inner[i + 1]
        if nxt not in escapes:
            raise YamlSubsetError(
                f"unsupported escape '\\{nxt}' in a double-quoted scalar", line
            )
        out.append(escapes[nxt])
        i += 2
    return "".join(out)


def _strip_comment(raw: str, line: int) -> str:
    """Drop a trailing ``#`` comment, honouring quoted spans."""
    quote: str | None = None
    for i, ch in enumerate(raw):
        if quote is not None:
            if ch == "\\" and quote == '"':
                continue
            if ch == quote:
                quote = None
        elif ch in "\"'":
            quote = ch
        elif ch == "#" and (i == 0 or raw[i - 1] in " \t"):
            return raw[:i]
    if quote is not None:
        raise YamlSubsetError("unterminated quoted scalar", line)
    return raw


def _split_outside_quotes(text: str, sep: str, line: int) -> list[str]:
    parts: list[str] = []
    buf: list[str] = []
    quote: str | None = None
    for ch in text:
        if quote is not None:
            buf.append(ch)
            if ch == quote:
                quote = None
            continue
        if ch in "\"'":
            quote = ch
            buf.append(ch)
        elif ch == sep:
            parts.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    if quote is not None:
        raise YamlSubsetError("unterminated quoted scalar", line)
    parts.append("".join(buf))
    return parts


def _quoted_end(raw: str, quote: str) -> int:
    """Index just past the closing quote of a quoted scalar, or -1."""
    i = 1
    while i < len(raw):
        ch = raw[i]
        if quote == '"' and ch == "\\":
            i += 2
            continue
        if ch == quote:
            if quote == "'" and i + 1 < len(raw) and raw[i + 1] == "'":
                i += 2
                continue
            return i + 1
        i += 1
    return -1


def _parse_scalar(raw: str, line: int, *, flow: bool = False) -> Any:
    raw = raw.strip()
    if not raw:
        return None
    head = raw[0]
    if head in _REJECTED_OPENERS:
        raise YamlSubsetError(
            f"{_REJECTED_OPENERS[head]} are outside the reproduction YAML subset", line
        )
    if head in "\"'":
        end = _quoted_end(raw, head)
        if end < 0:
            raise YamlSubsetError("unterminated quoted scalar", line)
        if raw[end:].strip():
            raise YamlSubsetError("trailing content after a quoted scalar", line)
        inner = raw[1:end - 1]
        return _unescape_double(inner, line) if head == '"' else inner.replace("''", "'")
    if head == "[":
        if flow:
            raise YamlSubsetError("nested inline lists are outside the subset", line)
        if not raw.endswith("]"):
            raise YamlSubsetError("unterminated inline list", line)
        inner = raw[1:-1].strip()
        if not inner:
            return []
        return [
            _parse_scalar(item, line, flow=True)
            for item in _split_outside_quotes(inner, ",", line)
        ]
    # An unquoted item of an inline list is a flow scalar, where YAML reserves
    # the flow indicators. A ``${VAR}`` path needs quotes here — PyYAML rejects
    # it otherwise, and the two parsers must agree on every accepted text.
    if flow and any(ch in raw for ch in "{}[],"):
        raise YamlSubsetError(
            f"inline-list item {raw!r} contains a flow indicator; quote it "
            f'(e.g. "{raw}") or use a block list',
            line,
        )
    return _resolve_plain(raw)


@dataclass(frozen=True)
class _Line:
    number: int
    indent: int
    text: str


def _tokenize(text: str) -> list[_Line]:
    lines: list[_Line] = []
    for number, raw in enumerate(text.replace("\r\n", "\n").replace("\r", "\n").split("\n"), 1):
        stripped = _strip_comment(raw, number).rstrip()
        if not stripped.strip():
            continue
        indent = len(stripped) - len(stripped.lstrip(" "))
        if stripped.lstrip(" ").startswith("\t"):
            raise YamlSubsetError("tabs may not indent a line", number)
        lines.append(_Line(number, indent, stripped.strip()))
    return lines


def _is_list_item(text: str) -> bool:
    return text == "-" or text.startswith("- ")


def _split_key(text: str, line: int) -> tuple[str, str] | None:
    """Split ``key: value`` at the first structural colon, or return None."""
    quote: str | None = None
    for i, ch in enumerate(text):
        if quote is not None:
            if ch == quote:
                quote = None
            continue
        if ch in "\"'":
            quote = ch
        elif ch == ":" and (i + 1 == len(text) or text[i + 1] in " \t"):
            key_raw = text[:i].strip()
            if not key_raw:
                raise YamlSubsetError("mapping key is empty", line)
            key = _parse_scalar(key_raw, line)
            if not isinstance(key, str):
                key = key_raw
            return key, text[i + 1:].strip()
    return None


def _parse_block(lines: list[_Line], start: int, indent: int) -> tuple[Any, int]:
    if _is_list_item(lines[start].text):
        return _parse_list(lines, start, indent)
    return _parse_mapping(lines, start, indent)


def _parse_mapping(lines: list[_Line], start: int, indent: int) -> tuple[dict, int]:
    result: dict = {}
    i = start
    while i < len(lines) and lines[i].indent >= indent:
        line = lines[i]
        if line.indent > indent:
            raise YamlSubsetError("unexpected indentation", line.number)
        split = _split_key(line.text, line.number)
        if split is None:
            raise YamlSubsetError(
                f"expected 'key: value', found {line.text!r}", line.number
            )
        key, value_text = split
        if key in result:
            raise YamlSubsetError(f"duplicate mapping key {key!r}", line.number)
        if value_text:
            result[key] = _parse_scalar(value_text, line.number)
            i += 1
            continue
        nxt = lines[i + 1] if i + 1 < len(lines) else None
        if nxt is not None and nxt.indent > indent:
            result[key], i = _parse_block(lines, i + 1, nxt.indent)
        elif nxt is not None and nxt.indent == indent and _is_list_item(nxt.text):
            # A block list may sit at its key's own indent.
            result[key], i = _parse_list(lines, i + 1, indent)
        else:
            result[key] = None
            i += 1
    return result, i


def _parse_list(lines: list[_Line], start: int, indent: int) -> tuple[list, int]:
    result: list = []
    i = start
    while i < len(lines) and lines[i].indent == indent:
        line = lines[i]
        if not _is_list_item(line.text):
            break
        body = line.text[1:].strip()
        i += 1
        if not body:
            if i < len(lines) and lines[i].indent > indent:
                item, i = _parse_block(lines, i, lines[i].indent)
                result.append(item)
            else:
                result.append(None)
            continue
        if _split_key(body, line.number) is None:
            result.append(_parse_scalar(body, line.number))
            continue
        # ``- key: value`` opens a mapping whose continuation lines sit at the
        # column the key starts in.
        item_indent = indent + (len(line.text) - len(line.text[1:].lstrip()))
        virtual = [_Line(line.number, item_indent, body)]
        while i < len(lines) and lines[i].indent >= item_indent:
            virtual.append(lines[i])
            i += 1
        item, consumed = _parse_mapping(virtual, 0, item_indent)
        if consumed < len(virtual):
            raise YamlSubsetError("unexpected indentation", virtual[consumed].number)
        result.append(item)
    if i < len(lines) and lines[i].indent > indent:
        raise YamlSubsetError("unexpected indentation", lines[i].number)
    return result, i


def parse_yaml_subset(text: str) -> Any:
    """Parse the bounded YAML subset the reproduction contract pins.

    Accepts block mappings, block lists, inline lists of scalars, plain and
    quoted scalars, and comments. Raises ``YamlSubsetError`` on anchors, tags,
    multi-line scalars, inline mappings, and malformed structure. Scalar typing
    follows PyYAML, so a file this parser accepts reads identically under
    ``yaml.safe_load``.
    """
    lines = _tokenize(text)
    if not lines:
        return None
    base = lines[0].indent
    if any(line.indent < base for line in lines):
        raise YamlSubsetError("inconsistent top-level indentation", lines[0].number)
    value, consumed = _parse_block(lines, 0, base)
    if consumed < len(lines):
        raise YamlSubsetError("unexpected content", lines[consumed].number)
    return value


def user_config_path() -> Path:
    return Path.home() / ".config" / "superra" / CONFIG_FILENAME


def config_paths(plan_root: Path) -> tuple[Path, Path]:
    return user_config_path(), plan_root / CONFIG_FILENAME


def _merge(defaults: dict, overrides: dict, path: tuple[str, ...]) -> dict:
    # Project entries come first because normalization uses first matching glob.
    merged = {**overrides}
    for key, value in defaults.items():
        if key not in overrides:
            merged[key] = value
        elif isinstance(value, dict) and isinstance(overrides[key], dict):
            # A variable source (env or shell) is a single choice.
            if path != ("reproduction", "vars"):
                merged[key] = _merge(value, overrides[key], (*path, key))
    return merged


@dataclass
class Section:
    values: dict = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    user_keys: set[tuple[str, str | None]] = field(default_factory=set)

    def error(self, key: str, message: str, name: str | None = None) -> str:
        # Scope filtering in _repro recognizes the config.yaml prefix.
        level = "user" if (key, name) in self.user_keys else "project"
        return f"{CONFIG_FILENAME}: {message} ({level} settings)"


def read_section(plan_root: Path, section: str, keys: tuple[str, ...],
                 retired: tuple[str, ...] = ()) -> Section:
    """Read both layers without evaluating settings from unrelated sections."""
    result = Section()
    for level, path in zip(("user", "project"), config_paths(plan_root)):
        try:
            document = parse_yaml_subset(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            continue
        except (OSError, ValueError, RecursionError) as exc:
            # The launcher must not echo malformed lines or unrelated values.
            detail = "" if section == "dashboard" else f": {exc}"
            result.errors.append(f"{CONFIG_FILENAME}: {level} settings could not be read{detail}")
            continue
        if document is None:
            continue
        if not isinstance(document, dict):
            result.errors.append(f"{CONFIG_FILENAME}: {level} settings must be a mapping of concern keys")
            continue
        if section not in document:
            continue
        values = document[section]
        if values is None and section == "reproduction":
            continue
        if not isinstance(values, dict):
            result.errors.append(f"{CONFIG_FILENAME}: '{section}' must be a mapping ({level} settings)")
            continue
        for key, value in values.items():
            if key not in keys + retired:
                detail = "" if section == "dashboard" else f" {key!r}"
                result.errors.append(f"{CONFIG_FILENAME}: unknown '{section}' key{detail}; "
                                     f"expected one of {list(keys)} ({level} settings)")
            entries = {(key, None)}
            if isinstance(value, dict):
                entries.update((key, name) for name in value)
            if level == "user":
                result.user_keys.update(entries)
            else:
                result.user_keys.difference_update(entries)
        result.values = _merge(result.values, values, (section,))
    return result


def dashboard_mode(plan_root: Path) -> str:
    section = read_section(plan_root, "dashboard", ("tailscale",))
    if section.errors:
        raise ValueError(section.errors[0])
    value = section.values.get("tailscale", "auto")
    if value is False:  # YAML 1.1 reads an unquoted off as false.
        return "off"
    if value not in ("auto", "off"):
        raise ValueError(section.error("tailscale", "dashboard.tailscale must be auto or off"))
    return value
