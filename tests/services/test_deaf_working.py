"""A chat that is working is not deaf (1.0.1 item 5, the false alarm)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from agentplane.services import monitor
from agentplane.services.talk import Talk
from agentplane.storage.db import read_connection, write_connection
from agentplane.storage.repositories import agents as agents_repo
from agentplane.storage.repositories import monitor as monitor_repo
from agentplane.storage.repositories import settings

_START = datetime(2026, 12, 14, 10, 0, tzinfo=UTC)


class _Sink:
    def __getattr__(self, name: str) -> object:
        return lambda *args, **kwargs: None


class _Down:
    def __init__(self, health: str = "down") -> None:
        self.health = health

    def state(self, agent_id: str) -> dict[str, object]:
        return {"health": self.health, "down_since": _START.isoformat()}


def _setup(state: Path) -> None:
    with write_connection(state) as conn:
        settings.set_setting(conn, "stuck_deaf_minutes", "10", now=_START.isoformat())
        settings.set_setting(conn, "stuck_stale_minutes", "60", now=_START.isoformat())
        for agent_id, tier in (("master-1", "master"), ("worker-1", "worker")):
            agents_repo.upsert_agent(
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
                now=_START.isoformat(),
            )
    talk = Talk(state, knowledge=_Sink(), clock=lambda: _START)  # type: ignore[arg-type]
    talk.ask("master-1", "worker-1", "look at this")


def _presence(state: Path, activity: str, at: datetime) -> None:
    ts = at.isoformat()
    with write_connection(state) as conn:
        monitor_repo.upsert_presence(
            conn,
            agent_id="worker-1",
            session_id=None,
            runtime="claude",
            state=activity,
            state_since=ts,
            last_event="pre_tool",
            last_event_at=ts,
            last_tool="Bash",
            tool_started_at=ts,
            last_mcp_at=None,
            updated_at=ts,
        )


def _deaf(state: Path, minutes: int, health: str = "down") -> dict[str, int]:
    with read_connection(state) as conn:
        now = _START + timedelta(minutes=minutes)
        return monitor.deaf_agents(conn, listener_health=_Down(health), now=now)


def test_a_silent_chat_with_something_waiting_is_deaf(tmp_path: Path) -> None:
    _setup(tmp_path)

    assert _deaf(tmp_path, 20) == {"worker-1": 1}
    assert _deaf(tmp_path, 5) == {}
    assert _deaf(tmp_path, 20, health="up") == {}


@pytest.mark.parametrize("activity", ["in_tool", "busy"])
def test_a_long_command_or_turn_is_not_deaf_until_stale(tmp_path: Path, activity: str) -> None:
    _setup(tmp_path)
    _presence(tmp_path, activity, _START)

    assert _deaf(tmp_path, 40) == {}
    assert _deaf(tmp_path, 90) == {"worker-1": 1}


def test_a_chat_that_was_just_active_is_not_deaf(tmp_path: Path) -> None:
    _setup(tmp_path)
    _presence(tmp_path, "idle", _START + timedelta(minutes=15))

    assert _deaf(tmp_path, 20) == {}
    assert _deaf(tmp_path, 30) == {"worker-1": 1}
