"""Monitor repository: SQLite reads and writes for presence, offsets, rollups, and alerts."""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from typing import Any

__all__ = [
    "active_agents",
    "all_agents",
    "all_presence",
    "clear_alert",
    "delete_offset",
    "delete_old_fyi_events",
    "delete_old_hourly",
    "agents_with_open_work",
    "finished_agent_ids",
    "get_offset",
    "get_presence",
    "hourly_since",
    "increment_hourly",
    "increment_tokens",
    "oldest_updated_at",
    "open_alert",
    "open_alerts",
    "open_inbox_alerts",
    "set_offset",
    "upsert_presence",
]


def get_offset(conn: sqlite3.Connection, file_key: str) -> int:
    """Return the saved byte offset for ``file_key``, or 0 when unseen."""
    row = conn.execute("SELECT offset FROM monitor_offsets WHERE file = ?", (file_key,)).fetchone()
    return int(row["offset"]) if row else 0


def set_offset(conn: sqlite3.Connection, file_key: str, offset: int) -> None:
    """Persist the byte offset for ``file_key``."""
    conn.execute(
        "INSERT INTO monitor_offsets (file, offset) VALUES (?, ?) "
        "ON CONFLICT(file) DO UPDATE SET offset = excluded.offset",
        (file_key, int(offset)),
    )


def delete_offset(conn: sqlite3.Connection, file_key: str) -> None:
    """Remove the saved byte offset for ``file_key``."""
    conn.execute("DELETE FROM monitor_offsets WHERE file = ?", (file_key,))


def get_presence(conn: sqlite3.Connection, agent_id: str) -> dict[str, Any] | None:
    """Return the presence row for ``agent_id``, or None."""
    row = conn.execute("SELECT * FROM presence WHERE agent_id = ?", (agent_id,)).fetchone()
    return dict(row) if row else None


def all_presence(conn: sqlite3.Connection) -> dict[str, dict[str, Any]]:
    """Return all presence rows keyed by ``agent_id``."""
    return {str(r["agent_id"]): dict(r) for r in conn.execute("SELECT * FROM presence").fetchall()}


def upsert_presence(
    conn: sqlite3.Connection,
    *,
    agent_id: str,
    session_id: str | None,
    runtime: str | None,
    state: str,
    state_since: str,
    last_event: str,
    last_event_at: str,
    last_tool: str | None,
    tool_started_at: str | None,
    last_mcp_at: str | None,
    updated_at: str,
) -> None:
    """Insert or update the presence row for ``agent_id``."""
    conn.execute(
        """
        INSERT INTO presence (
            agent_id, session_id, runtime, state, state_since, last_event,
            last_event_at, last_tool, tool_started_at, last_mcp_at, updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(agent_id) DO UPDATE SET
            session_id = COALESCE(excluded.session_id, presence.session_id),
            runtime = COALESCE(excluded.runtime, presence.runtime),
            state = excluded.state,
            state_since = excluded.state_since,
            last_event = excluded.last_event,
            last_event_at = excluded.last_event_at,
            last_tool = excluded.last_tool,
            tool_started_at = excluded.tool_started_at,
            last_mcp_at = excluded.last_mcp_at,
            updated_at = excluded.updated_at
        """,
        (
            agent_id,
            session_id,
            runtime,
            state,
            state_since,
            last_event,
            last_event_at,
            last_tool,
            tool_started_at,
            last_mcp_at,
            updated_at,
        ),
    )


_HOURLY_UPSERT_SQL: dict[str, str] = {
    "tool_calls": (
        "INSERT INTO activity_hourly (agent_id, hour, tool_calls) VALUES (?, ?, 1) "
        "ON CONFLICT(agent_id, hour) DO UPDATE SET tool_calls = tool_calls + 1"
    ),
    "tool_failures": (
        "INSERT INTO activity_hourly (agent_id, hour, tool_failures) VALUES (?, ?, 1) "
        "ON CONFLICT(agent_id, hour) DO UPDATE SET tool_failures = tool_failures + 1"
    ),
    "prompts": (
        "INSERT INTO activity_hourly (agent_id, hour, prompts) VALUES (?, ?, 1) "
        "ON CONFLICT(agent_id, hour) DO UPDATE SET prompts = prompts + 1"
    ),
}


def increment_hourly(conn: sqlite3.Connection, agent_id: str, hour: str, column: str) -> None:
    """Increment one hourly activity counter (``tool_calls``, ``tool_failures``, or ``prompts``)."""
    sql = _HOURLY_UPSERT_SQL.get(column)
    if sql is None:
        raise ValueError(f"unsupported hourly column: {column!r}")
    conn.execute(sql, (agent_id, hour))


def increment_tokens(conn: sqlite3.Connection, agent_id: str, hour: str, tokens: int) -> None:
    """Add ``tokens`` to ``tokens_out`` for ``(agent_id, hour)``."""
    conn.execute(
        "INSERT INTO activity_hourly (agent_id, hour, tokens_out) VALUES (?, ?, ?) "
        "ON CONFLICT(agent_id, hour) DO UPDATE SET tokens_out = tokens_out + excluded.tokens_out",
        (agent_id, hour, int(tokens)),
    )


