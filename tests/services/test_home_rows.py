"""What each Home row needs, and the stuck and not started lists."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from agentplane.services.home import home_overview
from agentplane.services.workflow import WorkflowEngine
from agentplane.storage.db import write_connection
from agentplane.storage.repositories import agents as agents_repo
from agentplane.storage.repositories import workflow as workflow_repo
from tests.task_text import FOR_YOU

_START = datetime(2026, 12, 14, 10, 0, tzinfo=UTC)


class _BossListens:
    def state(self, agent_id: str) -> dict[str, object]:
        return {"health": "up" if agent_id == "boss" else "down", "down_since": None}


def _master(state: Path) -> None:
    with write_connection(state) as conn:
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
            now=_START.isoformat(),
        )


def _home(state: Path, *, days: float, listeners: Any = None) -> dict[str, Any]:
    return home_overview(
        [("demo", "Demo", state)],
        listener_health_for=lambda _state: listeners,
        background_jobs=None,
        clock=lambda: _START + timedelta(days=days),
    )


def _task(state: Path, title: str, *, stage: str, owner: str | None = "worker-1") -> str:
    engine = WorkflowEngine(state, clock=lambda: _START)
    task_id = str(engine.create_task(title, "for the agent", for_you=FOR_YOU)["task_id"])
    with write_connection(state) as conn:
        if owner:
            workflow_repo.assign_task(
                conn,
                task_id,
                assignee=owner,
                reviewer="lead-1",
                qa_agent=None,
                state=stage,
                now=_START.isoformat(),
            )
        else:
            workflow_repo.set_task_state(conn, task_id, stage, now=_START.isoformat())
    return task_id


def _gate(state: Path, task_id: str, gate_type: str, *, files: list[str] | None = None) -> None:
    with write_connection(state) as conn:
        if files is not None:
            workflow_repo.insert_plan(
                conn,
                plan_id=f"plan_{task_id}",
                task_id=task_id,
                version=1,
                author="worker-1",
                summary="do it",
                steps_json="[]",
                inputs_json="[]",
                outputs_json="[]",
                test_plan_json="[]",
                files_to_touch_json=str(files).replace("'", '"'),
                risks_json="[]",
                validation_json="{}",
                status="pending_approval",
                require_spec=False,
                now=_START.isoformat(),
            )
        workflow_repo.insert_gate(
            conn,
            gate_id=f"gate_{task_id}",
            task_id=task_id,
            gate_type=gate_type,
            requested_by="worker-1",
            payload_json="{}",
            now=_START.isoformat(),
        )


def test_a_waiting_row_says_what_who_and_how_big(tmp_path: Path) -> None:
    small = _task(tmp_path, "Small one", stage="plan_review")
    _gate(tmp_path, small, "plan_approval", files=["src/a.py"])
    big = _task(tmp_path, "Big one", stage="plan_review")
    _gate(tmp_path, big, "plan_approval", files=[f"src/f{n}.py" for n in range(6)])
    bare = _task(tmp_path, "No plan", stage="final_gate")
    _gate(tmp_path, bare, "final_go_ahead")

    rows = {item["task_title"]: item for item in _home(tmp_path, days=1)["attention"]}

    assert (rows["Small one"]["what"], rows["Small one"]["from"]) == ("plan", "worker-1")
    assert rows["Small one"]["size"] == "Small"
    assert rows["Big one"]["size"] == "Big"
    assert (rows["No plan"]["what"], rows["No plan"]["size"]) == ("result", None)


def test_stuck_is_open_quiet_work_that_does_not_wait_for_the_human(tmp_path: Path) -> None:
    _task(tmp_path, "Working", stage="in_progress")
    _task(tmp_path, "Reviewing", stage="in_review")
    _task(tmp_path, "Free", stage="intake", owner=None)
    asked = _task(tmp_path, "Asked", stage="plan_review")
    _gate(tmp_path, asked, "plan_approval")
    _task(tmp_path, "Finished", stage="done")
    # With a master there, a task nobody owns stays under Not started.
    _master(tmp_path)

    assert _home(tmp_path, days=2, listeners=_BossListens())["stuck"] == []
    home = _home(tmp_path, days=4, listeners=_BossListens())

    assert {(item["title"], item["why"]) for item in home["stuck"]} == {
        ("Working", "In work by worker-1"),
        ("Reviewing", "Waits for lead-1 to review it"),
    }
    assert [item["title"] for item in home["not_started"]] == ["Free"]
    assert home["projects"][0]["has_master"] is True


def test_a_project_says_whether_it_has_a_search_index(tmp_path: Path) -> None:
    _task(tmp_path, "Any", stage="in_progress")

    assert _home(tmp_path, days=1)["projects"][0]["indexed"] is False
    (tmp_path / "index.db").write_bytes(b"")
    assert _home(tmp_path, days=1)["projects"][0]["indexed"] is True
