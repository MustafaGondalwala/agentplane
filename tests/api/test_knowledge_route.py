"""``GET /v1/projects/{project}/knowledge`` reads the bank and writes nothing."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from agentplane.api.errors import NotFoundError
from agentplane.api.routes import ApiRouter
from agentplane.cli.project import add_project

PATH = "/v1/projects/demo/knowledge"


def _project(tmp_path: Path) -> tuple[ApiRouter, Path]:
    repo = tmp_path / "demo"
    bank = repo / ".agentplane" / "knowledge"
    bank.mkdir(parents=True)
    config = tmp_path / "config.toml"
    add_project(repo, project_id="demo", config_path=config)
    return ApiRouter(config_path=config), bank


def _get(router: ApiRouter, **query: str) -> dict[str, Any]:
    params = {name: [value] for name, value in query.items()}
    return router.handle("GET", PATH, query=params, auth="session").body


def _entry(entry_id: str, day: str, **extra: Any) -> str:
    row = {
        "id": entry_id,
        "kind": "gotcha",
        "scopes": ["api"],
        "title": f"Title {entry_id}",
        "summary": "s",
        "evidence": [{"path": "src/a.py", "start_line": 1, "end_line": 2}],
        "author": "ada",
        "status": "active",
        "verified_at": f"2026-01-{day}T00:00:00Z",
        **extra,
    }
    return json.dumps(row) + "\n"


def test_entries_and_candidates_come_newest_first_with_status_and_totals(tmp_path: Path) -> None:
    router, bank = _project(tmp_path)
    status = {
        "type": "status",
        "id": "old",
        "status": "needs_review",
        "at": "2026-01-02T00:00:00Z",
        "by": "a",
    }
    (bank / "entries.jsonl").write_text(
        _entry("old", "01")
        + _entry("new", "05", evidence=["src/b.py:3"])
        + json.dumps({**status, "reason": "wrong"})
        + "\n",
        encoding="utf-8",
    )
    candidate = {"title": "Idea <b>x</b>", "summary": "see http://x.invalid", "at": "2026-02-01"}
    (bank / "candidates.jsonl").write_text(json.dumps(candidate) + "\nnot json\n", encoding="utf-8")
    before = {p.name: p.read_bytes() for p in bank.iterdir()}

    body = _get(router, limit="1")

    assert (body["total_entries"], body["total_candidates"]) == (2, 1)
    [first] = body["entries"]
    assert (first["id"], first["status"]) == ("new", "active")
    assert first["evidence"] == [{"path": "src/b.py:3", "start_line": None, "end_line": None}]
    assert body["candidates"][0]["status"] == "proposed"
    assert body["candidates"][0]["title"] == "Idea <b>x</b>"
    assert body["warnings"] == ["candidates.jsonl: 1 line(s) could not be read"]
    assert _get(router)["entries"][1]["status"] == "needs_review"
    assert {p.name: p.read_bytes() for p in bank.iterdir()} == before


def test_an_empty_project_and_a_broken_file_answer_without_an_error(tmp_path: Path) -> None:
    router, bank = _project(tmp_path)
    assert _get(router)["entries"] == []
    assert _get(router)["warnings"] == []

    (bank / "entries.jsonl").write_text(_entry("a", "01") + "<<<<<<< HEAD\n", encoding="utf-8")

    body = _get(router)
    assert body["entries"] == []
    assert "entries.jsonl could not be read" in body["warnings"][0]


def test_the_route_is_read_only(tmp_path: Path) -> None:
    router, _ = _project(tmp_path)
    with pytest.raises(NotFoundError):
        router.handle("POST", PATH, body={}, auth="session")


def test_a_decided_candidate_no_longer_waits(tmp_path: Path) -> None:
    router, bank = _project(tmp_path)
    (bank / "candidates.jsonl").write_text(
        json.dumps({"id": "know_a", "title": "a"}) + "\n" + json.dumps({"title": "b"}) + "\n",
        encoding="utf-8",
    )
    drop = {"id": "act_1", "action": "drop", "target": "know_a"}
    (bank / "lesson-actions.jsonl").write_text(json.dumps(drop) + "\n", encoding="utf-8")

    body = _get(router)

    assert [row["title"] for row in body["candidates"]] == ["b"]
    assert body["candidates"][0]["id"].startswith("cand_")
