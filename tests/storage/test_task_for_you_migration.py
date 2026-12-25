"""The For you column (migration 10): a fresh and an upgraded database both have it."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from agentplane.storage.db import upgrade_database, write_connection
from agentplane.storage.migrations import LATEST_VERSION, schema_version


def _task_columns(conn: sqlite3.Connection) -> set[str]:
    return {str(row[1]) for row in conn.execute("PRAGMA table_info(tasks)")}


def test_a_fresh_database_has_the_column(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        assert schema_version(conn) == LATEST_VERSION
        assert LATEST_VERSION >= 10
        assert "for_you" in _task_columns(conn)


def test_an_upgraded_database_gets_the_column(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        conn.execute("ALTER TABLE tasks DROP COLUMN for_you")
        conn.execute("PRAGMA user_version = 9")
    upgrade_database(tmp_path)
    with write_connection(tmp_path) as conn:
        assert schema_version(conn) == LATEST_VERSION
        assert "for_you" in _task_columns(conn)
