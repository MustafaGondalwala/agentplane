"""``agentplane skill list|show`` — read the team skills shipped in the package.

Read-only: no project, no database, nothing copied into the project. The skill files
are read from the installed package, so they work in every runtime that has agentplane.
"""

from __future__ import annotations

import argparse
from importlib import resources
from typing import Any

__all__ = ["SKILL_NAMES", "as_text", "run", "skill_lines", "skill_text"]

SKILL_NAMES: tuple[str, ...] = (
    "start-task",
    "ask-master",
    "check-others",
    "raise-ticket",
    "test-and-submit",
    "hand-over-knowledge",
)


def skill_text(name: str) -> str:
    """Return the full SKILL.md of one skill. An unknown name is an error."""
    if name not in SKILL_NAMES:
        valid = ", ".join(SKILL_NAMES)
        raise ValueError(f"unknown skill {name!r}; valid names: {valid}")
    return (resources.files("agentplane.skills") / name / "SKILL.md").read_text(encoding="utf-8")


def skill_lines() -> list[tuple[str, str]]:
    """``(name, when to use)`` for each skill, read from the file headers."""
    lines: list[tuple[str, str]] = []
    for name in SKILL_NAMES:
        header = _header(skill_text(name))
        if header.get("name") != name:
            raise ValueError(f"skill {name} has the wrong name in its header")
        lines.append((name, header.get("description", "")))
    return lines


def run(args: argparse.Namespace) -> dict[str, Any]:
    """Run ``skill list`` or ``skill show NAME``; the result is a JSON-ready dict."""
    if args.skill_cmd == "list":
        return {"skills": [{"name": n, "when": w} for n, w in skill_lines()]}
    name = str(args.name)
    return {"name": name, "text": skill_text(name)}


def as_text(result: dict[str, Any]) -> str:
    """Plain-text output: one line per skill, or the whole skill file."""
    if "text" in result:
        return str(result["text"])
    return "".join(f"{s['name']}: {s['when']}\n" for s in result["skills"])


def _header(text: str) -> dict[str, str]:
    """Parse the ``---`` header: plain ``key: value`` lines only."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise ValueError("skill file has no header")
    fields: dict[str, str] = {}
    for line in lines[1:]:
        if line.strip() == "---":
            return fields
        key, sep, value = line.partition(":")
        if not sep:
            raise ValueError(f"bad line in skill header: {line!r}")
        fields[key.strip()] = value.strip()
    raise ValueError("skill header is not closed")
