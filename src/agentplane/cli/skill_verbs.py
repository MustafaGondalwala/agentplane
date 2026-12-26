"""``agentplane skill list|show`` — read the team skills shipped in the package.

The skill files are read from the installed package, so they work in every runtime
that has agentplane. ``show`` still prints when no project is found. When a project
is found, a successful show is counted; a failed count never hides the skill.
"""

from __future__ import annotations

import argparse
import logging
import os
import sqlite3
from collections.abc import Mapping
from importlib import resources
from pathlib import Path
from typing import Any

from agentplane.api.errors import ProjectMismatchError, ProjectRequiredError
from agentplane.cli.project import resolve_project
from agentplane.services import skill_counts
from agentplane.storage.db import DatabaseNotFoundError

__all__ = ["SKILL_NAMES", "as_text", "run", "skill_lines", "skill_text"]

_log = logging.getLogger(__name__)

SKILL_NAMES: tuple[str, ...] = (
    "start-task",
    "ask-master",
    "check-others",
    "raise-ticket",
    "try-it",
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


def run(
    args: argparse.Namespace,
    *,
    cwd: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Run ``skill list`` or ``skill show NAME``; the result is a JSON-ready dict."""
    state_dir = _project_state_dir(args, cwd=cwd, env=env)
    if args.skill_cmd == "list":
        skills: list[dict[str, Any]] = [{"name": n, "when": w} for n, w in skill_lines()]
        if state_dir is not None:
            found = _counts_or_empty(state_dir)
            for item in skills:
                item["count"] = found.get(str(item["name"]), 0)
        return {"skills": skills}
    name = str(args.name)
    text = skill_text(name)
    if state_dir is not None:
        _record_show(state_dir, name, args)
    return {"name": name, "text": text}


def as_text(result: dict[str, Any]) -> str:
    """Plain-text output: one line per skill, or the whole skill file."""
    if "text" in result:
        return str(result["text"])
    lines: list[str] = []
    for skill in result["skills"]:
        line = f"{skill['name']}: {skill['when']}"
        if "count" in skill:
            line = f"{line} ({skill['count']})"
        lines.append(line)
    return "".join(f"{line}\n" for line in lines)


def _project_state_dir(
    args: argparse.Namespace,
    *,
    cwd: Path | None,
    env: Mapping[str, str] | None,
) -> Path | None:
    """The project database folder, or None when no project can be resolved."""
    try:
        resolved = resolve_project(
            project_arg=getattr(args, "project", None),
            env=env if env is not None else os.environ,
            cwd=cwd if cwd is not None else Path.cwd(),
            config_path=getattr(args, "config", None),
        )
    except (ProjectRequiredError, ProjectMismatchError):
        return None
    return resolved.state_dir


def _record_show(state_dir: Path, name: str, args: argparse.Namespace) -> None:
    """Count one show. A write error is logged and does not fail the command."""
    agent_id = str(getattr(args, "as_agent", None) or "")
    try:
        skill_counts.record_show(state_dir, name, agent_id)
    except (OSError, sqlite3.Error, ValueError, DatabaseNotFoundError) as exc:
        _log.debug("skill show %s not counted: %s", name, exc)


def _counts_or_empty(state_dir: Path) -> dict[str, int]:
    """Counts for this project, or none when the database cannot be read."""
    try:
        return skill_counts.counts(state_dir)
    except (OSError, sqlite3.Error, ValueError, DatabaseNotFoundError) as exc:
        _log.debug("skill counts not read: %s", exc)
        return {}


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
