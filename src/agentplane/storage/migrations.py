"""Versioned schema migrations, tracked in ``PRAGMA user_version``.

Migration 1 is the origin plane's schema. It is idempotent, so an existing
database opens without any change to its data.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Final

from agentplane.storage.schema import ENSURE_COLUMNS_V1, SCHEMA_V1_SQL

__all__ = ["LATEST_VERSION", "MIGRATIONS", "migrate", "schema_version"]


@dataclass(frozen=True)
class Migration:
    """One schema step. ``apply`` must be safe to run again on a database it already changed."""

    version: int
    apply: Callable[[sqlite3.Connection], None]


def _ensure_columns(conn: sqlite3.Connection, table: str, cols: Mapping[str, str]) -> None:
    present = {str(row[1]) for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    for name, decl in cols.items():
        if name not in present:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")


def _apply_v1(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA_V1_SQL)
    for table, cols in ENSURE_COLUMNS_V1:
        _ensure_columns(conn, table, cols)


MIGRATIONS: Final[tuple[Migration, ...]] = (Migration(version=1, apply=_apply_v1),)
LATEST_VERSION: Final = MIGRATIONS[-1].version


def schema_version(conn: sqlite3.Connection) -> int:
    """Return the schema version recorded in the database (0 for a new file)."""
    row = conn.execute("PRAGMA user_version").fetchone()
    return int(row[0])


def migrate(conn: sqlite3.Connection) -> int:
    """Apply every migration newer than the recorded version. Return the resulting version."""
    current = schema_version(conn)
    for step in MIGRATIONS:
        if step.version > current:
            step.apply(conn)
            conn.execute(f"PRAGMA user_version = {int(step.version)};")
            current = step.version
    return current
