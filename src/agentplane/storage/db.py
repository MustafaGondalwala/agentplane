"""SQLite connections for one plane database.

The state directory is always passed in explicitly. Storage never reads the
environment and never falls back to a default location (K14).
"""

from __future__ import annotations

import contextlib
import sqlite3
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Final

from agentplane.storage.migrations import (
    check_not_newer,
    check_not_older,
    migrate,
    schema_version,
)
from agentplane.storage.repo_paths import require_inside

__all__ = [
    "DATABASE_FILENAME",
    "DatabaseNotFoundError",
    "database_file",
    "read_connection",
    "try_write_connection",
    "upgrade_database",
    "write_connection",
]

DATABASE_FILENAME: Final = "plane.db"
# One copy, replaced by the next upgrade: the state before the last migration (ADR-0005).
BACKUP_BEFORE_UPGRADE: Final = Path("backups") / "plane-before-upgrade.db"
_CONNECT_TIMEOUT_S: Final = 10.0
_BUSY_TIMEOUT_MS: Final = 5000
# Switching a new database to WAL needs an exclusive lock, which the busy timeout does not cover.
_WAL_ATTEMPTS: Final = 200
_WAL_RETRY_S: Final = 0.02


class DatabaseNotFoundError(FileNotFoundError):
    """Raised when a read is requested for a database that does not exist yet."""


def _require_state_dir(state_dir: object) -> Path:
    """Refuse anything but an explicit ``Path``: no None, no str, no implicit default (K14)."""
    if not isinstance(state_dir, Path):
        raise TypeError(
            f"state_dir must be an explicit pathlib.Path, got {type(state_dir).__name__}"
        )
    return state_dir


def database_file(state_dir: Path) -> Path:
    """Return the database file inside ``state_dir``."""
    return _require_state_dir(state_dir) / DATABASE_FILENAME


def _open(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path), timeout=_CONNECT_TIMEOUT_S, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute(f"PRAGMA busy_timeout={_BUSY_TIMEOUT_MS};")
    return conn


def _enable_wal(conn: sqlite3.Connection) -> None:
    """Switch to WAL, retrying while another writer holds the lock. Re-raises after the last try."""
    for attempt in range(1, _WAL_ATTEMPTS + 1):
        mode = str(conn.execute("PRAGMA journal_mode").fetchone()[0]).lower()
        if mode == "wal":
            return
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc) or attempt == _WAL_ATTEMPTS:
                raise
            time.sleep(_WAL_RETRY_S)


@contextlib.contextmanager
def write_connection(state_dir: Path) -> Iterator[sqlite3.Connection]:
    """Create or open the database and run one write transaction.

    A new, empty database is set up. An older one is refused and left as it is: only
    ``upgrade_database`` changes the version of an existing database.
    The transaction commits when the block exits normally and rolls back when it raises.
    """
    state_dir = _require_state_dir(state_dir)
    state_dir.mkdir(parents=True, exist_ok=True)
    conn = _open(require_inside(state_dir, database_file(state_dir)))
    try:
        # A newer or an older database is refused before the WAL switch or any other write.
        check_not_newer(conn)
        new = schema_version(conn) == 0
        if not new:
            check_not_older(conn)
        _enable_wal(conn)
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        if new:
            migrate(conn)  # its own write transaction, under the same lock
        conn.execute("BEGIN IMMEDIATE;")
        try:
            yield conn
        except BaseException:
            conn.execute("ROLLBACK;")
            raise
        else:
            if conn.in_transaction:
                conn.execute("COMMIT;")
    finally:
        conn.close()


def upgrade_database(state_dir: Path) -> None:
    """Bring an existing database up to this version. Only ``agentplane upgrade`` calls this."""
    state_dir = _require_state_dir(state_dir)
    conn = _open(require_inside(state_dir, database_file(state_dir)))
    try:
        check_not_newer(conn)
        _enable_wal(conn)
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        # The backups path is checked only if a copy is really made (inside migrate).
        migrate(conn, backup_to=state_dir / BACKUP_BEFORE_UPGRADE)
    finally:
        conn.close()


@contextlib.contextmanager
def try_write_connection(state_dir: Path) -> Iterator[sqlite3.Connection]:
    """One write transaction on an existing database, or an error at once when it is busy.

    For bookkeeping that may be skipped: it never waits and never migrates.
    """
    path = database_file(_require_state_dir(state_dir))
    if not path.is_file():
        raise DatabaseNotFoundError(f"plane database does not exist: {path}")
    conn = sqlite3.connect(str(require_inside(state_dir, path)), timeout=0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        check_not_newer(conn)
        check_not_older(conn)
        conn.execute("BEGIN IMMEDIATE;")
        try:
            yield conn
        except BaseException:
            conn.execute("ROLLBACK;")
            raise
        else:
            conn.execute("COMMIT;")
    finally:
        conn.close()


@contextlib.contextmanager
def read_connection(state_dir: Path, *, allow_older: bool = False) -> Iterator[sqlite3.Connection]:
    """Open an existing database for reads. Takes no write lock and never migrates.

    ``allow_older`` is for doctor, which must inspect a database that still needs upgrade.
    """
    path = database_file(_require_state_dir(state_dir))
    if not path.is_file():
        raise DatabaseNotFoundError(f"plane database does not exist: {path}")
    conn = _open(require_inside(state_dir, path))
    try:
        check_not_newer(conn)
        if not allow_older:
            check_not_older(conn)
        yield conn
    finally:
        conn.close()
