"""One real daemon over temp repositories, driven through CLI, REST and MCP.

The daemon is the ``build_daemon`` composition root on a free port with a fake
clock. Only the HTTP server is started; a test calls ``tick`` to run one
scheduler pass, so nothing depends on wall-clock time.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from http.client import HTTPConnection
from pathlib import Path
from typing import Any

import pytest

from agentplane.api.auth import SESSION_COOKIE_NAME
from agentplane.cli.compose import DaemonRuntime
from agentplane.cli.main import main
from agentplane.cli.project import add_project, read_bearer_token

__all__ = ["FakeClock", "Plane"]


class FakeClock:
    """A clock the test advances by hand."""

    def __init__(self) -> None:
        self.moment = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.moment

    def advance(self, minutes: float) -> None:
        self.moment += timedelta(minutes=minutes)


@dataclass
class Plane:
    """The running daemon plus helpers that speak to it like a chat would."""

    root: Path
    config: Path
    clock: FakeClock
    runtime: DaemonRuntime
    capsys: pytest.CaptureFixture[str]
    repos: dict[str, Path] = field(default_factory=dict)

    def add_repo(self, *parts: str) -> str:
        """Register ``root/<parts>`` and return the project id the registry chose."""
        repo = self.root.joinpath(*parts)
        repo.mkdir(parents=True)
        record = add_project(repo, config_path=self.config)
        self.repos[record.id] = repo
        return record.id

    def cli(
        self,
        *argv: str,
        cwd: Path,
        env: Mapping[str, str] | None = None,
    ) -> tuple[int, dict[str, Any]]:
        """Run ``agentplane --json`` and return its exit code and envelope."""
        self.capsys.readouterr()
        rc = main(
            ["--json", "--config", str(self.config), *argv],
            env=dict(env or {}),
            cwd=cwd,
            clock=self.clock,
        )
        captured = self.capsys.readouterr()
        lines = (captured.out if captured.out.strip() else captured.err).strip().splitlines()
        if rc == 64 or not lines:  # a usage error is plain text, not an envelope
            return rc, {}
        return rc, json.loads(lines[-1])

    def request(
        self,
        method: str,
        path: str,
        body: Mapping[str, Any] | None = None,
        *,
        agent: str | None = None,
    ) -> tuple[int, dict[str, Any]]:
        """One authenticated HTTP request to the daemon."""
        headers = {
            "Authorization": f"Bearer {read_bearer_token(self.config)}",
            "Content-Type": "application/json",
        }
        if agent:
            headers["X-AgentPlane-Agent"] = agent
        conn = HTTPConnection("127.0.0.1", self.runtime.port, timeout=10)
        try:
            data = None if body is None else json.dumps(body).encode()
            conn.request(method, path, body=data, headers=headers)
            response = conn.getresponse()
            return response.status, json.loads(response.read() or b"{}")
        finally:
            conn.close()

    def api(
        self, method: str, project: str, path: str, body: Mapping[str, Any] | None = None
    ) -> dict[str, Any]:
        """A project-scoped request that must succeed."""
        status, payload = self.request(method, f"/v1/projects/{project}/{path}", body)
        assert status in (200, 201), f"{method} {path}: {status} {payload}"
        assert payload["project"]["id"] == project
        return payload

    def decide_gate(self, project: str, gate_id: str) -> None:
        """Approve a gate the way the human does: from a dashboard session."""
        auth = self.runtime.auth
        session = auth.exchange_pair_code(auth.create_pair_code())
        headers = {
            "Cookie": f"{SESSION_COOKIE_NAME}={session.session_id}",
            "X-AgentPlane-CSRF": session.csrf_token,
        }
        conn = HTTPConnection("127.0.0.1", self.runtime.port, timeout=10)
        try:
            path = f"/v1/projects/{project}/gates/{gate_id}/actions/decide"
            conn.request("POST", path, body=json.dumps({"decision": "approved"}), headers=headers)
            response = conn.getresponse()
            payload = response.read()
            assert response.status == 200, payload
        finally:
            conn.close()

    def mcp(
        self, project: str, agent: str, tool: str, **arguments: Any
    ) -> tuple[int, dict[str, Any]]:
        """One ``tools/call`` on ``/mcp/{project}``."""
        rpc = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": tool, "arguments": arguments},
        }
        return self.request("POST", f"/mcp/{project}", rpc, agent=agent)

    def register(
        self, project: str, agent: str, *, tier: str = "lead", parent: str | None = None
    ) -> None:
        body: dict[str, Any] = {"agent_id": agent, "tier": tier, "role": "coding"}
        if parent:
            body["parent_agent"] = parent
        self.api("POST", project, "agents", body)

    def tick(self) -> dict[str, Any]:
        """One scheduler pass over every registered project."""
        projects: dict[str, Any] = self.runtime.scheduler.tick_once()["projects"]
        return projects
