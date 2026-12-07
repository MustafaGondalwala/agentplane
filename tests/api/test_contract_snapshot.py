"""Contract snapshots for REST /v1 and MCP tool schemas."""

from __future__ import annotations

import json
from pathlib import Path

from agentplane.api.contract import api_v1_contract
from agentplane.mcp.http import MCP_TOOLS

_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "contract"


def test_api_v1_snapshot_matches_catalogue() -> None:
    fixture = json.loads((_FIXTURES / "api_v1.json").read_text(encoding="utf-8"))
    catalogue = api_v1_contract()
    assert fixture == catalogue
    paths = {route["path"] for route in catalogue["routes"]}
    assert "/v1/projects/{project}/controller" in paths
    assert "/v1/projects/{project}/controller/actions/quarantine" in paths
    codes = {err["code"]: err["cli_exit"] for err in catalogue["errors"]}
    assert codes["daemon_unreachable"] == 67


def test_mcp_tools_snapshot_matches_catalogue() -> None:
    fixture = json.loads((_FIXTURES / "mcp_tools.json").read_text(encoding="utf-8"))
    assert fixture["tools"] == list(MCP_TOOLS)
    assert fixture["result_envelope"] == ["project", "result", "_plane_delta"]
