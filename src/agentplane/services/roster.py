"""Old agents: which ones lists hide, and how a master or the human removes them.

An agent is old when it has not been seen for ``OLD_AFTER``, nothing open waits on it and
its listener is not up. Nothing is removed automatically.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

from agentplane.domain.agents import OLD_AFTER, is_old
from agentplane.domain.talk import HUMAN
from agentplane.services import bus
from agentplane.services.clock import Clock, iso, parse_iso, utc_now
from agentplane.services.ports import ListenerHealth
from agentplane.services.roles import HumanVia, is_moderator
from agentplane.storage.db import write_connection
from agentplane.storage.repositories import agents as agents_repo
from agentplane.storage.repositories import monitor as monitor_repo
from agentplane.storage.repositories import settings as settings_repo

__all__ = ["old_agents", "remove_agent", "remove_old_agents"]

_SHOWN_ITEMS = 5


def _open_work(conn: sqlite3.Connection) -> dict[str, list[str]]:
    held = agents_repo.open_work(conn)
    for key in ("qa_agent", "master_address"):
        named = settings_repo.get_setting(conn, key).strip()
        if named:
            held.setdefault(named, []).append(f"setting {key}")
    return held


def _last_seen(agent: Mapping[str, Any], presence: Mapping[str, Any]) -> datetime | None:
    times = (parse_iso(agent.get("last_seen")), parse_iso(presence.get("last_event_at")))
    return max((t for t in times if t is not None), default=None)


def old_agents(
    conn: sqlite3.Connection, *, now: datetime, listener_health: ListenerHealth | None
) -> set[str]:
    """Ids of the registered or observed agents that are old."""
    agents = monitor_repo.all_agents(conn)
    presence = monitor_repo.all_presence(conn)
    held = _open_work(conn)
    old: set[str] = set()
    for agent_id in set(agents) | set(presence):
        agent = agents.get(agent_id, {})
        if agent_id == HUMAN or agent.get("tier") == "human" or agent_id in held:
            continue
        if not is_old(_last_seen(agent, presence.get(agent_id, {})), now):
            continue
        if listener_health and listener_health.state(agent_id).get("health") == "up":
            continue
        old.add(agent_id)
    return old


def _require_remover(conn: sqlite3.Connection, actor: str, human_via: HumanVia | None) -> None:
    if human_via is None and (actor in ("", HUMAN) or not is_moderator(conn, actor)):
        raise PermissionError(
            "only a master or the human can remove an agent: pass --as <master-id>, "
            "or use the dashboard"
        )


def _human_only(conn: sqlite3.Connection, agent_id: str) -> str | None:
    """Why only the human may remove this agent, or None."""
    agent = agents_repo.get_agent(conn, agent_id) or {}
    if agent.get("tier") == "master":
        return "only the human can remove a master"
    if agent.get("status") == "quarantined":
        return "only the human can remove a quarantined agent"
    return None


def _remove(conn: sqlite3.Connection, agent_ids: list[str], *, by: str, now: str) -> None:
    """Delete the agents and record who removed them, with their role and tier."""
    removed = []
    for agent_id in agent_ids:
        agent = agents_repo.get_agent(conn, agent_id) or {}
        kept = {key: agent.get(key) for key in ("role", "tier", "last_seen")}
        removed.append({"agent_id": agent_id, **kept})
        agents_repo.delete_agent(conn, agent_id, now=now)
    bus.publish(
        conn,
        channel="system",
        from_agent=by,
        to_agent="all",
        kind="agent.removed",
        summary=f"{by} removed {len(agent_ids)} old agent(s): {', '.join(agent_ids)}",
        payload={"agents": removed, "by": by},
        now=now,
    )


def remove_agent(
    state_dir: Path,
    agent_id: str,
    *,
    actor: str,
    human_via: HumanVia | None,
    listener_health: ListenerHealth | None = None,
    clock: Clock | None = None,
) -> dict[str, Any]:
    """Remove one old agent. A master may not remove a master or a quarantined agent."""
    now = (clock or utc_now)()
    with write_connection(state_dir) as conn:
        _require_remover(conn, actor, human_via)
        known = agents_repo.get_agent(conn, agent_id) or monitor_repo.get_presence(conn, agent_id)
        if known is None:
            raise KeyError(f"unknown agent: {agent_id}")
        held = _open_work(conn).get(agent_id)
        if held:
            more = f" and {len(held) - _SHOWN_ITEMS} more" if len(held) > _SHOWN_ITEMS else ""
            raise ValueError(
                f"cannot remove {agent_id}: it has open work: "
                f"{', '.join(held[:_SHOWN_ITEMS])}{more}"
            )
        if agent_id not in old_agents(conn, now=now, listener_health=listener_health):
            raise ValueError(
                f"cannot remove {agent_id}: it was seen in the last {OLD_AFTER.days} days, "
                "or its listener is up"
            )
        reason = None if human_via else _human_only(conn, agent_id)
        if reason:
            raise PermissionError(f"cannot remove {agent_id}: {reason}")
        _remove(conn, [agent_id], by=HUMAN if human_via else actor, now=iso(now))
    return {"removed": [agent_id]}


def remove_old_agents(
    state_dir: Path,
    *,
    actor: str,
    human_via: HumanVia | None,
    listener_health: ListenerHealth | None = None,
    clock: Clock | None = None,
) -> dict[str, Any]:
    """Remove every old agent this caller may remove, and say why the others were kept."""
    now = (clock or utc_now)()
    with write_connection(state_dir) as conn:
        _require_remover(conn, actor, human_via)
        removed: list[str] = []
        kept: list[dict[str, str]] = []
        for agent_id in sorted(old_agents(conn, now=now, listener_health=listener_health)):
            reason = None if human_via else _human_only(conn, agent_id)
            if reason:
                kept.append({"agent_id": agent_id, "reason": reason})
            else:
                removed.append(agent_id)
        if removed:
            _remove(conn, removed, by=HUMAN if human_via else actor, now=iso(now))
    return {"removed": removed, "kept": kept}
