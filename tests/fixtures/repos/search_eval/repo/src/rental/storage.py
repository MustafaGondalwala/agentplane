"""SQLite persistence."""

from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA = "CREATE TABLE IF NOT EXISTS rides (rider TEXT, bike TEXT, started TEXT, ended TEXT)"


def connect(path: Path) -> sqlite3.Connection:
    """Open the database in write-ahead mode and create missing tables."""
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(SCHEMA)
    return conn


def backup(conn: sqlite3.Connection, target: Path) -> None:
    """Copy the live database to a file without stopping the service."""
    with sqlite3.connect(target) as copy:
        conn.backup(copy)


def purge_old_rides(conn: sqlite3.Connection, before_iso: str) -> int:
    """Delete trip history older than the retention date."""
    return conn.execute("DELETE FROM rides WHERE ended < ?", (before_iso,)).rowcount
