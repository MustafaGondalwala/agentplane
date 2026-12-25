"""Event log and per-agent read cursors: the storage side of the event bus.

Repositories take an open connection. The caller owns the transaction and the clock.
Dynamic ``IN (?, ?, ...)`` lists are built only from ``?`` markers; every value is bound.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence
from typing import Any

__all__ = [
    "event_stats",
    "get_cursor",
    "insert_event",
    "latest_payload",
    "latest_seq",
    "list_after_seq",
    "poll_events",
    "row_to_event",
    "set_cursor",
]


def _placeholders(count: int) -> str:
    return ",".join("?" for _ in range(count))


def row_to_event(row: sqlite3.Row) -> dict[str, Any]:
    """Map an events row to a dict. A payload that is not valid JSON is kept under ``raw``."""
    payload_raw = row["payload_json"]
    try:
        payload = json.loads(payload_raw) if payload_raw else {}
    except json.JSONDecodeError:
        payload = {"raw": payload_raw}
    return {
        "seq": int(row["seq"]),
        "ts": row["ts"],
        "channel": row["channel"],
        "from_agent": row["from_agent"],
        "to_agent": row["to_agent"],
        "task_id": row["task_id"],
        "kind": row["kind"],
        "summary": row["summary"],
        "payload": payload,
    }


def insert_event(
    conn: sqlite3.Connection,
    *,
    ts: str,
    channel: str,
    from_agent: str,
    to_agent: str,
    kind: str,
    summary: str,
    task_id: str | None,
    payload: dict[str, Any],
) -> int:
    """Append one event and return its sequence number."""
    cur = conn.execute(
        """
        INSERT INTO events (ts, channel, from_agent, to_agent, task_id, kind, summary, payload_json)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            ts,
            channel,
            from_agent,
            to_agent,
            task_id,
            kind,
            summary,
            json.dumps(payload, ensure_ascii=False),
        ),
    )
    return int(cur.lastrowid or 0)


def latest_seq(conn: sqlite3.Connection) -> int:
    """Return the highest sequence number in the log, or 0 when it is empty."""
    row = conn.execute("SELECT COALESCE(MAX(seq), 0) AS m FROM events").fetchone()
    return int(row["m"]) if row else 0


def event_stats(conn: sqlite3.Connection) -> dict[str, Any]:
    """Return the event count, latest sequence, count per channel and number of cursors."""
    channels = conn.execute(
        "SELECT channel, COUNT(*) AS c FROM events GROUP BY channel ORDER BY channel"
    ).fetchall()
    total = sum(int(row["c"]) for row in channels)
    cursors = conn.execute("SELECT COUNT(*) AS c FROM cursors").fetchone()
    return {
        "total_events": total,
        "latest_seq": latest_seq(conn),
        "channels": {str(row["channel"]): int(row["c"]) for row in channels},
        "cursors": int(cursors["c"]),
    }


def poll_events(
    conn: sqlite3.Connection,
    *,
    from_seq: int,
    addresses: Sequence[str],
    exclude_sender: str | None,
    channels: Sequence[str],
    task_id: str | None,
    limit: int,
) -> tuple[int, list[dict[str, Any]]]:
    """Return ``(unread_count, events)`` after ``from_seq`` for the given addresses."""
    clauses = ["seq > ?"]
    params: list[Any] = [from_seq]

    clauses.append(f"to_agent IN ({_placeholders(len(addresses))})")
    params.extend(addresses)

    if exclude_sender is not None:
        clauses.append("from_agent != ?")
        params.append(exclude_sender)

    if channels:
        clauses.append(f"channel IN ({_placeholders(len(channels))})")
        params.extend(channels)

    if task_id:
        clauses.append("task_id = ?")
        params.append(task_id)

    where = " AND ".join(clauses)
    count_row = conn.execute(f"SELECT COUNT(*) AS c FROM events WHERE {where}", params).fetchone()  # noqa: S608
    unread = int(count_row["c"]) if count_row else 0
    rows = conn.execute(
        f"SELECT * FROM events WHERE {where} ORDER BY seq ASC LIMIT ?",  # noqa: S608
        [*params, max(1, int(limit))],
    ).fetchall()
    return unread, [row_to_event(row) for row in rows]


