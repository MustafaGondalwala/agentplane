"""Tokens per task: the assignee's counts, only when one task was being worked on."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from agentplane.services import usage
from agentplane.storage.db import write_connection
from agentplane.storage.repositories import agents, sessions
from agentplane.storage.repositories import usage as repo

START = datetime(2026, 12, 13, 8, 0, tzinfo=UTC)
NOW = START + timedelta(hours=10)


def _clock() -> datetime:
    return NOW


def at(minute: int) -> str:
    return (START + timedelta(minutes=minute)).isoformat()


def project(tmp_path: Path, *, measured: tuple[str, ...] = ("w1",)) -> Path:
    state = tmp_path / "demo" / ".agentplane"
    state.mkdir(parents=True)
    with write_connection(state) as conn:
        for agent_id in ("w1", "w2"):
            agents.upsert_agent(
                conn,
                agent_id=agent_id,
                role="coding",
                tier="worker",
                parent_agent=None,
                runtime="cli",
                session_ref=None,
                status="idle",
                owned_paths=[],
                metadata={},
                now=at(0),
            )
        for agent_id in measured:
            sessions.bind_session(conn, f"chat-{agent_id}", agent_id, runtime="claude", now=at(0))
            repo.set_offset(conn, f"chat-{agent_id}", "file", 1)
    return state


def task(state: Path, task_id: str) -> None:
    with write_connection(state) as conn:
        conn.execute(
            "INSERT INTO tasks (task_id, title, description, role, state, owned_paths_json, "
            "created_by, created_at, updated_at) VALUES (?, ?, '', 'coding', 'done', '[]', "
            "'human', ?, ?)",
            (task_id, f"title of {task_id}", at(0), at(0)),
        )


def event(db: Path, minute: int, task_id: str, kind: str, **payload: Any) -> None:
    with write_connection(db) as conn:
        conn.execute(
            "INSERT INTO events (ts, channel, from_agent, to_agent, task_id, kind, summary, "
            "payload_json) VALUES (?, 'task', 'x', 'y', ?, ?, '', ?)",
            (at(minute), task_id, kind, json.dumps(payload)),
        )


def assign(state: Path, minute: int, task_id: str, agent_id: str = "w1") -> None:
    task(state, task_id)
    event(state, minute, task_id, "task.assigned", assignee=agent_id, state="planning")


def answer(state: Path, minute: int, output: int, agent_id: str = "w1") -> None:
    with write_connection(state) as conn:
        repo.upsert_answer(
            conn,
            message_id=f"{agent_id}-{minute}",
            at=at(minute),
            agent_id=agent_id,
            client="claude",
            model="model-a",
            counts=(1, 2, 3, output),
        )


def of(state: Path, task_id: str) -> dict[str, Any]:
    return usage.for_task(state, task_id, clock=_clock)


def test_one_open_task_counts_its_answers(tmp_path: Path) -> None:
    state = project(tmp_path)
    assign(state, 10, "t1")
    answer(state, 5, 100)  # before the task
    answer(state, 11, 7)
    answer(state, 12, 5)
    got = of(state, "t1")
    assert (got["known"], got["partial"], got["answers"]) == (True, False, 2)
    assert (got["input"], got["cache_write"], got["cache_read"], got["output"]) == (2, 4, 6, 12)
    assert got["agents"] == ["w1"]


def test_waiting_at_a_gate_or_in_review_is_not_counted(tmp_path: Path) -> None:
    state = project(tmp_path)
    assign(state, 10, "t1")
    answer(state, 11, 1)
    event(state, 20, "t1", "plan.submitted")
    answer(state, 25, 1000)
    event(state, 30, "t1", "gate.approved", gate_type="plan_approval")
    answer(state, 31, 2)
    event(state, 40, "t1", "task.ready_for_review")
    answer(state, 45, 1000)
    event(state, 50, "t1", "review.failed")
    answer(state, 51, 4)
    event(state, 60, "t1", "task.ready_for_review")
    event(state, 70, "t1", "gate.changes_requested", gate_type="final_go_ahead")
    answer(state, 71, 8)
    event(state, 80, "t1", "task.done")
    answer(state, 81, 1000)
    assert of(state, "t1")["output"] == 15


def test_blocked_time_and_a_rejected_wider_plan(tmp_path: Path) -> None:
    state = project(tmp_path)
    assign(state, 10, "t1")
    event(state, 11, "t1", "gate.approved", gate_type="plan_approval")
    event(state, 20, "t1", "task.blocked")
    answer(state, 25, 1000)
    event(state, 30, "t1", "task.unblocked", state="in_progress")
    answer(state, 31, 1)
    event(state, 40, "t1", "plan.submitted")
    event(state, 50, "t1", "gate.rejected", gate_type="plan_approval")
    answer(state, 51, 2)  # the approved plan stays in force
    event(state, 60, "t1", "task.cancelled")
    answer(state, 61, 1000)
    assert of(state, "t1")["output"] == 3


def test_two_open_tasks_are_unknown_and_partial_never_split(tmp_path: Path) -> None:
    state = project(tmp_path)
    assign(state, 10, "t1")
    assign(state, 20, "t2")
    answer(state, 25, 9)
    got = of(state, "t2")
    assert (got["known"], got["partial"], got["output"]) == (False, True, None)
    answer(state, 15, 3)
    first = of(state, "t1")
    assert (first["known"], first["partial"], first["output"]) == (True, True, 3)


def test_reassignment_moves_the_work_and_an_unmeasured_agent_is_partial(tmp_path: Path) -> None:
    state = project(tmp_path)
    assign(state, 10, "t1")
    answer(state, 11, 1)
    event(state, 20, "t1", "task.reassigned", assignee="w2")
    answer(state, 25, 1000)
    got = of(state, "t1")
    assert (got["agents"], got["output"], got["partial"]) == (["w1", "w2"], 1, True)


def test_nothing_to_go_on_is_unknown(tmp_path: Path) -> None:
    state = project(tmp_path)
    task(state, "t1")
    for got in (of(state, "t1"), of(tmp_path / "nowhere", "t1")):
        assert (got["known"], got["output"], got["answers"]) == (False, None, 0)


def test_the_report_lists_the_tasks_with_answers_in_the_days_asked_for(tmp_path: Path) -> None:
    state = project(tmp_path)
    assign(state, 10, "t1")
    answer(state, 11, 7)
    assign(state, 20, "t2", "w2")  # nothing was spent on it
    report = usage.report(state, days=1, clock=_clock)
    assert [(t["task_id"], t["title"], t["output"]) for t in report["tasks"]] == [
        ("t1", "title of t1", 7)
    ]
    later = usage.report(state, days=1, clock=lambda: NOW + timedelta(days=3))
    assert later["tasks"] == []
    assert "recent" not in report["tasks"][0]
