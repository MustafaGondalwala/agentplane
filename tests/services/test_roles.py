"""Roles: moderators, the master address and the QA agent with no built-in default."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from agentplane.services.roles import (
    change_setting,
    is_moderator,
    master_address,
    qa_agent,
    registered_master,
)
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


def test_moderators_are_humans_and_master_tier_agents(tmp_path: Path) -> None:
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
        assert is_moderator(conn, "master") is False
        assert is_moderator(conn, "dev-mcp-agent-1") is True
        assert is_moderator(conn, "ap-core") is False


NOW = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)


def _master_agent(
    conn: sqlite3.Connection, agent_id: str, *, minutes_ago: int, status: str
) -> None:
    agents.upsert_agent(
        conn,
        agent_id=agent_id,
        role="coordination",
        tier="master",
        parent_agent=None,
        runtime="cli",
        session_ref=None,
        status=status,
        owned_paths=[],
        metadata={},
        now=(NOW - timedelta(minutes=minutes_ago)).isoformat(),
    )


@pytest.mark.parametrize(
    ("creator_status", "expected"),
    [("idle", "old"), ("stale", "new"), ("offline", "new"), ("quarantined", "new")],
)
def test_the_master_that_made_the_task_comes_first(
    tmp_path: Path, creator_status: str, expected: str
) -> None:
    with write_connection(tmp_path) as conn:
        _master_agent(conn, "old", minutes_ago=30, status=creator_status)
        _master_agent(conn, "new", minutes_ago=1, status="idle")
        assert registered_master(conn, created_by="old", now=NOW) == expected


def test_without_the_creator_the_latest_active_master_is_chosen(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        _master_agent(conn, "first", minutes_ago=30, status="idle")
        _master_agent(conn, "quiet", minutes_ago=90, status="idle")
        _master_agent(conn, "latest", minutes_ago=2, status="idle")
        _master_agent(conn, "gone", minutes_ago=1, status="offline")
        assert registered_master(conn, created_by="nobody", now=NOW) == "latest"
        assert registered_master(conn, "quiet", now=NOW) == "quiet"


def test_with_nobody_live_the_most_recent_master_is_chosen(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        assert registered_master(conn, now=NOW) is None
        _master_agent(conn, "first", minutes_ago=90, status="idle")
        _master_agent(conn, "second", minutes_ago=80, status="stale")
        assert registered_master(conn, now=NOW) == "second"


def test_an_old_creator_does_not_beat_a_live_master(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        _master_agent(conn, "silent", minutes_ago=6 * 24 * 60, status="idle")
        _master_agent(conn, "live", minutes_ago=5, status="idle")
        assert registered_master(conn, created_by="silent", now=NOW) == "live"


def test_with_everyone_quiet_the_creator_that_is_older_does_not_win(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        _master_agent(conn, "old", minutes_ago=6 * 24 * 60, status="idle")
        _master_agent(conn, "recent", minutes_ago=120, status="idle")
        assert registered_master(conn, created_by="old", now=NOW) == "recent"


def test_with_no_activity_known_the_first_master_is_chosen(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        _master_agent(conn, "first", minutes_ago=30, status="offline")
        _master_agent(conn, "second", minutes_ago=5, status="quarantined")
        assert registered_master(conn, now=NOW) == "first"


@pytest.mark.parametrize("bad_id", ["bad\nid", "bad[id]", "bad id", "BadId", "-bad"])
def test_register_agent_refuses_invalid_id(tmp_path: Path, bad_id: str) -> None:
    from agentplane.services.roles import register_agent

    with write_connection(tmp_path) as conn, pytest.raises(ValueError, match="invalid agent id"):
        register_agent(
            conn,
            agent_id=bad_id,
            role="worker",
            tier="worker",
            parent_agent=None,
            runtime="cli",
            session_ref=None,
            status="idle",
            owned_paths=[],
            metadata={},
            human_via=None,
            now=NOW,
        )


def test_legacy_agent_id_already_on_board_keeps_working(tmp_path: Path) -> None:
    from agentplane.services.roles import register_agent
    from agentplane.storage.repositories.agents import get_agent, list_agents, upsert_agent

    with write_connection(tmp_path) as conn:
        upsert_agent(
            conn,
            agent_id="Legacy.Agent",
            role="worker",
            tier="worker",
            parent_agent=None,
            runtime="cli",
            session_ref=None,
            status="idle",
            owned_paths=[],
            metadata={},
            now=NOW,
        )
        assert get_agent(conn, "Legacy.Agent") is not None
        assert [a["agent_id"] for a in list_agents(conn)] == ["Legacy.Agent"]
        reregistered = register_agent(
            conn,
            agent_id="Legacy.Agent",
            role="worker",
            tier=None,
            parent_agent=None,
            runtime="cli",
            session_ref=None,
            status="idle",
            owned_paths=[],
            metadata={},
            human_via=None,
            now=NOW,
        )
        assert reregistered["agent_id"] == "Legacy.Agent"


def test_only_the_human_sets_the_protected_list(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        with pytest.raises(PermissionError):
            change_setting(conn, "protected.paths", "src/a.py", human_via=None, now="t")
        assert settings.get_setting(conn, "protected.paths") == ""

        change_setting(conn, "protected.paths", "./src/a.py, src/b", human_via="terminal", now="t")

        assert settings.get_setting(conn, "protected.paths") == "src/a.py,src/b"


def test_a_bad_protected_list_is_refused_and_the_old_one_kept(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        change_setting(conn, "protected.paths", "src/a.py", human_via="terminal", now="t")

        with pytest.raises(ValueError, match="inside the repository"):
            change_setting(conn, "protected.paths", "../up", human_via="terminal", now="t")

        assert settings.get_setting(conn, "protected.paths") == "src/a.py"


def test_the_master_permission_is_off_until_a_dashboard_session_raises_it(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        assert settings.get_setting(conn, "master.permission") == "off"
        for via in (None, "terminal"):
            for level in ("approve", "approve_and_merge"):
                with pytest.raises(PermissionError):
                    change_setting(conn, "master.permission", level, human_via=via, now="t")
        assert settings.get_setting(conn, "master.permission") == "off"

        change_setting(conn, "master.permission", "approve", human_via="dashboard", now="t")
        assert settings.get_setting(conn, "master.permission") == "approve"
        with pytest.raises(PermissionError):
            change_setting(conn, "master.permission", "off", human_via=None, now="t")
        change_setting(conn, "master.permission", "off", human_via="terminal", now="t")
        assert settings.get_setting(conn, "master.permission") == "off"


def test_an_unknown_master_permission_is_refused(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn, pytest.raises(ValueError, match="must be one of"):
        change_setting(conn, "master.permission", "all", human_via="dashboard", now="t")
