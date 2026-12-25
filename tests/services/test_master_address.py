"""A master answers what was sent to the master address (tkt_202c4048ef)."""

from __future__ import annotations

from pathlib import Path

import pytest

from agentplane.cli import next_step
from agentplane.services.talk import Talk, inbox_items, waiting_items
from agentplane.services.workflow import WorkflowEngine
from agentplane.storage.db import read_connection, write_connection
from agentplane.storage.repositories import agents as agents_repo
from tests.task_text import FOR_YOU

_NOW = "2026-12-14T10:00:00+00:00"


class _Sink:
    def __getattr__(self, name: str) -> object:
        return lambda *args, **kwargs: None


def _agent(state: Path, agent_id: str, *, tier: str = "worker", role: str = "coding") -> None:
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
            now=_NOW,
        )


def _team(state: Path) -> Talk:
    _agent(state, "worker-1")
    _agent(state, "master-1", tier="master", role="master")
    return Talk(state, knowledge=_Sink())  # type: ignore[arg-type]


def _lines(state: Path, me: str) -> list[tuple[str, str]]:
    with read_connection(state) as conn:
        return next_step._wake(conn, me, [])


def test_a_master_sees_and_answers_a_question_sent_to_master(tmp_path: Path) -> None:
    talk = _team(tmp_path)
    tid = talk.ask("worker-1", "master", "ready")["thread_id"]

    with read_connection(tmp_path) as conn:
        [item] = inbox_items(conn, "master-1")
    assert (item["id"], item["action"]) == (tid, "reply")
    [(who, what)] = _lines(tmp_path, "master-1")
    assert who == "master-1"
    assert f"`agentplane --as master-1 reply --thread {tid} --status answered" in what

    answered = talk.reply(tid, "master-1", status="answered", body="welcome")

    assert (answered["to_agent"], answered["status"]) == ("master-1", "answered")
    with read_connection(tmp_path) as conn:
        assert [i["action"] for i in inbox_items(conn, "worker-1")] == ["close"]


def test_the_asker_is_told_which_master_answers(tmp_path: Path) -> None:
    talk = _team(tmp_path)
    thread = talk.ask("worker-1", "master", "ready")

    with read_connection(tmp_path) as conn:
        line = next_step._receiver_line(conn, thread)

    assert line is not None and line[0] == "master-1"


def test_the_first_master_to_reply_takes_the_thread(tmp_path: Path) -> None:
    talk = _team(tmp_path)
    _agent(tmp_path, "master-2", tier="master", role="master")
    tid = talk.ask("worker-1", "master", "ready")["thread_id"]

    talk.reply(tid, "master-2", status="working", body="looking", eta_minutes=5)

    with read_connection(tmp_path) as conn:
        assert inbox_items(conn, "master-1") == []
        assert [i["id"] for i in waiting_items(conn, "worker-1")] == [tid]
    assert [who for who, _ in _lines(tmp_path, "master-2")] == ["master-2"]
    with pytest.raises(PermissionError, match="not a party"):
        talk.reply(tid, "master-1", status="answered", body="me too")


@pytest.mark.parametrize("agent", ["worker-2", "human"])
def test_nobody_else_can_answer_for_the_master(tmp_path: Path, agent: str) -> None:
    talk = _team(tmp_path)
    _agent(tmp_path, "worker-2")
    tid = talk.ask("worker-1", "master", "ready")["thread_id"]

    with pytest.raises(PermissionError, match="not a party"):
        talk.reply(tid, agent, status="answered", body="no")


def test_an_agent_registered_as_master_keeps_its_own_threads(tmp_path: Path) -> None:
    talk = _team(tmp_path)
    _agent(tmp_path, "master", tier="master")
    tid = talk.ask("worker-1", "master", "ready")["thread_id"]

    with read_connection(tmp_path) as conn:
        assert inbox_items(conn, "master-1") == []
    with pytest.raises(PermissionError, match="not a party"):
        talk.reply(tid, "master-1", status="answered", body="no")


def test_a_refused_assign_names_the_next_step(tmp_path: Path) -> None:
    _agent(tmp_path, "master-1", role="master")
    engine = WorkflowEngine(tmp_path)
    task_id = engine.create_task("Greet", "greet", for_you=FOR_YOU)["task_id"]

    with pytest.raises(PermissionError) as refused:
        engine.assign_task(task_id, "worker-1", assigned_by="master-1")

    assert "agentplane agent grant master-1 --tier master" in str(refused.value)
    assert "Allow" in str(refused.value)
