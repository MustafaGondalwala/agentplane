"""Concurrent first open: several writers migrate and write the same new database.

Regression for the QA finding on PR #13: parallel first opens used to fail with
"duplicate column name" and "database is locked". Each writer runs on its own
connection, as separate processes would.
"""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path

from agentplane.storage.db import read_connection, write_connection
from agentplane.storage.migrations import LATEST_VERSION, schema_version
from agentplane.storage.repositories.settings import set_setting

WRITERS = 4
TRIALS = 20


def _open_and_write(
    state_dir: Path, key: str, barrier: threading.Barrier, errors: list[str]
) -> None:
    try:
        barrier.wait(timeout=30.0)
        with write_connection(state_dir) as conn:
            set_setting(conn, key, key, now="t")
    except (
        sqlite3.Error,
        OSError,
        threading.BrokenBarrierError,
    ) as exc:  # collected and asserted below, never swallowed
        errors.append(f"{key}: {type(exc).__name__}: {exc}")


def test_concurrent_first_open_migrates_once_and_keeps_every_write(tmp_path: Path) -> None:
    for trial in range(TRIALS):
        state_dir = tmp_path / f"trial-{trial}"
        barrier = threading.Barrier(WRITERS)
        errors: list[str] = []
        keys = [f"writer_{i}" for i in range(WRITERS)]
        threads = [
            threading.Thread(target=_open_and_write, args=(state_dir, key, barrier, errors))
            for key in keys
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)

        assert errors == [], f"trial {trial}: {errors}"
        with read_connection(state_dir) as conn:
            assert schema_version(conn) == LATEST_VERSION
            stored = {
                row["key"]
                for row in conn.execute("SELECT key FROM settings WHERE key LIKE 'writer_%'")
            }
        assert stored == set(keys), f"trial {trial}: lost writes {set(keys) - stored}"
