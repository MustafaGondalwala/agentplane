"""A ticket can be unassigned to triaged, or deferred with a reason, and comes back by triage."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.services.test_tickets_service import (
    Clock,
    RecordingKnowledge,
    _desk,
    _file_and_triage,
    _setup,
)
from tests.services.test_ticket_follows_task import Board

MASTER = "dev-mcp-agent-1"


def test_unassign_returns_an_assigned_ticket_to_triaged_with_no_owner(tmp_path: Path) -> None:
    _setup(tmp_path)
    desk = _desk(tmp_path, Clock(), RecordingKnowledge())
    ticket_id = _file_and_triage(desk, owner="ap-core")
    assert desk.show(ticket_id)["state"] == "assigned"

    with pytest.raises(PermissionError, match="unassign"):
        desk.unassign(ticket_id, "ap-core")
    freed = desk.unassign(ticket_id, MASTER)

    assert freed["state"] == "triaged"
    assert freed["owner"] is None


def test_defer_parks_a_ticket_and_triage_brings_it_back(tmp_path: Path) -> None:
    _setup(tmp_path)
    desk = _desk(tmp_path, Clock(), RecordingKnowledge())
    ticket_id = _file_and_triage(desk, owner="ap-core")

    with pytest.raises(ValueError, match="reason is required"):
        desk.defer(ticket_id, MASTER, reason=" ")
    parked = desk.defer(ticket_id, MASTER, reason="waits for the 1.1 release")

    assert parked["state"] == "deferred"
    assert parked["owner"] is None
    assert desk.show(ticket_id)["history"][-1]["note"] == "waits for the 1.1 release"

    back = desk.triage(ticket_id, MASTER, root_cause="still true", acceptance=["works"])
    assert back["state"] == "triaged"


def test_a_deferred_ticket_is_never_nudged(tmp_path: Path) -> None:
    _setup(tmp_path)
    clock = Clock()
    desk = _desk(tmp_path, clock, RecordingKnowledge())
    ticket_id = _file_and_triage(desk, owner="ap-core")
    desk.defer(ticket_id, MASTER, reason="later")

    clock.advance(120)
    assert desk.sweep_nudges() == {"ack_missed": [], "eta_missed": []}


def test_a_ticket_following_an_open_task_cannot_be_unassigned_or_deferred(
    tmp_path: Path,
) -> None:
    board = Board(tmp_path)
    ticket_id = board.ticket()
    task_id = board.promote(ticket_id)
    board.assign(task_id)

    with pytest.raises(ValueError, match="follows task"):
        board.desk.unassign(ticket_id, "master")
    with pytest.raises(ValueError, match="follows task"):
        board.desk.defer(ticket_id, "master", reason="no")
