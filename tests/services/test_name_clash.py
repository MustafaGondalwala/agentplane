"""A second chat that takes a listening agent's name is remembered for a day."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

from agentplane.services.clock import utc_now
from agentplane.services.session_binding import name_in_use_warning, recent_name_clash
from agentplane.storage.db import write_connection


class _Listening:
    def __init__(self, health: str) -> None:
        self._health = health

    def state(self, agent_id: str) -> dict[str, object]:
        return {"health": self._health, "down_since": None}


def test_a_taken_name_is_remembered_for_a_day(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        assert name_in_use_warning(
            conn, agent_id="dev-1", session_id="chat-2", listener_health=_Listening("up")
        )

        assert recent_name_clash(conn, "dev-1", now=utc_now()) is not None
        assert recent_name_clash(conn, "dev-1", now=utc_now() + timedelta(hours=25)) is None


def test_a_free_name_leaves_no_mark(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        name_in_use_warning(
            conn, agent_id="dev-1", session_id="chat-2", listener_health=_Listening("down")
        )

        assert recent_name_clash(conn, "dev-1", now=utc_now()) is None
