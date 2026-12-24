"""A ticket opens by its short id (T-12) as well as its long id (tkt_...), and shows its task."""

from __future__ import annotations

from pathlib import Path

import pytest

from agentplane.services.tickets import TicketDesk
from agentplane.services.workflow import WorkflowEngine
from agentplane.storage.db import read_connection, write_connection
from agentplane.storage.repositories import settings
from agentplane.storage.repositories import workflow as workflow_repo
from tests.services.test_tickets_service import Clock, RecordingKnowledge, _desk
from tests.services.test_workflow_service import _register, _setup

MASTER = "master"


@pytest.fixture
def desk_and_state(tmp_path: Path) -> tuple[TicketDesk, Path, Clock, WorkflowEngine]:
    _setup(tmp_path)
    with write_connection(tmp_path) as conn:
        settings.set_setting(conn, "qa_agent", "ap-qa", now="t")
    _register(tmp_path, "worker-b")
    clock = Clock()
    desk: TicketDesk = _desk(tmp_path, clock, RecordingKnowledge())
    return desk, tmp_path, clock, WorkflowEngine(tmp_path, clock=clock)


def _filed(desk: TicketDesk) -> tuple[str, str]:
    """Return (long id, short id) of a new ticket."""
    ticket = desk.report("ap-qa", "login broken", severity="major", evidence=["l:1"])
    long_id = str(ticket["ticket_id"])
    short_id = str(desk.show(long_id)["short_id"])
    return long_id, short_id


def test_the_short_id_and_the_long_id_open_the_same_ticket(
    desk_and_state: tuple[TicketDesk, Path, Clock, WorkflowEngine],
) -> None:
    desk, _state, _clock, _wf = desk_and_state
    long_id, short_id = _filed(desk)
    assert short_id.startswith("T-")

    by_short = desk.show(short_id)
    by_long = desk.show(long_id)
    assert by_short["ticket_id"] == long_id == by_long["ticket_id"]
    assert by_short["history"] == by_long["history"]


def test_the_short_id_is_matched_without_regard_to_case_or_spaces(
    desk_and_state: tuple[TicketDesk, Path, Clock, WorkflowEngine],
) -> None:
    desk, _state, _clock, _wf = desk_and_state
    long_id, short_id = _filed(desk)
    number = short_id.removeprefix("T-")

    assert desk.show(f"t-{number}")["ticket_id"] == long_id
    assert desk.show(f"  {short_id}  ")["ticket_id"] == long_id


def test_an_unknown_short_id_gives_a_clear_error(
    desk_and_state: tuple[TicketDesk, Path, Clock, WorkflowEngine],
) -> None:
    desk, _state, _clock, _wf = desk_and_state
    _filed(desk)
    with pytest.raises(KeyError, match=r"unknown ticket: T-999 \(no ticket has that short id\)"):
        desk.show("T-999")


def test_an_unknown_long_id_keeps_the_old_error(
    desk_and_state: tuple[TicketDesk, Path, Clock, WorkflowEngine],
) -> None:
    desk, _state, _clock, _wf = desk_and_state
    with pytest.raises(KeyError, match="unknown ticket: tkt_nope"):
        desk.show("tkt_nope")


def test_a_ticket_without_a_task_shows_no_task_state(
    desk_and_state: tuple[TicketDesk, Path, Clock, WorkflowEngine],
) -> None:
    desk, _state, _clock, _wf = desk_and_state
    _long_id, short_id = _filed(desk)
    shown = desk.show(short_id)
    assert shown["task_id"] is None
    assert shown["task_state"] is None


def test_a_promoted_ticket_shows_its_task_and_the_task_state(
    desk_and_state: tuple[TicketDesk, Path, Clock, WorkflowEngine],
) -> None:
    desk, state, _clock, wf = desk_and_state
    long_id, short_id = _filed(desk)
    desk.triage(long_id, MASTER, root_cause="race", acceptance=["works"])
    task_id = str(wf.create_task("Fix login", "Desc")["task_id"])
    desk.link_task(long_id, MASTER, task_id)

    shown = desk.show(short_id)
    assert shown["task_id"] == task_id
    with read_connection(state) as conn:
        task = workflow_repo.get_task(conn, task_id)
    assert task is not None
    assert shown["task_state"] == task["state"]

    wf.assign_task(task_id, "worker-b", assigned_by="human")
    with read_connection(state) as conn:
        task = workflow_repo.get_task(conn, task_id)
    assert task is not None
    assert desk.show(short_id)["task_state"] == task["state"]
