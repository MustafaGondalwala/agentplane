"""Talk service: threads, replies, the settling fix (tkt_9c8485d4b6), sweeps and views."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from agentplane.domain.talk import turn_for
from agentplane.services.talk import Talk, inbox_items, waiting_items, wake_items
from agentplane.storage.db import read_connection, write_connection
from agentplane.storage.repositories import agents, settings
from tests.services.test_tickets_service import Clock, RecordingKnowledge


def _setup(state: Path, *, max_rounds: str = "20") -> None:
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
            parent_agent="dev-mcp-agent-1",
            runtime="claude",
            session_ref=None,
            status="active",
            owned_paths=[],
            metadata={},
            now="t",
        )
        agents.upsert_agent(
            conn,
            agent_id="ap-qa",
            role="qa",
            tier="qa",
            parent_agent=None,
            runtime="claude",
            session_ref=None,
            status="active",
            owned_paths=[],
            metadata={},
            now="t",
        )
        settings.set_setting(conn, "max_rounds", max_rounds, now="t")


def _talk(state: Path, clock: Clock | None = None) -> Talk:
    return Talk(state, knowledge=RecordingKnowledge(), clock=clock or Clock())  # type: ignore[arg-type]


def _ask(talk: Talk, **kw: Any) -> str:
    thread = talk.ask("ap-core", "ap-qa", "is the fix ready?", **kw)
    return str(thread["thread_id"])


def test_ask_validation_and_creation(tmp_path: Path) -> None:
    _setup(tmp_path)
    talk = _talk(tmp_path)
    with pytest.raises(ValueError, match="cannot ask itself"):
        talk.ask("ap-core", "ap-core", "q")
    with pytest.raises(ValueError, match="question is required"):
        talk.ask("ap-core", "ap-qa", "  ")
    with pytest.raises(ValueError, match="invalid kind"):
        talk.ask("ap-core", "ap-qa", "q", kind="shout")
    thread = talk.ask("ap-core", "ap-qa", "is it ready?", options=["yes", "no", " "])
    assert thread["status"] == "open"
    assert thread["options"] == ["yes", "no"]
    assert thread["messages"][0]["role"] == "question"


def test_order_needs_a_registered_target_and_an_allowed_sender(tmp_path: Path) -> None:
    _setup(tmp_path)
    talk = _talk(tmp_path)
    with pytest.raises(PermissionError, match="not registered"):
        talk.ask("dev-mcp-agent-1", "ghost", "do it", kind="order")
    with pytest.raises(PermissionError, match="may not order"):
        talk.ask("ap-qa", "ap-core", "do it", kind="order")
    order = talk.ask("dev-mcp-agent-1", "ap-core", "do it", kind="order")
    assert order["kind"] == "order"


def test_reply_validation(tmp_path: Path) -> None:
    _setup(tmp_path)
    talk = _talk(tmp_path)
    thread_id = _ask(talk)
    with pytest.raises(ValueError, match="status must be one of"):
        talk.reply(thread_id, "ap-qa", status="maybe", body="x")
    with pytest.raises(ValueError, match="body is required"):
        talk.reply(thread_id, "ap-qa", status="done", body=" ")
    with pytest.raises(ValueError, match="eta_minutes must be > 0"):
        talk.reply(thread_id, "ap-qa", status="working", body="x", eta_minutes=0)
    with pytest.raises(ValueError, match="needs eta_minutes"):
        talk.reply(thread_id, "ap-qa", status="working", body="x")
    with pytest.raises(PermissionError, match="not a party"):
        talk.reply(thread_id, "dev-mcp-agent-1", status="done", body="x")
    with pytest.raises(ValueError, match="not in options"):
        talk.ask("ap-core", "ap-qa", "pick", options=["a", "b"])
        other = talk.ask("ap-core", "ap-qa", "pick2", options=["a", "b"])
        talk.reply(other["thread_id"], "ap-qa", status="done", body="x", choice="c")


def test_receiver_answers_and_the_asker_closes_with_the_decision(tmp_path: Path) -> None:
    _setup(tmp_path)
    knowledge = RecordingKnowledge()
    talk = Talk(tmp_path, knowledge=knowledge, clock=Clock())  # type: ignore[arg-type]
    thread_id = _ask(talk)
    answered = talk.reply(thread_id, "ap-qa", status="answered", body="yes, merged")
    assert answered["status"] == "answered"
    assert answered["decision"] == "yes, merged"
    closed = talk.close(thread_id, "ap-core", note="thanks")
    assert closed["status"] == "closed"
    assert knowledge.proposed == []


def test_settling_fix_asker_done_closes_an_answered_thread(tmp_path: Path) -> None:
    """Regression for tkt_9c8485d4b6: a polite 'done' after an answer must not reopen the thread."""
    _setup(tmp_path)
    talk = _talk(tmp_path)
    thread_id = _ask(talk)
    talk.reply(thread_id, "ap-qa", status="answered", body="yes, merged")
    settled = talk.reply(thread_id, "ap-core", status="done", body="received, thanks")
    assert settled["status"] == "closed"
    assert settled["decision"] == "received, thanks"
    with read_connection(tmp_path) as conn:
        from agentplane.storage.repositories import talk as repo

        last = repo.last_message(conn, thread_id)
        assert last is not None
        assert turn_for(settled, last, "ap-core") is None
        assert turn_for(settled, last, "ap-qa") is None


def test_settling_fix_keeps_working_and_blocked_follow_ups_open(tmp_path: Path) -> None:
    _setup(tmp_path)
    talk = _talk(tmp_path)
    thread_id = _ask(talk)
    talk.reply(thread_id, "ap-qa", status="answered", body="yes")
    reopened = talk.reply(
        thread_id, "ap-core", status="working", body="one more check", eta_minutes=10
    )
    assert reopened["status"] == "open"
    assert reopened["decision"] == "yes"
    with read_connection(tmp_path) as conn:
        from agentplane.storage.repositories import talk as repo

        last = repo.last_message(conn, thread_id)
    assert last is not None
    assert turn_for(reopened, last, "ap-qa") == "reply"


def test_an_asker_settling_an_open_thread_does_not_close_it(tmp_path: Path) -> None:
    _setup(tmp_path)
    talk = _talk(tmp_path)
    thread_id = _ask(talk)
    still_open = talk.reply(thread_id, "ap-core", status="done", body="never mind")
    assert still_open["status"] == "open"


def test_repeated_rounds_escalate_at_the_cap_and_extend_resumes(tmp_path: Path) -> None:
    _setup(tmp_path, max_rounds="2")
    talk = _talk(tmp_path)
    thread_id = _ask(talk, max_rounds=2)
    talk.reply(thread_id, "ap-qa", status="working", body="still on it", eta_minutes=5)
    escalated = talk.reply(thread_id, "ap-core", status="working", body="and again", eta_minutes=5)
    assert escalated["status"] == "escalated"
    with pytest.raises(ValueError, match="paused"):
        talk.reply(thread_id, "ap-qa", status="done", body="x")
    with pytest.raises(PermissionError, match="only a master or a human"):
        talk.extend(thread_id, "ap-core")
    resumed = talk.extend(thread_id, "dev-mcp-agent-1", extra_rounds=5)
    assert resumed["status"] == "open"
    assert resumed["max_rounds"] == 7


def test_close_requires_the_asker_or_a_moderator(tmp_path: Path) -> None:
    _setup(tmp_path)
    talk = _talk(tmp_path)
    thread_id = _ask(talk)
    with pytest.raises(PermissionError, match="only the asker"):
        talk.close(thread_id, "ap-qa")
    assert talk.close(thread_id, "dev-mcp-agent-1", note="resolved")["status"] == "closed"
    with pytest.raises(ValueError, match="closed"):
        talk.extend(thread_id, "dev-mcp-agent-1")


def test_deadline_sweep_escalates_only_when_the_receiver_is_the_last_to_speak(
    tmp_path: Path,
) -> None:
    _setup(tmp_path)
    clock = Clock()
    talk = _talk(tmp_path, clock)
    waiting_id = _ask(talk, deadline_minutes=5)
    answered_id = _ask(talk, deadline_minutes=5)
    talk.reply(answered_id, "ap-qa", status="answered", body="yes")
    clock.advance(10)
    assert talk.sweep_overdue() == [waiting_id]
    assert talk.sweep_overdue() == []


def test_ack_and_eta_nudges_fire_once(tmp_path: Path) -> None:
    _setup(tmp_path)
    clock = Clock()
    talk = _talk(tmp_path, clock)
    thread_id = _ask(talk, deadline_minutes=None)
    assert talk.sweep_nudges()["ack_missed"] == []
    clock.advance(11)
    assert talk.sweep_nudges()["ack_missed"] == [thread_id]
    assert talk.sweep_nudges()["ack_missed"] == []
    talk.reply(thread_id, "ap-qa", status="working", body="on it", eta_minutes=5)
    clock.advance(6)
    assert talk.sweep_nudges()["eta_missed"] == [thread_id]
    assert talk.sweep_nudges()["eta_missed"] == []


def test_reads_list_show_and_views(tmp_path: Path) -> None:
    _setup(tmp_path)
    talk = _talk(tmp_path)
    thread_id = _ask(talk)
    assert talk.list() and talk.list()[0]["last_author"] == "ap-core"
    assert talk.show(thread_id)["messages"]
    with pytest.raises(KeyError, match="unknown thread"):
        talk.show("ask_missing")
    with read_connection(tmp_path) as conn:
        receiver = [i["action"] for i in inbox_items(conn, "ap-qa")]
        asker_waiting = [w["id"] for w in waiting_items(conn, "ap-core")]
    assert receiver == ["reply"]
    assert asker_waiting == [thread_id]


def test_status_heartbeat_updates_the_agent_and_informs_the_parent(tmp_path: Path) -> None:
    _setup(tmp_path)
    talk = _talk(tmp_path)
    updated = talk.post_status("ap-core", "busy", note="writing tests")
    assert updated["status"] == "busy"
    assert updated["metadata"]["status_note"] == "writing tests"
    with pytest.raises(ValueError, match="status is required"):
        talk.post_status("ap-core", " ")
    with pytest.raises(KeyError, match="not registered"):
        talk.post_status("ghost", "busy")


def test_missing_database_reads_are_empty(tmp_path: Path) -> None:
    talk = _talk(tmp_path / "no-db")
    assert talk.list() == []
    assert talk.sweep_overdue() == []
    assert talk.sweep_nudges() == {"ack_missed": [], "eta_missed": []}


def test_ask_refuses_an_unknown_recipient_or_sender(tmp_path: Path) -> None:
    _setup(tmp_path)
    talk = _talk(tmp_path)

    for sender, receiver, unknown in (("ap-core", "nobody", "nobody"), ("ghost", "ap-qa", "ghost")):
        with pytest.raises(ValueError, match=f"unknown agent: '{unknown}'.*ap-core, ap-qa"):
            talk.ask(sender, receiver, "hi")
    assert talk.list() == []

    # The human and the master role address are read by someone without registering.
    assert talk.ask("human", "ap-qa", "hi")["to_agent"] == "ap-qa"
    assert talk.ask("ap-core", "master", "hi")["to_agent"] == "master"


def test_a_working_note_by_the_asker_does_not_wake_a_receiver_who_answered(
    tmp_path: Path,
) -> None:
    _setup(tmp_path)
    talk = _talk(tmp_path)
    tid = _ask(talk)

    def woken() -> list[str]:
        with read_connection(tmp_path) as conn:
            return [str(item["id"]) for item in wake_items(conn, "ap-qa")]

    assert woken() == [tid]
    talk.reply(tid, "ap-qa", status="blocked", body="waiting for the human")
    talk.reply(tid, "ap-core", status="working", body="asking them now", eta_minutes=10)
    with read_connection(tmp_path) as conn:
        assert [item["id"] for item in inbox_items(conn, "ap-qa")] == [tid]
    assert woken() == []
    talk.reply(tid, "ap-core", status="answered", body="they said yes")
    with read_connection(tmp_path) as conn:
        assert wake_items(conn, "ap-qa") == inbox_items(conn, "ap-qa")


def test_list_sends_last_status_after_working_then_blocked(tmp_path: Path) -> None:
    _setup(tmp_path)
    talk = _talk(tmp_path)
    thread_id = str(talk.ask("human", "ap-qa", "CSV or JSON?")["thread_id"])
    talk.reply(thread_id, "ap-qa", status="working", body="on it", eta_minutes=10)
    talk.reply(thread_id, "ap-qa", status="blocked", body="CSV or JSON")
    row = next(item for item in talk.list() if item["thread_id"] == thread_id)
    assert row["last_author"] == "ap-qa"
    assert row["last_status"] == "blocked"
    assert row["eta_at"]
