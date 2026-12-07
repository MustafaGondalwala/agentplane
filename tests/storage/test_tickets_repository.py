"""Tickets, concerns and their event log on a real migrated database (repositories/tickets.py)."""

from __future__ import annotations

from pathlib import Path

import pytest

from agentplane.storage.db import write_connection
from agentplane.storage.repositories import tickets

NOW = "2026-12-06T10:00:00Z"


def _ticket(
    conn: object,
    ticket_id: str,
    *,
    severity: str = "minor",
    module: str | None = "talk",
    reporter: str = "ap-qa",
) -> None:
    tickets.insert_ticket(
        conn,  # type: ignore[arg-type]
        ticket_id=ticket_id,
        title="t",
        body="b",
        severity=severity,
        module=module,
        evidence_json="[]",
        reporter=reporter,
        origin_concern_id=None,
        now=NOW,
    )
    tickets.insert_ticket_event(
        conn,  # type: ignore[arg-type]
        ticket_id=ticket_id,
        actor=reporter,
        from_state=None,
        to_state="reported",
        note="",
        created_at=NOW,
    )


def test_insert_read_and_event_log(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        _ticket(conn, "tkt_1")
        row = tickets.get_ticket(conn, "tkt_1")
        events = tickets.ticket_events(conn, "tkt_1")
        assert tickets.get_ticket(conn, "missing") is None
    assert row is not None
    assert row["state"] == "reported"
    assert row["acceptance"] == []
    assert [e["to_state"] for e in events] == ["reported"]


def test_update_only_accepts_known_columns(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        _ticket(conn, "tkt_1")
        tickets.update_ticket_fields(
            conn, "tkt_1", {"state": "assigned", "owner": "ap-core", "updated_at": NOW}
        )
        with pytest.raises(ValueError, match="not a ticket column"):
            tickets.update_ticket_fields(conn, "tkt_1", {"state; DROP TABLE tickets": "x"})
        row = tickets.get_ticket(conn, "tkt_1")
    assert row is not None and row["state"] == "assigned" and row["owner"] == "ap-core"


def test_eta_and_nudge_flags(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        _ticket(conn, "tkt_1")
        tickets.update_ticket_fields(conn, "tkt_1", {"state": "assigned"})
        tickets.update_eta(conn, "tkt_1", eta_at="2026-12-06T12:00:00Z", now=NOW)
        pending = tickets.tickets_eta_pending(conn)
        tickets.set_nudged_eta(conn, "tkt_1")
        still = tickets.tickets_eta_pending(conn)
    assert [t["ticket_id"] for t in pending] == ["tkt_1"]
    assert still == []


def test_latest_fixed_note_is_the_newest_fixed_event(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        _ticket(conn, "tkt_1")
        for note in ("first fix", "second fix"):
            tickets.insert_ticket_event(
                conn,
                ticket_id="tkt_1",
                actor="ap-core",
                from_state="fixing",
                to_state="fixed",
                note=note,
                created_at=NOW,
            )
        assert tickets.latest_fixed_note(conn, "tkt_1") == "second fix"


def test_concern_accept_and_decline(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        tickets.insert_concern(
            conn,
            concern_id="cnc_1",
            raised_by="ap-qa",
            title="a",
            body="b",
            module=None,
            severity_hint=None,
            evidence_json="[]",
            now=NOW,
        )
        tickets.insert_concern(
            conn,
            concern_id="cnc_2",
            raised_by="ap-qa",
            title="c",
            body="d",
            module=None,
            severity_hint=None,
            evidence_json="[]",
            now=NOW,
        )
        tickets.set_concern_accepted(
            conn, "cnc_1", decided_by="ap-qa", decision_note=None, ticket_id="tkt_1", now=NOW
        )
        tickets.set_concern_declined(
            conn, "cnc_2", decided_by="ap-qa", decision_note="dup", now=NOW
        )
        accepted = tickets.get_concern(conn, "cnc_1")
        declined = tickets.get_concern(conn, "cnc_2")
        open_left = tickets.open_concerns(conn)
    assert accepted is not None and accepted["status"] == "accepted"
    assert declined is not None and declined["status"] == "declined"
    assert open_left == []


def test_list_hides_closed_unless_asked_and_sorts_by_severity(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        _ticket(conn, "minor_1", severity="minor")
        _ticket(conn, "blocker_1", severity="blocker")
        _ticket(conn, "closed_1", severity="blocker")
        tickets.update_ticket_fields(conn, "closed_1", {"state": "closed"})
        open_ids = [
            t["ticket_id"]
            for t in tickets.list_tickets(
                conn, state=None, owner=None, module=None, include_closed=False, limit=50
            )
        ]
        all_ids = [
            t["ticket_id"]
            for t in tickets.list_tickets(
                conn, state=None, owner=None, module=None, include_closed=True, limit=50
            )
        ]
    assert open_ids == ["blocker_1", "minor_1"]
    assert "closed_1" in all_ids


def test_counts_and_views(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        _ticket(conn, "tkt_1", reporter="ap-qa")
        tickets.update_ticket_fields(conn, "tkt_1", {"state": "assigned", "owner": "ap-core"})
        _ticket(conn, "tkt_2", reporter="ap-qa")
        by_state, open_concerns = tickets.ticket_counts(conn)
        inbox = [t["ticket_id"] for t in tickets.inbox_tickets(conn, "ap-core")]
        reported = [t["ticket_id"] for t in tickets.unassigned_reports(conn)]
        waiting = [t["ticket_id"] for t in tickets.waiting_tickets(conn, "ap-qa")]
    assert by_state == {"assigned": 1, "reported": 1}
    assert open_concerns == 0
    assert inbox == ["tkt_1"]
    assert reported == ["tkt_2"]
    assert waiting == ["tkt_1"]


def test_concern_limit_is_clamped_to_at_least_one(tmp_path: Path) -> None:
    # Matches the origin: limit 0 and negative limits clamp to 1, never to zero or all rows.
    with write_connection(tmp_path) as conn:
        for index in range(3):
            tickets.insert_concern(
                conn,
                concern_id=f"cnc_{index}",
                raised_by="ap-qa",
                title="t",
                body="b",
                module=None,
                severity_hint=None,
                evidence_json="[]",
                now=NOW,
            )
        for limit in (0, -1):
            assert len(tickets.concerns_by_status(conn, status=None, limit=limit)) == 1
            assert len(tickets.concerns_by_status(conn, status="open", limit=limit)) == 1
