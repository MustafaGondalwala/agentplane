"""Workflow vocabulary matches the demon source exactly (parity, see docs/migration.md)."""

from __future__ import annotations

from agentplane.domain import workflow


def test_task_states() -> None:
    assert workflow.TASK_STATES == (
        "intake",
        "assigned",
        "planning",
        "plan_review",
        "in_progress",
        "in_review",
        "final_gate",
        "done",
        "blocked",
        "cancelled",
    )


def test_goal_gate_and_review_vocabulary() -> None:
    assert workflow.GOAL_STATUSES == ("todo", "doing", "blocked", "done", "cancelled")
    assert workflow.GATE_DECISIONS == ("approved", "changes_requested", "rejected")
    assert workflow.REVIEW_KINDS == ("code_review", "qa_test")
    assert workflow.REVIEW_VERDICTS == ("pass", "fail", "changes_requested")
