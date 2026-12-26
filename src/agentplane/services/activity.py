"""Record that an agent is alive: it ran a command or made a call.

Called once at each entry point (CLI, REST, MCP), never by a command itself. It reads
without a lock, writes at most once a minute, never waits for a busy database, and never
fails the command that was run. A command that a finished agent starts brings it back.
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Mapping
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from agentplane.domain.agents import finished_record
from agentplane.domain.talk import HUMAN
from agentplane.services.clock import Clock, iso, parse_iso, utc_now
from agentplane.services.roles import welcome_back
from agentplane.storage.db import read_connection, try_write_connection
from agentplane.storage.repositories import agents as agents_repo

__all__ = ["record_activity"]

_log = logging.getLogger(__name__)
_EVERY = timedelta(seconds=60)


def record_activity(
    state_dir: Path,
    agent_id: str,
    *,
    clock: Clock = utc_now,
    started: datetime | None = None,
    revives: bool = True,
) -> None:
    """Move ``agents.last_seen`` to now when it is a minute old or more.

    An unknown id and the human are ignored. The declared status is left as it is. A
    finished agent is back when the command began, at ``started``, after it was finished;
    ``revives`` is False for an editor hook and for ``listen``, which handles it itself.
    """
    agent_id = agent_id.strip()
    if not agent_id or agent_id == HUMAN:
        return
    try:
        now = clock()
        with read_connection(state_dir) as conn:
            agent = agents_repo.get_agent(conn, agent_id)
        if agent is None:
            return
        began = started or now
        back = revives and _finished_before(agent, began)
        seen = parse_iso(agent["last_seen"])
        if not back and seen is not None and now - seen < _EVERY:
            return
        with try_write_connection(state_dir) as conn:
            # Read again: a master may have finished it since.
            if back and _finished_before(agents_repo.get_agent(conn, agent_id) or {}, began):
                welcome_back(conn, agent_id, now=iso(now))
            agents_repo.touch_agent(conn, agent_id, status=None, session_ref=None, now=iso(now))
    except (sqlite3.Error, OSError, ValueError) as exc:
        _log.debug("activity of %s not recorded: %s", agent_id, exc)


def _finished_before(agent: Mapping[str, Any], began: datetime) -> bool:
    record = finished_record(agent)
    at = parse_iso(str(record.get("at") or "")) if record else None
    return at is not None and began > at
