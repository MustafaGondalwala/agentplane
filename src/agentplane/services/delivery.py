"""Tell a working chat about a new message, after its next tool call.

The note names the sender and the kind, never the text: what another agent wrote does
not enter a chat unasked. Each message is mentioned once, and reading it stays
``sync``'s job: the agent's read cursor does not move.
"""

from __future__ import annotations

import logging
import sqlite3
from pathlib import Path

from agentplane.services import bus
from agentplane.services.clock import Clock, iso, utc_now
from agentplane.storage.db import database_file, read_connection, write_connection
from agentplane.storage.repositories import agents, events, sessions

__all__ = ["notice"]

_log = logging.getLogger(__name__)
_NAMED = 3


def notice(state_dir: Path, session_id: str, *, clock: Clock | None = None) -> str | None:
    """The note for the chat of ``session_id``, or None. A failure never stops the tool."""
    if not session_id or not database_file(state_dir).exists():
        return None
    try:
        with read_connection(state_dir) as conn:
            agent = sessions.resolve_session(conn, session_id)
            if not agent:
                return None
            told = f"hook:{agent}"
            seen = max(events.get_cursor(conn, agent), events.get_cursor(conn, told))
            _, rows = events.poll_events(
                conn,
                from_seq=seen,
                addresses=agents.addresses(conn, agent),
                exclude_sender=agent,
                channels=[],
                task_id=None,
                limit=100,
            )
        new = [row for row in rows if bus.is_wake_event(row)]
        if not new:
            return None
        with write_connection(state_dir) as conn:
            last = max(int(row["seq"]) for row in new)
            events.set_cursor(conn, told, last, now=iso((clock or utc_now)()))
    except (OSError, sqlite3.Error) as exc:
        _log.warning("hook could not look for new messages: %s", exc)
        return None
    named = "; ".join(f"{row['kind']} from {row['from_agent']}" for row in new[:_NAMED])
    return f"agentplane: {len(new)} new for you ({named}). Run: agentplane --as {agent} sync"