def hourly_since(conn: sqlite3.Connection, since_hour: str) -> list[dict[str, Any]]:
    """Return hourly rollup rows from ``since_hour`` onward."""
    rows = conn.execute(
        "SELECT agent_id, hour, tool_calls, tool_failures, prompts, tokens_out "
        "FROM activity_hourly WHERE hour >= ?",
        (since_hour,),
    ).fetchall()
    return [dict(r) for r in rows]


def finished_agent_ids(conn: sqlite3.Connection) -> set[str]:
    """Return agent ids that are quarantined or offline."""
    rows = conn.execute(
        "SELECT agent_id FROM agents WHERE status IN ('quarantined', 'offline')"
    ).fetchall()
    return {str(r["agent_id"]) for r in rows}


def agents_with_open_work(conn: sqlite3.Connection) -> set[str]:
    """Agents that own an unfinished task or ticket, or must still review a task in review."""
    rows = conn.execute(
        "SELECT assignee AS a FROM tasks WHERE state NOT IN ('done', 'cancelled') "
        "UNION SELECT reviewer FROM tasks WHERE state = 'in_review' "
        "UNION SELECT qa_agent FROM tasks WHERE state = 'in_review' "
        "UNION SELECT owner FROM tickets WHERE state NOT IN ('closed', 'rejected')"
    ).fetchall()
    return {str(r["a"]) for r in rows if r["a"]}


def active_agents(conn: sqlite3.Connection) -> dict[str, dict[str, Any]]:
    """Return non-human agents that are not stale, quarantined, or offline."""
    rows = conn.execute(
        "SELECT agent_id, status, last_seen, tier FROM agents "
        "WHERE status NOT IN ('stale', 'quarantined', 'offline') AND tier != 'human'"
    ).fetchall()
    return {str(r["agent_id"]): dict(r) for r in rows}


def all_agents(conn: sqlite3.Connection) -> dict[str, dict[str, Any]]:
    """Return all registered agent rows keyed by ``agent_id``."""
    rows = conn.execute(
        "SELECT agent_id, role, tier, parent_agent, runtime, status, last_seen FROM agents"
    ).fetchall()
    return {str(r["agent_id"]): dict(r) for r in rows}


def open_alerts(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Return all un-cleared monitor alerts ordered by ``opened_at``."""
    rows = conn.execute(
        "SELECT id, agent_id, rule, detail, opened_at FROM monitor_alerts "
        "WHERE cleared_at IS NULL ORDER BY opened_at ASC"
    ).fetchall()
    return [dict(r) for r in rows]


def open_inbox_alerts(
    conn: sqlite3.Connection, rules: Sequence[str], *, limit: int = 10
) -> list[dict[str, Any]]:
    """Return un-cleared monitor alerts matching ``rules`` for master sync banners."""
    if not rules:
        return []
    allowed = set(rules)
    try:
        rows = conn.execute(
            "SELECT * FROM monitor_alerts WHERE cleared_at IS NULL ORDER BY opened_at ASC"
        ).fetchall()
    except sqlite3.OperationalError:
        return []
    matched = [dict(r) for r in rows if r["rule"] in allowed]
    return matched[: max(1, int(limit))]


def open_alert(
    conn: sqlite3.Connection, *, agent_id: str, rule: str, detail: str, opened_at: str
) -> None:
    """Record a new open monitor alert."""
    conn.execute(
        "INSERT INTO monitor_alerts (agent_id, rule, detail, opened_at) VALUES (?, ?, ?, ?)",
        (agent_id, rule, detail, opened_at),
    )


def clear_alert(conn: sqlite3.Connection, row_id: int, *, cleared_at: str) -> None:
    """Mark an open monitor alert cleared."""
    conn.execute("UPDATE monitor_alerts SET cleared_at = ? WHERE id = ?", (cleared_at, row_id))


def delete_old_fyi_events(conn: sqlite3.Connection, cutoff_iso: str) -> None:
    """Prune old chat and alert events older than ``cutoff_iso``."""
    conn.execute(
        "DELETE FROM events WHERE channel IN ('chat', 'alert') AND ts < ?",
        (cutoff_iso,),
    )


def delete_old_hourly(conn: sqlite3.Connection, cutoff_hour: str) -> None:
    """Prune hourly rollup rows older than ``cutoff_hour``."""
    conn.execute("DELETE FROM activity_hourly WHERE hour < ?", (cutoff_hour,))


def oldest_updated_at(
    conn: sqlite3.Connection,
    *,
    thread_ids: Sequence[str],
    ticket_ids: Sequence[str],
) -> str | None:
    """Return the oldest ``updated_at`` among the given ``thread_ids`` and ``ticket_ids``."""
    candidates: list[str] = []
    if thread_ids:
        wanted_threads = set(thread_ids)
        for row in conn.execute("SELECT thread_id, updated_at FROM threads").fetchall():
            if row["thread_id"] in wanted_threads and row["updated_at"]:
                candidates.append(str(row["updated_at"]))
    if ticket_ids:
        wanted_tickets = set(ticket_ids)
        for row in conn.execute("SELECT ticket_id, updated_at FROM tickets").fetchall():
            if row["ticket_id"] in wanted_tickets and row["updated_at"]:
                candidates.append(str(row["updated_at"]))
    return min(candidates) if candidates else None
