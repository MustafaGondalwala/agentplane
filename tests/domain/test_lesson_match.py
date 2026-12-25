"""A lesson matches a plan by a planned file and two less common words, three at most."""

from __future__ import annotations

from typing import Any

import pytest

from agentplane.domain.lesson_match import match

PLAN = "Retry the upload with exponential backoff"


def _lesson(name: str = "l1", **changes: Any) -> dict[str, Any]:
    return {
        "id": name,
        "status": "active",
        "title": "WHEN you retry an upload DO use backoff",
        "summary": "BECAUSE the server throttles",
        "evidence": [{"path": "app.py"}],
        "at": "2026-12-01",
        **changes,
    }


def test_a_planned_file_and_two_shared_words_match() -> None:
    assert [row["id"] for row in match(["./app.py"], PLAN, [_lesson()])] == ["l1"]
    assert match(["app.py"], PLAN, [_lesson(evidence=[{"path": "app.py:3-4"}])])


@pytest.mark.parametrize(
    ("files", "text", "changes"),
    [
        (["other.py"], PLAN, {}),
        (["app.py"], "Retry the download", {}),
        (["app.py"], "when the file is used", {}),
        (["app.py"], PLAN, {"status": "superseded"}),
        (["app.py"], PLAN, {"status": "needs_review"}),
        (["app.py"], PLAN, {"evidence": []}),
        (["app.py"], PLAN, {"evidence": ["app.py:1"]}),
        (["app.py"], PLAN, {"evidence": [{}]}),
        (["app.py"], PLAN, {"evidence": [{"path": 5}]}),
        (["app.py"], PLAN, {"evidence": 5}),
        (["app.py"], PLAN, {"title": None}),
    ],
)
def test_no_match(files: list[str], text: str, changes: dict[str, Any]) -> None:
    assert match(files, text, [_lesson(**changes)]) == []


def _others(count: int) -> list[dict[str, Any]]:
    """Lessons that share nothing with the plan, so a word may be used by more lessons."""
    return [_lesson(f"o{n}", title="WHEN alpha DO beta", summary="s") for n in range(count)]


def test_at_most_three_most_shared_first_then_newest() -> None:
    lessons = [
        _lesson("old", at="2026-01-01"),
        _lesson("new", at="2026-03-01"),
        _lesson("mid", at="2026-02-01"),
        _lesson("older", at="2025-06-01"),
        _lesson("best", at="2025-01-01", summary="BECAUSE exponential waits help"),
    ]
    found = match(["app.py"], PLAN, [*lessons, *_others(15)])
    assert [row["id"] for row in found] == ["best", "new", "mid"]


def test_a_word_most_lessons_use_does_not_count() -> None:
    four = [_lesson(str(n)) for n in range(4)]
    assert match(["app.py"], PLAN, four) == []
    # With many lessons, a quarter of them may use it.
    assert len(match(["app.py"], PLAN, [*four, *_others(12)])) == 3
