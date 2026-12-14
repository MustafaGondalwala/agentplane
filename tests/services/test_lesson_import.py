"""Each lesson and its evidence is checked before anything is written."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from agentplane.domain.knowledge import KnowledgeError, evidence_line_hash
from agentplane.services.knowledge import KnowledgeStore
from agentplane.services.lesson_import import apply_import, plan_import

NOW = datetime(2026, 12, 14, tzinfo=UTC)
CODE = "one\ntwo\nthree\n"


def _lesson(entry_id: str, **changes: Any) -> dict[str, Any]:
    lesson = {
        "id": entry_id,
        "kind": "gotcha",
        "scope": ["api"],
        "title": f"Lesson {entry_id}",
        "summary": "Watch this.",
        "evidence": ["src/a.py:1-2"],
        "author": "ada",
        "status": "active",
    }
    lesson.update(changes)
    return lesson


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    (root / "src" / "a.py").write_text(CODE, encoding="utf-8")
    (tmp_path / "secret.txt").write_text("x\n", encoding="utf-8")
    (root / "src" / "out.py").symlink_to(tmp_path / "secret.txt")
    return root


def _store(repo: Path) -> KnowledgeStore:
    state = repo / ".agentplane"
    return KnowledgeStore(state / "knowledge", state, clock=lambda: NOW)


def _source(tmp_path: Path, *lines: Any) -> Path:
    path = tmp_path / "old.jsonl"
    text = "".join((ln if isinstance(ln, str) else json.dumps(ln)) + "\n" for ln in lines)
    path.write_text(text, encoding="utf-8")
    return path


def test_planning_writes_nothing_and_applying_writes_only_the_good_ones(
    tmp_path: Path, repo: Path
) -> None:
    good_hash = evidence_line_hash(CODE, 3, 3)
    source = _source(
        tmp_path,
        _lesson("no-hash"),
        _lesson(
            "hashed",
            evidence=[{"path": "src/a.py", "start_line": 3, "end_line": 3, "line_hash": good_hash}],
        ),
        _lesson("drifted", evidence=[{"path": "src/a.py", "line_hash": "ab" * 32}]),
    )
    store = _store(repo)

    plan = plan_import(source, root=repo, store=store, clock=lambda: NOW)

    assert not store.entries_path.exists()
    assert [item["id"] for item in plan.accepted] == ["no-hash", "hashed"]
    assert plan.unhashed == 1
    assert [item.entry_id for item in plan.refused] == ["drifted"]
    assert "changed" in plan.refused[0].reason
    assert apply_import(plan, store) == 2
    assert {row["record_id"] for row in store.active()} == {"no-hash", "hashed"}
    written = json.loads(store.entries_path.read_text(encoding="utf-8").splitlines()[0])
    assert written["evidence"][0]["line_hash"] == evidence_line_hash(CODE, 1, 2)

    again = plan_import(source, root=repo, store=store, clock=lambda: NOW)

    assert again.accepted == ()
    assert again.present == 2
    assert apply_import(again, store) == 0


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"evidence": ["src/missing.py"]}, "not a file of the repository"),
        ({"evidence": ["../secret.txt"]}, "not a file of the repository"),
        ({"evidence": ["src/out.py"]}, "not a file of the repository"),
        ({"evidence": ["src"]}, "not a file of the repository"),
        ({"evidence": ["src/a.py:2-9"]}, "outside the file"),
        ({"evidence": [{"path": "src/a.py", "start_line": "1"}]}, "not numbers"),
        ({"evidence": ["a\u0000b"]}, "evidence"),
        ({"evidence": []}, "evidence is missing"),
        ({"evidence": [7]}, "names no file"),
        ({"kind": "how-to"}, "kind must be one of"),
        ({"summary": "x" * 601}, "600"),
        ({"author": None}, "author"),
        ({"status": "stale"}, "status must be one of"),
        ({"summary": "cut \ud800"}, "not valid text"),
        ({"title": "cut \ud800"}, "not valid text"),
        ({"id": None, "title": "cut \ud800"}, "not valid text"),
        ({"evidence": ["src/\ud800.py"]}, "not valid text"),
    ],
)
def test_a_bad_lesson_is_refused_with_the_reason(
    changes: dict[str, Any], reason: str, tmp_path: Path, repo: Path
) -> None:
    plan = plan_import(_source(tmp_path, _lesson("bad", **changes)), root=repo, store=_store(repo))

    assert plan.accepted == ()
    assert reason in plan.refused[0].reason


def test_status_lines_broken_lines_and_repeated_ids(tmp_path: Path, repo: Path) -> None:
    event = {
        "type": "status",
        "id": "old",
        "status": "superseded",
        "at": "2026-12-01T00:00:00Z",
        "by": "ada",
        "reason": "replaced",
    }
    source = _source(
        tmp_path,
        _lesson("old"),
        "{not json",
        "[1]",
        "",
        _lesson("old"),
        {"type": "status", "id": "old"},
        event,
    )

    plan = plan_import(source, root=repo, store=_store(repo))

    assert [item["status"] for item in plan.accepted] == ["superseded"]
    assert [item.line for item in plan.refused] == [2, 3, 5, 6]


def test_a_file_that_cannot_be_read_is_an_error(
    tmp_path: Path, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    binary = tmp_path / "binary.jsonl"
    binary.write_bytes(b"\xff\xfe\x00")
    with pytest.raises(KnowledgeError, match="could not be read"):
        plan_import(binary, root=repo, store=_store(repo))
    with pytest.raises(KnowledgeError, match="not a file"):
        plan_import(tmp_path / "gone.jsonl", root=repo, store=_store(repo))
    monkeypatch.setattr("agentplane.services.lesson_import._MAX_SOURCE_BYTES", 1)
    with pytest.raises(KnowledgeError, match="larger than"):
        plan_import(_source(tmp_path, _lesson("a")), root=repo, store=_store(repo))
