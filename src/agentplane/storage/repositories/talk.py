"""Ask and order threads and their messages: the storage side of the talk service.

Repositories take an open connection. The caller owns the transaction and the clock.
Thread status rules and turn logic are domain or service concerns.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from agentplane.storage.repositories import agents as agents_repo

__all__ = [
    "clear_eta",
    "close_thread",
    "escalate_if_open",
    "escalated_threads",
    "get_thread",
    "has_message_by",
    "inbox_threads",
    "insert_question",
    "insert_reply",
    "insert_thread",
    "last_author",
    "last_message",
    "last_status",
    "list_threads",
    "messages_after",
    "open_threads",
    "open_threads_past_deadline",
    "receiving_as",
    "reopen_thread",
    "row_to_thread",
    "set_eta",
    "set_nudged_ack",
    "set_nudged_eta",
    "set_receiver",
    "update_thread_status",
    "waiting_threads",
]


def _loads(raw: str | None, default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return default


def row_to_thread(row: sqlite3.Row) -> dict[str, Any]:
    """Map a threads row. ``options_json`` becomes ``options`` (a list)."""
    data = dict(row)
    data["options"] = _loads(data.pop("options_json", None), [])
    return data


def get_thread(conn: sqlite3.Connection, thread_id: str) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM threads WHERE thread_id = ?", (thread_id,)).fetchone()
    return row_to_thread(row) if row else None


def insert_thread(
    conn: sqlite3.Connection,
    *,
    thread_id: str,
    kind: str,
    from_agent: str,
    to_agent: str,
    subject: str,
    options_json: str,
    max_rounds: int,
    deadline_at: str | None,
    ref_id: str | None,
    now: str,
) -> None:
    conn.execute(
        """
        INSERT INTO threads (thread_id, kind, from_agent, to_agent, subject, options_json,
                             status, decision, rounds, max_rounds, deadline_at, ref_id,
                             created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, 'open', NULL, 0, ?, ?, ?, ?, ?)
        """,
        (
            thread_id,
            kind,
            from_agent,
            to_agent,
            subject,
            options_json,
            max_rounds,
            deadline_at,
            ref_id,
            now,
            now,
        ),
    )


def insert_question(
    conn: sqlite3.Connection,
    *,
    thread_id: str,
    author: str,
    status_line: str | None,
    body: str,
    created_at: str,
) -> None:
    conn.execute(
        """
        INSERT INTO thread_messages (thread_id, author, role, status_line, body, choice, created_at)
        VALUES (?, ?, 'question', ?, ?, NULL, ?)
        """,
        (thread_id, author, status_line, body, created_at),
    )


def insert_reply(
    conn: sqlite3.Connection,
    *,
    thread_id: str,
    author: str,
    status_line: str | None,
    body: str,
    choice: str | None,
    created_at: str,
    eta_at: str | None,
) -> None:
    conn.execute(
        """
        INSERT INTO thread_messages (thread_id, author, role, status_line, body, choice,
                                     created_at, eta_at)
        VALUES (?, ?, 'reply', ?, ?, ?, ?, ?)
        """,
        (thread_id, author, status_line, body, choice, created_at, eta_at),
    )


def messages_after(
    conn: sqlite3.Connection, thread_id: str, after_msg_id: int = 0
) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM thread_messages WHERE thread_id = ? AND msg_id > ? ORDER BY msg_id ASC",
        (thread_id, int(after_msg_id)),
    ).fetchall()
    return [dict(row) for row in rows]


def last_message(conn: sqlite3.Connection, thread_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM thread_messages WHERE thread_id = ? ORDER BY msg_id DESC LIMIT 1",
        (thread_id,),
    ).fetchone()
    return dict(row) if row else None


def last_author(conn: sqlite3.Connection, thread_id: str) -> str | None:
    row = conn.execute(
        "SELECT author FROM thread_messages WHERE thread_id = ? ORDER BY msg_id DESC LIMIT 1",
        (thread_id,),
    ).fetchone()
    return str(row["author"]) if row else None


def last_status(conn: sqlite3.Connection, thread_id: str) -> str | None:
    row = conn.execute(
        "SELECT status_line FROM thread_messages WHERE thread_id = ? ORDER BY msg_id DESC LIMIT 1",
        (thread_id,),
    ).fetchone()
    return str(row["status_line"]) if row else None


def has_message_by(conn: sqlite3.Connection, thread_id: str, author: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM thread_messages WHERE thread_id = ? AND author = ? LIMIT 1",
        (thread_id, author),
    ).fetchone()
    return row is not None


def update_thread_status(
    conn: sqlite3.Connection,
    thread_id: str,
    *,
    status: str,
    decision: str | None,
    rounds: int,
    now: str,
) -> None:
    conn.execute(
        "UPDATE threads SET status = ?, decision = ?, rounds = ?, updated_at = ? "
        "WHERE thread_id = ?",
        (status, decision, rounds, now, thread_id),
    )


def clear_eta(conn: sqlite3.Connection, thread_id: str) -> None:
    conn.execute(
        "UPDATE threads SET eta_at = NULL, eta_by = NULL WHERE thread_id = ?", (thread_id,)
    )


def set_eta(conn: sqlite3.Connection, thread_id: str, *, eta_at: str, eta_by: str) -> None:
    conn.execute(
        "UPDATE threads SET eta_at = ?, eta_by = ?, nudged_eta = 0 WHERE thread_id = ?",
        (eta_at, eta_by, thread_id),
    )


def close_thread(
    conn: sqlite3.Connection, thread_id: str, *, decision: str | None, now: str
) -> None:
    conn.execute(
        "UPDATE threads SET status = 'closed', decision = ?, updated_at = ? WHERE thread_id = ?",
        (decision, now, thread_id),
    )


def reopen_thread(
    conn: sqlite3.Connection,
    thread_id: str,
    *,
    max_rounds: int,
    deadline_at: str | None,
    now: str,
) -> None:
    conn.execute(
        "UPDATE threads SET status = 'open', max_rounds = ?, deadline_at = ?, updated_at = ? "
        "WHERE thread_id = ?",
        (max_rounds, deadline_at, now, thread_id),
    )


def escalate_if_open(conn: sqlite3.Connection, thread_id: str, *, now: str) -> bool:
    """Escalate an open thread. Return True when it changed (it was open)."""
    cur = conn.execute(
        "UPDATE threads SET status = 'escalated', updated_at = ? "
        "WHERE thread_id = ? AND status = 'open'",
        (now, thread_id),
    )
    return cur.rowcount > 0


def set_nudged_ack(conn: sqlite3.Connection, thread_id: str) -> None:
    conn.execute("UPDATE threads SET nudged_ack = 1 WHERE thread_id = ?", (thread_id,))


def set_nudged_eta(conn: sqlite3.Connection, thread_id: str) -> None:
    conn.execute("UPDATE threads SET nudged_eta = 1 WHERE thread_id = ?", (thread_id,))


def open_threads(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT * FROM threads WHERE status = 'open'").fetchall()
    return [row_to_thread(row) for row in rows]


def open_threads_past_deadline(conn: sqlite3.Connection, now: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM threads "
        "WHERE status = 'open' AND deadline_at IS NOT NULL AND deadline_at < ?",
        (now,),
    ).fetchall()
    return [row_to_thread(row) for row in rows]


def escalated_threads(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM threads WHERE status = 'escalated' ORDER BY updated_at DESC LIMIT 10"
    ).fetchall()
    return [row_to_thread(row) for row in rows]


def receiving_as(conn: sqlite3.Connection, agent_id: str) -> str:
    """The second address whose threads ``agent_id`` answers, else its own id.

    A master answers for the master address, unless an agent is registered under it.
    """
    for address in agents_repo.addresses(conn, agent_id):
        if address not in (agent_id, "human") and not agents_repo.get_agent(conn, address):
            return address
    return agent_id


def set_receiver(conn: sqlite3.Connection, thread_id: str, agent_id: str) -> None:
    conn.execute("UPDATE threads SET to_agent = ? WHERE thread_id = ?", (agent_id, thread_id))


def waiting_threads(conn: sqlite3.Connection, agent_id: str) -> list[dict[str, Any]]:
    """Open threads ``agent_id`` is in, including those a master may answer."""
    rows = conn.execute(
        """
        SELECT * FROM threads WHERE status = 'open' AND (from_agent = ? OR to_agent IN (?, ?))
        ORDER BY updated_at DESC LIMIT 20
        """,
        (agent_id, agent_id, receiving_as(conn, agent_id)),
    ).fetchall()
    return [row_to_thread(row) for row in rows]


def inbox_threads(conn: sqlite3.Connection, agent_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT * FROM threads
        WHERE status IN ('open', 'answered', 'escalated')
          AND (to_agent IN (?, ?) OR from_agent = ?)
        ORDER BY updated_at DESC LIMIT 40
        """,
        (agent_id, receiving_as(conn, agent_id), agent_id),
    ).fetchall()
    return [row_to_thread(row) for row in rows]


_LIST_THREADS = """
    SELECT * FROM threads
    WHERE (? IS NULL OR from_agent = ? OR to_agent = ?)
      AND (? IS NULL OR status = ?)
      AND (? IS NULL OR kind = ?)
    ORDER BY updated_at DESC LIMIT ?
"""


def list_threads(
    conn: sqlite3.Connection,
    *,
    agent_id: str | None,
    status: str | None,
    kind: str | None,
    limit: int,
) -> list[dict[str, Any]]:
    """List threads with optional filters, most recently updated first."""
    # One fixed statement: each filter is a NULL-guarded bound parameter.
    rows = conn.execute(
        _LIST_THREADS,
        (agent_id, agent_id, agent_id, status, status, kind, kind, max(1, int(limit))),
    ).fetchall()
    return [row_to_thread(row) for row in rows]
