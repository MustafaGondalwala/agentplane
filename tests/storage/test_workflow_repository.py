"""Goals, tasks, plans, reviews and gates on a real migrated database (repositories/workflow.py)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from agentplane.storage.db import write_connection
from agentplane.storage.repositories import workflow as wf

NOW = "2026-12-06T10:00:00Z"


def _goal(conn: sqlite3.Connection, goal_id: str = "goal_1") -> None:
    wf.insert_goal(
        conn,
        goal_id=goal_id,
        title="g",
        description="d",
        parent_id=None,
        owner=None,
        priority=2,
        acceptance_json='["a"]',
        now=NOW,
    )


def _task(
    conn: sqlite3.Connection,
    task_id: str = "task_1",
    *,
    goal_id: str | None = "goal_1",
    priority: int = 2,
) -> None:
    wf.insert_task(
        conn,
        task_id=task_id,
        goal_id=goal_id,
        title="t",
        description="d",
        role="coding",
        module="agentplane",
        priority=priority,
        owned_paths_json='["src/"]',
        artifacts_dir="work/_dev/a",
        created_by="human",
        now=NOW,
    )


def test_goal_insert_progress_and_status(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        _goal(conn)
        _task(conn, "task_1")
        _task(conn, "task_2")
        conn.execute("UPDATE tasks SET state = 'done' WHERE task_id = 'task_1'")
        conn.execute("UPDATE tasks SET state = 'cancelled' WHERE task_id = 'task_2'")
        progress = wf.goal_progress(conn, "goal_1")
        wf.set_goal_status(conn, "goal_1", "doing", now=NOW)
        goal = wf.get_goal(conn, "goal_1")
        doing = [g["goal_id"] for g in wf.list_goals(conn, status="doing")]
    assert progress == (2, 1, 1)
    assert goal is not None and goal["status"] == "doing" and goal["acceptance"] == ["a"]
    assert doing == ["goal_1"]


def test_task_assign_reassign_and_lease(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        _goal(conn)
        _task(conn)
        wf.assign_task(
            conn,
            "task_1",
            assignee="ap-core",
            reviewer="ap-qa",
            qa_agent=None,
            state="assigned",
            now=NOW,
        )
        wf.reassign_task(
            conn,
            "task_1",
            assignee="ap-architect",
            reviewer=None,
            qa_agent=None,
            lease_owner=None,
            now=NOW,
        )
        wf.set_lease(
            conn, "task_1", lease_owner="ap-core", lease_expires_at="2026-12-06T11:00:00Z", now=NOW
        )
        leased = wf.get_task(conn, "task_1")
        wf.clear_lease(conn, "task_1", now=NOW)
        cleared = wf.get_task(conn, "task_1")
    assert leased is not None
    assert leased["assignee"] == "ap-architect"
    assert leased["reviewer"] == "ap-qa"  # COALESCE keeps the old reviewer
    assert leased["lease_owner"] == "ap-core"
    assert cleared is not None and cleared["lease_owner"] is None


def test_state_moves_remember_the_previous_state(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        _goal(conn)
        _task(conn)
        wf.set_task_state(conn, "task_1", "planning", now=NOW)
        wf.set_task_state_and_lease(
            conn,
            "task_1",
            "in_progress",
            lease_owner="ap-core",
            lease_expires_at="2026-12-06T11:00:00Z",
            now=NOW,
        )
        in_progress = wf.get_task(conn, "task_1")
        wf.set_task_state_and_lease(
            conn, "task_1", "done", lease_owner=None, lease_expires_at=None, now=NOW
        )
        done = wf.get_task(conn, "task_1")
        wf.unblock_task(conn, "task_1", "planning", now=NOW)
        unblocked = wf.get_task(conn, "task_1")
    assert in_progress is not None and in_progress["prev_state"] == "planning"
    assert in_progress["state"] == "in_progress" and in_progress["lease_owner"] == "ap-core"
    assert done is not None and done["state"] == "done" and done["lease_owner"] is None
    assert unblocked is not None and unblocked["prev_state"] == "blocked"


def test_list_tasks_filters_and_orders_by_priority(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        _goal(conn)
        _task(conn, "low", priority=5)
        _task(conn, "high", priority=1, goal_id=None)
        all_ids = [
            t["task_id"]
            for t in wf.list_tasks(conn, state=None, assignee=None, goal_id=None, limit=50)
        ]
        with_goal = [
            t["task_id"]
            for t in wf.list_tasks(conn, state=None, assignee=None, goal_id="goal_1", limit=50)
        ]
    assert all_ids == ["high", "low"]
    assert with_goal == ["low"]


def test_plan_versions_and_status(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        _goal(conn)
        _task(conn)
        assert wf.max_plan_version(conn, "task_1") == 0
        for version in (1, 2):
            wf.insert_plan(
                conn,
                plan_id=f"plan_{version}",
                task_id="task_1",
                version=version,
                author="ap-core",
                summary="s",
                steps_json="[]",
                inputs_json="[]",
                outputs_json="[]",
                test_plan_json="[]",
                files_to_touch_json="[]",
                risks_json="[]",
                validation_json='{"valid": true}',
                status="pending",
                now=NOW,
            )
        wf.set_plan_status(conn, "plan_2", "approved")
        assert wf.max_plan_version(conn, "task_1") == 2
        plans = wf.plans_for_task(conn, "task_1")
    assert [p["version"] for p in plans] == [1, 2]
    assert plans[1]["status"] == "approved"
    assert plans[0]["validation"] == {"valid": True}


def test_gates_pending_and_decision(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        _goal(conn)
        _task(conn)
        wf.insert_gate(
            conn,
            gate_id="gate_1",
            task_id="task_1",
            gate_type="plan_approval",
            requested_by="ap-core",
            payload_json='{"plan_id": "plan_1"}',
            now=NOW,
        )
        wf.insert_gate(
            conn,
            gate_id="gate_2",
            task_id="task_1",
            gate_type="final_go_ahead",
            requested_by="ap-core",
            payload_json="{}",
            now=NOW,
        )
        pending_all = [g["gate_id"] for g in wf.pending_gates(conn, gate_type=None)]
        pending_plan = [g["gate_id"] for g in wf.pending_gates(conn, gate_type="plan_approval")]
        wf.decide_gate_row(
            conn,
            "gate_1",
            status="approved",
            decided_by="human-dashboard",
            decision_note=None,
            decided_at=NOW,
        )
        decided = wf.get_gate(conn, "gate_1")
        still = [g["gate_id"] for g in wf.pending_gates(conn, gate_type=None)]
        for_agent = [g["gate_id"] for g in wf.gates_for_agent_sync(conn, "ap-core")]
    assert pending_all == ["gate_1", "gate_2"]
    assert pending_plan == ["gate_1"]
    assert decided is not None and decided["status"] == "approved"
    assert decided["payload"] == {"plan_id": "plan_1"}
    assert still == ["gate_2"]
    assert for_agent == ["gate_2"]


def test_reviews_and_review_events(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        _goal(conn)
        _task(conn)
        wf.insert_review(
            conn,
            review_id="rev_1",
            task_id="task_1",
            reviewer="ap-qa",
            kind="qa_test",
            verdict="pass",
            summary="ok",
            findings_json="[]",
            test_results_json='["pytest: 9 passed"]',
            now=NOW,
        )
        review = wf.get_review(conn, "rev_1")
        reviews = [r["review_id"] for r in wf.reviews_for_task(conn, "task_1")]
        conn.execute(
            "INSERT INTO events (ts, channel, from_agent, to_agent, task_id, kind, summary, "
            "payload_json) VALUES (?, 'task', 'ap-core', 'ap-qa', 'task_1', "
            "'task.ready_for_review', 'r', '{}')",
            (NOW,),
        )
        seq = wf.ready_for_review_seq(conn, "task_1")
        conn.execute(
            "INSERT INTO events (ts, channel, from_agent, to_agent, task_id, kind, summary, "
            "payload_json) VALUES (?, 'review', 'ap-qa', 'ap-core', 'task_1', 'review.recorded', "
            "'v', '{\"v\": 1}')",
            (NOW,),
        )
        payloads = wf.review_payloads_after(conn, "task_1", 0)
        latest = wf.latest_ready_for_review(conn, "task_1")
    assert review is not None and review["test_results"] == ["pytest: 9 passed"]
    assert reviews == ["rev_1"]
    assert seq > 0
    assert payloads == ['{"v": 1}']
    assert latest is not None and latest["summary"] == "r"


def test_agent_sync_view_of_tasks(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        _goal(conn)
        _task(conn)
        wf.assign_task(
            conn,
            "task_1",
            assignee="ap-core",
            reviewer="ap-qa",
            qa_agent=None,
            state="in_progress",
            now=NOW,
        )
        mine = [t["task_id"] for t in wf.tasks_for_agent_sync(conn, "ap-core")]
        reviewing = [t["task_id"] for t in wf.tasks_for_agent_sync(conn, "ap-qa")]
    assert mine == ["task_1"]
    assert reviewing == []
