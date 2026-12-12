"""Knowledge index repository: replace, skip an unchanged hash, and read by scope."""

from __future__ import annotations

from pathlib import Path

from agentplane.domain.knowledge import IndexedRecord
from agentplane.storage.db import write_connection
from agentplane.storage.repositories.knowledge import list_records, replace_source


def _record(line_no: int, record_id: str, *, scopes: tuple[str, ...] = ("api",)) -> IndexedRecord:
    return IndexedRecord(
        line_no=line_no,
        record_id=record_id,
        status="active",
        kind="gotcha",
        subject=None,
        scopes=scopes,
        payload_sha256="ab" * 32,
    )


def test_replace_round_trip_and_same_hash_skips(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        assert replace_source(conn, "entries.jsonl", "hash-1", [_record(1, "a")], now="t1")
        assert list_records(conn, scope="api")[0]["record_id"] == "a"
        assert replace_source(conn, "entries.jsonl", "hash-1", [_record(1, "b")], now="t2") is False
        assert list_records(conn)[0]["record_id"] == "a"
        assert replace_source(
            conn, "entries.jsonl", "hash-2", [_record(1, "b", scopes=("cli",))], now="t3"
        )
        assert list_records(conn, scope="api") == []
        assert list_records(conn, status="active")[0]["record_id"] == "b"
