"""A working chat is told about a new message once, without the text of it."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from agentplane.services import bus, delivery
from agentplane.services.talk import Talk
from agentplane.storage.db import read_connection, write_connection
from agentplane.storage.repositories import agents, events, sessions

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
