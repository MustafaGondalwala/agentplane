"""Ticket desk service: concerns, the fix lifecycle, nudges and the inbox (services/tickets.py)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from agentplane.services.tickets import (
    TicketDesk,
    inbox_items,
    record_shown,
    waiting_items,
    wake_items,
)
from agentplane.storage.db import read_connection, write_connection
from agentplane.storage.repositories import agents, events, settings
from agentplane.storage.repositories import tickets as tickets_repo

START = datetime(2026, 12, 6, 10, 0, tzinfo=UTC)


def _none_knowledge() -> dict[str, object]:
    return {"candidates": [], "none_reason": "Nothing new learned in this change.", "used": []}


class Clock:
    """A clock the test moves by hand."""

    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> datetime:
        return self.now

    def advance(self, minutes: float) -> None:
        self.now = self.now + timedelta(minutes=minutes)


class RecordingKnowledge:
    """Stands in for the knowledge service and records what the ticket desk sent it."""

    def __init__(self) -> None:
        self.changed: list[dict[str, Any]] = []
        self.proposed: list[dict[str, Any]] = []
        self.reports: list[dict[str, Any]] = []

    def note_changed(self, conn: object, **kwargs: Any) -> None:
        self.changed.append(kwargs)

    def propose(self, conn: object, **kwargs: Any) -> None:
        self.proposed.append(kwargs)

    def accept_report(self, conn: object, **kwargs: Any) -> None:
        self.reports.append(kwargs)


def _setup(state: Path, *, qa: str | None = "ap-qa") -> None:
    with write_connection(state) as conn:
        agents.upsert_agent(
            conn,
            agent_id="dev-mcp-agent-1",
            role="coding",
            tier="master",
            parent_agent=None,
            runtime="claude",
            session_ref=None,
            status="active",
            owned_paths=[],
            metadata={},
            now="t",
        )
        agents.upsert_agent(
            conn,
            agent_id="ap-core",
            role="coding",
            tier="lead",
            parent_agent=None,
            runtime="claude",
            session_ref=None,
            status="active",
            owned_paths=[],
            metadata={},
            now="t",
        )
        if qa is not None:
            settings.set_setting(conn, "qa_agent", qa, now="t")


def _desk(state: Path, clock: Clock, knowledge: RecordingKnowledge) -> TicketDesk:
    return TicketDesk(state, knowledge=knowledge, clock=clock)  # type: ignore[arg-type]


def _file_and_triage(desk: TicketDesk, owner: str = "ap-core") -> str:
    ticket = desk.report("ap-qa", "login broken", "steps", severity="major", evidence=["log:12"])
    desk.triage(
        ticket["ticket_id"],
        "dev-mcp-agent-1",
        root_cause="race in login",
        acceptance=["login works"],
        owner=owner,
    )
    return str(ticket["ticket_id"])


def test_only_qa_or_a_human_files_tickets(tmp_path: Path) -> None:
    _setup(tmp_path)
    desk = _desk(tmp_path, Clock(), RecordingKnowledge())
    assert desk.report("ap-qa", "t", severity="minor", evidence=["e"])["state"] == "reported"
    assert desk.report("human", "t2", severity="minor", evidence=["e"])["state"] == "reported"
    with pytest.raises(PermissionError, match="file a ticket"):
        desk.report("ap-core", "nope", severity="minor", evidence=["e"])


def test_with_no_qa_agent_set_only_a_human_can_file_or_verify(tmp_path: Path) -> None:
    _setup(tmp_path, qa=None)
    knowledge = RecordingKnowledge()
    desk = _desk(tmp_path, Clock(), knowledge)
    with pytest.raises(PermissionError, match="not set"):
        desk.report("ap-qa", "t", severity="minor", evidence=["e"])
    ticket = desk.report("human", "t", severity="minor", evidence=["e"])
    assert ticket["state"] == "reported"


def test_triage_needs_root_cause_and_acceptance_and_a_moderator(tmp_path: Path) -> None:
    _setup(tmp_path)
    desk = _desk(tmp_path, Clock(), RecordingKnowledge())
    ticket = desk.report("ap-qa", "t", severity="minor", evidence=["e"])
    with pytest.raises(ValueError, match="root_cause"):
        desk.triage(ticket["ticket_id"], "dev-mcp-agent-1", root_cause="", acceptance=["x"])
    with pytest.raises(ValueError, match="acceptance"):
        desk.triage(ticket["ticket_id"], "dev-mcp-agent-1", root_cause="r", acceptance=[])
    with pytest.raises(PermissionError, match="triage"):
        desk.triage(ticket["ticket_id"], "ap-core", root_cause="r", acceptance=["x"])
    triaged = desk.triage(ticket["ticket_id"], "dev-mcp-agent-1", root_cause="r", acceptance=["x"])
    assert triaged["state"] == "triaged"


def test_fix_lifecycle_and_knowledge_hooks(tmp_path: Path) -> None:
    _setup(tmp_path)
    clock, knowledge = Clock(), RecordingKnowledge()
    desk = _desk(tmp_path, clock, knowledge)
    ticket_id = _file_and_triage(desk)
    started = desk.start(ticket_id, "ap-core", eta_minutes=30)
    assert started["state"] == "fixing"
    fixed = desk.mark_fixed(
        ticket_id,
        "ap-core",
        note="patched",
        changed_files=["src/login.py"],
        knowledge=_none_knowledge(),
    )
    assert fixed["state"] == "fixed"
    assert knowledge.changed[0]["files"] == ["src/login.py"]
    verified = desk.verify(ticket_id, "ap-qa", passed=True, note="rechecked")
    assert verified["state"] == "verified"
    assert knowledge.proposed == []
    closed = desk.close(ticket_id, "dev-mcp-agent-1", note="done")
    assert closed["state"] == "closed"


def test_failed_verification_reopens_to_the_owner(tmp_path: Path) -> None:
    _setup(tmp_path)
    desk = _desk(tmp_path, Clock(), RecordingKnowledge())
    ticket_id = _file_and_triage(desk)
    desk.start(ticket_id, "ap-core", eta_minutes=30)
    desk.mark_fixed(ticket_id, "ap-core", note="patched", knowledge=_none_knowledge())
    reopened = desk.verify(ticket_id, "ap-qa", passed=False, note="still broken")
    assert reopened["state"] == "assigned"


def test_only_the_owner_starts_and_an_eta_is_required(tmp_path: Path) -> None:
    _setup(tmp_path)
    desk = _desk(tmp_path, Clock(), RecordingKnowledge())
    ticket_id = _file_and_triage(desk)
    with pytest.raises(PermissionError, match="only the owner"):
        desk.start(ticket_id, "dev-mcp-agent-1", eta_minutes=10)
    with pytest.raises(ValueError, match="eta_minutes"):
        desk.start(ticket_id, "ap-core", eta_minutes=0)


def test_invalid_transition_is_refused(tmp_path: Path) -> None:
    _setup(tmp_path)
    desk = _desk(tmp_path, Clock(), RecordingKnowledge())
    ticket = desk.report("ap-qa", "t", severity="minor", evidence=["e"])
    with pytest.raises(ValueError, match="needs one of"):
        desk.close(ticket["ticket_id"], "dev-mcp-agent-1")


def test_concern_is_accepted_into_a_ticket_once(tmp_path: Path) -> None:
    _setup(tmp_path)
    desk = _desk(tmp_path, Clock(), RecordingKnowledge())
    concern = desk.raise_concern("ap-core", "flaky test", "fails sometimes", module="talk")
    accepted = desk.accept_concern(
        concern["concern_id"], "ap-qa", severity="minor", evidence=["ci:88"]
    )
    assert accepted["concern"]["status"] == "accepted"
    assert accepted["ticket"]["origin_concern_id"] == concern["concern_id"]
    with pytest.raises(ValueError, match="already accepted"):
        desk.accept_concern(concern["concern_id"], "ap-qa", severity="minor", evidence=["x"])


def test_concern_decline_needs_a_reason(tmp_path: Path) -> None:
    _setup(tmp_path)
    desk = _desk(tmp_path, Clock(), RecordingKnowledge())
    concern = desk.raise_concern("ap-core", "noise", "")
    with pytest.raises(ValueError, match="reason is required"):
        desk.decline_concern(concern["concern_id"], "ap-qa", reason="  ")
    declined = desk.decline_concern(concern["concern_id"], "ap-qa", reason="not a defect")
    assert declined["status"] == "declined"


def test_ack_nudge_fires_once_after_the_window(tmp_path: Path) -> None:
    _setup(tmp_path)
    clock = Clock()
    desk = _desk(tmp_path, clock, RecordingKnowledge())
    ticket_id = _file_and_triage(desk)
    assert desk.sweep_nudges()["ack_missed"] == []
    clock.advance(11)  # ack_minutes defaults to 10
    assert desk.sweep_nudges()["ack_missed"] == [ticket_id]
    assert desk.sweep_nudges()["ack_missed"] == []


def test_eta_nudge_fires_once_after_the_eta(tmp_path: Path) -> None:
    _setup(tmp_path)
    clock = Clock()
    desk = _desk(tmp_path, clock, RecordingKnowledge())
    ticket_id = _file_and_triage(desk)
    desk.start(ticket_id, "ap-core", eta_minutes=5)
    clock.advance(6)
    assert desk.sweep_nudges()["eta_missed"] == [ticket_id]
    assert desk.sweep_nudges()["eta_missed"] == []


def test_inbox_views_follow_the_role(tmp_path: Path) -> None:
    _setup(tmp_path)
    desk = _desk(tmp_path, Clock(), RecordingKnowledge())
    ticket_id = _file_and_triage(desk)
    with read_connection(tmp_path) as conn:
        owner_items = [i["action"] for i in inbox_items(conn, "ap-core")]
        qa_items = [i["action"] for i in inbox_items(conn, "ap-qa")]
        waiting = [w["id"] for w in waiting_items(conn, "ap-qa")]
    assert owner_items == ["fix"]
    assert qa_items == []
    assert waiting == [ticket_id]
    assert desk.counts()["assigned"] == 1


def test_mark_fixed_notifies_master_when_no_qa_agent_is_set(tmp_path: Path) -> None:
    _setup(tmp_path, qa=None)
    desk = _desk(tmp_path, Clock(), RecordingKnowledge())
    ticket = desk.report("human", "t", severity="minor", evidence=["e"])
    desk.triage(ticket["ticket_id"], "dev-mcp-agent-1", root_cause="r", acceptance=["x"])
    desk.assign(ticket["ticket_id"], "dev-mcp-agent-1", owner="ap-core")
    desk.start(ticket["ticket_id"], "ap-core", eta_minutes=15)
    desk.mark_fixed(
        ticket["ticket_id"], "ap-core", note="fixed without qa", knowledge=_none_knowledge()
    )
    with read_connection(tmp_path) as conn:
        _, rows = events.poll_events(
            conn,
            from_seq=0,
            addresses=("master",),
            exclude_sender=None,
            channels=(),
            task_id=None,
            limit=50,
        )
    fixed_events = [r for r in rows if r["kind"] == "ticket.fixed"]
    assert len(fixed_events) == 1
    assert fixed_events[0]["to_agent"] == "master"


_MODULE_MAP = """
[modules.cli]
paths = ["src/cli/**"]
"""


def test_ticket_gets_a_module_and_a_short_id(tmp_path: Path) -> None:
    _setup(tmp_path)
    desk = _desk(tmp_path, Clock(), RecordingKnowledge())
    first = desk.report("ap-qa", "one", severity="minor", evidence=["notes"])
    assert first["module"] == "general"
    assert first["short_id"] == "T-1"

    (tmp_path / "modules.toml").write_text(_MODULE_MAP, encoding="utf-8")
    named = desk.report("ap-qa", "two", severity="minor", evidence=["x"], module="general")
    assert named["module"] == "general"
    assert named["short_id"] == "T-2"
    derived = desk.report(
        "ap-qa", "three", severity="minor", evidence=["src/cli/main.py", "README.md"]
    )
    assert derived["module"] == "cli"
    missed = desk.report("ap-qa", "four", severity="minor", evidence=["docs/readme.md"])
    assert missed["module"] == "general"
    with pytest.raises(ValueError, match="not in modules"):
        desk.report("ap-qa", "bad", severity="minor", evidence=["e"], module="missing")

    (tmp_path / "modules.toml").write_text("modules = [\n", encoding="utf-8")
    with pytest.raises(ValueError, match="is invalid"):
        desk.report("ap-qa", "bad toml", severity="minor", evidence=["e"])
    (tmp_path / "modules.toml").unlink()
    after = desk.report("ap-qa", "five", severity="minor", evidence=["e"])
    assert after["short_id"] == "T-5"


@pytest.mark.parametrize(
    ("qa", "raised_by", "notified", "notice"),
    [
        ("", "dev", None, "agentplane settings set qa_agent"),
        ("ap-qa", "dev", "ap-qa", "Told the QA agent 'ap-qa'"),
        ("ap-qa", "ap-qa", None, "You are the QA agent"),
    ],
)
def test_raise_concern_says_who_was_told(
    tmp_path: Path, qa: str, raised_by: str, notified: str | None, notice: str
) -> None:
    with write_connection(tmp_path) as conn:
        settings.set_setting(conn, "qa_agent", qa, now="t")
    desk = TicketDesk(tmp_path, knowledge=RecordingKnowledge(), clock=Clock())  # type: ignore[arg-type]

    concern = desk.raise_concern(raised_by, "HALF coupon untested")

    assert concern["notified"] == notified
    assert notice in concern["notice"]


def _woken(state: Path, clock: Clock) -> list[str]:
    with read_connection(state) as conn:
        items = wake_items(conn, "ap-core", clock().isoformat())
    return [str(item["id"]) for item in items]


def test_an_owned_ticket_wakes_until_acknowledged_and_again_after_the_eta(
    tmp_path: Path,
) -> None:
    _setup(tmp_path)
    clock = Clock()
    desk = _desk(tmp_path, clock, RecordingKnowledge())
    ticket_id = _file_and_triage(desk)
    assert _woken(tmp_path, clock) == [ticket_id]
    clock.advance(1)
    desk.start(ticket_id, "ap-core", eta_minutes=30)
    assert _woken(tmp_path, clock) == []
    with read_connection(tmp_path) as conn:
        assert [item["id"] for item in inbox_items(conn, "ap-core")] == [ticket_id]
    clock.advance(31)
    assert _woken(tmp_path, clock) == [ticket_id]


def test_another_agents_event_wakes_the_owner_again(tmp_path: Path) -> None:
    _setup(tmp_path)
    clock = Clock()
    desk = _desk(tmp_path, clock, RecordingKnowledge())
    ticket_id = _file_and_triage(desk)
    desk.start(ticket_id, "ap-core", eta_minutes=30)
    with write_connection(tmp_path) as conn:
        tickets_repo.insert_ticket_event(
            conn,
            ticket_id=ticket_id,
            actor="dev-mcp-agent-1",
            from_state="fixing",
            to_state="fixing",
            note="one more thing",
            created_at=clock().isoformat(),
        )
    assert _woken(tmp_path, clock) == [ticket_id]


_EXACT_FILE_MAP = """
[modules.dispatch]
paths = ["src/domain/gates.py"]

