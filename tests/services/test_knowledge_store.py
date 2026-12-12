"""Knowledge store: append-only JSONL, file lock, and a rebuilt database index."""

from __future__ import annotations

import json
import threading
from datetime import UTC, datetime
from pathlib import Path

import pytest

from agentplane.domain.knowledge import KnowledgeError
from agentplane.services.knowledge import KnowledgeStore
from agentplane.storage.db import read_connection
from agentplane.storage.repositories.knowledge import source_indexed_at

FIXTURE = Path(__file__).parents[1] / "fixtures" / "knowledge" / "demon_entries.jsonl"
_HASH = "ab" * 32
_NOW = datetime(2026, 12, 12, tzinfo=UTC)


def _store(tmp_path: Path) -> KnowledgeStore:
    return KnowledgeStore(tmp_path / "knowledge", tmp_path / "state", clock=lambda: _NOW)


def _entry(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "id": "gotcha-v1",
        "kind": "gotcha",
        "scopes": ["api"],
        "title": "A gotcha",
        "summary": "Watch this.",
        "evidence": [{"path": "src/x.py", "line_hash": _HASH}],
        "author": "ap-context",
        "status": "active",
        "verified_at": "2026-12-12T00:00:00+00:00",
    }
    base.update(overrides)
    return base


def _objects(path: Path) -> list[dict[str, object]]:
    text = path.read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def test_import_keeps_every_origin_field_and_reindexes(tmp_path: Path) -> None:
    store = _store(tmp_path)
    source = _objects(FIXTURE)
    assert store.import_lines(FIXTURE) == 75
    assert _objects(store.entries_path) == source
    assert any("superseded_by" in item for item in source)
    assert any("replaces_version" in item for item in source)
    active = store.active()
    assert len(active) == 63
    assert {item["status"] for item in active} == {"active"}
    store.state_dir.joinpath("plane.db").unlink()
    assert store.reindex() is True
    assert len(store.active()) == 63


def test_second_reindex_does_not_touch_rows(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.import_lines(FIXTURE)
    with read_connection(store.state_dir) as conn:
        first = source_indexed_at(conn, "entries.jsonl")
    assert store.reindex() is False
    with read_connection(store.state_dir) as conn:
        assert source_indexed_at(conn, "entries.jsonl") == first


def test_supersede_leaves_the_original_line_intact(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.append_entry(_entry())
    original = store.entries_path.read_bytes()
    store.supersede(
        _entry(id="gotcha-v2", supersedes="gotcha-v1", summary="The current gotcha."),
        by="ap-context",
        reason="Replaced by v2.",
    )
    updated = store.entries_path.read_bytes()
    assert updated.startswith(original)
    assert json.loads(original.decode("utf-8"))["id"] == "gotcha-v1"
    assert [item["record_id"] for item in store.active()] == ["gotcha-v2"]


def test_overlong_summary_is_refused(tmp_path: Path) -> None:
    store = _store(tmp_path)
    with pytest.raises(KnowledgeError, match="600"):
        store.append_entry(_entry(summary="x" * 601))
    assert not store.entries_path.exists()


def test_candidate_append_does_not_rewrite_entries(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.append_entry(_entry())
    before = store.entries_path.read_bytes()
    store.append_candidate({"kind": "gotcha", "title": "Maybe"})
    assert store.entries_path.read_bytes() == before
    assert _objects(store.candidates_path) == [{"kind": "gotcha", "title": "Maybe"}]


def test_two_threads_append_two_lines(tmp_path: Path) -> None:
    store = _store(tmp_path)
    errors: list[BaseException] = []

    def add(entry_id: str) -> None:
        try:
            store.append_entry(_entry(id=entry_id, summary=f"Note {entry_id}."))
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=add, args=(f"gotcha-{index}",)) for index in (1, 2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    ids = {item["id"] for item in _objects(store.entries_path)}
    assert ids == {"gotcha-1", "gotcha-2"}
