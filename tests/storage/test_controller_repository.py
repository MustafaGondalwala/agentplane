"""Repository queries used by controller policy checks."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from agentplane.services import bus
from agentplane.storage.db import write_connection
from agentplane.storage.repositories import controller as repo
from agentplane.storage.repositories import workflow

NOW = datetime(2026, 12, 6, 10, 0, tzinfo=UTC).isoformat()


def _submit(conn: sqlite3.Connection, task_id: str | None, files: object) -> None:
    bus.publish(
        conn,
        channel="review",
        from_agent="ap-core",
        to_agent="ap-qa",
        kind="task.ready_for_review",
        summary="ready",
        now=NOW,
        task_id=task_id,
        payload={"changed_files": files},
    )


def test_submissions_query_takes_the_latest_list_of_each_open_task(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        for task_id in ("t-open", "t-done"):
            workflow.insert_task(
                conn,
                task_id=task_id,
                goal_id=None,
                title=task_id,
                description="",
                role="coding",
                module=None,
                priority=2,
                owned_paths_json='["src/"]',
                artifacts_dir=str(tmp_path),
                created_by="human",
                now=NOW,
            )
        conn.execute("UPDATE tasks SET state = 'done' WHERE task_id = 't-done'")
        _submit(conn, "t-open", ["src/a.py"])
        _submit(conn, "t-open", "not-a-list")
        _submit(conn, "t-open", ["src/b.py"])
        _submit(conn, "t-done", ["src/c.py"])
        _submit(conn, None, ["src/d.py"])
        assert repo.submissions_of_open_tasks(conn) == [
            {
                "agent_id": "ap-core",
                "task_id": "t-open",
                "changed_files": ["src/b.py"],
                "owned_paths_json": '["src/"]',
            }
        ]
