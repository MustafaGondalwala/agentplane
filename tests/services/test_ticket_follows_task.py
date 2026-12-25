"""A ticket that was promoted to a task moves with that task (services/tickets.follow_task)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from agentplane.services import controller
from agentplane.services.tickets import TicketDesk, inbox_items, waiting_items
from agentplane.services.workflow import WorkflowEngine
from agentplane.storage.db import read_connection, write_connection
from agentplane.storage.repositories import tickets as tickets_repo
from tests.plan_parts import plain_parts
from tests.services.test_tickets_service import Clock, RecordingKnowledge, _desk
from tests.services.test_workflow_service import (
    _none_knowledge,
    _register,
    _setup,
    _valid_plan_kwargs,
)
from tests.task_text import FOR_YOU

MASTER = "master"


class Board:
    def __init__(self, state: Path) -> None:
        _setup(state)
        with write_connection(state) as conn:
            from agentplane.storage.repositories import settings

            settings.set_setting(conn, "qa_agent", "ap-qa", now="t")
        _register(state, "worker-b")
        self.state = state
        self.clock = Clock()
        self.desk: TicketDesk = _desk(state, self.clock, RecordingKnowledge())
        self.wf = WorkflowEngine(state, clock=self.clock)

    def ticket(self) -> str:
        ticket = self.desk.report("ap-qa", "login broken", severity="major", evidence=["l:1"])
        tid = str(ticket["ticket_id"])
        self.desk.triage(tid, MASTER, root_cause="race", acceptance=["works"])
        return tid

    def promote(self, ticket_id: str) -> str:
        task_id = str(self.wf.create_task("Fix login", "Desc", for_you=FOR_YOU)["task_id"])
        self.desk.link_task(ticket_id, MASTER, task_id)
        return task_id

    def assign(self, task_id: str, who: str = "ap-core") -> None:
        self.wf.assign_task(task_id, who, assigned_by="human")

    def plan(self, task_id: str, who: str = "ap-core") -> str:
        return str(
            self.wf.submit_plan(task_id, who, parts=plain_parts(), **_valid_plan_kwargs())["gate"][
                "gate_id"
            ]
        )

    def submit(self, task_id: str) -> None:
        self.wf.submit_work(
            task_id,
            "ap-core",
            summary="done",
            knowledge=_none_knowledge(),
            test_summary="pytest: passed",
        )

    def to_gate2(self, task_id: str) -> str:
        self.wf.decide_gate(self.plan(task_id), decision="approved")
        self.submit(task_id)
        self.wf.submit_review(
            task_id, "ap-architect", kind="code_review", verdict="pass", summary="ok"
        )
        out = self.wf.submit_review(task_id, "ap-qa", kind="qa_test", verdict="pass", summary="ok")
        assert out["task"]["state"] == "final_gate"
        return str(self.wf.pending_gates()[0]["gate_id"])

    def show(self, ticket_id: str) -> tuple[str, str | None]:
        tk = self.desk.show(ticket_id)
        return str(tk["state"]), tk["owner"]

    def qa_told(self, ticket_id: str) -> int:
        with read_connection(self.state) as conn:
            row = conn.execute(
                "SELECT COUNT(*) FROM events WHERE kind = 'ticket.fixed' "
                "AND to_agent = 'ap-qa' AND payload_json LIKE ?",
                (f"%{ticket_id}%",),
            ).fetchone()
        return int(row[0])


@pytest.fixture
def board(tmp_path: Path) -> Board:
    return Board(tmp_path)


def test_the_ticket_shows_each_step_of_its_task(board: Board) -> None:
    ticket = board.ticket()
    task = board.promote(ticket)
    assert board.show(ticket) == ("triaged", None)
    board.assign(task)
    assert board.show(ticket) == ("assigned", "ap-core")
    gate = board.plan(task)
    assert board.show(ticket) == ("assigned", "ap-core")
    board.wf.decide_gate(gate, decision="approved")
    assert board.show(ticket) == ("fixing", "ap-core")
    board.submit(task)
    assert board.show(ticket) == ("fixing", "ap-core")


def test_gate_two_hands_the_ticket_to_qa_once(board: Board) -> None:
    ticket = board.ticket()
    task = board.promote(ticket)
    board.assign(task)
    board.wf.decide_gate(board.to_gate2(task), decision="approved")
    board.desk.sweep_nudges()
    assert board.show(ticket) == ("fixed", "ap-core")
    assert board.qa_told(ticket) == 1
    assert board.desk.verify(ticket, "ap-qa", passed=True, note="ran it")["state"] == "verified"
    assert board.desk.close(ticket, MASTER)["state"] == "closed"


def test_a_failed_verify_is_not_overwritten(board: Board) -> None:
    ticket = board.ticket()
    task = board.promote(ticket)
    board.assign(task)
    board.wf.decide_gate(board.to_gate2(task), decision="approved")
    board.desk.verify(ticket, "ap-qa", passed=False, note="still broken")
    board.desk.sweep_nudges()
    assert board.show(ticket) == ("assigned", "ap-core")
    assert board.qa_told(ticket) == 1
    board.desk.start(ticket, "ap-core", eta_minutes=5)
    board.desk.mark_fixed(ticket, "ap-core", note="again", knowledge=_none_knowledge())
    assert board.show(ticket)[0] == "fixed"


def test_gate_two_changes_keep_it_fixing_and_reassign_moves_the_owner(board: Board) -> None:
    ticket = board.ticket()
    task = board.promote(ticket)
    board.assign(task)
    board.wf.decide_gate(board.to_gate2(task), decision="changes_requested", note="more")
    assert board.show(ticket) == ("fixing", "ap-core")
    board.wf.reassign_task(task, "human", assignee="worker-b")
    assert board.show(ticket) == ("fixing", "worker-b")


def test_a_wider_plan_does_not_move_the_ticket_back(board: Board) -> None:
    ticket = board.ticket()
    task = board.promote(ticket)
    board.assign(task)
    board.wf.decide_gate(board.plan(task), decision="approved")
    board.plan(task)
    board.desk.sweep_nudges()
    assert board.show(ticket) == ("fixing", "ap-core")


@pytest.mark.parametrize("how", ["cancel", "gate1", "gate2"])
def test_a_cancelled_task_frees_the_ticket(board: Board, how: str) -> None:
    ticket = board.ticket()
    task = board.promote(ticket)
    board.assign(task)
    if how == "cancel":
        board.wf.cancel_task(task, "not needed")
    elif how == "gate1":
        board.wf.decide_gate(board.plan(task), decision="rejected")
    else:
        board.wf.decide_gate(board.to_gate2(task), decision="rejected")
    assert board.show(ticket) == ("triaged", None)
    assert board.desk.show(ticket)["task_id"] is None
    assert task in board.desk.show(ticket)["history"][-1]["note"]
    board.promote(ticket)


def test_an_open_task_blocks_the_ticket_verbs_and_the_reminders(board: Board) -> None:
    ticket = board.ticket()
    task = board.promote(ticket)
    with pytest.raises(ValueError, match="follows task"):
        board.desk.assign(ticket, MASTER, "worker-b")
    board.assign(task)
    for verb in (
        lambda: board.desk.assign(ticket, MASTER, "worker-b"),
        lambda: board.desk.start(ticket, "ap-core", eta_minutes=5),
        lambda: board.desk.update_eta(ticket, "ap-core", eta_minutes=5),
        lambda: board.desk.mark_fixed(ticket, "ap-core", note="x", knowledge=_none_knowledge()),
    ):
        with pytest.raises(ValueError, match=task):
            verb()
    board.clock.advance(600)
    swept = board.desk.sweep_nudges()
    assert swept == {"ack_missed": [], "eta_missed": []}
    with read_connection(board.state) as conn:
        assert [i for i in inbox_items(conn, "ap-core") if i["kind"] == "ticket"] == []
        assert waiting_items(conn, MASTER) == []


def test_old_links_are_caught_up_by_the_sweep(board: Board) -> None:
    """A link made before this change: the task is done and the ticket still says triaged."""
    ticket = board.ticket()
    task = str(board.wf.create_task("Fix login", "Desc", for_you=FOR_YOU)["task_id"])
    board.assign(task)
    board.wf.decide_gate(board.to_gate2(task), decision="approved")
    with write_connection(board.state) as conn:
        tickets_repo.update_ticket_fields(conn, ticket, {"task_id": task})
    board.desk.sweep_nudges()
    assert board.show(ticket) == ("fixed", "ap-core")
    assert board.qa_told(ticket) == 1


def test_a_ticket_without_a_task_is_untouched(board: Board) -> None:
    ticket = board.ticket()
    board.desk.assign(ticket, MASTER, "ap-core")
    board.desk.sweep_nudges()
    assert board.show(ticket) == ("assigned", "ap-core")
    board.desk.start(ticket, "ap-core", eta_minutes=5)


def test_the_returned_link_is_already_in_line(board: Board) -> None:
    ticket = board.ticket()
    task = str(board.wf.create_task("Fix login", "Desc", for_you=FOR_YOU)["task_id"])
    board.assign(task)
    out: dict[str, Any] = board.desk.link_task(ticket, MASTER, task)
    assert (out["state"], out["owner"]) == ("assigned", "ap-core")


def _overdue(board: Board, ticket_id: str) -> list[str]:
    plan = controller.reconcile(board.state, clock=board.clock)
    return [str(i) for i in plan["items"] if ticket_id in str(i) and "overdue_eta" in str(i)]


@pytest.mark.parametrize("assigned", [False, True])
def test_an_eta_from_before_the_link_is_not_chased(board: Board, assigned: bool) -> None:
    ticket = board.ticket()
    board.desk.assign(ticket, MASTER, "ap-core")
    board.desk.start(ticket, "ap-core", eta_minutes=5)
    task = board.promote(ticket)
    if assigned:
        board.assign(task)
    board.clock.advance(60)
    assert board.desk.show(ticket)["eta_at"] is None
    assert _overdue(board, ticket) == []


def test_an_old_link_with_an_eta_is_cleared_by_the_sweep(board: Board) -> None:
    """A board from before: state and owner already match the task, only the ETA is left."""
    ticket = board.ticket()
    board.desk.assign(ticket, MASTER, "ap-core")
    board.desk.start(ticket, "ap-core", eta_minutes=5)
    task = str(board.wf.create_task("Fix login", "Desc", for_you=FOR_YOU)["task_id"])
    board.assign(task)
    board.wf.decide_gate(board.plan(task), decision="approved")
    with write_connection(board.state) as conn:
        tickets_repo.update_ticket_fields(conn, ticket, {"task_id": task})
    board.clock.advance(60)
    assert _overdue(board, ticket) != []
    board.desk.sweep_nudges()
    assert board.show(ticket) == ("fixing", "ap-core")
    assert _overdue(board, ticket) == []


def test_a_deferred_ticket_with_a_task_follows_it_and_without_stays_deferred(board: Board) -> None:
    linked_done = board.ticket()
    board.desk.defer(linked_done, MASTER, reason="later")
    task_done = board.promote(linked_done)
    board.assign(task_done)
    assert board.show(linked_done) == ("assigned", "ap-core")
    board.wf.decide_gate(board.to_gate2(task_done), decision="approved")
    assert board.show(linked_done) == ("fixed", "ap-core")

    linked_cancelled = board.ticket()
    board.desk.defer(linked_cancelled, MASTER, reason="later")
    task_cancelled = board.promote(linked_cancelled)
    board.wf.cancel_task(task_cancelled, "dropped")
    assert board.show(linked_cancelled) == ("triaged", None)
    assert board.desk.show(linked_cancelled)["task_id"] is None

    # A deferred ticket already pointing at a task is picked up by following().
    retro = board.ticket()
    board.desk.defer(retro, MASTER, reason="later")
    task_retro = str(board.wf.create_task("Retro fix", "Desc", for_you=FOR_YOU)["task_id"])
    board.assign(task_retro)
    board.wf.decide_gate(board.plan(task_retro), decision="approved")
    with write_connection(board.state) as conn:
        tickets_repo.update_ticket_fields(conn, retro, {"task_id": task_retro})
    board.desk.sweep_nudges()
    assert board.show(retro) == ("fixing", "ap-core")

    # A deferred ticket without a task stays deferred.
    parked = board.ticket()
    board.desk.defer(parked, MASTER, reason="after 1.1")
    board.desk.sweep_nudges()
    assert board.show(parked) == ("deferred", None)
