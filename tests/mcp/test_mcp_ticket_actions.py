"""MCP: a master unassigns and defers a ticket with plane_ticket."""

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
from agentplane.services.tickets import TicketDesk
from agentplane.storage.db import write_connection
from agentplane.storage.repositories import agents as agents_repo
from agentplane.storage.repositories import settings

START = datetime(2026, 12, 13, 10, 0, tzinfo=UTC)


class _NoKnowledge:
    def __getattr__(self, name: str) -> Any:
        return lambda *args, **kwargs: None


def _call(port: int, ticket_id: str, action: str, **arguments: str) -> dict[str, Any]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        body = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "plane_ticket",
                "arguments": {"action": action, "ticket_id": ticket_id, **arguments},
            },
        }
        conn.request(
            "POST",
            "/mcp/demo",
            body=json.dumps(body).encode("utf-8"),
            headers={
                "Authorization": "Bearer tok",
                "Content-Type": "application/json",
                "x-agentplane-agent": "boss",
            },
        )
        resp = conn.getresponse()
        parsed = json.loads(resp.read().decode("utf-8"))
    finally:
        conn.close()
    assert resp.status == 200, parsed
    envelope = json.loads(parsed["result"]["content"][0]["text"])
    return envelope["result"]


def test_mcp_master_unassigns_and_defers_a_ticket(tmp_path: Path) -> None:
    cfg = tmp_path / "config.toml"
    repo = tmp_path / "demo"
    state = repo / ".agentplane"
    state.mkdir(parents=True)
    with write_connection(state) as conn:
        settings.set_setting(conn, "qa_agent", "ap-qa", now="2026-12-13T10:00:00+00:00")
        agents_repo.upsert_agent(
            conn,
            agent_id="boss",
            role="master",
            tier="master",
            parent_agent=None,
            runtime="cli",
            session_ref=None,
            status="idle",
            owned_paths=[],
            metadata={},
            now=START.isoformat(),
        )
    desk = TicketDesk(state, knowledge=_NoKnowledge(), clock=lambda: START)  # type: ignore[arg-type]
    tid = str(desk.report("ap-qa", "t", severity="minor", evidence=["e"])["ticket_id"])
    desk.triage(tid, "human", root_cause="r", acceptance=["a"], owner="ap-core")
    add_project(repo, project_id="demo", name="Demo", config_path=cfg)

    srv = DaemonServer(
        port=0,
        auth=AuthManager("tok", clock=lambda: START),
        router=ApiRouter(config_path=cfg, clock=lambda: START),
        mcp_handler=McpHttpHandler(config_path=cfg, clock=lambda: START),
    )
    srv.start_background()
    try:
        freed = _call(srv.port, tid, "unassign", note="owner left")
        assert freed["state"] == "triaged"
        assert freed["owner"] is None
        parked = _call(srv.port, tid, "defer", reason="after 1.1")
        assert parked["state"] == "deferred"
    finally:
        srv.stop()
