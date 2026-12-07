"""Who may moderate: humans, the master role address, and master-tier agents.

``qa_agent`` has no built-in default. When it is not set, only a human can act as QA.
"""

from __future__ import annotations

import sqlite3

from agentplane.domain.talk import HUMAN
from agentplane.storage.repositories.agents import get_agent
from agentplane.storage.repositories.settings import get_setting

__all__ = ["is_moderator", "master_address", "qa_agent"]


def master_address(conn: sqlite3.Connection) -> str:
    return get_setting(conn, "master_address") or "master"


def qa_agent(conn: sqlite3.Connection) -> str | None:
    """The configured QA agent id, or None when the project has not set one."""
    value = get_setting(conn, "qa_agent").strip()
    return value or None


def is_moderator(conn: sqlite3.Connection, actor: str) -> bool:
    if actor == HUMAN:
        return True
    configured = get_setting(conn, "master_address")
    if configured and actor == configured:
        return True
    agent = get_agent(conn, actor)
    return bool(agent and agent["tier"] == "master")
