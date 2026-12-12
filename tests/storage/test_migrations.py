"""Migration runner: versioning, idempotence and upgrade of a legacy database."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from agentplane.storage.db import database_file, read_connection, write_connection
from agentplane.storage.migrations import LATEST_VERSION, migrate, schema_version
from agentplane.storage.repositories.settings import get_setting, set_setting
from agentplane.storage.schema import SCHEMA_V1_SQL


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {str(row[1]) for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}


def test_fresh_database_is_at_latest_version(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        assert schema_version(conn) == LATEST_VERSION
        assert {"module", "owner", "order_thread_id"} <= _columns(conn, "work_items")
        assert "require_spec" in _columns(conn, "plans")


def test_migrate_is_idempotent(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        assert migrate(conn) == LATEST_VERSION
        assert migrate(conn) == LATEST_VERSION
        assert schema_version(conn) == LATEST_VERSION


def test_legacy_database_is_upgraded_and_keeps_its_rows(tmp_path: Path) -> None:
    # A database written by the origin schema: tables exist, the later additive
    # columns do not, and the version is still 0.
    raw = sqlite3.connect(str(database_file(tmp_path)))
    raw.executescript(SCHEMA_V1_SQL)
    raw.execute("INSERT INTO settings (key, value, updated_at) VALUES ('ack_minutes', '7', 't')")
    raw.commit()
    assert "eta_at" not in _columns(raw, "threads")
    raw.close()

    with write_connection(tmp_path) as conn:
        assert schema_version(conn) == LATEST_VERSION
        assert get_setting(conn, "ack_minutes") == "7"
        assert {"eta_at", "eta_by", "nudged_ack", "nudged_eta"} <= _columns(conn, "threads")
        assert {"eta_at", "assigned_at", "nudged_ack", "nudged_eta"} <= _columns(conn, "tickets")


def test_reads_never_migrate(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        set_setting(conn, "ack_minutes", "3", now="t")
    with read_connection(tmp_path) as conn:
        assert schema_version(conn) == LATEST_VERSION
        assert get_setting(conn, "ack_minutes") == "3"
