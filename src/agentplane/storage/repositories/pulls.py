"""Pull request rows linked to tasks. The caller owns the transaction and the clock."""

from __future__ import annotations

import sqlite3
from typing import Any

__all__ = ["get_pull", "list_for_task", "set_verdict", "upsert_pull"]


def get_pull(conn: sqlite3.Connection, task_id: str, number: int) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM task_pulls WHERE task_id = ? AND number = ?", (task_id, number)
    ).fetchone()
    return dict(row) if row else None


def list_for_task(conn: sqlite3.Connection, task_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM task_pulls WHERE task_id = ? ORDER BY number", (task_id,)
    ).fetchall()
    return [dict(row) for row in rows]


def upsert_pull(
    conn: sqlite3.Connection,
    *,
    task_id: str,
    number: int,
    title: str,
    head_sha: str,
    state: str,
    ci_status: str,
    linked_by: str,
    now: str,
) -> None:
    conn.execute(
        "INSERT INTO task_pulls (task_id, number, title, head_sha, state, ci_status, "
        "linked_by, linked_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(task_id, number) DO UPDATE SET title = excluded.title, "
        "head_sha = excluded.head_sha, state = excluded.state, "
        "ci_status = excluded.ci_status, linked_by = excluded.linked_by",
        (task_id, number, title, head_sha, state, ci_status, linked_by, now),
    )


def set_verdict(
    conn: sqlite3.Connection,
    task_id: str,
    number: int,
    *,
    verdict: str,
    head_sha: str,
    by: str,
    now: str,
) -> None:
    conn.execute(
        "UPDATE task_pulls SET qa_verdict = ?, qa_head_sha = ?, qa_by = ?, qa_at = ? "
        "WHERE task_id = ? AND number = ?",
        (verdict, head_sha, by, now, task_id, number),
    )
