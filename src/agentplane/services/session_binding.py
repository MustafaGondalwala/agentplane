"""Bind the chat that registers an agent to that agent, so that nobody has to run ``bind``.

Only the session id is stored. A chat is never taken from an agent that is listening,
and an agent that registers another one does not give away its own chat.
"""

from __future__ import annotations

import shlex
import sqlite3

from agentplane.services.ports import ListenerHealth
from agentplane.storage.repositories import sessions as sessions_repo

__all__ = ["bind_on_register"]


def bind_on_register(
    conn: sqlite3.Connection,
    *,
    agent_id: str,
    actor: str,
    session_id: str,
    listener_health: ListenerHealth,
    now: str,
) -> str:
    """Bind ``session_id`` to ``agent_id`` when that is safe, and say what was done.

    ``actor`` is who runs the command; empty when it did not say.
    """
    if not session_id:
        command = f"agentplane bind --agent {shlex.quote(agent_id)} --session <session id>"
        return f"no session id is known, so this chat is not bound. To bind it: {command}"
    if actor and actor != agent_id:
        return f"not bound: {actor} registered another agent and keeps its own chat"
    owner = sessions_repo.resolve_session(conn, session_id)
    if owner not in (None, agent_id) and (
        not actor or listener_health.state(str(owner))["health"] == "up"
    ):
        return f"not bound: this chat belongs to {owner}"
    sessions_repo.bind_session(conn, session_id, agent_id, runtime="claude", now=now)
    return "this chat is bound to the agent"
