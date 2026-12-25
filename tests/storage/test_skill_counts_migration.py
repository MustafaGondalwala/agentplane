"""The skill_shows table (migration 11): a fresh and a version 10 database both have it."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from agentplane.storage.db import upgrade_database, write_connection
from agentplane.storage.migrations import LATEST_VERSION, schema_version


def _tables(conn: sqlite3.Connection) -> set[str]:
    return {
        str(row[0]) for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    }


def test_a_fresh_database_has_the_skill_shows_table(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        assert schema_version(conn) == LATEST_VERSION
        assert LATEST_VERSION >= 11
        assert "skill_shows" in _tables(conn)
        columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(skill_shows)")}
        assert columns == {"id", "skill", "agent_id", "shown_at"}


def test_a_version_10_database_gets_the_skill_shows_table(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        conn.execute("DROP TABLE skill_shows")
        conn.execute("PRAGMA user_version = 10")
    upgrade_database(tmp_path)
    with write_connection(tmp_path) as conn:
        assert schema_version(conn) == LATEST_VERSION
        assert "skill_shows" in _tables(conn)
