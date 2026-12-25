"""Tests for MCP over HTTP ``POST /mcp/{project}`` (docs/design/mcp.md, ADR-0003)."""

from __future__ import annotations

import http.client
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from tests.plan_parts import plain_parts, plain_risks
from tests.task_text import FOR_YOU

from agentplane import __version__
from agentplane.api.auth import AuthManager
from agentplane.api.errors import ForbiddenError, InvalidStatusError, InvalidTransitionError
from agentplane.api.routes import ApiRouter
from agentplane.api.server import DaemonServer
from agentplane.cli.project import add_project
from agentplane.mcp.http import McpHttpHandler
from agentplane.mcp.tools import MCP_TOOLS
from agentplane.services.knowledge import KnowledgeStore
from agentplane.services.workflow import WorkflowEngine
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
        assert b_init["result"]["serverInfo"]["version"] == __version__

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
            "plane_search",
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


def test_mcp_submit_plan_enforces_require_spec_as_the_calling_agent(tmp_path: Path) -> None:
    cfg = tmp_path / "config.toml"
    repo = tmp_path / "demo"
    (repo / ".agentplane").mkdir(parents=True)
    (repo / "mod.py").write_text("def main() -> None:\n    pass\n", encoding="utf-8")
    with write_connection(repo / ".agentplane") as conn:
        agents_repo.upsert_agent(
            conn,
            agent_id="ap-core",
            role="coding",
            tier="lead",
            parent_agent=None,
            runtime="claude",
            session_ref=None,
            status="idle",
            owned_paths=[],
            metadata={},
            now=START.isoformat(),
        )
    add_project(repo, project_id="demo", name="Demo", config_path=cfg)
    flow = WorkflowEngine(repo / ".agentplane", clock=lambda: START)
    task_id = flow.create_task("Spec", "d", for_you=FOR_YOU)["task_id"]
    flow.assign_task(task_id, "ap-core", assigned_by="human")
    handler = McpHttpHandler(config_path=cfg, clock=lambda: START)

    def submit(**overrides: Any) -> dict[str, Any]:
        step = {
            "file": "mod.py",
            "action": "test",
            "where": "after `main`",
            "what": "Cover it.",
            "how": "mod.py:1-2",
            "check": "pytest",
        }
        args: dict[str, Any] = {
            "action": "submit_plan",
            "task_id": task_id,
            "author": "somebody-else",
            "summary": "Cover the main function",
            "steps": [step],
            "inputs": ["mod.py"],
            "outputs": ["test"],
            "test_plan": ["pytest"],
            "files_to_touch": ["mod.py"],
            "require_spec": True,
            "parts": plain_parts(),
            "risks": plain_risks(),
        }
        args.update(overrides)
        call = {"name": "plane_task", "arguments": args}
        _, body = handler.handle_http(
            "demo",
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": call},
            agent_id="ap-core",
        )
        return body

    refused = json.loads(submit(steps=["free text"])["result"]["content"][0]["text"])["result"]
    assert refused["gate"] is None
    assert any("step must be an object" in e for e in refused["validation"]["errors"])

    accepted = json.loads(submit()["result"]["content"][0]["text"])["result"]
    assert accepted["validation"]["errors"] == []
    assert accepted["plan"]["author"] == "ap-core"
    assert accepted["plan"]["require_spec"] is True


@pytest.mark.parametrize(
    "arguments",
    [
        {"agent_id": "master"},
        {"channel": "gate", "kind": "note"},
        {"channel": "system", "kind": "note"},
        {"channel": "chat", "kind": "gate.approved"},
        {"channel": "chat", "kind": " Task.assigned"},
    ],
    ids=["other-identity", "gate", "system", "gate-kind", "task-kind"],
)
def test_mcp_publish_cannot_impersonate(tmp_path: Path, arguments: dict[str, str]) -> None:
    cfg = tmp_path / "config.toml"
    state = tmp_path / "demo" / ".agentplane"
    state.mkdir(parents=True)
    with write_connection(state) as conn:
        for aid in ("master", "ap-core"):
            agents_repo.upsert_agent(
                conn,
                agent_id=aid,
                role="coding",
                tier="lead",
                parent_agent=None,
                runtime="claude",
                session_ref=None,
                status="idle",
                owned_paths=[],
                metadata={},
                now=START.isoformat(),
            )
    add_project(tmp_path / "demo", project_id="demo", config_path=cfg)
    call = {
        "name": "plane_bus",
        "arguments": {"action": "publish", "summary": "s", **arguments},
    }

    with pytest.raises(ForbiddenError):
        McpHttpHandler(config_path=cfg, clock=lambda: START).handle_http(
            "demo",
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": call},
            agent_id="ap-core",
        )
    with read_connection(state) as conn:
        assert conn.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 0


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
    with pytest.raises(InvalidTransitionError, match="parent_id must be a string"):
        call(action="create_goal", title="t", parent_id={"a": 1})
    with pytest.raises(InvalidStatusError, match="goal status"):
        call(action="list_goals", status={"a": 1})


