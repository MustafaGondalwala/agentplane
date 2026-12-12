"""work_items repository on a migrated database."""

from __future__ import annotations

from pathlib import Path

from agentplane.storage.db import write_connection
from agentplane.storage.repositories import work_items as repo


def test_work_item_round_trip(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        repo.insert_item(
            conn,
            item_id="item_1",
            task_id="task_1",
            plan_id="plan_1",
            step_index=1,
            file="src/alpha/a.py",
            module="alpha",
            acceptance="uv run pytest -q",
            depends_on=[],
            status="ready",
            created_at="2026-12-12T10:00:00+00:00",
        )
        stored = repo.get_item(conn, "item_1")
        assert stored is not None
        assert stored["depends_on"] == []
        assert stored["module"] == "alpha"
        repo.set_status(conn, "item_1", "done")
        assert repo.list_by_status(conn, "ready") == []
        assert repo.list_for_plan(conn, "plan_1")[0]["status"] == "done"