def get_cursor(conn: sqlite3.Connection, agent_id: str) -> int:
    """Return the last sequence number an agent has read, or 0."""
    row = conn.execute(
        "SELECT last_seen_seq FROM cursors WHERE agent_id = ?", (agent_id,)
    ).fetchone()
    return int(row["last_seen_seq"]) if row else 0


def set_cursor(conn: sqlite3.Connection, agent_id: str, seq: int, *, now: str) -> int:
    """Advance an agent's cursor. The cursor never moves backwards. Return the stored value."""
    conn.execute(
        """
        INSERT INTO cursors (agent_id, last_seen_seq, updated_at)
        VALUES (?, ?, ?)
        ON CONFLICT(agent_id) DO UPDATE SET
            last_seen_seq = MAX(cursors.last_seen_seq, excluded.last_seen_seq),
            updated_at = excluded.updated_at
        """,
        (agent_id, int(seq), now),
    )
    return get_cursor(conn, agent_id)


def list_after_seq(
    conn: sqlite3.Connection, *, from_seq: int, limit: int = 100
) -> list[dict[str, Any]]:
    """Return project events with ``seq > from_seq`` in ascending order for SSE streaming."""
    rows = conn.execute(
        "SELECT * FROM events WHERE seq > ? ORDER BY seq ASC LIMIT ?",
        (int(from_seq), max(1, int(limit))),
    ).fetchall()
    return [row_to_event(row) for row in rows]


def latest_block_reasons(conn: sqlite3.Connection, task_ids: list[str]) -> dict[str, str]:
    """The reason of the newest ``task.blocked`` event for each task in ``task_ids``."""
    if not task_ids:
        return {}
    rows = conn.execute(
        "SELECT task_id, payload_json FROM events "  # noqa: S608 - placeholders only
        f"WHERE kind = 'task.blocked' AND task_id IN ({_placeholders(len(task_ids))}) "
        "ORDER BY seq",
        tuple(task_ids),
    ).fetchall()
    reasons: dict[str, str] = {}
    for row in rows:
        try:
            payload = json.loads(row["payload_json"] or "{}")
        except json.JSONDecodeError:
            payload = {}
        reasons[str(row["task_id"])] = str(payload.get("reason") or "")
    return reasons


def latest_payload(
    conn: sqlite3.Connection, *, kind: str, from_agent: str
) -> dict[str, Any] | None:
    """The payload of the newest event of ``kind`` from ``from_agent``."""
    row = conn.execute(
        "SELECT payload_json FROM events WHERE kind = ? AND from_agent = ? ORDER BY seq DESC",
        (kind, from_agent),
    ).fetchone()
    return _payload_or_none(row["payload_json"]) if row else None


def previous_work(
    conn: sqlite3.Connection, task_id: str, *, limit: int = 3
) -> list[dict[str, Any]]:
    """The ``old_work`` of earlier owners of ``task_id``, newest first, one per owner.

    Only records that name a folder or a branch count, so an owner with no work of
    its own hides nobody. When none does, the newest record alone, so that the
    reassignment is still shown.
    """
    rows = conn.execute(
        "SELECT payload_json FROM events "
        "WHERE kind = 'task.reassigned' AND task_id = ? "
        "ORDER BY seq DESC",
        (task_id,),
    )
    found: dict[str, dict[str, Any]] = {}
    newest: dict[str, Any] | None = None
    for row in rows:
        payload = _payload_or_none(row["payload_json"])
        old = payload.get("old_work") if payload is not None else None
        if not isinstance(old, dict):
            continue
        newest = newest or old
        if old.get("folder") or old.get("branch"):
            found.setdefault(str(old.get("agent")), old)
        if len(found) == limit:
            break
    return list(found.values()) or ([newest] if newest else [])


def _payload_or_none(text: str | None) -> dict[str, Any] | None:
    """A payload object, or None when it is not valid JSON or not an object."""
    try:
        payload = json.loads(text or "{}")
    except json.JSONDecodeError:
        return None
    return payload if isinstance(payload, dict) else None
