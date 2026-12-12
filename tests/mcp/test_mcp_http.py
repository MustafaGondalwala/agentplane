"""Tests for MCP over HTTP ``POST /mcp/{project}`` (docs/design/mcp.md, ADR-0003)."""

from __future__ import annotations

import http.client
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agentplane.api.auth import AuthManager
from agentplane.api.routes import ApiRouter
from agentplane.api.server import DaemonServer
from agentplane.cli.project import add_project
from agentplane.mcp.http import McpHttpHandler
from agentplane.storage.db import read_connection, write_connection
from agentplane.storage.repositories import agents as agents_repo

START = datetime(2026, 12, 6, 10, 0, tzinfo=UTC)


def _post_mcp(
    port: int, path: str, body: dict[str, Any], *, agent: str | None = None
) -> tuple[int, dict[str, Any]]:
    headers = {"Authorization": "Bearer tok", "Content-Type": "application/json"}
    if agent:
        headers["X-AgentPlane-Agent"] = agent
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.request("POST", path, body=json.dumps(body).encode("utf-8"), headers=headers)
        resp = conn.getresponse()
        return resp.status, json.loads(resp.read().decode("utf-8"))
    finally:
        conn.close()


def test_mcp_http_binding_envelope_and_ack_rules(tmp_path: Path) -> None:
    cfg = tmp_path / "config.toml"
    repo = tmp_path / "demo"
    (repo / ".agentplane").mkdir(parents=True)
    with write_connection(repo / ".agentplane") as conn:
        for aid, tier in (("master", "master"), ("ap-core", "lead")):
            agents_repo.upsert_agent(
                conn,
                agent_id=aid,
                role="coding",
                tier=tier,
                parent_agent=None,
                runtime="claude",
                session_ref=None,
                status="idle",
                owned_paths=[],
                metadata={},
                now=START.isoformat(),
            )
    add_project(repo, project_id="demo", name="Demo", config_path=cfg)

    srv = DaemonServer(
        port=0,
        auth=AuthManager("tok", clock=lambda: START),
        router=ApiRouter(config_path=cfg, clock=lambda: START),
        mcp_handler=McpHttpHandler(config_path=cfg, clock=lambda: START),
    )
    srv.start_background()
    try:
        # Bare /mcp refused (ADR-0003 §5)
        st_bare, b_bare = _post_mcp(
            srv.port, "/mcp", {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
        )
        assert st_bare == 400
        assert b_bare["error"]["code"] == "project_required"

        # initialize & tools/list
        st_init, b_init = _post_mcp(
            srv.port, "/mcp/demo", {"jsonrpc": "2.0", "id": 1, "method": "initialize"}
        )
        assert st_init == 200
        assert b_init["result"]["serverInfo"]["name"] == "agentplane"

        st_list, b_list = _post_mcp(
            srv.port, "/mcp/demo", {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}
        )
        assert st_list == 200
        assert {t["name"] for t in b_list["result"]["tools"]} == {
            "plane_ask",
            "plane_ticket",
            "plane_task",
            "plane_bus",
            "plane_master",
            "plane_knowledge",
            "plane_health",
            "plane_context",
        }
        st_health, b_health = _post_mcp(
            srv.port,
            "/mcp/demo",
            {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "plane_health"}},
            agent="master",
        )
        assert st_health == 200
        health_env = json.loads(b_health["result"]["content"][0]["text"])
        assert health_env["project"]["id"] == "demo"
        assert "agents" in health_env["result"]

        # Foreign project_id refused -> 409 project_mismatch
        st_mis, b_mis = _post_mcp(
            srv.port,
            "/mcp/demo",
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {
                    "name": "plane_bus",
                    "arguments": {"action": "sync", "project_id": "other"},
                },
            },
            agent="ap-core",
        )
        assert st_mis == 409
        assert b_mis["error"]["code"] == "project_mismatch"

        # Unbound/unregistered agent refused -> 401 unauthorized
        st_unauth, _ = _post_mcp(
            srv.port,
            "/mcp/demo",
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {"name": "plane_bus", "arguments": {"action": "sync"}},
            },
            agent="stranger",
        )
        assert st_unauth == 401

        # plane_ask + ack-first + envelope
        st_ask, b_ask = _post_mcp(
            srv.port,
            "/mcp/demo",
            {
                "jsonrpc": "2.0",
                "id": 5,
                "method": "tools/call",
                "params": {
                    "name": "plane_ask",
                    "arguments": {"action": "ask", "to_agent": "ap-core", "question": "ping?"},
                },
            },
            agent="master",
        )
        assert st_ask == 200
        env = json.loads(b_ask["result"]["content"][0]["text"])
        assert env["project"]["id"] == "demo"
        assert "_plane_delta" in env
        tid = env["result"]["thread_id"]

        # working without eta_minutes -> 422 ack_required
        st_eta, b_eta = _post_mcp(
            srv.port,
            "/mcp/demo",
            {
                "jsonrpc": "2.0",
                "id": 6,
                "method": "tools/call",
                "params": {
                    "name": "plane_ask",
                    "arguments": {
                        "action": "reply",
                        "thread_id": tid,
                        "status": "working",
                        "body": "checking",
                    },
                },
            },
            agent="ap-core",
        )
        assert st_eta == 422
        assert b_eta["error"]["code"] == "ack_required"
    finally:
        srv.stop()


