"""Connection layer: explicit state dir, WAL, commit and rollback, no silent upgrades."""

from __future__ import annotations

from pathlib import Path

import pytest

from agentplane.storage.db import (
    DATABASE_FILENAME,
    DatabaseNotFoundError,
    database_file,
    read_connection,
    upgrade_database,
    write_connection,
)
from agentplane.storage.migrations import LATEST_VERSION, OlderDatabaseError, schema_version
from agentplane.storage.repositories.settings import DEFAULT_SETTINGS, get_setting, set_setting


def test_write_creates_the_database_and_commits(tmp_path: Path) -> None:
    state = tmp_path / "state"
    with write_connection(state) as conn:
        set_setting(conn, "ack_minutes", "5", now="t")
    assert database_file(state) == state / DATABASE_FILENAME
    assert database_file(state).is_file()
    with read_connection(state) as conn:
        assert get_setting(conn, "ack_minutes") == "5"


def test_exception_rolls_the_write_back(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError), write_connection(tmp_path) as conn:
        set_setting(conn, "ack_minutes", "99", now="t")
        raise RuntimeError("boom")
    with read_connection(tmp_path) as conn:
        assert get_setting(conn, "ack_minutes") == DEFAULT_SETTINGS["ack_minutes"]


def test_read_refuses_a_missing_database(tmp_path: Path) -> None:
    with pytest.raises(DatabaseNotFoundError), read_connection(tmp_path / "absent"):
        pass


def test_state_dir_must_be_an_explicit_path(tmp_path: Path) -> None:
    # K14: storage never resolves a default location. None and str are both refused.
    with pytest.raises(TypeError), write_connection(None):  # type: ignore[arg-type]
        pass
    with pytest.raises(TypeError), read_connection(str(tmp_path)):  # type: ignore[arg-type]
        pass
    with pytest.raises(TypeError):
        database_file("relative")  # type: ignore[arg-type]


def test_write_connection_uses_wal(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
    assert str(mode).lower() == "wal"


def test_only_upgrade_database_changes_the_version(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        assert schema_version(conn) == LATEST_VERSION  # a new database is set up
        conn.execute("ALTER TABLE tasks DROP COLUMN for_you")
        conn.execute("PRAGMA user_version = 9")

    with pytest.raises(OlderDatabaseError), write_connection(tmp_path):
        pass
    with read_connection(tmp_path, allow_older=True) as conn:
        assert schema_version(conn) == 9

    upgrade_database(tmp_path)

    with write_connection(tmp_path) as conn:
        assert schema_version(conn) == LATEST_VERSION
