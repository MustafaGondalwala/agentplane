"""A fresh migrated database matches the origin plane schema exactly (schema-diff test).

The golden fixture is the sqlite_master text and the full PRAGMA table_info of a
database created by the origin plane's ``init_schema``. It contains no data.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from agentplane.storage.db import write_connection

GOLDEN = Path(__file__).parent / "golden_schema_v1.json"


def _objects(conn: Any) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT type, name, tbl_name, sql FROM sqlite_master "
        "WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name"
    ).fetchall()
    return [dict(row) for row in rows]


def _columns(conn: Any) -> dict[str, list[list[Any]]]:
    tables = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
    ).fetchall()
    out: dict[str, list[list[Any]]] = {}
    for (table,) in tables:
        rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
        # cid, name, type, notnull, default, primary-key position: the full column definition.
        out[table] = [[row[0], row[1], row[2], row[3], row[4], row[5]] for row in rows]
    return out


def test_fresh_database_matches_golden_schema(tmp_path: Path) -> None:
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
    with write_connection(tmp_path) as conn:
        assert _objects(conn) == golden["objects"]
        assert _columns(conn) == golden["columns"]
