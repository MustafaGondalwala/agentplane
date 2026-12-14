"""Talk, ticket, bus and agent vocabularies match the origin plane values (parity)."""

from __future__ import annotations

from agentplane.domain import agents, bus, talk, tickets


def test_talk_vocabulary() -> None:
    assert talk.THREAD_KINDS == ("ask", "order")
    assert talk.THREAD_STATUSES == ("open", "answered", "escalated", "closed")
    assert talk.REPLY_STATUSES == ("working", "blocked", "done", "answered", "declined")
    assert talk.SETTLING_STATUSES == ("done", "answered", "declined")
    assert talk.HUMAN == "human"


def test_ticket_vocabulary() -> None:
    assert tickets.TICKET_STATES == (
        "reported",
        "triaged",
        "deferred",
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


def test_plane_tiers() -> None:
    assert agents.PLANE_TIERS == ("master", "lead", "worker", "human", "qa", "reviewer")
