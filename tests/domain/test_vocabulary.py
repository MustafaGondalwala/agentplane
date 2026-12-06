"""The domain vocabularies match the demon source exactly (parity, see docs/migration.md)."""

from __future__ import annotations

from agentplane.domain import agents, bus, monitor, talk, tickets, workflow


def test_task_and_gate_vocabulary() -> None:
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
    assert workflow.GOAL_STATUSES == ("todo", "doing", "blocked", "done", "cancelled")
    assert workflow.GATE_DECISIONS == ("approved", "changes_requested", "rejected")
    assert workflow.REVIEW_KINDS == ("code_review", "qa_test")
    assert workflow.REVIEW_VERDICTS == ("pass", "fail", "changes_requested")


def test_ticket_vocabulary() -> None:
    assert tickets.TICKET_STATES == (
        "reported",
        "triaged",
        "assigned",
        "fixing",
        "fixed",
        "verified",
        "closed",
        "rejected",
        "duplicate",
    )
    assert tickets.TERMINAL_STATES == ("closed", "rejected", "duplicate")
    assert tickets.SEVERITIES == ("blocker", "major", "minor", "trivial")
    assert tickets.CONCERN_STATUSES == ("open", "accepted", "declined")


def test_talk_vocabulary() -> None:
    assert talk.THREAD_KINDS == ("ask", "order")
    assert talk.THREAD_STATUSES == ("open", "answered", "escalated", "closed")
    assert talk.REPLY_STATUSES == ("working", "blocked", "done", "answered", "declined")
    assert talk.SETTLING_STATUSES == ("done", "answered", "declined")
    assert talk.HUMAN == "human"


def test_bus_channels() -> None:
    assert bus.VALID_CHANNELS == (
        "chat",
        "task",
        "plan",
        "review",
        "qa",
        "gate",
        "alert",
        "goal",
        "system",
        "ask",
        "order",
        "ticket",
        "knowledge",
    )
    assert bus.WAKE_CHANNELS == ("ask", "order", "ticket")
    assert set(bus.WAKE_CHANNELS) <= set(bus.VALID_CHANNELS)


def test_monitor_retention_and_fields() -> None:
    assert monitor.FIELDS == ("ts", "sid", "ag", "ev", "tool", "tuid", "ms", "nt", "rt")
    assert (monitor.RAW_RETENTION_DAYS, monitor.ROLLUP_RETENTION_DAYS) == (7, 30)
    assert monitor.FYI_RETENTION_DAYS == 90


def test_plane_tiers() -> None:
    assert agents.PLANE_TIERS == ("master", "lead", "worker", "human", "qa", "reviewer")
