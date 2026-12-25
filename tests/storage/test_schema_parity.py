"""A migration-1 database matches the origin plane schema exactly (schema-diff test).

The golden fixture is the sqlite_master text and the full PRAGMA table_info of a
database created by the origin plane's ``init_schema``. It contains no data.
Migration 2 adds the knowledge index and is checked separately, so the golden
file stays the origin schema.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from agentplane.storage.db import write_connection
from agentplane.storage.migrations import LATEST_VERSION, MIGRATIONS, schema_version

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


def test_migration_1_matches_golden_schema(tmp_path: Path) -> None:
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
    conn = sqlite3.connect(tmp_path / "v1.db")
    conn.row_factory = sqlite3.Row
    MIGRATIONS[0].apply(conn)
    conn.execute("PRAGMA user_version = 1")
    conn.commit()
    assert schema_version(conn) == 1
    assert _objects(conn) == golden["objects"]
    assert _columns(conn) == golden["columns"]
    conn.close()


def test_latest_migration_adds_the_knowledge_index_and_work_items(tmp_path: Path) -> None:
    """v1 objects stay identical. Later migrations add tables; they must not rewrite v1."""
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
    with write_connection(tmp_path) as conn:
        assert schema_version(conn) == LATEST_VERSION
        names = {
            str(row[0])
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        assert {"knowledge_sources", "knowledge_records", "knowledge_record_scopes"} <= names
        current = {obj["name"]: obj for obj in _objects(conn)}
        for obj in golden["objects"]:
            live = dict(current[obj["name"]])
            sql = str(live["sql"])
            if obj["name"] == "plans":
                sql = sql.replace(", require_spec INTEGER NOT NULL DEFAULT 0", "")
                sql = sql.replace(", parts_json TEXT NOT NULL DEFAULT '{}'", "")
            if obj["name"] == "tasks":
                sql = sql.replace(", for_you TEXT NOT NULL DEFAULT ''", "")
            if obj["name"] == "tickets":
                sql = sql.replace(", short_n INTEGER", "")
            live["sql"] = sql
            assert live == obj
        columns = _columns(conn)
        for table, expected in golden["columns"].items():
            live = columns[table]
            assert live[: len(expected)] == expected
        assert any(column[1] == "acceptance" for column in columns["work_items"])
        assert any(column[1] == "require_spec" for column in columns["plans"])
        assert any(column[1] == "parts_json" for column in columns["plans"])
