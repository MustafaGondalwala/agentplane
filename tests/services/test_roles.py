"""Roles: moderators, the master address and the QA agent with no built-in default."""

from __future__ import annotations

from pathlib import Path

from agentplane.services.roles import is_moderator, master_address, qa_agent
from agentplane.storage.db import write_connection
from agentplane.storage.repositories import agents, settings


def test_qa_agent_has_no_built_in_default(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        assert qa_agent(conn) is None
        settings.set_setting(conn, "qa_agent", " ap-qa ", now="t")
        assert qa_agent(conn) == "ap-qa"


def test_master_address_defaults_to_master(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        assert master_address(conn) == "master"


def test_moderators_are_humans_the_master_address_and_master_tier_agents(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        agents.upsert_agent(
            conn,
            agent_id="dev-mcp-agent-1",
            role="coding",
            tier="master",
            parent_agent=None,
            runtime="claude",
            session_ref=None,
            status="active",
            owned_paths=[],
            metadata={},
            now="t",
        )
        agents.upsert_agent(
            conn,
            agent_id="ap-core",
            role="coding",
            tier="lead",
            parent_agent=None,
            runtime="claude",
            session_ref=None,
            status="active",
            owned_paths=[],
            metadata={},
            now="t",
        )
        assert is_moderator(conn, "human") is True
        assert is_moderator(conn, "master") is True
        assert is_moderator(conn, "dev-mcp-agent-1") is True
        assert is_moderator(conn, "ap-core") is False
