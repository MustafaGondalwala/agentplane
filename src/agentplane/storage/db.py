"""SQLite connections for one plane database.

The state directory is always passed in explicitly. Storage never reads the
environment and never falls back to a default location (K14).
"""

from __future__ import annotations

import contextlib
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Final

from agentplane.storage.migrations import migrate

__all__ = [
    "DATABASE_FILENAME",
    "DatabaseNotFoundError",
    "database_file",
    "read_connection",
    "write_connection",
]

DATABASE_FILENAME: Final = "plane.db"
_CONNECT_TIMEOUT_S: Final = 10.0
_BUSY_TIMEOUT_MS: Final = 5000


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


@contextlib.contextmanager
def write_connection(state_dir: Path) -> Iterator[sqlite3.Connection]:
    """Create or open the database, migrate it, and run one write transaction.

    The transaction commits when the block exits normally and rolls back when it raises.
    """
    state_dir = _require_state_dir(state_dir)
    state_dir.mkdir(parents=True, exist_ok=True)
    conn = _open(database_file(state_dir))
    try:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        migrate(conn)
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


@contextlib.contextmanager
def read_connection(state_dir: Path) -> Iterator[sqlite3.Connection]:
    """Open an existing database for reads. Takes no write lock and never migrates."""
    path = database_file(_require_state_dir(state_dir))
    if not path.is_file():
        raise DatabaseNotFoundError(f"plane database does not exist: {path}")
    conn = _open(path)
    try:
        yield conn
    finally:
        conn.close()
