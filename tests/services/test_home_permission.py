"""Home lists a master that waits for the human to give it rights."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from agentplane.api.errors import ApiError
from agentplane.api.routes import ApiRouter
from agentplane.cli.project import add_project
from agentplane.services.home import home_overview
from agentplane.services.workflow import WorkflowEngine
from agentplane.storage.db import write_connection
from agentplane.storage.repositories import agents as agents_repo
from tests.task_text import FOR_YOU

# Every reader gets the time the agents joined: after 7 days one counts as old and is hidden.
_NOW = datetime(2026, 12, 14, 10, 0, tzinfo=UTC)


def _clock() -> datetime:
    return _NOW


def _agent(state: Path, agent_id: str, *, role: str, tier: str, status: str = "idle") -> None:
    with write_connection(state) as conn:
        agents_repo.upsert_agent(
            conn,
            agent_id=agent_id,
            role=role,
            tier=tier,
            parent_agent=None,
            runtime="cli",
            session_ref=None,
            status=status,
            owned_paths=[],
            metadata={},
            now=_NOW.isoformat(),
        )


def test_only_a_master_without_rights_is_listed(tmp_path: Path) -> None:
    _agent(tmp_path, "master-1", role="master", tier="worker")
    _agent(tmp_path, "boss", role="master", tier="master")
    _agent(tmp_path, "deputy", role="master", tier="lead")
    _agent(tmp_path, "worker-1", role="coding", tier="worker")
    _agent(tmp_path, "held", role="master", tier="worker", status="quarantined")

    home = home_overview(
        [("demo", "Demo", tmp_path)],
        listener_health_for=lambda _state: None,
        background_jobs=None,
        clock=_clock,
    )

    [item] = home["attention"]
    assert item["kind"] == "permission"
    assert item["agent_id"] == "master-1"
    assert item["project"] == "demo"
    assert "cannot assign work" in item["title"]


def test_allow_on_home_lets_the_master_assign(tmp_path: Path) -> None:
    """The request the button sends, as a dashboard session, then the work it unlocks."""
    repo = tmp_path / "demo"
    state = repo / ".agentplane"
    state.mkdir(parents=True)
    _agent(state, "master-1", role="master", tier="worker")
    _agent(state, "worker-1", role="coding", tier="worker")
    config = tmp_path / "config.toml"
    add_project(repo, project_id="demo", config_path=config)
    router = ApiRouter(config_path=config, clock=_clock)
    engine = WorkflowEngine(state)
    task_id = engine.create_task("Greet", "greet", for_you=FOR_YOU)["task_id"]

    def waiting() -> list[dict[str, str]]:
        attention = router.handle("GET", "/v1/projects", auth="session").body["attention"]
        return [item for item in attention if item["kind"] == "permission"]

    [item] = waiting()
    grant = f"/v1/projects/demo/agents/{item['agent_id']}/actions/grant"

    with pytest.raises(ApiError):
        router.handle("POST", grant, body={"tier": "master"})
    router.handle("POST", grant, body={"tier": "master"}, auth="session")

    assert waiting() == []
    assert engine.assign_task(task_id, "worker-1", assigned_by="master-1")
