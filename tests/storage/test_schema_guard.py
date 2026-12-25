"""A database from a newer agentplane is refused and changed by nothing; one copy is kept
before a migration (ADR-0005, task_4f868ec39e)."""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

import pytest

from agentplane.storage import migrations
from agentplane.storage.db import (
    BACKUP_BEFORE_UPGRADE,
    database_file,
    read_connection,
    try_write_connection,
    upgrade_database,
    write_connection,
)
from agentplane.storage.migrations import (
    LATEST_VERSION,
    MigrationCopyError,
    NewerDatabaseError,
    OlderDatabaseError,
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

    upgrade_database(state)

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
    with pytest.raises(MigrationCopyError) as failed:
        upgrade_database(state)

    assert "Nothing was migrated" in str(failed.value)
    conn = sqlite3.connect(str(database_file(state)))
    try:
        assert schema_version(conn) == LATEST_VERSION - 1
    finally:
        conn.close()
    assert not (state / (str(BACKUP_BEFORE_UPGRADE) + ".tmp")).exists()


def test_a_second_migration_finds_nothing_to_do_and_copies_nothing(tmp_path: Path) -> None:
    state = tmp_path / "state"
    _new_database(state)
    _set_version(state, LATEST_VERSION - 1)
    upgrade_database(state)
    copy = state / BACKUP_BEFORE_UPGRADE
    first = copy.read_bytes()
    copy.unlink()

    upgrade_database(state)

    assert not copy.exists() or copy.read_bytes() == first


def _old_database(state: Path) -> None:
    _new_database(state)
    _set_version(state, LATEST_VERSION - 1)


def test_a_backups_file_gives_a_clear_message_not_a_traceback(tmp_path: Path) -> None:
    state = tmp_path / "state"
    _old_database(state)
    (state / "backups").write_text("a file in the way", encoding="utf-8")

    with pytest.raises(MigrationCopyError) as failed:
        upgrade_database(state)

    message = str(failed.value)
    assert "backups is a file" in message
    assert "Nothing was migrated" in message and "next:" in message
    assert not isinstance(failed.value, FileExistsError)


@pytest.mark.skipif(os.geteuid() == 0, reason="root can write a read-only folder")
def test_a_read_only_backups_folder_says_so(tmp_path: Path) -> None:
    state = tmp_path / "state"
    _old_database(state)
    (state / "backups").mkdir()
    (state / "backups").chmod(0o500)
    try:
        with pytest.raises(MigrationCopyError) as failed:
            upgrade_database(state)
    finally:
        (state / "backups").chmod(0o700)

    assert "cannot be written" in str(failed.value)


def test_a_linked_backups_folder_stops_only_an_upgrade_that_copies(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    state = tmp_path / "state"
    _new_database(state)
    (state / "backups").symlink_to(outside, target_is_directory=True)

    with write_connection(state):
        pass  # current database: no copy is made, so the link is not checked

    _set_version(state, LATEST_VERSION - 1)
    with pytest.raises(MigrationCopyError) as failed:
        upgrade_database(state)
    assert "link that leads outside" in str(failed.value)


def test_a_full_disk_during_the_copy_says_the_disk_is_full(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = tmp_path / "state"
    _old_database(state)

    def full_disk(_src: object, _dst: object) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(migrations.os, "replace", full_disk)
    with pytest.raises(MigrationCopyError) as failed:
        upgrade_database(state)
    assert "the disk is full" in str(failed.value)


def test_the_refusal_says_how_to_restore_a_copy(tmp_path: Path) -> None:
    error = NewerDatabaseError(99, LATEST_VERSION)

    assert "stop the daemon" in str(error)
    assert "plane.db-wal" in str(error) and "plane.db-shm" in str(error)
    assert "backups/plane-before-upgrade.db" in str(error)


def test_a_link_at_the_temporary_name_cannot_write_outside(tmp_path: Path) -> None:
    outside = tmp_path / "outside.db"
    outside.write_bytes(b"outside, untouched")
    state = tmp_path / "state"
    _old_database(state)
    (state / "backups").mkdir()
    (state / "backups" / "plane-before-upgrade.db.tmp").symlink_to(outside)

    upgrade_database(state)
    with write_connection(state) as conn:
        assert schema_version(conn) == LATEST_VERSION

    assert outside.read_bytes() == b"outside, untouched"
    assert (state / BACKUP_BEFORE_UPGRADE).is_file()


def test_reads_and_try_writes_refuse_an_older_database(tmp_path: Path) -> None:
    state = tmp_path / "state"
    _old_database(state)
    before = database_file(state).read_bytes()

    with pytest.raises(OlderDatabaseError) as refused, read_connection(state):
        pass
    assert "agentplane upgrade" in str(refused.value)
    with pytest.raises(OlderDatabaseError), try_write_connection(state):
        pass
    assert database_file(state).read_bytes() == before


def test_a_write_refuses_an_older_database_and_keeps_its_bytes(tmp_path: Path) -> None:
    state = tmp_path / "state"
    _old_database(state)
    before = database_file(state).read_bytes()

    with pytest.raises(OlderDatabaseError), write_connection(state):
        pass

    assert database_file(state).read_bytes() == before
    assert not (state / BACKUP_BEFORE_UPGRADE).exists()


def test_a_link_to_a_missing_file_creates_nothing_outside(tmp_path: Path) -> None:
    outside = tmp_path / "made-by-link.db"
    state = tmp_path / "state"
    _old_database(state)
    (state / "backups").mkdir()
    (state / "backups" / "plane-before-upgrade.db.tmp").symlink_to(outside)

    upgrade_database(state)

    assert not outside.exists()
    assert (state / BACKUP_BEFORE_UPGRADE).is_file()
