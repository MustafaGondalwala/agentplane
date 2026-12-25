"""Rows for each successful ``skill show``. SQL only."""

from __future__ import annotations

import sqlite3

__all__ = ["counts", "insert_show"]


def insert_show(conn: sqlite3.Connection, *, skill: str, agent_id: str, shown_at: str) -> None:
    """Store one successful show."""
    conn.execute(
        "INSERT INTO skill_shows (skill, agent_id, shown_at) VALUES (?, ?, ?)",
        (skill, agent_id, shown_at),
    )


def counts(conn: sqlite3.Connection) -> dict[str, int]:
    """How many times each skill has been shown."""
    rows = conn.execute("SELECT skill, COUNT(*) AS n FROM skill_shows GROUP BY skill").fetchall()
    return {str(row["skill"]): int(row["n"]) for row in rows}
