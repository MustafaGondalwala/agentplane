"""Home lists under Waits for you only the rows the human can act on."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from agentplane.services import bus
from agentplane.services.home import home_overview
from agentplane.services.pulls import PullService
from agentplane.services.talk import Talk
from agentplane.services.workflow import WorkflowEngine
from agentplane.storage.db import write_connection
from agentplane.storage.repositories import agents as agents_repo
from agentplane.storage.repositories import workflow as workflow_repo
from tests.task_text import FOR_YOU

_START = datetime(2026, 12, 14, 10, 0, tzinfo=UTC)
_NOW = _START + timedelta(days=1)
_STOPPED = _START + timedelta(hours=2)


class _Sink:
    def __getattr__(self, name: str) -> object:
        return lambda *args, **kwargs: None


class _Listeners:
    def __init__(self, *up: str) -> None:
        self.up = set(up)

    def state(self, agent_id: str) -> dict[str, object]:
        if agent_id in self.up:
            return {"health": "up", "down_since": None}
        return {"health": "down", "down_since": _STOPPED.isoformat()}


def _agent(state: Path, agent_id: str, tier: str = "worker", role: str = "coding") -> None:
    with write_connection(state) as conn:
        agents_repo.upsert_agent(
            conn,
            agent_id=agent_id,
            role=role,
            tier=tier,
            parent_agent=None,
            runtime="cli",
            session_ref=None,
            status="idle",
            owned_paths=[],
            metadata={},
            now=_START.isoformat(),
        )


def _talk(state: Path, at: list[datetime]) -> Talk:
    return Talk(state, knowledge=_Sink(), clock=lambda: at[0])  # type: ignore[arg-type]


def _task(state: Path, title: str, *, stage: str, owner: str | None = "dev-1") -> str:
    engine = WorkflowEngine(state, clock=lambda: _START)
    task_id = str(engine.create_task(title, "for the agent", for_you=FOR_YOU)["task_id"])
    with write_connection(state) as conn:
        if owner:
            workflow_repo.assign_task(
                conn,
                task_id,
                assignee=owner,
                reviewer="lead-1",
                qa_agent=None,
                state=stage,
                now=(_NOW - timedelta(hours=1)).isoformat(),
            )
        else:
            workflow_repo.set_task_state(conn, task_id, stage, now=_START.isoformat())
        if stage == "blocked":
            bus.publish(
                conn,
                channel="alert",
                from_agent=owner or "boss",
                to_agent="all",
                kind="task.blocked",
                summary="blocked",
                now=_START.isoformat(),
                task_id=task_id,
                payload={"reason": "the schema is missing"},
            )
    return task_id


def _gate(state: Path, task_id: str, gate_type: str) -> str:
    gate_id = f"gate_{task_id}"
    with write_connection(state) as conn:
        workflow_repo.insert_gate(
            conn,
            gate_id=gate_id,
            task_id=task_id,
            gate_type=gate_type,
            requested_by="dev-1",
            payload_json="{}",
            now=_START.isoformat(),
        )
    return gate_id


class _Board:
    """One of each row Home knows, with a master that can or cannot be reached."""

    def __init__(self, state: Path) -> None:
        self.state = state
        _agent(state, "boss", "master", "master")
        _agent(state, "dev-1")
        _agent(state, "dev-2")
        _agent(state, "helper", "worker", "master")
        at = [_START]
        talk = _talk(state, at)
        self.expired = str(talk.ask("dev-1", "dev-2", "which file?")["thread_id"])
        self.mine = str(talk.ask("human", "dev-2", "any news?")["thread_id"])
        at[0] = _NOW
        talk.sweep_overdue()
        self.question = str(talk.ask("dev-2", "human", "which colour?")["thread_id"])
        at[0] = _STOPPED - timedelta(minutes=30)
        talk.ask("dev-2", "dev-1", "are you there?")
        self.free = _task(state, "Free", stage="intake", owner=None)
        self.blocked = _task(state, "Stopped", stage="blocked")
        self.plan = _gate(state, _task(state, "Plan me", stage="plan_review"), "plan_approval")
        held = _task(state, "Not yet", stage="final_gate")
        self.held = _gate(state, held, "final_go_ahead")
        PullService(state, clock=lambda: _START).link(held, 7, by="dev-1", state="draft")

    def home(self, *, reachable: bool, moment: datetime = _NOW) -> dict[str, Any]:
        listeners = _Listeners("boss") if reachable else _Listeners()
        return home_overview(
            [("demo", "Demo", self.state)],
            listener_health_for=lambda _state: listeners,
            background_jobs=None,
            clock=lambda: moment,
        )


def _by_id(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {str(row["id"]): row for row in rows}


@pytest.fixture
def board(tmp_path: Path) -> _Board:
    return _Board(tmp_path)


def test_with_a_master_only_what_you_can_do_waits(board: _Board) -> None:
    home = board.home(reachable=True)

    assert set(_by_id(home["attention"])) == {
        board.plan,
        board.question,
        board.mine,
        "permission:demo:helper",
    }
    aside = _by_id(home["not_for_you"])
    assert {row_id: row["group"] for row_id, row in aside.items()} == {
        "deaf:demo:dev-1": "stopped_chat",
        f"task:demo:{board.blocked}": "blocked_task",
        board.held: "not_ready",
        board.expired: "agent_question",
    }
    assert [row["title"] for row in home["not_started"]] == ["Free"]


def test_the_closed_rows_say_who_sees_to_them(board: _Board) -> None:
    aside = _by_id(board.home(reachable=True)["not_for_you"])

    deaf = aside["deaf:demo:dev-1"]
    assert deaf["title"] == "dev-1 stopped listening with 1 waiting"
    assert deaf["note"] == "the master sees to it"
    assert deaf["link"] == "/p/demo/listeners"
    blocked = aside[f"task:demo:{board.blocked}"]
    assert blocked["title"] == "Blocked task: Stopped (the schema is missing)"
    assert blocked["note"] == "the master unblocks it"
    held = aside[board.held]
    assert (held["title"], held["from"]) == ("Result: Not yet", "dev-1")
    assert held["note"] == "it cannot be approved yet"
    question = aside[board.expired]
    assert question["title"] == "Question from dev-1 to dev-2 ran out of time: which file?"
    assert question["note"] == "the master answers it"
    assert question["link"] == f"/p/demo/talk/{board.expired}"


def test_without_a_master_the_rows_come_back_with_what_to_do(board: _Board) -> None:
    home = board.home(reachable=False)

    waits = _by_id(home["attention"])
    assert waits["deaf:demo:dev-1"]["title"] == (
        "dev-1 stopped listening with 1 waiting, and no master can be reached. "
        "You: run agentplane --as dev-1 listen in that chat, or start a master"
    )
    assert waits["deaf:demo:dev-1"]["group"] == "stopped_chat"
    assert waits[f"task:demo:{board.blocked}"]["title"] == (
        "Blocked task: Stopped (the schema is missing). "
        "No master can be reached. You: start a master to unblock it"
    )
    assert waits[f"task:demo:{board.free}"]["title"] == (
        "Task without an owner: Free. "
        "No master can be reached. You: start a master to give it to someone"
    )
    assert waits[board.expired]["title"] == (
        "Expired ask from dev-1 to dev-2, and no master can be reached. You: answer it: which file?"
    )
    assert home["not_started"] == []
    # Nothing to press on a result that is not ready, so it is still not counted.
    [held] = home["not_for_you"]
    assert (held["id"], held["group"]) == (board.held, "not_ready")
    assert held["note"] == "it cannot be approved yet · no master can be reached"


@pytest.mark.parametrize("reachable", [True, False])
def test_a_question_to_or_from_you_always_waits(board: _Board, reachable: bool) -> None:
    waits = _by_id(board.home(reachable=reachable)["attention"])

    assert waits[board.question]["title"] == "Question for you from dev-2: which colour?"
    assert waits[board.mine]["title"] == (
        "Your ask to dev-2 expired. You: extend or close it: any news?"
    )
    assert waits[board.plan]["title"] == "Plan to approve: Plan me"


def test_a_stopped_chat_says_when_it_stopped(board: _Board) -> None:
    later = _NOW + timedelta(hours=3)

    [row] = [
        row
        for row in board.home(reachable=True, moment=later)["not_for_you"]
        if row["group"] == "stopped_chat"
    ]
    assert row["since"] == _STOPPED.isoformat()

    with write_connection(board.state) as conn:
        agents_repo.touch_agent(
            conn,
            "dev-1",
            status=None,
            session_ref=None,
            now=(_NOW + timedelta(hours=1)).isoformat(),
        )
    [again] = [
        row
        for row in board.home(reachable=True, moment=later)["not_for_you"]
        if row["group"] == "stopped_chat"
    ]
    assert again["since"] == (_NOW + timedelta(hours=1)).isoformat()


@pytest.mark.parametrize("reachable", [True, False])
def test_nothing_is_listed_twice(board: _Board, reachable: bool) -> None:
    # Four days on, the blocked task is also quiet enough for Stuck.
    with write_connection(board.state) as conn:
        workflow_repo.set_task_state(conn, board.blocked, "blocked", now=_START.isoformat())

    home = board.home(reachable=reachable, moment=_START + timedelta(days=4))

    lists = ("attention", "not_for_you", "stuck", "not_started")
    links = [row["link"] for name in lists for row in home[name]]
    tasks = [link for link in links if "/tasks/" in link]
    assert len(tasks) == len(set(tasks))
    blocked_link = f"/p/demo/tasks/{board.blocked}"
    in_stuck = [row for row in home["stuck"] if row["link"] == blocked_link]
    # With a master it stays under Stuck; without one it moves to Waits for you.
    assert len(in_stuck) == (1 if reachable else 0)


def test_a_project_with_no_database_has_an_empty_closed_list(tmp_path: Path) -> None:
    home = home_overview(
        [("new", "New", tmp_path / "none")],
        listener_health_for=lambda _state: None,
        background_jobs=None,
        clock=lambda: _NOW,
    )

    assert (home["attention"], home["not_for_you"]) == ([], [])
    assert "not_for_you" not in home["projects"][0]


def test_without_listener_information_no_chat_is_called_stopped(board: _Board) -> None:
    home = home_overview(
        [("demo", "Demo", board.state)],
        listener_health_for=lambda _state: None,
        background_jobs=None,
        clock=lambda: _NOW,
    )

    rows = [*home["attention"], *home["not_for_you"]]
    assert not [row for row in rows if str(row["id"]).startswith("deaf:")]
    assert board.held in _by_id(home["not_for_you"])
