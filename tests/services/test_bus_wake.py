"""Exhaustive tests for ``bus.is_wake_event`` across all event kinds."""

from __future__ import annotations

import pytest

from agentplane.services.bus import is_wake_event


@pytest.mark.parametrize(
    ("channel", "kind", "to_agent"),
    [
        ("ask", "ask.new", "core-1"),
        ("order", "order.new", "core-1"),
        ("ask", "ask.reply", "master"),
        ("order", "order.reply", "master"),
        ("ask", "ask.escalated", "master"),
        ("order", "order.escalated", "master"),
        ("ask", "ask.ack_missed", "core-1"),
        ("order", "order.ack_missed", "core-1"),
        ("ask", "ask.eta_missed", "core-1"),
        ("order", "order.eta_missed", "core-1"),
        ("task", "task.created", "master"),
        ("task", "task.assigned", "core-1"),
        ("task", "task.reassigned", "core-2"),
        ("task", "task.unblocked", "core-1"),
        ("review", "task.ready_for_review", "reviewer-1"),
        ("qa", "task.ready_for_qa", "qa-1"),
        ("plan", "plan.submitted", "master"),
        ("plan", "plan.validation_failed", "core-1"),
        ("gate", "gate.requested", "human"),
        ("gate", "gate.approved", "core-1"),
        ("gate", "gate.changes_requested", "core-1"),
        ("gate", "gate.rejected", "core-1"),
        ("review", "review.recorded", "master"),
        ("review", "review.failed", "core-1"),
        ("review", "pr.linked", "master"),
        ("qa", "qa.verdict", "master"),
        ("ticket", "ticket.reported", "master"),
        ("ticket", "ticket.triaged", "core-1"),
        ("ticket", "ticket.assigned", "core-1"),
        ("ticket", "ticket.fixed", "qa-1"),
        ("ticket", "concern.raised", "qa-1"),
        ("alert", "controller.nudge", "core-1"),
        ("alert", "controller.escalated", "master"),
        ("alert", "alert.raised", "human"),
        ("alert", "agent.quarantined", "master"),
        ("alert", "escalation.sent", "master"),
        ("alert", "quarantine.released", "core-1"),
        ("alert", "agent.stuck.deaf", "master"),
        ("alert", "knowledge.report.missing", "master"),
        ("knowledge", "knowledge.publish_reminder", "core-1"),
        ("knowledge", "knowledge.candidate", "curator-1"),
        ("knowledge", "knowledge.needs_review", "curator-1"),
    ],
)
def test_actionable_events_wake_recipient(channel: str, kind: str, to_agent: str) -> None:
    ev = {
        "channel": channel,
        "kind": kind,
        "from_agent": "other",
        "to_agent": to_agent,
        "payload": {},
    }
    assert is_wake_event(ev) is True


@pytest.mark.parametrize(
    ("channel", "kind", "to_agent"),
    [
        ("gate", "task.done", "all"),
        ("review", "task.ready_for_review", "all"),
        ("qa", "task.ready_for_qa", "all"),
        ("gate", "gate.rejected", "all"),
        ("task", "task.cancelled", "core-1"),
        ("task", "task.cancelled", "all"),
        ("alert", "task.blocked", "all"),
        ("chat", "ask.closed", "core-1"),
        ("chat", "order.closed", "core-1"),
        ("ask", "ask.extended", "core-1"),
        ("order", "order.extended", "core-1"),
        ("chat", "ask.ack_missed", "master"),
        ("chat", "order.ack_missed", "master"),
        ("chat", "ask.eta_missed", "master"),
        ("chat", "order.eta_missed", "master"),
        ("chat", "agent.status", "master"),
        ("chat", "ticket.fixing", "master"),
        ("chat", "ticket.eta", "master"),
        ("chat", "ticket.closed", "core-1"),
        ("chat", "ticket.rejected", "core-1"),
        ("chat", "ticket.verified", "core-1"),
        ("chat", "concern.declined", "core-1"),
        ("goal", "goal.created", "all"),
        ("goal", "goal.updated", "all"),
        ("goal", "goal.progress", "all"),
        ("system", "role.setting_changed", "all"),
        ("system", "role.tier_changed", "all"),
        ("system", "project.registered", "all"),
        ("knowledge", "knowledge.proposed", "all"),
        ("chat", "chat.note", "all"),
        ("chat", "chat.note", "core-1"),
    ],
)
def test_informational_and_broadcast_events_do_not_wake(
    channel: str, kind: str, to_agent: str
) -> None:
    ev = {
        "channel": channel,
        "kind": kind,
        "from_agent": "other",
        "to_agent": to_agent,
        "payload": {},
    }
    assert is_wake_event(ev) is False


def test_broadcast_wake_flag_only_honored_from_human_or_moderator() -> None:
    base = {"channel": "chat", "kind": "chat.note", "to_agent": "all", "payload": {"wake": True}}
    assert is_wake_event({**base, "from_agent": "human"}) is True
    assert (
        is_wake_event({**base, "from_agent": "ap-master"}, moderator_senders={"ap-master"}) is True
    )
    assert (
        is_wake_event({**base, "from_agent": "worker-1"}, moderator_senders={"ap-master"}) is False
    )
