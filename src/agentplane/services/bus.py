"""Event bus service: publish events and poll them for an agent, with a read cursor.

Ported from the origin ``bus.publish_in_tx`` and ``bus.poll_in_conn``. Each call runs
inside the caller's transaction. Validation and channel defaults live here.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from typing import Any

from agentplane.storage.repositories import events

__all__ = ["poll", "publish", "stats"]


def publish(
    conn: sqlite3.Connection,
    *,
    channel: str,
    from_agent: str,
    to_agent: str,
    kind: str,
    summary: str,
    now: str,
    task_id: str | None = None,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Append one event and return it. Raises ValueError when a required field is empty."""
    if not from_agent or not to_agent:
        raise ValueError("from_agent and to_agent are required")
    if not kind or not summary:
        raise ValueError("kind and summary are required")
    resolved_channel = channel or "chat"
    body = payload or {}
    seq = events.insert_event(
        conn,
        ts=now,
        channel=resolved_channel,
        from_agent=from_agent,
        to_agent=to_agent,
        kind=kind,
        summary=summary,
        task_id=task_id,
        payload=body,
    )
    return {
        "seq": seq,
        "ts": now,
        "channel": resolved_channel,
        "from_agent": from_agent,
        "to_agent": to_agent,
        "task_id": task_id,
        "kind": kind,
        "summary": summary,
        "payload": body,
    }


def poll(
    conn: sqlite3.Connection,
    agent_id: str,
    *,
    now: str,
    since_seq: int | None = None,
    include_broadcast: bool = True,
    include_self: bool = False,
    channels: Sequence[str] = (),
    task_id: str | None = None,
    limit: int = 50,
    advance_cursor: bool = False,
    aliases: Sequence[str] = (),
) -> dict[str, Any]:
    """Return the events an agent has not read yet, optionally moving its cursor forward."""
    if not agent_id:
        raise ValueError("agent_id is required")
    from_seq = events.get_cursor(conn, agent_id) if since_seq is None else int(since_seq)
    latest = events.latest_seq(conn)
    addresses = [agent_id, *[a for a in aliases if a and a != agent_id]]
    if include_broadcast:
        addresses.append("all")
    unread, rows = events.poll_events(
        conn,
        from_seq=from_seq,
        addresses=addresses,
        exclude_sender=None if include_self else agent_id,
        channels=list(channels),
        task_id=task_id,
        limit=limit,
    )
    cursor_seq = from_seq
    if advance_cursor and rows:
        cursor_seq = events.set_cursor(conn, agent_id, max(e["seq"] for e in rows), now=now)
    return {
        "agent_id": agent_id,
        "from_seq": from_seq,
        "cursor_seq": cursor_seq,
        "latest_seq": latest,
        "unread_count": unread,
        "events": rows,
    }


def stats(conn: sqlite3.Connection | None) -> dict[str, Any]:
    """Return bus counters; all zero without a connection (no database yet)."""
    if conn is None:
        return {"total_events": 0, "latest_seq": 0, "channels": {}, "cursors": 0}
    return events.event_stats(conn)
