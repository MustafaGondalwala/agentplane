"""Who acts next on a task, by its state (services/task_next) and what the board shows."""

from __future__ import annotations

from pathlib import Path

import pytest

from agentplane.services.task_next import actor_for, next_action_for
from agentplane.services.workflow import WorkflowEngine
from tests.services.test_workflow_service import Clock, _register, _setup
from tests.task_text import FOR_YOU


@pytest.mark.parametrize(
    ("state", "reviewer", "expected"),
    [
        ("intake", "", "master assigns an owner"),
        ("assigned", "", "ap-core writes the plan"),
        ("planning", "", "ap-core writes the plan"),
        ("plan_review", "", "master checks the plan and asks the human to approve Gate 1"),
        ("in_progress", "", "approved; ap-core can start"),
        ("in_review", "ap-qa", "ap-qa reviews the work"),
        ("in_review", "", "master reviews the work"),
        ("final_gate", "", "master asks the human to approve Gate 2"),
        ("blocked", "", "master unblocks the task"),
        ("done", "", ""),
        ("cancelled", "", ""),
    ],
)
def test_each_state_names_its_actor_and_action(state: str, reviewer: str, expected: str) -> None:
    text = next_action_for(state, worker="ap-core", master="master", reviewer=reviewer)
    assert text == expected


def test_no_worker_means_nobody_is_named_for_worker_states() -> None:
    assert actor_for("in_progress", worker="", master="master") == ""
    assert next_action_for("assigned", worker="", master="master") == ""


def test_a_blocked_task_carries_its_reason_until_it_is_unblocked(tmp_path: Path) -> None:
    _setup(tmp_path)
    _register(tmp_path, "worker-b")
    wf = WorkflowEngine(tmp_path, clock=Clock())
    task_id = str(wf.create_task("Fix login", "Desc", for_you=FOR_YOU)["task_id"])

    wf.block_task(task_id, "waiting on ADR", actor="master")
    shown = wf.get_task(task_id)
    assert shown["state"] == "blocked"
    assert shown["blocked_reason"] == "waiting on ADR"
    assert shown["next_action"] == "master unblocks the task"
    [row] = [item for item in wf.board_snapshot()["tasks"] if item["task_id"] == task_id]
    assert row["blocked_reason"] == "waiting on ADR"

    wf.unblock_task(task_id, actor="master")
    unblocked = wf.get_task(task_id)
    assert unblocked["blocked_reason"] is None
    assert unblocked["next_action"] != "master unblocks the task"


def test_in_review_names_the_agent_the_next_verdict_waits_for() -> None:
    """After the code review passed, the board names the tester the next: lines name."""
    tester = next_action_for(
        "in_review", worker="ap-core", master="master", reviewer="master", review_actor="ap-qa"
    )
    assert tester == "ap-qa reviews the work"
    nobody_named = next_action_for(
        "in_review", worker="ap-core", master="master", reviewer="master"
    )
    assert nobody_named == "master reviews the work"
