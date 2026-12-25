"""Bind the chat that registers an agent to that agent, so that nobody has to run ``bind``.

Only the session id is stored. A chat is never taken from an agent that is listening,
and an agent that registers another one does not give away its own chat.
"""

from __future__ import annotations

import shlex
import sqlite3
from datetime import datetime, timedelta
from typing import Final

from agentplane.services.clock import iso, parse_iso, utc_now
from agentplane.services.ports import ListenerHealth
from agentplane.storage.repositories import sessions as sessions_repo
from agentplane.storage.repositories import settings as settings_repo

__all__ = ["bind_on_register", "name_in_use_warning", "recent_name_clash"]

_CLASH: Final = "agents.name_clash."
_CLASH_SHOWN: Final = timedelta(hours=24)


def recent_name_clash(conn: sqlite3.Connection, agent_id: str, *, now: datetime) -> str | None:
    """When a second chat last took ``agent_id``, if that was within the last day."""
    found = settings_repo.get_setting(conn, _CLASH + agent_id)
    at = parse_iso(found)
    return found if at is not None and now - at < _CLASH_SHOWN else None


def name_in_use_warning(
    conn: sqlite3.Connection,
    *,
    agent_id: str,
    session_id: str,
    listener_health: ListenerHealth,
) -> str:
    """Why registering ``agent_id`` may take a name another chat is using; empty when not.

    Call it before ``bind_on_register``, which binds this chat to the name. It never refuses.
    """
    if listener_health.state(agent_id)["health"] != "up":
        return ""
    if session_id and sessions_repo.resolve_session(conn, session_id) == agent_id:
        return ""
    now = iso(utc_now())
    settings_repo.set_setting(conn, _CLASH + agent_id, now, now=now)
    return (
        f"{agent_id} is already used by a listening chat. If that is not this chat, two chats "
        "now share one name and only one gets its messages: register with another id."
    )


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
