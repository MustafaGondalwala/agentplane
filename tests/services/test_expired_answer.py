"""The human answers a question that expired (1.0.1 item 5)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from agentplane.services.talk import Talk, inbox_items
from agentplane.storage.db import read_connection, write_connection
from agentplane.storage.repositories import agents as agents_repo

_START = datetime(2026, 12, 14, 10, 0, tzinfo=UTC)


class _Sink:
    def __getattr__(self, name: str) -> object:
        return lambda *args, **kwargs: None


def _talk(state: Path, *, asker: str = "worker-1", asked: str = "worker-2") -> tuple[Talk, str]:
    with write_connection(state) as conn:
        for agent_id in ("worker-1", "worker-2"):
            agents_repo.upsert_agent(
                conn,
                agent_id=agent_id,
                role="coding",
                tier="worker",
                parent_agent=None,
                runtime="cli",
                session_ref=None,
                status="idle",
                owned_paths=[],
                metadata={},
                now=_START.isoformat(),
            )
    now = [_START]
    talk = Talk(state, knowledge=_Sink(), clock=lambda: now[0])  # type: ignore[arg-type]
    tid = str(talk.ask(asker, asked, "which file?")["thread_id"])
    now[0] = _START + timedelta(days=1)
    assert talk.sweep_overdue() == [tid]
    return talk, tid


def test_the_answer_reaches_the_asker(tmp_path: Path) -> None:
    talk, tid = _talk(tmp_path)

    done = talk.reply(tid, "human", status="answered", body="app.py")

    assert (done["status"], done["decision"], done["to_agent"]) == (
        "answered",
        "app.py",
        "worker-2",
    )
    with read_connection(tmp_path) as conn:
        assert [i["action"] for i in inbox_items(conn, "worker-1")] == ["close"]
        assert inbox_items(conn, "worker-2") == []


def test_it_takes_an_answer_not_a_progress_note(tmp_path: Path) -> None:
    talk, tid = _talk(tmp_path)

    with pytest.raises(ValueError, match="takes an answer"):
        talk.reply(tid, "human", status="working", body="later", eta_minutes=5)


def test_the_human_asked_agent_still_cannot_answer_until_extended(tmp_path: Path) -> None:
    talk, tid = _talk(tmp_path)

    with pytest.raises(ValueError, match="safety stop"):
        talk.reply(tid, "worker-2", status="answered", body="app.py")


def test_the_humans_own_expired_question_is_extended_or_closed(tmp_path: Path) -> None:
    talk, tid = _talk(tmp_path, asker="human", asked="worker-1")

    with pytest.raises(ValueError, match="safety stop"):
        talk.reply(tid, "human", status="answered", body="never mind")
