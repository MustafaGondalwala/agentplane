"""Counting skill shows for one project."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from agentplane.services import skill_counts
from agentplane.storage.db import write_connection


def test_each_show_adds_one_to_that_skill(tmp_path: Path) -> None:
    with write_connection(tmp_path):
        pass

    skill_counts.record_show(tmp_path, "start-task", "alice")
    skill_counts.record_show(tmp_path, "start-task", "bob")
    skill_counts.record_show(tmp_path, "ask-master", "")

    assert skill_counts.counts(tmp_path) == {"start-task": 2, "ask-master": 1}


def test_the_clock_is_stored_with_the_show(tmp_path: Path) -> None:
    with write_connection(tmp_path):
        pass
    when = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)

    skill_counts.record_show(tmp_path, "start-task", "alice", clock=lambda: when)

    with write_connection(tmp_path) as conn:
        row = conn.execute("SELECT skill, agent_id, shown_at FROM skill_shows").fetchone()
    assert row is not None
    assert str(row["skill"]) == "start-task"
    assert str(row["agent_id"]) == "alice"
    assert str(row["shown_at"]).startswith("2026-12-25T12:00:00")
