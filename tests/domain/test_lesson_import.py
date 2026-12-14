"""The shape change from an earlier tool's lesson to a knowledge entry."""

from __future__ import annotations

from agentplane.domain.lesson_import import legacy_entry

NOW = "2026-12-14T00:00:00+00:00"


def test_old_keys_become_entry_keys_and_others_are_dropped() -> None:
    entry = legacy_entry(
        {
            "kind": "gotcha",
            "scope": "api",
            "title": "T",
            "summary": "S",
            "owner": "ada",
            "note": "extra",
            "supersedes": "old-1",
            "evidence": "src/a.py:2-3",
        },
        status="active",
        now=NOW,
    )

    assert entry["scopes"] == ["api"]
    assert entry["author"] == "ada"
    assert entry["supersedes"] == "old-1"
    assert entry["verified_at"] == NOW
    assert entry["evidence"] == [{"path": "src/a.py", "start_line": 2, "end_line": 3}]
    assert "note" not in entry


def test_a_lesson_without_an_id_gets_the_same_one_every_time() -> None:
    raw = {"kind": "gotcha", "title": "T", "summary": "S"}

    first = legacy_entry(raw, status="proposed", now=NOW)

    assert first["id"] == legacy_entry(raw, status="proposed", now=NOW)["id"]
    assert first["id"].startswith("know_")
    assert "verified_at" not in first


def test_every_evidence_shape() -> None:
    entry = legacy_entry(
        {
            "id": "x",
            "evidence": [
                "src/a.py",
                "src/a.py:7",
                {"ref": "src/b.py:1-2", "line_hash": "h"},
                {"path": "src/c.py", "start_line": 4, "end_line": 4},
                5,
            ],
        },
        status="proposed",
        now=NOW,
    )

    assert entry["evidence"] == [
        {"path": "src/a.py"},
        {"path": "src/a.py", "start_line": 7, "end_line": 7},
        {"line_hash": "h", "path": "src/b.py", "start_line": 1, "end_line": 2},
        {"path": "src/c.py", "start_line": 4, "end_line": 4},
        5,
    ]
    assert legacy_entry({"evidence": 3}, status="proposed", now=NOW)["evidence"] == 3
