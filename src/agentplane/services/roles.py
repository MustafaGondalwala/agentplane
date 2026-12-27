"""Who may moderate, and who may change the settings that grant rights (ADR-0008).

A moderator is the human or a registered agent with tier ``master``. Only the human gives
or removes that tier; it stays with the agent id across registrations. ``master_address``
is only a delivery address. ``qa_agent`` has no built-in default: when it is not set,
only a human can act as QA.

This guards the plane's own interfaces against mistakes. It is not a security boundary
between processes of one operating-system user.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any, Final, Literal

from agentplane.domain import protected
from agentplane.domain.agents import FINISHED, PLANE_TIERS, finished_record, validate_agent_id
from agentplane.domain.talk import HUMAN
from agentplane.services import bus
from agentplane.services.clock import parse_iso, utc_now
from agentplane.storage.repositories.agents import (
    clear_finished,
    get_agent,
    list_agents,
    set_tier,
    upsert_agent,
)
from agentplane.storage.repositories.events import latest_seq, poll_events, set_cursor
from agentplane.storage.repositories.monitor import all_presence
from agentplane.storage.repositories.settings import get_setting, set_setting
from agentplane.storage.repositories.workflow import tasks_for_agent_sync

__all__ = [
    "HUMAN_ONLY_SETTINGS",
    "MASTER_PERMISSION",
    "MASTER_PERMISSIONS",
    "HumanVia",
    "change_setting",
    "grant_tier",
    "is_moderator",
    "master_address",
    "qa_agent",
    "register_agent",
    "registered_master",
    "switch_permission_off",
]

HumanVia = Literal["dashboard", "terminal"]
"""How an interface established that the caller is the human."""

MASTER_PERMISSION: Final = "master.permission"
MASTER_PERMISSIONS: Final[tuple[str, ...]] = ("off", "approve", "approve_and_merge")
# Whether the master may keep, merge and drop lessons. Off until the human switches it on.
MASTER_LESSONS: Final = "knowledge.master_lessons"

HUMAN_ONLY_SETTINGS: Final[tuple[str, ...]] = (
    "qa_agent",
    "master_address",
    "index.allow_remote",
    "knowledge.require_report",
    "usage.read_transcripts",
    "usage.read_antigravity",
    protected.SETTING,
    MASTER_PERMISSION,
    MASTER_LESSONS,
    "notify.desktop",
    "merge.check",
    "master.small_max_files",
    "master.small_max_lines",
)


def master_address(conn: sqlite3.Connection) -> str:
    return get_setting(conn, "master_address") or "master"


def registered_master(
    conn: sqlite3.Connection,
    me: str = "",
    *,
    created_by: str | None = None,
    now: datetime | None = None,
) -> str | None:
    """The master agent to address, from the registry.

    ``me`` when it is a master. Else ``created_by`` (the master that made the task) when
    it is live: not offline, stale or quarantined. Else the live master active most
    recently. With none live, the one active most recently that is not offline or
    quarantined. Else, when no activity tells them apart, the first master. None when no
    master is registered; callers pick their own fallback (the ``master_address`` alias
    is not a registered agent and may not review).
    """
    if me and me != HUMAN and is_moderator(conn, me):
        return me
    masters = [row for row in list_agents(conn) if row["tier"] == "master"]
    if not masters:
        return None
    presence = all_presence(conn)
    current = now or utc_now()
    stale_after = timedelta(minutes=float(get_setting(conn, "stuck_stale_minutes") or 60))
    present: list[tuple[datetime, str]] = []
    live: list[tuple[datetime, str]] = []
    for row in masters:
        agent_id = str(row["agent_id"])
        seen = parse_iso(row["last_seen"])
        beat = presence.get(agent_id, {})
        event = parse_iso(beat.get("last_event_at"))
        ended = beat.get("state") == "offline" and event and (seen is None or event >= seen)
        if row["status"] in ("offline", "quarantined", FINISHED) or ended:
            continue
        activity = max((t for t in (seen, event) if t), default=None)
        if activity is None:
            continue
        present.append((activity, agent_id))
        if row["status"] != "stale" and current - activity < stale_after:
            live.append((activity, agent_id))
    if any(agent_id == created_by for _, agent_id in live):
        return created_by
    best = live or present
    if best:
        return max(best, key=lambda item: item[0])[1]
    unfinished = [row for row in masters if row["status"] != FINISHED]
    return str((unfinished or masters)[0]["agent_id"])


def welcome_back(conn: sqlite3.Connection, agent_id: str, *, now: str) -> None:
    """A finished agent that shows up again is back, with the same rights; say so."""
    if clear_finished(conn, agent_id):
        _publish_return(conn, agent_id, now)


def _publish_return(conn: sqlite3.Connection, agent_id: str, now: str) -> None:
    bus.publish(
        conn,
        channel="system",
        from_agent=agent_id,
        to_agent=master_address(conn),
        kind="agent.returned",
        summary=f"{agent_id} is back",
        payload={"agent_id": agent_id},
        now=now,
    )


def qa_agent(conn: sqlite3.Connection) -> str | None:
    """The configured QA agent id, or None when the project has not set one."""
    value = get_setting(conn, "qa_agent").strip()
    return value or None


def is_moderator(conn: sqlite3.Connection, actor: str) -> bool:
    if actor == HUMAN:
        return True
    agent = get_agent(conn, actor)
    return bool(agent and agent["tier"] == "master")


def switch_permission_off(conn: sqlite3.Connection, *, by: str, now: str) -> None:
    """Turn the master permission off after a failed check on main. The human turns it on again."""
    old = get_setting(conn, MASTER_PERMISSION)
    if old == "off":
        return
    set_setting(conn, MASTER_PERMISSION, "off", now=now)
    bus.publish(
        conn,
        channel="system",
        from_agent=by or HUMAN,
        to_agent="all",
        kind="role.setting_changed",
        summary=f"{MASTER_PERMISSION} changed from {old!r} to 'off' (failed check on main)",
        payload={"key": MASTER_PERMISSION, "old": old, "new": "off", "via": "merge"},
        now=now,
    )


def change_setting(
    conn: sqlite3.Connection, key: str, value: str, *, human_via: HumanVia | None, now: str
) -> None:
    """Store a setting. ``HUMAN_ONLY_SETTINGS`` need the human and publish an event.

    ``human_via`` is None for every caller that is not the human. Raising the master
    permission needs a dashboard session; a terminal can only switch it off.
    """
    if key not in HUMAN_ONLY_SETTINGS:
        set_setting(conn, key, value, now=now)
        return
    if human_via is None:
        raise PermissionError(
            f"only the human can set {key}: use a dashboard session, or run "
            f"'agentplane settings set {key} <value>' at an interactive terminal"
        )
    if key == MASTER_PERMISSION:
        if value not in MASTER_PERMISSIONS:
            raise ValueError(f"{key} must be one of {MASTER_PERMISSIONS}")
        if value != "off" and human_via != "dashboard":
            raise PermissionError(f"only the human can raise {key}: use a dashboard session")
    if key == MASTER_LESSONS and value not in ("on", "off"):
        raise ValueError(f"{key} must be on or off")
    if key == "notify.desktop" and value not in ("on", "off"):
        raise ValueError("notify.desktop must be on or off")
    if key == protected.SETTING:
        value = ",".join(protected.parse_protected_list(value))
    old = get_setting(conn, key)
    set_setting(conn, key, value, now=now)
    if old != value:
        bus.publish(
            conn,
            channel="system",
            from_agent=HUMAN,
            to_agent="all",
            kind="role.setting_changed",
            summary=f"{key} changed from {old!r} to {value!r} ({human_via})",
            payload={"key": key, "old": old, "new": value, "via": human_via},
            now=now,
        )


def _first_cursor(conn: sqlite3.Connection, agent_id: str) -> int:
    """Where a new agent starts reading: the latest event, or just before the first one
    sent to it about a task that is still open, so that a ``listen`` wakes for it."""
    start = latest_seq(conn)
    for task in tasks_for_agent_sync(conn, agent_id):
        _, rows = poll_events(
            conn,
            from_seq=0,
            addresses=[agent_id],
            exclude_sender=agent_id,
            channels=[],
            task_id=str(task["task_id"]),
            limit=1,
        )
        if rows:
            start = min(start, int(rows[0]["seq"]) - 1)
    return start


def register_agent(
    conn: sqlite3.Connection,
    *,
    agent_id: str,
    role: str,
    tier: str | None,
    parent_agent: str | None,
    runtime: str,
    session_ref: str | None,
    status: str,
    owned_paths: Sequence[str],
    metadata: dict[str, Any],
    human_via: HumanVia | None,
    now: str,
) -> dict[str, Any]:
    """Register or re-register an agent. Without ``tier`` the stored one is kept.

    A new agent does not read the history: it starts at the latest event, or before the
    first one about an open task of its own. Open threads and tickets reach it through its
    inbox.

    Changing whether the agent is a ``master`` needs the human.
    """
    existing = get_agent(conn, agent_id)
    if existing is None:
        validate_agent_id(agent_id)
    old = str(existing["tier"]) if existing else None
    new = tier or old or "worker"
    changes_master = (old == "master") != (new == "master")
    if changes_master and human_via is None:
        raise PermissionError(
            "only the human can give or remove tier master: register without it, then run "
            f"'agentplane agent grant {agent_id} --tier {new}' at an interactive terminal, "
            "or use a dashboard session"
        )
    row = upsert_agent(
        conn,
        agent_id=agent_id,
        role=role,
        tier=new,
        parent_agent=parent_agent,
        runtime=runtime,
        session_ref=session_ref,
        status=status,
        owned_paths=owned_paths,
        metadata=metadata,
        now=now,
    )
    if existing is None:
        set_cursor(conn, agent_id, _first_cursor(conn, agent_id), now=now)
    elif finished_record(existing):
        _publish_return(conn, agent_id, now)
    if changes_master and human_via is not None:
        _publish_tier(conn, agent_id, old, new, human_via, now)
    return row


def grant_tier(
    conn: sqlite3.Connection,
    agent_id: str,
    tier: str,
    *,
    human_via: HumanVia | None,
    now: str,
) -> dict[str, Any]:
    """Set a registered agent's tier. Only the human uses this route."""
    if human_via is None:
        raise PermissionError(
            "only the human can grant a tier: run "
            f"'agentplane agent grant {agent_id} --tier {tier}' at an interactive terminal, "
            "or use a dashboard session"
        )
    if tier not in PLANE_TIERS:
        raise ValueError(f"tier must be one of {', '.join(PLANE_TIERS)}")
    existing = get_agent(conn, agent_id)
    if existing is None:
        raise KeyError(f"unknown agent: {agent_id}; register it first")
    old = str(existing["tier"])
    if old != tier:
        set_tier(conn, agent_id, tier)
        _publish_tier(conn, agent_id, old, tier, human_via, now)
    return {**existing, "tier": tier}


def _publish_tier(
    conn: sqlite3.Connection,
    agent_id: str,
    old: str | None,
    new: str,
    via: HumanVia,
    now: str,
) -> None:
    bus.publish(
        conn,
        channel="system",
        from_agent=HUMAN,
        to_agent="all",
        kind="role.tier_changed",
        summary=f"{agent_id} tier changed from {old or 'none'} to {new} ({via})",
        payload={"agent_id": agent_id, "old": old, "new": new, "via": via},
        now=now,
    )
