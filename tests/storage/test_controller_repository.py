"""Repository queries used by controller policy checks."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from agentplane.services import bus
from agentplane.storage.db import write_connection
from agentplane.storage.repositories import controller as repo

NOW = datetime(2026, 12, 6, 10, 0, tzinfo=UTC).isoformat()


def test_changed_files_query_takes_the_latest_list(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        bus.publish(
            conn,
            channel="review",
            from_agent="ap-core",
            to_agent="ap-qa",
            kind="task.ready_for_review",
            summary="ready",
            now=NOW,
            payload={"changed_files": ["src/a.py"]},
        )
        bus.publish(
            conn,
            channel="review",
            from_agent="ap-core",
            to_agent="ap-qa",
            kind="task.ready_for_review",
            summary="ready again",
            now=NOW,
            payload={"changed_files": "not-a-list"},
        )
        bus.publish(
            conn,
            channel="review",
            from_agent="ap-core",
            to_agent="ap-qa",
            kind="task.ready_for_review",
            summary="latest",
            now=NOW,
            payload={"changed_files": ["src/b.py"]},
        )
        assert repo.changed_files_by_agent(conn) == {"ap-core": ["src/b.py"]}
