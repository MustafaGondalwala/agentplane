"""Tell a working chat about a new message, after its next tool call.

The note names the sender and the kind, never the text: what another agent wrote does
not enter a chat unasked. Each message is mentioned once, and reading it stays
``sync``'s job: the agent's read cursor does not move.

The mark of what was named is shared with the hook wait, so that a message one of them
named is not announced again by the other.
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from agentplane.services import bus
from agentplane.services.clock import Clock, iso, utc_now
from agentplane.storage.db import database_file, read_connection, write_connection
from agentplane.storage.repositories import agents, events, sessions

__all__ = [
    "latest_about",
    "mark_named",
    "named_up_to",
    "notice",
    "owning_chat",
    "was_named",
]

_log = logging.getLogger(__name__)
_NAMED = 3
_PAGE = 200


def _mark(agent: str, chat: str) -> str:
    return f"hook:{agent}:{chat}" if chat else f"hook:{agent}"


def named_up_to(conn: sqlite3.Connection, agent: str, *, chat: str = "") -> int:
    """The last event marked as named to ``agent``, or to its second chat ``chat``."""
    return events.get_cursor(conn, _mark(agent, chat))


def mark_named(conn: sqlite3.Connection, agent: str, seq: int, *, now: str, chat: str = "") -> None:
    """Keep that events up to ``seq`` were named. The mark never moves backwards."""
    events.set_cursor(conn, _mark(agent, chat), seq, now=now)


def was_named(event: Mapping[str, Any], *, after: int, upto: int) -> bool:
    """Whether a mark at ``upto`` says this event was named, ``after`` an earlier one.

    A broadcast never was: the note after a tool call does not look at those.
    """
    addressed = event.get("to_agent") != "all" and bus.is_wake_event(event)
    return addressed and after < int(event["seq"]) <= upto


def owning_chat(conn: sqlite3.Connection, agent: str) -> str:
    """The chat bound to the name last: the only one that may wait for it."""
    rows = sessions.sessions_for_agent(conn, agent)
    return str(max(rows, key=lambda row: str(row["bound_at"]))["session_id"]) if rows else ""


def latest_about(conn: sqlite3.Connection, agent: str, since: int) -> dict[str, int]:
    """For each thread, ticket or concern with a waking event after ``since``: its latest."""
    latest: dict[str, int] = {}
    for row in _wake_events(conn, agent, since)[0]:
        payload = row.get("payload")
        if isinstance(payload, Mapping):
            for key in ("thread_id", "ticket_id", "concern_id"):
                if payload.get(key):
                    latest[str(payload[key])] = int(row["seq"])
    return latest


def _wake_events(
    conn: sqlite3.Connection, agent: str, since: int
) -> tuple[list[dict[str, Any]], int]:
    """The waking events sent to ``agent`` after ``since``, and the last one looked at."""
    addresses = agents.addresses(conn, agent)
    found: list[dict[str, Any]] = []
    last = since
    # To the end: many quiet events must not hide a question behind them.
    while True:
        _, rows = events.poll_events(
            conn,
            from_seq=last,
            addresses=addresses,
            exclude_sender=agent,
            channels=[],
            task_id=None,
            limit=_PAGE,
        )
        found += [row for row in rows if bus.is_wake_event(row)]
        if rows:
            last = int(rows[-1]["seq"])
        if len(rows) < _PAGE:
            return found, last


def notice(state_dir: Path, session_id: str, *, clock: Clock | None = None) -> str | None:
    """The note for the chat of ``session_id``, or None. A failure never stops the tool."""
    if not session_id or not database_file(state_dir).exists():
        return None
    try:
        with read_connection(state_dir) as conn:
            agent = sessions.resolve_session(conn, session_id)
            if not agent:
                return None
            # A second chat on the name keeps its own mark: what it was told must not
            # silence the chat that is woken for the name.
            chat = session_id.strip()
            second = "" if owning_chat(conn, agent) == chat else chat
            seen = max(
                events.get_cursor(conn, agent),
                named_up_to(conn, agent),
                named_up_to(conn, agent, chat=second),
            )
            new, last = _wake_events(conn, agent, seen)
        if last == seen:
            return None
        with write_connection(state_dir) as conn:
            mark_named(conn, agent, last, now=iso((clock or utc_now)()), chat=second)
    except (OSError, sqlite3.Error) as exc:
        _log.warning("hook could not look for new messages: %s", exc)
        return None
    if not new:
        return None
    named = "; ".join(f"{row['kind']} from {row['from_agent']}" for row in new[:_NAMED])
    return f"agentplane: {len(new)} new for you ({named}). Run: agentplane --as {agent} sync"
