"""Who may moderate, and who may change the settings that grant rights (ADR-0008).

A moderator is the human or a registered agent with tier ``master``. ``master_address``
is only a delivery address. ``qa_agent`` has no built-in default: when it is not set,
only a human can act as QA.

This guards the plane's own interfaces against mistakes. It is not a security boundary
between processes of one operating-system user.
"""

from __future__ import annotations

import sqlite3
from typing import Final, Literal

from agentplane.domain.talk import HUMAN
from agentplane.services import bus
from agentplane.storage.repositories.agents import get_agent
from agentplane.storage.repositories.settings import get_setting, set_setting

__all__ = [
    "HUMAN_ONLY_SETTINGS",
    "HumanVia",
    "change_setting",
    "is_moderator",
    "master_address",
    "qa_agent",
]

HumanVia = Literal["dashboard", "terminal"]
"""How an interface established that the caller is the human."""

HUMAN_ONLY_SETTINGS: Final[tuple[str, ...]] = (
    "qa_agent",
    "master_address",
    "index.allow_remote",
    "knowledge.require_report",
)


def master_address(conn: sqlite3.Connection) -> str:
    return get_setting(conn, "master_address") or "master"


def qa_agent(conn: sqlite3.Connection) -> str | None:
    """The configured QA agent id, or None when the project has not set one."""
    value = get_setting(conn, "qa_agent").strip()
    return value or None


def is_moderator(conn: sqlite3.Connection, actor: str) -> bool:
    if actor == HUMAN:
        return True
    agent = get_agent(conn, actor)
    return bool(agent and agent["tier"] == "master")


def change_setting(
    conn: sqlite3.Connection, key: str, value: str, *, human_via: HumanVia | None, now: str
) -> None:
    """Store a setting. ``HUMAN_ONLY_SETTINGS`` need the human and publish an event.

    ``human_via`` is None for every caller that is not the human.
    """
    if key not in HUMAN_ONLY_SETTINGS:
        set_setting(conn, key, value, now=now)
        return
    if human_via is None:
        raise PermissionError(
            f"only the human can set {key}: use a dashboard session, or run "
            f"'agentplane settings set {key} <value>' at an interactive terminal"
        )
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
