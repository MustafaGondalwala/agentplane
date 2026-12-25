"""Versioned schema migrations, tracked in ``PRAGMA user_version``.

Migration 1 is the origin plane's schema. It is idempotent, so an existing
database opens without any change to its data.

Concurrency: a migration runs inside one ``BEGIN IMMEDIATE`` transaction, so
only one writer migrates at a time. The version is read again after the lock is
taken, so a writer that waited simply finds nothing left to do.
"""

from __future__ import annotations

import contextlib
import errno
import os
import sqlite3
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from agentplane.storage.repo_paths import OutsideRepositoryError, require_inside
from agentplane.storage.schema import ENSURE_COLUMNS_V1, KNOWLEDGE_INDEX_SQL, SCHEMA_V1_SQL

__all__ = [
    "LATEST_VERSION",
    "MIGRATIONS",
    "MigrationCopyError",
    "NewerDatabaseError",
    "OlderDatabaseError",
    "check_not_newer",
    "check_not_older",
    "migrate",
    "schema_version",
]


class NewerDatabaseError(RuntimeError):
    """A database written by a newer agentplane. This program refuses it and changes nothing."""

    def __init__(self, found: int, program: int) -> None:
        self.found = found
        self.program = program
        super().__init__(
            f"this database is schema version {found}, newer than this agentplane "
            f"(schema {program}). Nothing was changed. next: upgrade agentplane to a version "
            f"that knows schema {found}, or restore the copy made before that upgrade: stop the "
            f"daemon, delete plane.db-wal and plane.db-shm, then copy "
            f"backups/plane-before-upgrade.db over plane.db"
        )


class OlderDatabaseError(RuntimeError):
    """A database written by an older agentplane. Reads refuse it until upgrade."""

    def __init__(self, found: int, program: int) -> None:
        self.found = found
        self.program = program
        super().__init__(
            f"this database is older than this version (schema {found}, this agentplane "
            f"needs schema {program}). Nothing was changed. next: run agentplane upgrade in a "
            f"terminal and type yes"
        )


class MigrationCopyError(OSError):
    """The copy taken before a migration failed. Nothing was migrated."""


@dataclass(frozen=True)
class Migration:
    """One schema step. ``apply`` runs inside the migration transaction."""

    version: int
    apply: Callable[[sqlite3.Connection], None]


def _statements(script: str) -> list[str]:
    """Split a script into single statements. Safe here: no ';' occurs inside a string literal."""
    return [part.strip() for part in script.split(";") if part.strip()]


