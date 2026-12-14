"""The two REST actions that remove old agents."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from agentplane.api.errors import ApiError
from agentplane.api.routes import ApiRouter
from agentplane.cli.project import add_project
from agentplane.services.roles import grant_tier
from agentplane.storage.db import write_connection

AGENTS = "/v1/projects/demo/agents"


class _Project:
    def __init__(self, root: Path) -> None:
        self.state = root / "demo" / ".agentplane"
        self.state.mkdir(parents=True)
        with write_connection(self.state):
            pass
        config = root / "config.toml"
        add_project(root / "demo", project_id="demo", config_path=config)
        self.long_ago = datetime.now(UTC) - timedelta(days=30)
        self.past = ApiRouter(config_path=config, clock=lambda: self.long_ago)
        self.router = ApiRouter(config_path=config)
        for agent_id in ("gone-1", "gone-2"):
            self.past.handle("POST", AGENTS, body={"agent_id": agent_id})
        self.router.handle("POST", AGENTS, body={"agent_id": "boss"})
        with write_connection(self.state) as conn:
            grant_tier(conn, "boss", "master", human_via="dashboard", now=self.long_ago.isoformat())

    def post(self, tail: str, *, auth: str | None = None, **body: Any) -> Any:
        return self.router.handle("POST", f"{AGENTS}/{tail}", body=body, auth=auth).body

    def ids(self) -> list[str]:
        rows = self.router.handle("GET", AGENTS).body["agents"]
        return [row["agent_id"] for row in rows]


@pytest.fixture
def project(tmp_path: Path) -> _Project:
    return _Project(tmp_path)


def test_the_dashboard_removes_one_and_then_the_rest(project: _Project) -> None:
    one = project.post("gone-1/actions/remove", auth="session")
    rest = project.post("actions/remove-old", auth="session")

    assert one["removal"] == {"removed": ["gone-1"]}
    assert rest["removal"] == {"removed": ["gone-2"], "kept": []}
    assert project.ids() == ["boss"]


def test_a_token_call_must_name_a_master(project: _Project) -> None:
    for body in ({}, {"actor": "gone-1"}, {"actor": "human"}):
        with pytest.raises(ApiError) as refused:
            project.post("actions/remove-old", **body)
        assert refused.value.http_status == 403

    assert project.post("actions/remove-old", actor="boss")["removal"]["removed"] == [
        "gone-1",
        "gone-2",
    ]


def test_a_recent_agent_is_refused(project: _Project) -> None:
    with pytest.raises(ApiError) as refused:
        project.post("boss/actions/remove", auth="session")

    assert "last 7 days" in str(refused.value)
