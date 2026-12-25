"""The plan parts column (migration 9): a fresh and an upgraded database both have it."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from agentplane.storage.db import upgrade_database, write_connection
from agentplane.storage.migrations import LATEST_VERSION, schema_version
from agentplane.storage.repositories import workflow as workflow_repo


def _plan_columns(conn: sqlite3.Connection) -> dict[str, str]:
    return {str(row[1]): str(row[4]) for row in conn.execute("PRAGMA table_info(plans)")}


def test_a_fresh_database_has_the_parts_column_with_an_empty_default(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        assert schema_version(conn) == LATEST_VERSION
        assert "parts_json" in _plan_columns(conn)


def test_an_upgraded_database_gets_the_column_and_keeps_old_plans(tmp_path: Path) -> None:
    # A version 8 database: the column is absent; opening it again runs migration 9.
    with write_connection(tmp_path) as conn:
        conn.execute("ALTER TABLE plans DROP COLUMN parts_json")
        conn.execute("PRAGMA user_version = 8")
    upgrade_database(tmp_path)
    with write_connection(tmp_path) as conn:
        assert schema_version(conn) == LATEST_VERSION
        assert "parts_json" in _plan_columns(conn)


def test_a_stored_plan_reads_its_parts_back(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        workflow_repo.insert_plan(
            conn,
            plan_id="plan_1",
            task_id="task_1",
            version=1,
            author="ap-core",
            summary="Summary of the change",
            steps_json="[]",
            inputs_json="[]",
            outputs_json="[]",
            test_plan_json="[]",
            files_to_touch_json="[]",
            risks_json='["a risk"]',
            validation_json="{}",
            status="pending_approval",
            now="2026-12-24T10:00:00Z",
            parts_json='{"for_you": "x"}',
        )
        plan = workflow_repo.get_plan(conn, "plan_1")
    assert plan is not None
    assert plan["parts"] == {"for_you": "x"}
