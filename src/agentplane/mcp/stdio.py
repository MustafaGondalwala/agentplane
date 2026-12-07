"""Stdio MCP shim ``agentplane mcp --project <path>`` (K4, docs/design/mcp.md §1)."""

from __future__ import annotations

import json
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import IO, Any

from agentplane.api.errors import ApiError
from agentplane.cli.project import ResolvedProject, resolve_project
from agentplane.mcp.http import MCP_TOOLS, McpHttpHandler
from agentplane.services.clock import Clock, utc_now

__all__ = ["StdioMcpServer", "serve_stdio"]


def _jsonrpc_err(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


class StdioMcpServer:
    """Processes newline-delimited JSON-RPC 2.0 requests bound to one project."""

    def __init__(
        self,
        resolved: ResolvedProject,
        *,
        config_path: Path | None = None,
        clock: Clock | None = None,
        default_agent: str | None = None,
    ) -> None:
        self._resolved = resolved
        self._clock = clock or utc_now
        self._default_agent = default_agent
        self._handler = McpHttpHandler(config_path=config_path, clock=self._clock)

    def handle_line(self, line: str) -> dict[str, Any] | None:
        raw = line.strip()
        if not raw:
            return None
        try:
            payload = json.loads(raw)
        except ValueError as exc:
            return _jsonrpc_err(None, -32700, f"parse error: {exc}")
        if not isinstance(payload, Mapping):
            return _jsonrpc_err(None, -32600, "invalid request")
        req_id = payload.get("id")
        try:
            # Reuse McpHttpHandler's JSON-RPC dispatch directly against the resolved project
            method = str(payload.get("method") or "")
            if method == "initialize":
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "protocolVersion": "2024-11-05",
                        "capabilities": {"tools": {}},
                        "serverInfo": {"name": "agentplane", "version": "0.1.0"},
                        "project": self._resolved.to_meta(),
                    },
                }
            if method == "tools/list":
                return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": list(MCP_TOOLS)}}
            if method == "tools/call":
                params = payload.get("params")
                params_map = params if isinstance(params, Mapping) else {}
                _, resp = self._handler._handle_tool_call(
                    req_id,
                    self._resolved,
                    params_map,
                    header_agent=self._default_agent,
                )
                return resp
            return _jsonrpc_err(req_id, -32601, f"method not found: {method}")
        except ApiError as err:
            return _jsonrpc_err(req_id, -32000, f"{err.code}: {err.message}")


def serve_stdio(
    *,
    project_arg: str | None = None,
    agent_id: str | None = None,
    stdin: IO[str] | None = None,
    stdout: IO[str] | None = None,
    config_path: Path | None = None,
    clock: Clock | None = None,
    cwd: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> int:
    """Run the stdio MCP shim bound to the resolved project; stdout carries JSON-RPC only."""
    resolved = resolve_project(project_arg=project_arg, env=env, cwd=cwd, config_path=config_path)
    srv = StdioMcpServer(resolved, config_path=config_path, clock=clock, default_agent=agent_id)
    in_stream = stdin or sys.stdin
    out_stream = stdout or sys.stdout
    for line in in_stream:
        resp = srv.handle_line(line)
        if resp is not None:
            out_stream.write(json.dumps(resp, ensure_ascii=False) + "\n")
            out_stream.flush()
    return 0
