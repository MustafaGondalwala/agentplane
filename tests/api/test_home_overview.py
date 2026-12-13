"""GET /v1/projects carries what the Home page needs: counts, waiting gates, tasks in progress."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agentplane.api.routes import ApiRouter
from agentplane.cli.project import add_project
from agentplane.storage.db import write_connection
from agentplane.storage.repositories import agents as agents_repo
from agentplane.storage.repositories import workflow as workflow_repo

START = datetime(2026, 12, 6, 10, 0, tzinfo=UTC)


def _insert_task(conn: Any, task_id: str, title: str, state: str) -> None:
    workflow_repo.insert_task(
        conn,
        task_id=task_id,
        goal_id=None,
        title=title,
        description="",
        role="coding",
        module=None,
        priority=1,
        owned_paths_json="[]",
        artifacts_dir="artifacts",
        created_by="master",
        now=START.isoformat(),
    )
    workflow_repo.set_task_state(conn, task_id, state, now=START.isoformat())


def _setup(tmp_path: Path) -> ApiRouter:
    cfg = tmp_path / "config.toml"
    state = tmp_path / "demo" / ".agentplane"
    state.mkdir(parents=True)
    with write_connection(state) as conn:
        agents_repo.upsert_agent(
            conn,
            agent_id="worker",
            role="coding",
            tier="worker",
            parent_agent=None,
            runtime="claude",
            session_ref=None,
            status="idle",
            owned_paths=[],
            metadata={},
            now=START.isoformat(),
        )
        _insert_task(conn, "task_build", "Build the thing", "in_progress")
        _insert_task(conn, "task_plan", "Plan the next thing", "plan_review")
        workflow_repo.insert_gate(
            conn,
            gate_id="gate_plan",
            task_id="task_plan",
            gate_type="plan_approval",
            requested_by="worker",
            payload_json="{}",
            now=START.isoformat(),
        )
    add_project(tmp_path / "demo", project_id="demo", config_path=cfg)
    (tmp_path / "empty").mkdir()
    add_project(tmp_path / "empty", project_id="empty", config_path=cfg)
    return ApiRouter(config_path=cfg, clock=lambda: START)


def test_home_lists_the_waiting_gate_and_the_task_in_progress(tmp_path: Path) -> None:
    router = _setup(tmp_path)

    body = router.handle("GET", "/v1/projects", auth="session").body

    [demo] = [p for p in body["projects"] if p["id"] == "demo"]
    assert demo["open_tasks"] == 2
    assert demo["pending_gates"] == 1
    assert demo["agents_total"] == 1
    assert demo["listeners_total"] == 1

    [gate] = body["attention"]
    assert gate["kind"] == "gate"
    assert gate["link"] == "/p/demo/gates"
    assert "Plan the next thing" in gate["title"]

    [task] = body["in_progress"]
    assert task == {
        "id": "task_build",
        "project": "demo",
        "title": "Build the thing",
        "link": "/p/demo/tasks/task_build",
    }
    assert body["coordination"]["agents_active"] == demo["agents_active"]
    assert body["as_of"].startswith("2026-12-06")


def test_a_project_without_a_database_shows_nulls_not_an_error(tmp_path: Path) -> None:
    router = _setup(tmp_path)

    response = router.handle("GET", "/v1/projects", auth="session")

    assert response.status == 200
    [empty] = [p for p in response.body["projects"] if p["id"] == "empty"]
    assert empty["open_tasks"] is None
    assert empty["pending_gates"] is None
    assert empty["agents_active"] is None
    assert empty["last_activity_at"] is None


def test_the_project_summary_is_still_there(tmp_path: Path) -> None:
    router = _setup(tmp_path)

    body = router.handle("GET", "/v1/projects", auth="session").body

    [demo] = [p for p in body["projects"] if p["id"] == "demo"]
    assert demo["name"] == "demo"
    assert demo["state_dir"].endswith(".agentplane")
