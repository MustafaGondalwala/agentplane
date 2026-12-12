"""Tests for stdio MCP shim (mcp/stdio.py)."""

from __future__ import annotations

import io
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from agentplane.api.errors import ProjectRequiredError
from agentplane.mcp.stdio import serve_stdio
from agentplane.storage.db import write_connection
from agentplane.storage.repositories import agents as agents_repo

START = datetime(2026, 12, 6, 10, 0, tzinfo=UTC)


def test_stdio_mcp_requires_project(tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(ProjectRequiredError):
        serve_stdio(
            project_arg=None, env={}, cwd=empty, stdin=io.StringIO(""), stdout=io.StringIO()
        )


def test_stdio_mcp_handles_initialize_list_and_call(tmp_path: Path) -> None:
    repo = tmp_path / "demo"
    (repo / ".agentplane").mkdir(parents=True)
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

    requests = "\n".join(
        [
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize"}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {"name": "plane_bus", "arguments": {"action": "sync"}},
                }
            ),
            "{bad-json",
        ]
    )
    out = io.StringIO()
    rc = serve_stdio(
        project_arg=str(repo),
        agent_id="ap-core",
        stdin=io.StringIO(requests + "\n"),
        stdout=out,
        clock=lambda: START,
    )
    assert rc == 0
    lines = [json.loads(line) for line in out.getvalue().strip().splitlines()]
    assert len(lines) == 4
    assert lines[0]["result"]["serverInfo"]["name"] == "agentplane"
    assert len(lines[1]["result"]["tools"]) == 7
    assert {tool["name"] for tool in lines[1]["result"]["tools"]} >= {"plane_health"}
    env = json.loads(lines[2]["result"]["content"][0]["text"])
    assert env["project"]["name"] == "demo"
    assert "_plane_delta" in env
    assert lines[3]["error"]["code"] == -32700
