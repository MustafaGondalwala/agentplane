"""Ticket desk: the remaining paths (reject, duplicate, link, ETA, reads, QA inbox, helpers)."""

from __future__ import annotations

from pathlib import Path

import pytest

from agentplane.services.clock import clip, hhmm, parse_iso, utc_now
from agentplane.services.tickets import TicketDesk, inbox_items
from agentplane.storage.db import read_connection
from tests.services.test_tickets_service import (
    Clock,
    RecordingKnowledge,
    _desk,
    _file_and_triage,
    _none_knowledge,
    _setup,
)


def test_reject_and_duplicate_rules(tmp_path: Path) -> None:
    _setup(tmp_path)
    desk = _desk(tmp_path, Clock(), RecordingKnowledge())
    first = desk.report("ap-qa", "a", severity="minor", evidence=["e"])
    second = desk.report("ap-qa", "b", severity="minor", evidence=["e"])
    with pytest.raises(PermissionError, match="reject"):
        desk.reject(first["ticket_id"], "ap-core", reason="no")
    with pytest.raises(ValueError, match="reason is required"):
        desk.reject(first["ticket_id"], "ap-qa", reason=" ")
    rejected = desk.reject(first["ticket_id"], "ap-qa", reason="not reproducible")
    assert rejected["state"] == "rejected"
    with pytest.raises(PermissionError, match="duplicates"):
        desk.mark_duplicate(second["ticket_id"], "ap-core", of_ticket=first["ticket_id"])
    with pytest.raises(ValueError, match="cannot duplicate itself"):
        desk.mark_duplicate(second["ticket_id"], "dev-mcp-agent-1", of_ticket=second["ticket_id"])
    with pytest.raises(KeyError, match="unknown ticket"):
        desk.mark_duplicate(second["ticket_id"], "dev-mcp-agent-1", of_ticket="tkt_missing")
    dup = desk.mark_duplicate(second["ticket_id"], "dev-mcp-agent-1", of_ticket=first["ticket_id"])
    assert dup["state"] == "duplicate" and dup["duplicate_of"] == first["ticket_id"]


def test_link_task_records_the_promotion(tmp_path: Path) -> None:
    _setup(tmp_path)
    desk = _desk(tmp_path, Clock(), RecordingKnowledge())
    ticket = desk.report("ap-qa", "t", severity="major", evidence=["e"])
    with pytest.raises(PermissionError, match="promote"):
        desk.link_task(ticket["ticket_id"], "ap-core", "task_1")
    linked = desk.link_task(ticket["ticket_id"], "dev-mcp-agent-1", "task_1")
    assert linked["task_id"] == "task_1"
    shown = desk.show(ticket["ticket_id"])
    assert shown["history"][-1]["note"] == "promoted to task task_1"
    with pytest.raises(ValueError, match="already promoted to task task_1"):
        desk.link_task(ticket["ticket_id"], "dev-mcp-agent-1", "task_2")
    assert desk.show(ticket["ticket_id"])["task_id"] == "task_1"


def test_eta_updates_while_queued_and_while_fixing(tmp_path: Path) -> None:
    _setup(tmp_path)
    desk = _desk(tmp_path, Clock(), RecordingKnowledge())
    ticket_id = _file_and_triage(desk)
    with pytest.raises(PermissionError, match="only the owner"):
        desk.update_eta(ticket_id, "dev-mcp-agent-1", eta_minutes=5)
    with pytest.raises(ValueError, match="eta_minutes"):
        desk.update_eta(ticket_id, "ap-core", eta_minutes=None)
    queued = desk.update_eta(ticket_id, "ap-core", eta_minutes=20, note="queued behind QA")
    assert queued["state"] == "assigned" and queued["eta_at"]
    desk.start(ticket_id, "ap-core", eta_minutes=15)
    fixing = desk.update_eta(ticket_id, "ap-core", eta_minutes=40)
    assert fixing["state"] == "fixing"
    with pytest.raises(ValueError, match="ETAs apply"):
        desk.mark_fixed(ticket_id, "ap-core", note="done", knowledge=_none_knowledge())
        desk.update_eta(ticket_id, "ap-core", eta_minutes=5)


def test_reads_list_show_and_counts(tmp_path: Path) -> None:
    _setup(tmp_path)
    desk = _desk(tmp_path, Clock(), RecordingKnowledge())
    assert desk.list() == []
    assert desk.counts() == {"open_concerns": 0}
    ticket_id = _file_and_triage(desk)
    listed = [t["ticket_id"] for t in desk.list(owner="ap-core")]
    assert listed == [ticket_id]
    assert desk.show(ticket_id)["history"]
    with pytest.raises(KeyError, match="unknown ticket"):
        desk.show("tkt_missing")
    assert desk.counts()["open_concerns"] == 0


def test_concern_reads_and_unknown_ids(tmp_path: Path) -> None:
    _setup(tmp_path)
    desk = _desk(tmp_path, Clock(), RecordingKnowledge())
    assert desk.list_concerns() == []
    desk.raise_concern("ap-core", "x", "y")
    assert len(desk.list_concerns(status=None)) == 1
    assert len(desk.list_concerns(status="open", limit=0)) == 1
    with pytest.raises(KeyError, match="unknown concern"):
        desk.accept_concern("cnc_missing", "ap-qa", severity="minor", evidence=["e"])


def test_qa_inbox_lists_fixed_tickets_and_open_concerns(tmp_path: Path) -> None:
    _setup(tmp_path)
    desk = _desk(tmp_path, Clock(), RecordingKnowledge())
    ticket_id = _file_and_triage(desk)
    desk.start(ticket_id, "ap-core", eta_minutes=30)
    desk.mark_fixed(ticket_id, "ap-core", note="patched", knowledge=_none_knowledge())
    desk.raise_concern("ap-core", "open question", "")
    with read_connection(tmp_path) as conn:
        actions = sorted(i["action"] for i in inbox_items(conn, "ap-qa"))
        master_actions = sorted(i["action"] for i in inbox_items(conn, "dev-mcp-agent-1"))
    assert actions == ["decide", "verify"]
    assert master_actions == []


def test_helpers_handle_missing_and_bad_values() -> None:
    assert parse_iso(None) is None
    assert parse_iso("not a time") is None
    assert hhmm(None) == "?"
    assert hhmm("2026-12-06T10:30:00+00:00") == "10:30 UTC"
    assert clip("a   b") == "a b"
    assert clip("x" * 200).endswith("…")
    assert utc_now().tzinfo is not None


def test_desk_refuses_an_implicit_state_dir() -> None:
    with pytest.raises(TypeError, match="explicit"):
        TicketDesk(None, knowledge=RecordingKnowledge())  # type: ignore[arg-type]


def test_reads_on_a_missing_database_are_empty(tmp_path: Path) -> None:
    desk = _desk(tmp_path / "no-db", Clock(), RecordingKnowledge())
    assert desk.list() == []
    assert desk.counts() == {}
    assert desk.list_concerns() == []
    assert desk.sweep_nudges() == {"ack_missed": [], "eta_missed": []}
