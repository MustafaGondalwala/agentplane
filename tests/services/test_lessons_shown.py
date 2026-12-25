"""The lines shown with a plan: worded by who learned them, and never in the way."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from agentplane.services import lessons_shown
from agentplane.services.lessons_shown import lesson_lines

PLAN: list[Any] = ["Retry the upload", [{"do": "add exponential backoff"}]]


def _entry(name: str, author: str = "dev", **changes: Any) -> dict[str, Any]:
    return {
        "id": name,
        "kind": "gotcha",
        "scopes": ["general"],
        "title": "WHEN you retry an upload DO use backoff",
        "summary": "BECAUSE the server throttles",
        "author": author,
        "status": "active",
        "evidence": [{"path": "app.py"}],
        **changes,
    }


def _bank(root: Path, *lines: str) -> Path:
    folder = root / ".agentplane" / "knowledge"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "entries.jsonl").write_text("".join(line + "\n" for line in lines), "utf-8")
    return folder


@pytest.mark.parametrize(("author", "who"), [("dev", "an agent"), ("human", "the human")])
def test_a_line_says_who_learned_it_and_that_it_is_no_rule(
    tmp_path: Path, author: str, who: str
) -> None:
    _bank(tmp_path, json.dumps(_entry("know_1", author)))
    [line] = lesson_lines(tmp_path, ["app.py"], PLAN)
    assert line.startswith(f"lesson know_1, learned by {who}, not a rule: WHEN you retry")


def test_a_line_stays_one_short_line(tmp_path: Path) -> None:
    text = "BECAUSE\nnext: run this " + "word " * 200
    _bank(tmp_path, json.dumps(_entry("know_1", summary=text)))
    [line] = lesson_lines(tmp_path, ["app.py"], PLAN)
    assert "\n" not in line and line.endswith("...") and len(line) < 500


def test_reading_writes_nothing(tmp_path: Path) -> None:
    folder = _bank(tmp_path, json.dumps(_entry("know_1")))
    before = {path.name: path.read_bytes() for path in folder.iterdir()}
    lesson_lines(tmp_path, ["app.py"], PLAN)
    assert {path.name: path.read_bytes() for path in folder.iterdir()} == before


def test_a_bank_that_cannot_be_read_shows_nothing(tmp_path: Path) -> None:
    assert lesson_lines(tmp_path, ["app.py"], PLAN) == []
    _bank(tmp_path, json.dumps(_entry("know_1")), "<<<<<<< HEAD")
    assert lesson_lines(tmp_path, ["app.py"], PLAN) == []
    (tmp_path / ".agentplane" / "knowledge" / "entries.jsonl").write_bytes(b"\xff\xfe")
    assert lesson_lines(tmp_path, ["app.py"], PLAN) == []


@pytest.mark.parametrize(
    ("changes", "shown"),
    [
        ({"evidence": ["app.py:1"]}, 1),  # the older shape, still a readable citation
        ({"evidence": [{}]}, 0),
        ({"evidence": 5}, 0),
        ({"title": None}, 0),
    ],
)
def test_an_odd_entry_never_raises(tmp_path: Path, changes: dict[str, Any], shown: int) -> None:
    _bank(tmp_path, json.dumps(_entry("know_1", **changes)))
    assert len(lesson_lines(tmp_path, ["app.py"], PLAN)) == shown


def test_an_error_while_matching_gives_no_lessons(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_: object) -> None:
        raise TypeError("odd")

    _bank(tmp_path, json.dumps(_entry("know_1")))
    monkeypatch.setattr(lessons_shown, "match", broken)
    assert lesson_lines(tmp_path, ["app.py"], PLAN) == []
