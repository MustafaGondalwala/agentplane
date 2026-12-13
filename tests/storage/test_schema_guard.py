"""A database from a newer agentplane is refused and changed by nothing; one copy is kept
before a migration (ADR-0005, task_4f868ec39e)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from agentplane.storage import migrations
from agentplane.storage.db import (
    BACKUP_BEFORE_UPGRADE,
    database_file,
    read_connection,
    try_write_connection,
    write_connection,
)
from agentplane.storage.migrations import (
    LATEST_VERSION,
    MigrationCopyError,
    NewerDatabaseError,
    schema_version,
)


def _set_version(state: Path, version: int, *, marker: bool = False) -> None:
    """Write user_version straight into the file, checkpointed so the bytes on disk match."""
    conn = sqlite3.connect(str(database_file(state)))
    try:
        if marker:
            conn.execute("CREATE TABLE IF NOT EXISTS marker (v TEXT)")
            conn.execute("INSERT INTO marker (v) VALUES ('kept in the copy')")
            conn.commit()
        conn.execute(f"PRAGMA user_version = {int(version)}")
        conn.commit()
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        conn.close()


def _new_database(state: Path) -> None:
    with write_connection(state):
        pass


def test_a_newer_database_is_refused_and_its_bytes_do_not_change(tmp_path: Path) -> None:
    state = tmp_path / "state"
    _new_database(state)
    _set_version(state, 99)
    before = database_file(state).read_bytes()

    with pytest.raises(NewerDatabaseError) as refused, write_connection(state):
        pass

    assert refused.value.found == 99
    assert refused.value.program == LATEST_VERSION
    assert "99" in str(refused.value) and str(LATEST_VERSION) in str(refused.value)
    assert database_file(state).read_bytes() == before


def test_reads_and_try_writes_refuse_a_newer_database_too(tmp_path: Path) -> None:
    state = tmp_path / "state"
    _new_database(state)
    _set_version(state, 99)
    before = database_file(state).read_bytes()

    with pytest.raises(NewerDatabaseError), read_connection(state):
        pass
    with pytest.raises(NewerDatabaseError), try_write_connection(state):
        pass
    assert database_file(state).read_bytes() == before


def test_one_copy_before_a_migration_includes_the_write_ahead_log(tmp_path: Path) -> None:
    state = tmp_path / "state"
    _new_database(state)
    _set_version(state, LATEST_VERSION - 1, marker=True)

    with write_connection(state) as conn:
        assert schema_version(conn) == LATEST_VERSION

    copy = state / BACKUP_BEFORE_UPGRADE
    assert copy.is_file()
    backup = sqlite3.connect(str(copy))
    try:
        assert backup.execute("PRAGMA user_version").fetchone()[0] == LATEST_VERSION - 1
        assert backup.execute("SELECT v FROM marker").fetchone()[0] == "kept in the copy"
    finally:
        backup.close()


def test_a_new_file_and_an_already_current_one_get_no_copy(tmp_path: Path) -> None:
    state = tmp_path / "state"
    _new_database(state)
    assert not (state / BACKUP_BEFORE_UPGRADE).exists()

    with write_connection(state):
        pass
    assert not (state / BACKUP_BEFORE_UPGRADE).exists()


def test_a_failed_copy_means_no_migration(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state = tmp_path / "state"
    _new_database(state)
    _set_version(state, LATEST_VERSION - 1)

    def full_disk(_src: object, _dst: object) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(migrations.os, "replace", full_disk)
    with pytest.raises(MigrationCopyError) as failed, write_connection(state):
        pass

    assert "nothing was migrated" in str(failed.value)
    with read_connection(state) as conn:
        assert schema_version(conn) == LATEST_VERSION - 1
    assert not (state / (str(BACKUP_BEFORE_UPGRADE) + ".tmp")).exists()


def test_a_second_migration_finds_nothing_to_do_and_copies_nothing(tmp_path: Path) -> None:
    state = tmp_path / "state"
    _new_database(state)
    _set_version(state, LATEST_VERSION - 1)
    with write_connection(state):
        pass
    copy = state / BACKUP_BEFORE_UPGRADE
    first = copy.read_bytes()
    copy.unlink()

    with write_connection(state):
        pass

    assert not copy.exists() or copy.read_bytes() == first