def test_mcp_propose_saves_a_candidate_and_names_a_missing_field(tmp_path: Path) -> None:
    cfg = tmp_path / "config.toml"
    repo = tmp_path / "demo"
    (repo / ".agentplane").mkdir(parents=True)
    (repo / "mod.py").write_text("def main() -> None:\n    pass\n", encoding="utf-8")
    with write_connection(repo / ".agentplane") as conn:
        agents_repo.upsert_agent(
            conn,
            agent_id="ap-core",
            role="coding",
            tier="lead",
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

    def propose(**arguments: Any) -> dict[str, Any]:
        call = {"name": "plane_knowledge", "arguments": {"action": "propose", **arguments}}
        _, body = handler.handle_http(
            "demo",
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": call},
            agent_id="ap-core",
        )
        return body

    refused = propose(summary="Run the gate first", evidence=["mod.py:1-2"])
    assert refused["error"]["code"] == -32602
    assert "title is required" in refused["error"]["message"]

    saved = propose(
        title="Run the gate first",
        summary="The gate must pass before a worker hands in.",
        evidence=["mod.py:1-2"],
    )
    assert "error" not in saved
    rows = [
        json.loads(line)
        for line in (repo / ".agentplane" / "knowledge" / "candidates.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    ]
    assert [row["title"] for row in rows] == ["Run the gate first"]
    assert rows[0]["source"] == "mcp"
    assert rows[0]["author"] == "ap-core"


def test_mcp_propose_works_when_called_as_its_declaration_describes(tmp_path: Path) -> None:
    cfg = tmp_path / "config.toml"
    repo = tmp_path / "demo"
    (repo / ".agentplane").mkdir(parents=True)
    (repo / "mod.py").write_text("def main() -> None:\n    pass\n", encoding="utf-8")
    with write_connection(repo / ".agentplane") as conn:
        agents_repo.upsert_agent(
            conn,
            agent_id="ap-core",
            role="coding",
            tier="lead",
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

    [tool] = [item for item in MCP_TOOLS if item["name"] == "plane_knowledge"]
    props = tool["inputSchema"]["properties"]
    # Build the call from the declaration: the first action, the required fields,
    # the evidence as an array of strings, and the last kind the schema allows.
    arguments: dict[str, Any] = {
        "action": props["action"]["enum"][0],
        "title": "Round trip from the declaration",
        "summary": "The declared schema is enough to save a candidate.",
        "evidence": ["mod.py:1-2"],
        "kind": props["kind"]["enum"][-1],
    }
    assert set(arguments) - {"agent_id"} <= set(props)
    call = {"name": tool["name"], "arguments": arguments}
    _, body = handler.handle_http(
        "demo",
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": call},
        agent_id="ap-core",
    )

    assert "error" not in body
    result = json.loads(body["result"]["content"][0]["text"])["result"]
    assert result["candidate"] == "saved"
    rows = [
        json.loads(line)
        for line in (repo / ".agentplane" / "knowledge" / "candidates.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    ]
    assert [(row["title"], row["kind"]) for row in rows] == [
        ("Round trip from the declaration", "benchmark")
    ]


def _propose_setup(tmp_path: Path) -> tuple[Path, McpHttpHandler]:
    cfg = tmp_path / "config.toml"
    repo = tmp_path / "demo"
    (repo / ".agentplane").mkdir(parents=True)
    (repo / "mod.py").write_text("def main() -> None:\n    pass\n", encoding="utf-8")
    with write_connection(repo / ".agentplane") as conn:
        agents_repo.upsert_agent(
            conn,
            agent_id="ap-core",
            role="coding",
            tier="lead",
            parent_agent=None,
            runtime="claude",
            session_ref=None,
            status="idle",
            owned_paths=[],
            metadata={},
            now=START.isoformat(),
        )
    add_project(repo, project_id="demo", name="Demo", config_path=cfg)
    return repo, McpHttpHandler(config_path=cfg, clock=lambda: START)


def _propose_call(handler: McpHttpHandler, **arguments: Any) -> dict[str, Any]:
    call = {"name": "plane_knowledge", "arguments": {"action": "propose", **arguments}}
    _, body = handler.handle_http(
        "demo",
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": call},
        agent_id="ap-core",
    )
    return body


def test_mcp_propose_says_known_for_a_repeat_and_errors_on_not_saved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, handler = _propose_setup(tmp_path)
    args = {
        "title": "Repeat me",
        "summary": "Same suggestion twice.",
        "evidence": ["mod.py:1-2"],
    }

    first = _propose_call(handler, **args)
    again = _propose_call(handler, **args)

    assert json.loads(first["result"]["content"][0]["text"])["result"]["candidate"] == "saved"
    assert json.loads(again["result"]["content"][0]["text"])["result"]["candidate"] == "known"

    monkeypatch.setattr(KnowledgeStore, "suggest", lambda *_a, **_k: "not_saved")
    refused = _propose_call(handler, **{**args, "title": "Cannot be written"})
    assert refused["error"]["code"] == -32602
    assert "not_saved" in refused["error"]["message"]


def test_mcp_propose_refuses_evidence_that_is_not_a_path(tmp_path: Path) -> None:
    _, handler = _propose_setup(tmp_path)

    body = _propose_call(
        handler,
        title="A link is not a file",
        summary="Only a URL was given.",
        evidence=["https://example.com/doc"],
    )

    assert body["error"]["code"] == -32602
    assert "evidence is required" in body["error"]["message"]
    assert "looks like a repository file path" in body["error"]["message"]


def _raw_mcp_post(
    conn: http.client.HTTPConnection,
    path: str,
    body: dict[str, Any],
    *,
    headers: dict[str, str],
) -> tuple[int, bytes, dict[str, str]]:
    conn.request("POST", path, body=json.dumps(body).encode("utf-8"), headers=headers)
    resp = conn.getresponse()
    raw = resp.read()
    resp_headers = {k.lower(): v for k, v in resp.getheaders()}
    return resp.status, raw, resp_headers


def test_mcp_http_matches_agent_header_case_insensitively(tmp_path: Path) -> None:
    cfg = tmp_path / "config.toml"
    repo = tmp_path / "demo"
    (repo / ".agentplane").mkdir(parents=True)
    with write_connection(repo / ".agentplane") as conn:
        agents_repo.upsert_agent(
            conn,
            agent_id="tester",
            role="coding",
            tier="worker",
            parent_agent=None,
            runtime="cli",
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
        for header_name in ("x-agentplane-agent", "X-AGENTPLANE-AGENT", "X-AgentPlane-Agent"):
            http_conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=5)
            try:
                status, raw, _ = _raw_mcp_post(
                    http_conn,
                    "/mcp/demo",
                    {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "tools/call",
                        "params": {"name": "plane_health"},
                    },
                    headers={
                        "Authorization": "Bearer tok",
                        "Content-Type": "application/json",
                        header_name: "tester",
                    },
                )
            finally:
                http_conn.close()
            assert status == 200, header_name
            parsed = json.loads(raw.decode("utf-8"))
            envelope = json.loads(parsed["result"]["content"][0]["text"])
            assert envelope["_plane_delta"]["agent_id"] == "tester"

        http_conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=5)
        try:
            st_mismatch, raw_mismatch, _ = _raw_mcp_post(
                http_conn,
                "/mcp/demo",
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {
                        "name": "plane_bus",
                        "arguments": {"action": "sync", "agent_id": "other"},
                    },
                },
                headers={
                    "Authorization": "Bearer tok",
                    "Content-Type": "application/json",
                    "x-agentplane-agent": "tester",
                },
            )
            assert st_mismatch == 403
            assert json.loads(raw_mismatch.decode("utf-8"))["error"]["code"] == "forbidden"

            st_human, raw_human, _ = _raw_mcp_post(
                http_conn,
                "/mcp/demo",
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {"name": "plane_ticket", "arguments": {"action": "list"}},
                },
                headers={
                    "Authorization": "Bearer tok",
                    "Content-Type": "application/json",
                    "x-agentplane-agent": "human",
                },
            )
            assert st_human == 403
            assert json.loads(raw_human.decode("utf-8"))["error"]["code"] == "forbidden"
        finally:
            http_conn.close()
    finally:
        srv.stop()


def test_mcp_http_notifications_return_202_with_empty_body(tmp_path: Path) -> None:
    cfg = tmp_path / "config.toml"
    repo = tmp_path / "demo"
    (repo / ".agentplane").mkdir(parents=True)
    with write_connection(repo / ".agentplane") as conn:
        agents_repo.upsert_agent(
            conn,
            agent_id="tester",
            role="coding",
            tier="worker",
            parent_agent=None,
            runtime="cli",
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
    auth_headers = {"Authorization": "Bearer tok", "Content-Type": "application/json"}
    try:
        http_conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=5)
        try:
            st_init_notif, raw_init_notif, hdrs_notif = _raw_mcp_post(
                http_conn,
                "/mcp/demo",
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                headers=auth_headers,
            )
            assert st_init_notif == 202
            assert raw_init_notif == b""
            assert hdrs_notif.get("content-length") == "0"

            # Reuse the same persistent HTTP/1.1 connection right after the 202 empty response.
            st_cancel_notif, raw_cancel_notif, _ = _raw_mcp_post(
                http_conn,
                "/mcp/demo",
                {
                    "jsonrpc": "2.0",
                    "method": "notifications/cancelled",
                    "params": {"requestId": 1},
                },
                headers=auth_headers,
            )
            assert st_cancel_notif == 202
            assert raw_cancel_notif == b""

            st_list, raw_list, _ = _raw_mcp_post(
                http_conn,
                "/mcp/demo",
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                headers=auth_headers,
            )
            assert st_list == 200
            assert "tools" in json.loads(raw_list.decode("utf-8"))["result"]

            # Requests carrying an id (even null) or missing a method are not notifications.
            st_with_null_id, raw_with_null_id, _ = _raw_mcp_post(
                http_conn,
                "/mcp/demo",
                {"jsonrpc": "2.0", "id": None, "method": "notifications/initialized"},
                headers=auth_headers,
            )
            assert st_with_null_id == 200
            assert json.loads(raw_with_null_id.decode("utf-8"))["error"]["code"] == -32601

            st_empty_obj, raw_empty_obj, _ = _raw_mcp_post(
                http_conn,
                "/mcp/demo",
                {},
                headers=auth_headers,
            )
            assert st_empty_obj == 200
            assert json.loads(raw_empty_obj.decode("utf-8"))["error"]["code"] == -32601

            st_bare, raw_bare, _ = _raw_mcp_post(
                http_conn,
                "/mcp",
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                headers=auth_headers,
            )
            assert st_bare == 400
            assert json.loads(raw_bare.decode("utf-8"))["error"]["code"] == "project_required"

            st_unauth, _, _ = _raw_mcp_post(
                http_conn,
                "/mcp/demo",
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                headers={"Content-Type": "application/json"},
            )
            assert st_unauth == 401
        finally:
            http_conn.close()
    finally:
        srv.stop()


@pytest.mark.parametrize("bad_id", ["bad\nid", "bad[id]", "bad id"])
def test_mcp_register_refuses_invalid_agent_id(tmp_path: Path, bad_id: str) -> None:
    from agentplane.api.errors import UnauthorizedError

    cfg = tmp_path / "config.toml"
    repo = tmp_path / "demo"
    (repo / ".agentplane").mkdir(parents=True)
    with write_connection(repo / ".agentplane"):
        pass
    add_project(repo, project_id="demo", name="Demo", config_path=cfg)
    handler = McpHttpHandler(config_path=cfg, clock=lambda: START)
    with pytest.raises(UnauthorizedError, match="not registered"):
        handler.handle_http(
            "demo",
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "plane_health", "arguments": {}},
            },
            agent_id=bad_id,
        )
