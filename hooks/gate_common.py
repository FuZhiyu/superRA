"""PreToolUse payloads, responses and task edit reconstruction."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path


def tool_call(data: dict) -> tuple[str, dict, Path]:
    tool_input = data.get("tool_input") or {}
    if not isinstance(tool_input, dict):
        raise ValueError("Expected tool_input object")
    name = data.get("tool_name") or data.get("tool", "")
    return name, tool_input, Path(data.get("cwd") or os.getcwd())


def empty() -> None:
    print("{}")


def deny(reason: str) -> None:
    print(
        json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": reason,
                }
            },
            separators=(",", ":"),
        )
    )


def ensure_scripts_on_path() -> None:
    scripts = str(Path(__file__).resolve().parents[1] / "skills" / "task-tree" / "scripts")
    if scripts not in sys.path:
        sys.path.insert(0, scripts)


def resolve(raw: str, cwd: Path) -> Path:
    path = Path(raw.strip().strip("'\""))
    return path if path.is_absolute() else cwd / path


def is_task_md(path: Path) -> bool:
    if path.name != "task.md":
        return False
    return any(
        part == "superRA" or part == ".plan" or part.startswith(".plan.")
        for part in path.parts
    )


def _edit_result(path: Path, tool_input: dict) -> str | None:
    try:
        current = path.read_text(encoding="utf-8")
    except OSError:
        return None
    old = tool_input.get("old_string")
    new = tool_input.get("new_string")
    if not isinstance(old, str) or not isinstance(new, str) or old not in current:
        return None
    if tool_input.get("replace_all"):
        return current.replace(old, new)
    return current.replace(old, new, 1)


def proposed_write(tool_name: str, tool_input: dict, cwd: Path) -> tuple[Path, str] | None:
    """Reconstruct a task.md Edit or Write."""
    raw = tool_input.get("file_path")
    if not isinstance(raw, str) or not raw:
        return None
    path = resolve(raw, cwd)
    if not is_task_md(path):
        return None
    result = _edit_result(path, tool_input) if tool_name == "Edit" else tool_input.get("content")
    return (path, result) if isinstance(result, str) else None


def disk_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def task_patches(command: str, cwd: Path, *, include_moves: bool):
    """Yield task patches with their source, destination and best-effort result."""
    ensure_scripts_on_path()
    from _apply_patch import apply_to_text, parse_patch

    for patch in parse_patch(command):
        if patch.kind == "delete" or (patch.move_to and not include_moves):
            continue
        source = resolve(patch.path, cwd)
        target = resolve(patch.target_path, cwd)
        if is_task_md(source) or is_task_md(target):
            yield patch, source, target, apply_to_text(patch, disk_text(source))
