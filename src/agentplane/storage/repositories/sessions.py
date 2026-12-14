"""Session bindings: which agent a chat or session id speaks for.

Repositories take an open connection. The caller owns the transaction and the clock.
"""

from __future__ import annotations

import sqlite3
from typing import Any

__all__ = ["bind_session", "resolve_session", "sessions_for_agent"]


def bind_session(
    conn: sqlite3.Connection,
    session_id: str,
    agent_id: str,
    *,
    runtime: str,
    now: str,
) -> None:
    """Bind a chat or session id to an agent. A rebind replaces the earlier binding."""
    conn.execute(
        """
        INSERT INTO sessions (session_id, agent_id, runtime, bound_at, last_seen)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(session_id) DO UPDATE SET
            agent_id = excluded.agent_id,
            runtime = excluded.runtime,
            bound_at = excluded.bound_at,
            last_seen = excluded.last_seen
        """,
        (session_id, agent_id, runtime, now, now),
    )


def resolve_session(conn: sqlite3.Connection, session_id: str) -> str | None:
    """Return the agent id bound to a session, or None when the session is unbound."""
    try:
        row = conn.execute(
            "SELECT agent_id FROM sessions WHERE session_id = ?", (session_id.strip(),)
        ).fetchone()
    except sqlite3.OperationalError:
        return None
    return str(row["agent_id"]) if row else None


# Kept: docs/migration.md names it in the table that maps the earlier project's symbols.
# Delete it once that table is settled.
def sessions_for_agent(conn: sqlite3.Connection, agent_id: str) -> list[dict[str, Any]]:
    """Return every session bound to an agent, most recently seen first."""
    rows = conn.execute(
        "SELECT * FROM sessions WHERE agent_id = ? ORDER BY last_seen DESC", (agent_id,)
    ).fetchall()
    return [dict(row) for row in rows]
