"""Tokens per agent and model, from the transcripts Claude Code keeps on this machine.

Off until the human sets ``usage.read_transcripts``. Only chats bound to an agent of the
project are read, in bounded pieces. From each line it takes the message id, the time, the
model and four counts. No prompt, answer, tool text, path or command line is stored or
logged. The transcript format is not a published interface: a line that does not parse is
skipped.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Iterator
from datetime import UTC, timedelta
from pathlib import Path
from typing import Any

from agentplane.services.clock import Clock, iso, parse_iso, utc_now
from agentplane.storage.db import DatabaseNotFoundError, read_connection, write_connection
from agentplane.storage.repositories import agents as agents_repo
from agentplane.storage.repositories import settings as settings_repo
from agentplane.storage.repositories import usage as repo

__all__ = ["SETTING", "collect", "report"]

SETTING = "usage.read_transcripts"
_CLIENT = "claude"
_BUDGET = 1024 * 1024
_MAX_LINE = 8 * 1024 * 1024
_KEEP = timedelta(days=90)
# Nothing but these may reach a glob pattern.
_SESSION_ID = re.compile(r"[A-Za-z0-9-]{1,128}")
# Claude Code's usage fields, in the order of the stored columns.
_FIELDS = (
    "input_tokens",
    "cache_creation_input_tokens",
    "cache_read_input_tokens",
    "output_tokens",
)

Answer = tuple[str, str, str, tuple[int, int, int, int]]


def _projects_dir(home: Path | None) -> Path:
    return (home or Path.home()) / ".claude" / "projects"


def _transcripts(root: Path, session_id: str) -> Iterator[tuple[str, Path]]:
    """``(name, file)`` of one chat and its subagents, never outside ``root``."""
    base = root.resolve()
    for pattern in (f"*/{session_id}.jsonl", f"*/{session_id}/subagents/*.jsonl"):
        for path in sorted(root.glob(pattern)):
            if path.is_file() and path.resolve().is_relative_to(base):
                yield path.name, path


def _count(value: Any) -> int:
    return value if isinstance(value, int) and 0 <= value < 2**53 else 0


def _answer(line: bytes) -> Answer | None:
    """``(message id, time, model, counts)`` of a transcript line, when it has a usage."""
    try:
        data = json.loads(line)
        message = data["message"]
        usage = message["usage"]
        message_id, model = message["id"], message["model"]
        at = parse_iso(data["timestamp"])
        if not isinstance(message_id, str) or not isinstance(model, str) or at is None:
            return None
        counts = tuple(_count(usage.get(field)) for field in _FIELDS)
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
        return None
    stamp = iso(at.astimezone(UTC))
    return message_id[:200], stamp, model[:100], (counts[0], counts[1], counts[2], counts[3])


def _read(path: Path, start: int, budget: int) -> tuple[list[Answer], int]:
    """The answers in the complete lines after ``start``, and where the next read begins."""
    answers: list[Answer] = []
    with path.open("rb") as handle:
        if handle.seek(0, 2) < start:
            start = 0  # the file was replaced
        handle.seek(start)
        position = start
        while position - start < budget:
            line = handle.readline(_MAX_LINE)
            while line and not line.endswith(b"\n") and len(line) >= _MAX_LINE:
                # A line too long to hold is skipped whole.
                rest = handle.readline(_MAX_LINE)
                if not rest.endswith(b"\n") and len(rest) < _MAX_LINE:
                    return answers, position
                line = rest if not rest.endswith(b"\n") else b"\n"
            if not line.endswith(b"\n"):
                break  # still being written
            position = handle.tell()
            answer = _answer(line)
            if answer is not None:
                answers.append(answer)
    return answers, position


def collect(
    state_dir: Path, *, clock: Clock = utc_now, home: Path | None = None, budget: int = _BUDGET
) -> int:
    """Read at most ``budget`` bytes of new transcript lines; return the answers seen.

    With the setting off, no transcript is looked for or opened.
    """
    cutoff = iso(clock() - _KEEP)
    try:
        with read_connection(state_dir) as conn:
            enabled = settings_repo.get_setting(conn, SETTING) == "true"
            sessions = repo.bound_sessions(conn) if enabled else []
            expired = repo.has_before(conn, cutoff)
    except (DatabaseNotFoundError, sqlite3.OperationalError):
        return 0  # no database, or one that no write has brought up to date yet
    root = _projects_dir(home)
    seen = 0
    left = budget
    for session_id, agent_id in sessions:
        if not _SESSION_ID.fullmatch(session_id):
            continue
        for name, path in _transcripts(root, session_id):
            if left <= 0:
                break
            with read_connection(state_dir) as conn:
                start = repo.offset(conn, session_id, name)
            answers, end = _read(path, start, left)
            left -= max(0, end - start)
            seen += len(answers)
            if end == start:
                continue
            with write_connection(state_dir) as conn:
                for message_id, at, model, counts in answers:
                    repo.upsert_answer(
                        conn,
                        message_id=message_id,
                        at=at,
                        agent_id=agent_id,
                        client=_CLIENT,
                        model=model,
                        counts=counts,
                    )
                repo.set_offset(conn, session_id, name, end)
    # Rows age out whether the reading is on or off; a sweep writes only when one has.
    if expired or seen:
        with write_connection(state_dir) as conn:
            repo.delete_before(conn, cutoff)
    return seen


def report(state_dir: Path, *, days: int = 7, clock: Clock = utc_now) -> dict[str, Any]:
    """Totals per agent, model and day, and the agents that are not measured."""
    days = max(1, min(int(days), _KEEP.days))
    since = (clock() - timedelta(days=days - 1)).astimezone(UTC).date().isoformat()
    empty: dict[str, Any] = {"enabled": False, "days": days, "rows": [], "not_measured": []}
    try:
        with read_connection(state_dir) as conn:
            enabled = settings_repo.get_setting(conn, SETTING) == "true"
            rows = repo.totals(conn, since)
            measured = repo.measured_agents(conn)
            agents = [str(a["agent_id"]) for a in agents_repo.list_agents(conn)]
    except (DatabaseNotFoundError, sqlite3.OperationalError):
        return empty
    return {
        "enabled": enabled,
        "days": days,
        "rows": rows,
        "not_measured": sorted(a for a in agents if a not in measured),
    }
