"""Token counts per answer, and how far each transcript has been read. Numbers only."""

from __future__ import annotations

import sqlite3
from typing import Any

__all__ = [
    "answers_of",
    "bound_runtimes",
    "bound_sessions",
    "delete_before",
    "has_before",
    "measured_agents",
    "offset",
    "set_offset",
    "task_events",
    "task_names",
    "totals",
    "upsert_answer",
]


def bound_sessions(conn: sqlite3.Connection) -> list[tuple[str, str]]:
    """``(session id, agent id)`` of every chat bound to a registered agent."""
    rows = conn.execute(
        "SELECT s.session_id, s.agent_id FROM sessions s "
        "JOIN agents a ON a.agent_id = s.agent_id ORDER BY s.session_id"
    ).fetchall()
    return [(str(row["session_id"]), str(row["agent_id"])) for row in rows]


def bound_runtimes(conn: sqlite3.Connection) -> dict[str, set[str]]:
    """The apps of each agent's bound chats, as the binding said."""
    found: dict[str, set[str]] = {}
    for row in conn.execute("SELECT agent_id, runtime FROM sessions").fetchall():
        found.setdefault(str(row["agent_id"]), set()).add(str(row["runtime"]))
    return found


def offset(conn: sqlite3.Connection, session_id: str, file_name: str) -> int:
    row = conn.execute(
        "SELECT offset FROM usage_offsets WHERE session_id = ? AND file_name = ?",
        (session_id, file_name),
    ).fetchone()
    return int(row["offset"]) if row else 0


def set_offset(conn: sqlite3.Connection, session_id: str, file_name: str, value: int) -> None:
    conn.execute(
        "INSERT INTO usage_offsets (session_id, file_name, offset) VALUES (?, ?, ?) "
        "ON CONFLICT(session_id, file_name) DO UPDATE SET offset = excluded.offset",
        (session_id, file_name, value),
    )


def upsert_answer(
    conn: sqlite3.Connection,
    *,
    message_id: str,
    at: str,
    agent_id: str,
    client: str,
    model: str,
    counts: tuple[int, int, int, int],
) -> None:
    """One answer. It spans several lines, so the largest counts seen for it are kept."""
    conn.execute(
        "INSERT INTO usage_messages (message_id, at, agent_id, client, model, input, "
        "cache_write, cache_read, output) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(message_id) DO UPDATE SET input = MAX(input, excluded.input), "
        "cache_write = MAX(cache_write, excluded.cache_write), "
        "cache_read = MAX(cache_read, excluded.cache_read), "
        "output = MAX(output, excluded.output)",
        (message_id, at, agent_id, client, model, *counts),
    )


def has_before(conn: sqlite3.Connection, cutoff: str) -> bool:
    row = conn.execute("SELECT 1 FROM usage_messages WHERE at < ? LIMIT 1", (cutoff,)).fetchone()
    return row is not None


def delete_before(conn: sqlite3.Connection, cutoff: str) -> None:
    conn.execute("DELETE FROM usage_messages WHERE at < ?", (cutoff,))


def totals(conn: sqlite3.Connection, since: str) -> list[dict[str, Any]]:
    """Sums per day, agent, client and model from ``since`` on."""
    rows = conn.execute(
        "SELECT substr(at, 1, 10) AS day, agent_id, client, model, COUNT(*) AS answers, "
        "SUM(input) AS input, SUM(cache_write) AS cache_write, "
        "SUM(cache_read) AS cache_read, SUM(output) AS output "
        "FROM usage_messages WHERE at >= ? GROUP BY day, agent_id, client, model "
        "ORDER BY day, agent_id, model",
        (since,),
    ).fetchall()
    return [dict(row) for row in rows]


def measured_agents(conn: sqlite3.Connection) -> set[str]:
    """Agents with a bound chat whose transcript has been found."""
    rows = conn.execute(
        "SELECT DISTINCT s.agent_id FROM sessions s "
        "JOIN usage_offsets o ON o.session_id = s.session_id"
    ).fetchall()
    return {str(row["agent_id"]) for row in rows}


def task_events(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """The events that start or stop work on a task, oldest first."""
    return conn.execute(
        "SELECT task_id, kind, ts, payload_json FROM events "
        "WHERE task_id IS NOT NULL AND (kind LIKE 'task.%' OR kind LIKE 'gate.%' "
        "OR kind IN ('plan.submitted', 'review.failed')) ORDER BY seq"
    ).fetchall()


def answers_of(conn: sqlite3.Connection, agent_id: str) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT at, client, input, cache_write, cache_read, output "
        "FROM usage_messages WHERE agent_id = ?",
        (agent_id,),
    ).fetchall()


def task_names(conn: sqlite3.Connection) -> dict[str, tuple[str, str]]:
    """``task id -> (title, state)``."""
    rows = conn.execute("SELECT task_id, title, state FROM tasks").fetchall()
    return {str(r["task_id"]): (str(r["title"]), str(r["state"])) for r in rows}
