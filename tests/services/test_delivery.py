"""A working chat is told about a new message once, without the text of it."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest

from agentplane.services import bus, delivery
from agentplane.services.talk import Talk
from agentplane.storage.db import read_connection, write_connection
from agentplane.storage.repositories import agents, events, sessions
from tests.cli.test_listen_hook import CHAT, ME, SILENT, _Board, _StillWaiting, board

__all__ = ["board"]

NOW = datetime(2026, 12, 6, 10, 0, tzinfo=UTC)


class _Sink:
    def __getattr__(self, name: str) -> object:
        return lambda *args, **kwargs: None


def _setup(state: Path) -> Talk:
    with write_connection(state) as conn:
        for agent_id, tier in (("master-1", "master"), ("worker-1", "worker")):
            agents.upsert_agent(
                conn,
                agent_id=agent_id,
                role="coding",
                tier=tier,
                parent_agent=None,
                runtime="claude",
                session_ref=None,
                status="idle",
                owned_paths=[],
                metadata={},
                now=NOW.isoformat(),
            )
        sessions.bind_session(conn, "chat-1", "worker-1", runtime="claude", now=NOW.isoformat())
    return Talk(state, knowledge=_Sink(), clock=lambda: NOW)  # type: ignore[arg-type]


def test_a_new_message_is_named_once_and_stays_unread(tmp_path: Path) -> None:
    talk = _setup(tmp_path)
    assert delivery.notice(tmp_path, "chat-1", clock=lambda: NOW) is None
    talk.ask("master-1", "worker-1", "the secret words of the question")

    note = delivery.notice(tmp_path, "chat-1", clock=lambda: NOW)

    assert note == (
        "agentplane: 1 new for you (ask.new from master-1). Run: agentplane --as worker-1 sync"
    )
    assert delivery.notice(tmp_path, "chat-1", clock=lambda: NOW) is None
    with read_connection(tmp_path) as conn:
        assert events.get_cursor(conn, "worker-1") == 0


def test_a_question_behind_many_quiet_events_is_still_named(tmp_path: Path) -> None:
    talk = _setup(tmp_path)
    with write_connection(tmp_path) as conn:
        # More than two pages of events that wake nobody.
        for number in range(450):
            bus.publish(
                conn,
                channel="talk",
                from_agent="master-1",
                to_agent="worker-1",
                kind="note.fyi",
                summary=f"note {number}",
                now=NOW.isoformat(),
            )
    assert delivery.notice(tmp_path, "chat-1", clock=lambda: NOW) is None
    talk.ask("master-1", "worker-1", "look")

    note = delivery.notice(tmp_path, "chat-1", clock=lambda: NOW)

    assert note is not None and "1 new for you (ask.new from master-1)" in note


def test_an_unbound_chat_or_no_database_says_nothing(tmp_path: Path) -> None:
    assert delivery.notice(tmp_path, "chat-1") is None
    _setup(tmp_path).ask("master-1", "worker-1", "look")

    assert delivery.notice(tmp_path, "another-chat") is None
    assert delivery.notice(tmp_path, "") is None


# The note after a tool call and the hook wait, on the hook tests' scratch board.


def _tool_call(board: _Board, chat: str = CHAT) -> str | None:
    return delivery.notice(board.state, chat, clock=board.time.wall)


def _quiet_wait(board: _Board) -> None:
    board.time.sleeps = 0
    with pytest.raises(_StillWaiting):
        board.hook()


def test_named_after_a_tool_call_is_not_named_again_at_the_turn_end(board: _Board) -> None:
    before = board.cursor()
    board.assign()
    assert _tool_call(board)

    _quiet_wait(board)

    assert board.cursor() == before


def test_named_by_the_wait_is_not_named_again_after_a_tool_call(board: _Board) -> None:
    board.assign()
    assert board.hook().code == 2

    assert _tool_call(board) is None


def test_a_question_named_inside_the_turn_gets_one_reminder_at_its_end(board: _Board) -> None:
    board.ask()
    assert _tool_call(board)

    reminder = board.hook()

    assert reminder.code == 2
    assert reminder.err.startswith("agentplane: 1 to do (ask reply). Run:")
    _quiet_wait(board)


def test_a_wait_running_through_the_turn_leaves_the_reminder_to_the_next_one(
    board: _Board,
) -> None:
    def a_question_is_named_mid_turn() -> None:
        board.ask()
        assert _tool_call(board)

    board.time.steps = [a_question_is_named_mid_turn]

    _quiet_wait(board)

    board.time.sleeps = 0
    assert board.hook().err.startswith("agentplane: 1 to do (ask reply). Run:")
    _quiet_wait(board)


def test_a_reopened_chat_hears_what_a_tool_call_named_before(board: _Board) -> None:
    board.ask()
    assert _tool_call(board)

    reopened = board.hook("SessionStart")

    assert "1 new (ask.new from peer), 1 to do (ask reply)" in reopened.err


def test_a_broadcast_the_note_never_looks_at_still_wakes(board: _Board) -> None:
    with write_connection(board.state) as conn:
        agents.set_tier(conn, "peer", "master")
        bus.publish(
            conn,
            channel="alert",
            from_agent="peer",
            to_agent="all",
            kind="note.broadcast",
            summary="stop",
            now=NOW.isoformat(),
            payload={"wake": True},
        )
    board.assign()
    note = _tool_call(board)
    assert note is not None and "1 new for you (task.assigned from peer)" in note

    ended = board.hook()

    assert ended.code == 2
    assert "1 new (note.broadcast from peer)" in ended.err


def test_a_second_chat_on_the_name_does_not_silence_the_one_that_waits(board: _Board) -> None:
    env = {"CLAUDE_CODE_SESSION_ID": "chat-2"}
    board.run(ME, "agent", "register", "--id", ME, "--role", "coding", env=env)
    board.assign()
    assert _tool_call(board, CHAT)
    assert _tool_call(board, CHAT) is None
    assert board.hook() == SILENT

    ended = board.hook(session_id="chat-2")

    assert ended.code == 2
    assert "task.assigned from peer" in ended.err
    assert _tool_call(board, "chat-2") is None


def test_a_wait_whose_mark_cannot_be_written_still_wakes(
    board: _Board, monkeypatch: pytest.MonkeyPatch
) -> None:
    def locked(*_args: object, **_more: object) -> None:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(delivery, "mark_named", locked)
    board.assign()

    ended = board.hook()

    assert ended.code == 2
    assert "locked" not in ended.err
