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
from tests.task_text import FOR_YOU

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


def test_a_huge_short_id_is_unknown_and_does_not_crash(
    desk_and_state: tuple[TicketDesk, Path, Clock, WorkflowEngine],
) -> None:
    desk, _state, _clock, _wf = desk_and_state
    with pytest.raises(KeyError, match="no ticket has that short id"):
        desk.show("T-" + "9" * 30)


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
    task_id = str(wf.create_task("Fix login", "Desc", for_you=FOR_YOU)["task_id"])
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


# -- write commands by short id -------------------------------------------------------------------

Env = tuple[TicketDesk, Path, Clock, WorkflowEngine]
SPELLINGS = pytest.mark.parametrize("prefix", ["T-", "t-"])


def _typed(short_id: str, prefix: str) -> str:
    return prefix + short_id.removeprefix("T-")


def _triaged(desk: TicketDesk, ticket_id: str, **kwargs: str) -> None:
    desk.triage(ticket_id, MASTER, root_cause="race", acceptance=["works"], **kwargs)


def _events(desk: TicketDesk, long_id: str) -> int:
    return len(desk.show(long_id)["history"])


@SPELLINGS
def test_the_owner_and_qa_steps_change_the_ticket_by_short_id(
    desk_and_state: Env, prefix: str
) -> None:
    desk, _state, _clock, _wf = desk_and_state
    long_id, short_id = _filed(desk)
    typed = _typed(short_id, prefix)

    _triaged(desk, typed)
    assert desk.show(long_id)["state"] == "triaged"
    desk.assign(typed, MASTER, "worker-b")
    assert desk.show(long_id)["owner"] == "worker-b"
    desk.unassign(typed, MASTER)
    assert desk.show(long_id)["owner"] is None
    desk.assign(typed, MASTER, "worker-b")

    before = _events(desk, long_id)
    desk.update_eta(typed, "worker-b", eta_minutes=30)
    assert desk.show(long_id)["eta_at"] is not None
    assert _events(desk, long_id) == before + 1
    desk.start(typed, "worker-b", eta_minutes=10)
    assert desk.show(long_id)["state"] == "fixing"
    report: dict[str, object] = {"candidates": [], "none_reason": "test", "used": []}
    desk.mark_fixed(typed, "worker-b", note="done", knowledge=report)
    assert desk.show(long_id)["state"] == "fixed"
    desk.verify(typed, "ap-qa", passed=True, note="checked")
    assert desk.show(long_id)["state"] == "verified"
    desk.close(typed, MASTER)
    assert desk.show(long_id)["state"] == "closed"


@SPELLINGS
def test_defer_and_reject_change_the_ticket_by_short_id(desk_and_state: Env, prefix: str) -> None:
    desk, _state, _clock, _wf = desk_and_state
    long_id, short_id = _filed(desk)
    typed = _typed(short_id, prefix)

    desk.defer(typed, MASTER, reason="later")
    assert desk.show(long_id)["state"] == "deferred"
    _triaged(desk, typed)
    desk.reject(typed, MASTER, reason="not a bug")
    assert desk.show(long_id)["state"] == "rejected"


@SPELLINGS
def test_duplicate_by_short_id_stores_the_long_ids(desk_and_state: Env, prefix: str) -> None:
    desk, _state, _clock, _wf = desk_and_state
    first_long, first_short = _filed(desk)
    long_id, short_id = _filed(desk)

    desk.mark_duplicate(_typed(short_id, prefix), MASTER, of_ticket=_typed(first_short, prefix))
    shown = desk.show(long_id)
    assert shown["state"] == "duplicate"
    assert shown["duplicate_of"] == first_long


@SPELLINGS
def test_a_ticket_cannot_duplicate_itself_under_another_id(
    desk_and_state: Env, prefix: str
) -> None:
    desk, _state, _clock, _wf = desk_and_state
    long_id, short_id = _filed(desk)
    typed = _typed(short_id, prefix)

    for ticket_id, of_ticket in ((typed, long_id), (long_id, typed)):
        with pytest.raises(ValueError, match="cannot duplicate itself"):
            desk.mark_duplicate(ticket_id, MASTER, of_ticket=of_ticket)
    assert desk.show(long_id)["state"] == "reported"


@SPELLINGS
def test_promote_by_short_id_links_one_task_once(desk_and_state: Env, prefix: str) -> None:
    desk, _state, _clock, wf = desk_and_state
    long_id, short_id = _filed(desk)
    typed = _typed(short_id, prefix)
    _triaged(desk, long_id)
    task_id = str(wf.create_task("Fix login", "Desc", for_you=FOR_YOU)["task_id"])

    desk.check_promotable(typed, MASTER)
    desk.link_task(typed, MASTER, task_id)
    assert desk.show(long_id)["task_id"] == task_id
    with pytest.raises(ValueError, match="already promoted"):
        desk.check_promotable(typed, MASTER)
