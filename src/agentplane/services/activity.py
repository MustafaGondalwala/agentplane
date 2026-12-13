"""Record that an agent is alive: it ran a command or made a call.

Called once at each entry point (CLI, REST, MCP), never by a command itself. It reads
without a lock, writes at most once a minute, never waits for a busy database, and never
fails the command that was run.
"""

from __future__ import annotations

import logging
import sqlite3
from datetime import timedelta
from pathlib import Path

from agentplane.domain.talk import HUMAN
from agentplane.services.clock import Clock, iso, parse_iso, utc_now
from agentplane.storage.db import read_connection, try_write_connection
from agentplane.storage.repositories import agents as agents_repo

__all__ = ["record_activity"]

_log = logging.getLogger(__name__)
_EVERY = timedelta(seconds=60)


def record_activity(state_dir: Path, agent_id: str, *, clock: Clock = utc_now) -> None:
    """Move ``agents.last_seen`` to now when it is a minute old or more.

    An unknown id and the human are ignored. The declared status is left as it is.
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
        seen = parse_iso(agent["last_seen"])
        if seen is not None and now - seen < _EVERY:
            return
        with try_write_connection(state_dir) as conn:
            agents_repo.touch_agent(conn, agent_id, status=None, session_ref=None, now=iso(now))
    except (sqlite3.Error, OSError, ValueError) as exc:
        _log.debug("activity of %s not recorded: %s", agent_id, exc)
