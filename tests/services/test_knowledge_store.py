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

_HASH = "ab" * 32
_ORIGIN = "\n".join(
    [
        '{"id":"card-v1","kind":"gotcha","scope":["api"],"title":"Old card rule",'
        '"summary":"Kept so a later entry can replace it.","evidence":["src/cards.py:1-4"],'
        '"author":"ap-context","status":"superseded","owner":"ap-context",'
        '"superseded_by":"card-v2","note":"extra field"}',
        '{"id":"card-v2","kind":"contract","scopes":["api"],"title":"Card rule",'
        '"summary":"Current card rule.","evidence":["src/cards.py:10-12"],'
        '"author":"ap-context","status":"active","subject":"cards.rule",'
        '"replaces_version":1,"version":2}',
        '{"id":"how-to-v1","kind":"how-to","scopes":["cli"],"title":"A how-to",'
        '"summary":"Import keeps kinds outside the new vocabulary.","evidence":["src/cli.py"],'
        '"author":"ap-context","status":"active"}',
        '{"id":"bench-v1","kind":"benchmark","scope":["qa"],"title":"A benchmark",'
        '"summary":"Scope singular still indexes.","evidence":["tests/bench.py"],'
        '"author":"ap-context","status":"active"}',
    ]
)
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


def _origin_file(tmp_path: Path) -> Path:
    path = tmp_path / "origin.jsonl"
    path.write_text(_ORIGIN + "\n", encoding="utf-8")
    return path


def test_import_keeps_every_field_and_reindexes(tmp_path: Path) -> None:
    store = _store(tmp_path)
    origin = _origin_file(tmp_path)
    source = _objects(origin)
    assert store.import_lines(origin) == 4
    assert _objects(store.entries_path) == source
    assert any("superseded_by" in item for item in source)
    assert any("replaces_version" in item for item in source)
    assert any(item.get("kind") == "how-to" for item in source)
    active = store.active()
    assert {item["record_id"] for item in active} == {"card-v2", "how-to-v1", "bench-v1"}
    assert store.active(scope="api")[0]["record_id"] == "card-v2"
    store.state_dir.joinpath("plane.db").unlink()
    assert store.reindex() is True
    assert len(store.active()) == 3


def test_second_reindex_does_not_touch_rows(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.import_lines(_origin_file(tmp_path))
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


def test_repeated_id_is_refused_before_any_byte_is_appended(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.append_entry(_entry())
    before = store.entries_path.read_bytes()
    with pytest.raises(KnowledgeError, match="repeated"):
        store.append_entry(_entry(summary="Another note."))
    assert store.entries_path.read_bytes() == before


def test_unknown_status_target_is_refused_before_any_byte_is_appended(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.append_entry(_entry())
    before = store.entries_path.read_bytes()
    with pytest.raises(KnowledgeError, match="unknown"):
        store.supersede(
            _entry(id="gotcha-v2", supersedes="missing", summary="The next note."),
            by="ap-context",
            reason="There is no such entry.",
        )
    assert store.entries_path.read_bytes() == before


def test_accept_report_appends_candidates_and_flags_wrong(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.append_entry(_entry())
    before = store.entries_path.read_bytes()
    store.accept_report(
        object(),
        actor="ap-context",
        source="task",
        ref_id="task_1",
        report={
            "candidates": [
                {
                    "kind": "gotcha",
                    "scopes": ["api"],
                    "title": "New lesson",
                    "summary": "Learned while fixing.",
                    "evidence": ["src/x.py:1-2"],
                }
            ],
            "none_reason": None,
            "used": [{"id": "gotcha-v1", "verdict": "wrong"}],
        },
        parent_agent="ap-master",
        now="2026-12-12T00:00:00+00:00",
    )
    cands = _objects(store.candidates_path)
    assert len(cands) == 1
    assert cands[0]["title"] == "New lesson"
    assert cands[0]["ref_id"] == "task_1"
    assert cands[0]["parent_agent"] == "ap-master"
    assert store.entries_path.read_bytes().startswith(before)
    assert store.active() == []
    events = [item for item in _objects(store.entries_path) if item.get("type") == "status"]
    assert events[-1]["status"] == "needs_review"
    assert events[-1]["id"] == "gotcha-v1"


def test_sweep_evidence_flags_changed_hash(tmp_path: Path) -> None:
    store = _store(tmp_path)
    root = tmp_path / "repo"
    root.mkdir()
    cited = root / "src"
    cited.mkdir()
    (cited / "x.py").write_text("line-one\nline-two\n", encoding="utf-8")
    from agentplane.domain.knowledge import evidence_line_hash

    digest = evidence_line_hash("line-one\nline-two\n", 1, 2)
    store.append_entry(
        _entry(evidence=[{"path": "src/x.py", "start_line": 1, "end_line": 2, "line_hash": digest}])
    )
    (cited / "x.py").write_text("changed\nline-two\n", encoding="utf-8")
    flagged = store.sweep_evidence(root)
    assert flagged and flagged[0]["id"] == "gotcha-v1"
    assert "hash changed" in flagged[0]["reason"]
    assert store.active() == []
    assert len(store.needs_review_queue()) == 1


def test_accept_report_skips_unknown_used_id(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.append_entry(_entry())
    before = store.entries_path.read_bytes()
    store.accept_report(
        object(),
        actor="ap-context",
        source="ticket",
        ref_id="tk_1",
        report={
            "candidates": [],
            "none_reason": "Nothing new.",
            "used": [{"id": "missing", "verdict": "outdated"}],
        },
        parent_agent=None,
        now="2026-12-12T00:00:00+00:00",
    )
    assert store.entries_path.read_bytes() == before
    assert not store.candidates_path.exists()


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


def test_reads_follow_the_file_when_the_index_is_stale(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.import_lines(_origin_file(tmp_path))
    fresh = KnowledgeStore(store.knowledge_dir, tmp_path / "clone-state")
    assert len(fresh.active()) == 3
    event = {
        "type": "status",
        "id": "bench-v1",
        "status": "needs_review",
        "at": "2026-12-12T06:00:00Z",
        "by": "ada",
        "reason": "arrived with a git pull",
    }
    with store.entries_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(event) + "\n")
    assert [item["record_id"] for item in fresh.needs_review_queue()] == ["bench-v1"]
    assert len(fresh.active()) == 2


def test_sweep_flags_entries_on_a_database_that_never_indexed(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.append_entry(_entry())
    fresh = KnowledgeStore(store.knowledge_dir, tmp_path / "clone-state")
    root = tmp_path / "empty-repo"
    root.mkdir()
    assert len(fresh.sweep_evidence(root)) == 1


def test_append_entries_writes_all_of_them_or_none(tmp_path: Path) -> None:
    store = _store(tmp_path)
    with pytest.raises(KnowledgeError, match="600"):
        store.append_entries([_entry(), _entry(id="two", summary="x" * 601)])
    assert store.entry_ids() == set()
    store.append_entries([_entry(), _entry(id="two")])
    assert store.entry_ids() == {"gotcha-v1", "two"}
