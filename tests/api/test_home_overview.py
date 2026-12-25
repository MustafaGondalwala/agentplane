"""GET /v1/projects carries what the Home page needs: counts, waiting gates, tasks in progress."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agentplane.api.routes import ApiRouter
from agentplane.cli.project import add_project
from agentplane.storage.db import write_connection
from agentplane.storage.repositories import agents as agents_repo
from agentplane.storage.repositories import talk as talk_repo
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
    # It joined just now, so it counts as working though it never set a status.
    assert demo["agents_active"] == 1

    [gate] = body["attention"]
    assert gate["kind"] == "gate"
    assert gate["link"] == "/p/demo/tasks/task_plan"
    assert gate["title"] == "Plan to approve: Plan the next thing"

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


def _broken_project(tmp_path: Path, router: ApiRouter) -> None:
    """A project whose database file is damaged: the page must still load."""
    broken = tmp_path / "broken"
    state = broken / ".agentplane"
    state.mkdir(parents=True)
    (state / "plane.db").write_bytes(b"this is not a database" * 200)
    add_project(broken, project_id="broken", config_path=tmp_path / "config.toml")


def test_one_damaged_database_does_not_break_home(tmp_path: Path) -> None:
    router = _setup(tmp_path)
    _broken_project(tmp_path, router)

    response = router.handle("GET", "/v1/projects", auth="session")

    assert response.status == 200
    rows = {p["id"]: p for p in response.body["projects"]}
    assert rows["broken"]["readable"] is False
    assert rows["broken"]["open_tasks"] is None
    assert rows["demo"]["readable"] is True
    assert rows["demo"]["pending_gates"] == 1
    assert [g["id"] for g in response.body["attention"]] == ["gate_plan"]


def test_cancelled_tasks_are_not_open(tmp_path: Path) -> None:
    cfg = tmp_path / "config.toml"
    state = tmp_path / "demo" / ".agentplane"
    state.mkdir(parents=True)
    with write_connection(state) as conn:
        _insert_task(conn, "task_done", "Finished", "done")
        _insert_task(conn, "task_cancelled", "Dropped", "cancelled")
        _insert_task(conn, "task_open", "Still going", "in_progress")
    add_project(tmp_path / "demo", project_id="demo", config_path=cfg)
    router = ApiRouter(config_path=cfg, clock=lambda: START)

    [demo] = router.handle("GET", "/v1/projects", auth="session").body["projects"]

    assert demo["open_tasks"] == 1


def test_a_final_gate_reads_as_final_approval(tmp_path: Path) -> None:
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
        _insert_task(conn, "task_final", "Ship it", "final_gate")
        workflow_repo.insert_gate(
            conn,
            gate_id="gate_final",
            task_id="task_final",
            gate_type="final_go_ahead",
            requested_by="worker",
            payload_json="{}",
            now=START.isoformat(),
        )
    add_project(tmp_path / "demo", project_id="demo", config_path=cfg)
    router = ApiRouter(config_path=cfg, clock=lambda: START)

    body = router.handle("GET", "/v1/projects", auth="session").body

    [gate] = body["attention"]
    assert gate["title"] == "Final approval: Ship it"
    assert gate["link"] == "/p/demo/tasks/task_final"


def test_deferred_tickets_are_counted_apart_from_open_ones(tmp_path: Path) -> None:
    from tests.services.test_tickets_service import Clock, RecordingKnowledge, _setup

    from agentplane.services.tickets import TicketDesk

    cfg = tmp_path / "config.toml"
    state = tmp_path / "demo" / ".agentplane"
    state.mkdir(parents=True)
    _setup(state)
    desk = TicketDesk(state, knowledge=RecordingKnowledge(), clock=Clock())  # type: ignore[arg-type]
    desk.report("ap-qa", "open one", severity="minor", evidence=["e"])
    parked = desk.report("ap-qa", "parked", severity="minor", evidence=["e"])
    desk.defer(parked["ticket_id"], "human", reason="later")
    add_project(tmp_path / "demo", project_id="demo", config_path=cfg)
    router = ApiRouter(config_path=cfg, clock=lambda: START)

    [demo] = router.handle("GET", "/v1/projects", auth="session").body["projects"]

    assert demo["tickets_open"] == 1
    assert demo["tickets_deferred"] == 1


def test_a_question_for_the_human_is_in_attention_not_an_agent_thread(tmp_path: Path) -> None:
    router = _setup(tmp_path)
    with write_connection(tmp_path / "demo" / ".agentplane") as conn:
        talk_repo.insert_thread(
            conn,
            thread_id="ask_human",
            kind="ask",
            from_agent="fern",
            to_agent="human",
            subject="Which bed do the tomatoes go in?",
            options_json="[]",
            max_rounds=20,
            deadline_at=None,
            ref_id=None,
            now=START.isoformat(),
        )
        talk_repo.insert_thread(
            conn,
            thread_id="ask_agent",
            kind="ask",
            from_agent="fern",
            to_agent="worker",
            subject="Between agents",
            options_json="[]",
            max_rounds=20,
            deadline_at=None,
            ref_id=None,
            now=START.isoformat(),
        )

    body = router.handle("GET", "/v1/projects", auth="session").body

    questions = [item for item in body["attention"] if item["kind"] == "thread"]
    assert [item["id"] for item in questions] == ["ask_human"]
    assert questions[0]["title"] == "Question for you from fern: Which bed do the tomatoes go in?"
    assert questions[0]["link"] == "/p/demo/talk/ask_human"
    assert "gate_plan" in [item["id"] for item in body["attention"]]