class _UpListeners:
    def state(self, agent_id: str) -> dict[str, object]:
        return {"health": "up", "down_since": None}


class _LocalMlJobs:
    def crashed_jobs(self) -> dict[str, list[str]]:
        return {}

    def local_ml_agents(self) -> set[str]:
        return {"master"}


def test_mcp_health_matches_the_http_health_ports(tmp_path: Path) -> None:
    listeners = _UpListeners()
    jobs = _LocalMlJobs()
    cfg = tmp_path / "config.toml"
    repo = tmp_path / "demo"
    (repo / ".agentplane").mkdir(parents=True)
    with write_connection(repo / ".agentplane") as conn:
        agents_repo.upsert_agent(
            conn,
            agent_id="master",
            role="coding",
            tier="master",
            parent_agent=None,
            runtime="claude",
            session_ref=None,
            status="idle",
            owned_paths=[],
            metadata={},
            now=START.isoformat(),
        )
    add_project(repo, project_id="demo", name="Demo", config_path=cfg)
    srv = DaemonServer(
        port=0,
        auth=AuthManager("tok", clock=lambda: START),
        router=ApiRouter(
            config_path=cfg,
            clock=lambda: START,
            listeners=lambda _state: listeners,
            background_jobs=jobs,
        ),
        mcp_handler=McpHttpHandler(
            config_path=cfg,
            clock=lambda: START,
            listeners=lambda _state: listeners,
            background_jobs=jobs,
        ),
    )
    srv.start_background()
    try:
        http_conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=5)
        http_conn.request(
            "GET", "/v1/projects/demo/health", headers={"Authorization": "Bearer tok"}
        )
        http_resp = http_conn.getresponse()
        http_body = json.loads(http_resp.read().decode("utf-8"))
        http_conn.close()
        assert http_resp.status == 200
        st_health, b_health = _post_mcp(
            srv.port,
            "/mcp/demo",
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "plane_health"}},
            agent="master",
        )
        assert st_health == 200
        mcp_health = json.loads(b_health["result"]["content"][0]["text"])["result"]
        assert mcp_health["agents"] == http_body["health"]["agents"]
        master = next(a for a in mcp_health["agents"] if a["agent_id"] == "master")
        assert master["listener"] == "up"
        assert master["heavy_job"] is True
    finally:
        srv.stop()


def test_mcp_creates_and_lists_goals_as_the_session_agent(tmp_path: Path) -> None:
    cfg = tmp_path / "config.toml"
    repo = tmp_path / "demo"
    (repo / ".agentplane").mkdir(parents=True)
    with write_connection(repo / ".agentplane") as conn:
        agents_repo.upsert_agent(
            conn,
            agent_id="master",
            role="coding",
            tier="master",
            parent_agent=None,
            runtime="claude",
            session_ref=None,
            status="idle",
            owned_paths=[],
            metadata={},
            now=START.isoformat(),
        )
    add_project(repo, project_id="demo", name="Demo", config_path=cfg)
    handler = McpHttpHandler(config_path=cfg, clock=lambda: START)

    def call(**arguments: object) -> dict[str, object]:
        status, body = handler.handle_http(
            "demo",
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "plane_task", "arguments": arguments},
            },
            agent_id="master",
        )
        assert status == 200
        return body

    made = json.loads(
        call(action="create_goal", title="Ship it", created_by="human")["result"]["content"][0][
            "text"
        ]
    )
    listed = json.loads(call(action="list_goals", status="todo")["result"]["content"][0]["text"])

    assert [g["goal_id"] for g in listed["result"]] == [made["result"]["goal_id"]]
    with read_connection(repo / ".agentplane") as conn:
        creators = [
            row["from_agent"]
            for row in conn.execute("SELECT from_agent FROM events WHERE kind = 'goal.created'")
        ]
    assert creators == ["master"]
    assert "goal title is required" in call(action="create_goal", title=" ")["error"]["message"]