def _ensure_columns(conn: sqlite3.Connection, table: str, cols: Mapping[str, str]) -> None:
    present = {str(row[1]) for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    for name, decl in cols.items():
        if name not in present:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")


def _apply_v1(conn: sqlite3.Connection) -> None:
    # Single statements, not executescript: executescript would COMMIT the open transaction.
    for statement in _statements(SCHEMA_V1_SQL):
        conn.execute(statement)
    for table, cols in ENSURE_COLUMNS_V1:
        _ensure_columns(conn, table, cols)


def _apply_v2(conn: sqlite3.Connection) -> None:
    """Add the knowledge index. Rows are rebuilt from files, so there is no backfill."""
    for statement in _statements(KNOWLEDGE_INDEX_SQL):
        conn.execute(statement)


def _apply_v3(conn: sqlite3.Connection) -> None:
    """Add per-project ticket numbers. Existing rows are numbered in created_at order."""
    _ensure_columns(conn, "tickets", {"short_n": "INTEGER"})
    pending = conn.execute(
        "SELECT ticket_id FROM tickets WHERE short_n IS NULL ORDER BY created_at, ticket_id"
    ).fetchall()
    current = conn.execute("SELECT COALESCE(MAX(short_n), 0) FROM tickets").fetchone()
    nxt = int(current[0]) if current is not None else 0
    for row in pending:
        nxt += 1
        conn.execute("UPDATE tickets SET short_n = ? WHERE ticket_id = ?", (nxt, row[0]))
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_tickets_short_n ON tickets(short_n)")


_WORK_ITEMS_SQL = """
CREATE TABLE IF NOT EXISTS work_items (
    item_id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL,
    plan_id TEXT NOT NULL,
    step_index INTEGER NOT NULL,
    file TEXT NOT NULL,
    module TEXT,
    acceptance TEXT NOT NULL,
    depends_on_json TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_work_items_task_status ON work_items(task_id, status);
CREATE UNIQUE INDEX IF NOT EXISTS idx_work_items_plan_step ON work_items(plan_id, step_index)
"""


def _apply_v4(conn: sqlite3.Connection) -> None:
    for statement in _statements(_WORK_ITEMS_SQL):
        conn.execute(statement)


def _apply_v5(conn: sqlite3.Connection) -> None:
    _ensure_columns(
        conn,
        "work_items",
        {"owner": "TEXT", "order_thread_id": "TEXT"},
    )


def _apply_v6(conn: sqlite3.Connection) -> None:
    """Remember whether a plan required a work spec. Older plans stay free-text."""
    _ensure_columns(conn, "plans", {"require_spec": "INTEGER NOT NULL DEFAULT 0"})


_TASK_PULLS_SQL = """
CREATE TABLE IF NOT EXISTS task_pulls (
    task_id TEXT NOT NULL,
    number INTEGER NOT NULL,
    title TEXT NOT NULL,
    head_sha TEXT NOT NULL,
    state TEXT NOT NULL,
    ci_status TEXT NOT NULL,
    qa_verdict TEXT,
    qa_head_sha TEXT,
    qa_by TEXT,
    qa_at TEXT,
    linked_by TEXT NOT NULL,
    linked_at TEXT NOT NULL,
    PRIMARY KEY (task_id, number)
)
"""


def _apply_v7(conn: sqlite3.Connection) -> None:
    """Add the pull requests linked to a task (M13)."""
    for statement in _statements(_TASK_PULLS_SQL):
        conn.execute(statement)


_USAGE_SQL = """
CREATE TABLE IF NOT EXISTS usage_messages (
    message_id TEXT PRIMARY KEY,
    at TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    client TEXT NOT NULL,
    model TEXT NOT NULL,
    input INTEGER NOT NULL,
    cache_write INTEGER NOT NULL,
    cache_read INTEGER NOT NULL,
    output INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_usage_messages_at ON usage_messages (at);
CREATE TABLE IF NOT EXISTS usage_offsets (
    session_id TEXT NOT NULL,
    file_name TEXT NOT NULL,
    offset INTEGER NOT NULL,
    PRIMARY KEY (session_id, file_name)
);
"""


def _apply_v8(conn: sqlite3.Connection) -> None:
    """Add token counts per answer and the read position of each transcript."""
    for statement in _statements(_USAGE_SQL):
        conn.execute(statement)


def _apply_v9(conn: sqlite3.Connection) -> None:
    """Store the five plain parts of each plan beside its steps (parts_json)."""
    _ensure_columns(conn, "plans", {"parts_json": "TEXT NOT NULL DEFAULT '{}'"})


def _apply_v10(conn: sqlite3.Connection) -> None:
    """Store what a task says to the human beside the agent's description."""
    _ensure_columns(conn, "tasks", {"for_you": "TEXT NOT NULL DEFAULT ''"})


_SKILL_SHOWS_SQL = """
CREATE TABLE IF NOT EXISTS skill_shows (
    id INTEGER PRIMARY KEY,
    skill TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    shown_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_skill_shows_skill ON skill_shows (skill);
"""


def _apply_v11(conn: sqlite3.Connection) -> None:
    """Record each successful skill show so use can be counted."""
    for statement in _statements(_SKILL_SHOWS_SQL):
        conn.execute(statement)


MIGRATIONS: Final[tuple[Migration, ...]] = (
    Migration(version=1, apply=_apply_v1),
    Migration(version=2, apply=_apply_v2),
    Migration(version=3, apply=_apply_v3),
    Migration(version=4, apply=_apply_v4),
    Migration(version=5, apply=_apply_v5),
    Migration(version=6, apply=_apply_v6),
    Migration(version=7, apply=_apply_v7),
    Migration(version=8, apply=_apply_v8),
    Migration(version=9, apply=_apply_v9),
    Migration(version=10, apply=_apply_v10),
    Migration(version=11, apply=_apply_v11),
)
LATEST_VERSION: Final = MIGRATIONS[-1].version


def schema_version(conn: sqlite3.Connection) -> int:
    """Return the schema version recorded in the database (0 for a new file)."""
    row = conn.execute("PRAGMA user_version").fetchone()
    return int(row[0])


def check_not_newer(conn: sqlite3.Connection) -> None:
    """Refuse a database written by a newer program. Reads only ``user_version``; writes nothing."""
    found = schema_version(conn)
    if found > LATEST_VERSION:
        raise NewerDatabaseError(found, LATEST_VERSION)


def check_not_older(conn: sqlite3.Connection) -> None:
    """Refuse a database older than this program. Reads only ``user_version``; writes nothing."""
    found = schema_version(conn)
    if found < LATEST_VERSION:
        raise OlderDatabaseError(found, LATEST_VERSION)


def _copy_advice(exc: BaseException) -> tuple[str, str]:
    """The cause of a failed copy, and the step that fits it."""
    if isinstance(exc, OutsideRepositoryError):
        return (
            "the backups folder is a link that leads outside .agentplane",
            "replace the link with a folder inside .agentplane, then run upgrade again",
        )
    if isinstance(exc, (FileExistsError, NotADirectoryError)):
        return (
            "backups is a file, not a folder",
            "move that file aside so agentplane can make the folder, then run upgrade again",
        )
    if isinstance(exc, PermissionError):
        return (
            "the backups folder cannot be written",
            "make .agentplane/backups writable, then run upgrade again",
        )
    if (isinstance(exc, OSError) and exc.errno == errno.ENOSPC) or (
        isinstance(exc, sqlite3.Error) and "full" in str(exc).lower()
    ):
        return ("the disk is full", "free some disk space, then run upgrade again")
    return ("the copy failed", "fix the cause named in the message, then run upgrade again")


def _copy_before_upgrade(conn: sqlite3.Connection, target: Path) -> None:
    """Copy the database with the SQLite backup function, so a write-ahead log is included.

    The copy goes to a temporary file and is moved into place only when it is complete, so
    an earlier good copy is never replaced by a partial one. The backups folder is checked
    here, and only when a copy is really made.
    """
    row = conn.execute("PRAGMA database_list").fetchone()
    source_path = str(row[2])
    tmp = target.with_name(target.name + ".tmp")
    try:
        if not source_path:
            raise OSError("the database has no file to copy")
        require_inside(target.parent.parent, target.parent)
        target.parent.mkdir(parents=True, exist_ok=True)
        if not os.access(target.parent, os.W_OK):
            raise PermissionError(
                errno.EACCES, "backups folder is not writable", str(target.parent)
            )
        # Whatever sits at the temporary name goes first: a link there would make SQLite write
        # its target, possibly outside the state folder. unlink removes the link, not the target.
        tmp.unlink(missing_ok=True)
        source = sqlite3.connect(source_path)
        try:
            dest = sqlite3.connect(str(tmp))
            try:
                source.backup(dest)
            finally:
                dest.close()
        finally:
            source.close()
        os.replace(tmp, target)
    except (OSError, sqlite3.Error) as exc:
        with contextlib.suppress(OSError):
            tmp.unlink(missing_ok=True)
        cause, fix = _copy_advice(exc)
        raise MigrationCopyError(
            f"could not copy the database before the upgrade: {cause} ({exc}). Nothing was "
            f"migrated and nothing was changed. next: {fix}"
        ) from exc


def migrate(conn: sqlite3.Connection, *, backup_to: Path | None = None) -> int:
    """Bring the database up to the latest version under one write lock. Return that version.

    A database from a newer program is refused before anything is written. Before a real
    migration, one copy is kept at ``backup_to``, taken under the same write lock, so a second
    program that waited finds the version already current and copies nothing.
    """
    if schema_version(conn) == LATEST_VERSION:
        return LATEST_VERSION
    check_not_newer(conn)
    conn.execute("BEGIN IMMEDIATE;")
    try:
        current = schema_version(conn)  # re-read: another writer may have migrated while we waited
        if current > LATEST_VERSION:
            raise NewerDatabaseError(current, LATEST_VERSION)
        if backup_to is not None and 0 < current < LATEST_VERSION:
            _copy_before_upgrade(conn, backup_to)
        for step in MIGRATIONS:
            if step.version > current:
                step.apply(conn)
                conn.execute(f"PRAGMA user_version = {int(step.version)};")
                current = step.version
    except BaseException:
        conn.execute("ROLLBACK;")
        raise
    conn.execute("COMMIT;")
    return current