[modules.architecture]
paths = ["src/domain"]
"""


def test_evidence_with_a_line_suffix_gets_the_module_of_its_file(tmp_path: Path) -> None:
    _setup(tmp_path)
    (tmp_path / "modules.toml").write_text(_EXACT_FILE_MAP, encoding="utf-8")
    desk = _desk(tmp_path, Clock(), RecordingKnowledge())
    plain = desk.report("ap-qa", "plain", severity="minor", evidence=["src/domain/gates.py"])
    lined = desk.report("ap-qa", "line", severity="minor", evidence=["src/domain/gates.py:5"])
    ranged = desk.report("ap-qa", "range", severity="minor", evidence=["src/domain/gates.py:5-9"])
    assert plain["module"] == "dispatch"
    assert lined["module"] == "dispatch"
    assert ranged["module"] == "dispatch"


def test_raise_concern_refuses_an_unknown_module_at_once(tmp_path: Path) -> None:
    _setup(tmp_path)
    (tmp_path / "modules.toml").write_text(_EXACT_FILE_MAP, encoding="utf-8")
    desk = _desk(tmp_path, Clock(), RecordingKnowledge())
    with pytest.raises(ValueError, match="not in modules"):
        desk.raise_concern("dev", "unknown module", module="nosuchmod")
    kept = desk.raise_concern("dev", "known module", module="dispatch")
    assert kept["module"] == "dispatch"


def test_qa_verify_and_decide_items_wake_qa(tmp_path: Path) -> None:
    _setup(tmp_path)
    clock = Clock()
    desk = _desk(tmp_path, clock, RecordingKnowledge())
    concern_id = desk.raise_concern("ap-core", "missing test")["concern_id"]
    ticket_id = _file_and_triage(desk)
    desk.start(ticket_id, "ap-core", eta_minutes=30)
    desk.mark_fixed(
        ticket_id,
        "ap-core",
        note="fixed",
        knowledge={"candidates": [], "none_reason": "test", "used": []},
    )
    with read_connection(tmp_path) as conn:
        woken_ids = {item["id"] for item in wake_items(conn, "ap-qa", clock().isoformat())}
        assert woken_ids == {ticket_id, concern_id}


def _register_qa(state: Path) -> None:
    with write_connection(state) as conn:
        agents.upsert_agent(
            conn,
            agent_id="ap-qa",
            role="qa",
            tier="lead",
            parent_agent=None,
            runtime="claude",
            session_ref=None,
            status="active",
            owned_paths=[],
            metadata={"k": 1},
            now="t",
        )


def test_a_shown_verify_or_decide_item_stays_quiet_until_it_changes(tmp_path: Path) -> None:
    _setup(tmp_path)
    _register_qa(tmp_path)
    clock = Clock()
    desk = _desk(tmp_path, clock, RecordingKnowledge())
    concern_id = desk.raise_concern("ap-core", "missing test")["concern_id"]
    ticket_id = _file_and_triage(desk)
    desk.start(ticket_id, "ap-core", eta_minutes=30)
    desk.mark_fixed(
        ticket_id,
        "ap-core",
        note="fixed",
        knowledge={"candidates": [], "none_reason": "test", "used": []},
    )
    with write_connection(tmp_path) as conn:
        first = wake_items(conn, "ap-qa", clock().isoformat())
        assert {item["id"] for item in first} == {ticket_id, concern_id}
        record_shown(conn, "ap-qa", first)
        assert wake_items(conn, "ap-qa", clock().isoformat()) == []
        assert {item["id"] for item in inbox_items(conn, "ap-qa")} == {ticket_id, concern_id}
    clock.advance(1)
    desk.verify(ticket_id, "ap-qa", passed=False, note="still broken")
    desk.start(ticket_id, "ap-core", eta_minutes=30)
    clock.advance(1)
    desk.mark_fixed(
        ticket_id,
        "ap-core",
        note="fixed again",
        knowledge={"candidates": [], "none_reason": "test", "used": []},
    )
    with write_connection(tmp_path) as conn:
        woken = {item["id"] for item in wake_items(conn, "ap-qa", clock().isoformat())}
        assert woken == {ticket_id}
        assert {item["id"] for item in inbox_items(conn, "ap-qa")} == {ticket_id, concern_id}


def test_a_gone_item_drops_its_mark_and_other_metadata_stays(tmp_path: Path) -> None:
    _setup(tmp_path)
    _register_qa(tmp_path)
    clock = Clock()
    desk = _desk(tmp_path, clock, RecordingKnowledge())
    ticket_id = _file_and_triage(desk)
    desk.start(ticket_id, "ap-core", eta_minutes=30)
    desk.mark_fixed(
        ticket_id,
        "ap-core",
        note="fixed",
        knowledge={"candidates": [], "none_reason": "test", "used": []},
    )
    with write_connection(tmp_path) as conn:
        first = wake_items(conn, "ap-qa", clock().isoformat())
        record_shown(conn, "ap-qa", first)
        row = agents.get_agent(conn, "ap-qa")
        assert row is not None
        assert ticket_id in row["metadata"]["shown_wake"]
        assert row["metadata"]["k"] == 1
    clock.advance(1)
    desk.verify(ticket_id, "ap-qa", passed=True, note="rechecked")
    with write_connection(tmp_path) as conn:
        record_shown(conn, "ap-qa", [])
        row = agents.get_agent(conn, "ap-qa")
        assert row is not None
        assert ticket_id not in row["metadata"].get("shown_wake", {})
        assert row["metadata"]["k"] == 1
        assert wake_items(conn, "ap-qa", clock().isoformat()) == []
