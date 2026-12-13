"""REST actions for master and human task admin: reassign, block, unblock and cancel."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from agentplane.api.errors import ApiError
from agentplane.api.routes import ApiRouter
from agentplane.cli.project import add_project
from agentplane.services.workflow import WorkflowEngine
from agentplane.storage.db import write_connection
from agentplane.storage.repositories import agents


@pytest.fixture
def project(tmp_path: Path) -> tuple[ApiRouter, WorkflowEngine, str]:
    repo = tmp_path / "demo"
    state = repo / ".agentplane"
    state.mkdir(parents=True)
    config = tmp_path / "config.toml"
    add_project(repo, project_id="demo", config_path=config)
    with write_connection(state) as conn:
        agents.upsert_agent(
            conn,
            agent_id="master",
            role="coordination",
            tier="master",
            parent_agent=None,
            runtime="cli",
            session_ref=None,
            status="idle",
            owned_paths=[],
            metadata={},
            now="2026-12-13T00:00:00+00:00",
        )
    flow = WorkflowEngine(state)
    tid = flow.create_task("Route target", "d")["task_id"]
    flow.assign_task(tid, "dev", reviewer="rev", qa_agent="qa1", assigned_by="human")
    return ApiRouter(config_path=config), flow, tid


def _post(router: ApiRouter, tid: str, action: str, body: dict[str, Any]) -> dict[str, Any]:
    path = f"/v1/projects/demo/tasks/{tid}/actions/{action}"
    return router.handle("POST", path, body=body).body  # type: ignore[attr-defined]


def test_reassign_without_an_actor_is_refused(
    project: tuple[ApiRouter, WorkflowEngine, str],
) -> None:
    router, flow, tid = project
    with pytest.raises(ApiError):
        _post(router, tid, "reassign", {"qa_agent": "qa2"})
    assert flow.get_task(tid)["qa_agent"] == "qa1"


def test_master_reassigns_the_tester_over_rest(
    project: tuple[ApiRouter, WorkflowEngine, str],
) -> None:
    router, flow, tid = project
    _post(router, tid, "reassign", {"actor": "master", "qa_agent": "qa2", "note": "handoff"})
    assert flow.get_task(tid)["qa_agent"] == "qa2"


def test_a_worker_cannot_block_cancel_or_reassign_over_rest(
    project: tuple[ApiRouter, WorkflowEngine, str],
) -> None:
    router, flow, tid = project
    before = flow.get_task(tid)["state"]
    for action, body in (
        ("reassign", {"actor": "dev", "qa_agent": "dev"}),
        ("block", {"actor": "dev", "reason": "x"}),
        ("cancel", {"actor": "dev", "reason": "x"}),
    ):
        with pytest.raises(Exception, match="only a master or the human"):
            _post(router, tid, action, body)
    assert flow.get_task(tid)["state"] == before


def test_master_block_and_unblock_over_rest(project: tuple[ApiRouter, WorkflowEngine, str]) -> None:
    router, flow, tid = project
    before = flow.get_task(tid)["state"]
    _post(router, tid, "block", {"actor": "master", "reason": "wait"})
    assert flow.get_task(tid)["state"] == "blocked"
    _post(router, tid, "unblock", {"actor": "master"})
    assert flow.get_task(tid)["state"] == before
