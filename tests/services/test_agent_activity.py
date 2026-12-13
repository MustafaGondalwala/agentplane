"""Commands and calls of a registered agent count as activity."""

from __future__ import annotations

import sqlite3
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from agentplane.api.routes import ApiRouter
from agentplane.cli.main import main
from agentplane.cli.project import add_project
from agentplane.mcp.http import McpHttpHandler
from agentplane.services.activity import record_activity
from agentplane.storage.db import database_file, read_connection, write_connection
from agentplane.storage.repositories import agents

OLD = "2026-12-01T00:00:00+00:00"
NOW = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)


def _project(tmp_path: Path, status: str = "idle") -> Path:
    repo = tmp_path / "demo"
    (repo / ".agentplane").mkdir(parents=True)
    with write_connection(repo / ".agentplane") as conn:
        agents.upsert_agent(
            conn,
            agent_id="w1",
            role="coding",
            tier="worker",
            parent_agent=None,
            runtime="cli",
            session_ref=None,
            status=status,
            owned_paths=[],
            metadata={},
            now=OLD,
        )
    return repo


def _seen(repo: Path) -> str:
    with read_connection(repo / ".agentplane") as conn:
        agent = agents.get_agent(conn, "w1")
    assert agent is not None
    return str(agent["last_seen"])


def test_a_cli_command_counts(tmp_path: Path) -> None:
    repo = _project(tmp_path)
    argv = ["--config", str(tmp_path / "c.toml"), "--as", "w1", "sync"]
    assert main(argv, env={}, cwd=repo) == 0
    assert _seen(repo) > OLD


def test_a_rest_call_counts(tmp_path: Path) -> None:
    repo = _project(tmp_path)
    config = tmp_path / "c.toml"
    add_project(repo, project_id="demo", config_path=config)
    router = ApiRouter(config_path=config, clock=lambda: NOW)
    router.handle(
        "POST",
        "/v1/projects/demo/agents/w1/actions/heartbeat",
        body={"status": "busy"},
        auth="bearer",
    )
    assert _seen(repo) > OLD


def test_an_mcp_call_counts(tmp_path: Path) -> None:
    repo = _project(tmp_path)
    config = tmp_path / "c.toml"
    add_project(repo, project_id="demo", config_path=config)
    handler = McpHttpHandler(config_path=config, clock=lambda: NOW)
    call = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "plane_health"}}
    status, _ = handler.handle_http("demo", call, agent_id="w1")
    assert status == 200
    assert _seen(repo) > OLD


def test_a_second_command_within_a_minute_writes_nothing(tmp_path: Path) -> None:
    repo = _project(tmp_path)
    state = repo / ".agentplane"
    record_activity(state, "w1", clock=lambda: NOW)
    first = _seen(repo)
    record_activity(state, "w1", clock=lambda: NOW + timedelta(seconds=59))
    assert _seen(repo) == first
    record_activity(state, "w1", clock=lambda: NOW + timedelta(seconds=60))
    assert _seen(repo) > first


def test_a_busy_database_neither_fails_nor_delays(tmp_path: Path) -> None:
    repo = _project(tmp_path)
    state = repo / ".agentplane"
    holder = sqlite3.connect(database_file(state), isolation_level=None)
    holder.execute("BEGIN IMMEDIATE")
    try:
        started = time.monotonic()
        record_activity(state, "w1", clock=lambda: NOW)
        assert time.monotonic() - started < 1
    finally:
        holder.execute("ROLLBACK")
        holder.close()
    assert _seen(repo) == OLD


@pytest.mark.parametrize("agent_id", ["", "human", "nobody"])
def test_unknown_ids_and_the_human_write_nothing(tmp_path: Path, agent_id: str) -> None:
    repo = _project(tmp_path)
    record_activity(repo / ".agentplane", agent_id, clock=lambda: NOW)
    assert _seen(repo) == OLD
    record_activity(tmp_path / "no-database", "w1", clock=lambda: NOW)


def test_a_quarantined_agent_stays_quarantined(tmp_path: Path) -> None:
    repo = _project(tmp_path, status="quarantined")
    record_activity(repo / ".agentplane", "w1", clock=lambda: NOW)
    with read_connection(repo / ".agentplane") as conn:
        agent = agents.get_agent(conn, "w1")
    assert agent is not None and agent["status"] == "quarantined"


@pytest.mark.parametrize("action", ["nudge", "alert", "quarantine"])
def test_the_target_of_a_call_does_not_count_as_active(tmp_path: Path, action: str) -> None:
    repo = _project(tmp_path)
    with write_connection(repo / ".agentplane") as conn:
        agents.upsert_agent(
            conn,
            agent_id="lead",
            role="coordination",
            tier="master",
            parent_agent=None,
            runtime="cli",
            session_ref=None,
            status="idle",
            owned_paths=[],
            metadata={},
            now=OLD,
        )
    config = tmp_path / "c.toml"
    add_project(repo, project_id="demo", config_path=config)
    router = ApiRouter(config_path=config, clock=lambda: NOW)
    body = {"actor": "lead", "agent_id": "w1", "item_id": "i", "target": "w1", "reason": "r"}
    router.handle(
        "POST", f"/v1/projects/demo/controller/actions/{action}", body=body, auth="bearer"
    )

    with read_connection(repo / ".agentplane") as conn:
        lead = agents.get_agent(conn, "lead")
        target = agents.get_agent(conn, "w1")
    assert lead is not None and lead["last_seen"] > OLD
    assert target is not None
    # Quarantine writes the target's row itself; it must not look like the target's work.
    if action != "quarantine":
        assert target["last_seen"] == OLD
    else:
        assert target["status"] == "quarantined"
