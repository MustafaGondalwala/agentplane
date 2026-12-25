"""``agentplane goal`` creates the goal a task can then join."""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path
from typing import Any

import pytest
from tests.task_text import FOR_YOU

from agentplane.cli.main import main


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "repo" / ".agentplane").mkdir(parents=True)
    return tmp_path / "repo"


def _run(repo: Path, capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, Any]:
    cfg = str(repo.parent / "config.toml")
    rc = main(["--json", "--config", cfg, *argv], env={}, cwd=repo)
    captured = capsys.readouterr()
    stream = captured.out if rc == 0 else captured.err
    body = json.loads(stream[stream.index('{"project"') :])
    return rc, body["result"] if rc == 0 else body["error"]


def test_goal_is_created_joined_by_a_task_and_listed(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rc, goal = _run(
        repo,
        capsys,
        "goal",
        "create",
        "--title",
        "Ship it",
        "--accept",
        "tests pass",
        "--accept",
        "docs updated",
        "--as",
        "ap-master",
    )
    assert rc == 0
    assert goal["acceptance"] == ["tests pass", "docs updated"]

    rc, task = _run(
        repo,
        capsys,
        "task",
        "create",
        "--for-you",
        FOR_YOU,
        "--title",
        "Step",
        "--goal",
        goal["goal_id"],
        "--as",
        "ap-master",
    )
    assert (rc, task["goal_id"]) == (0, goal["goal_id"])

    rc, goals = _run(repo, capsys, "goal", "list", "--status", "doing")
    assert rc == 0
    assert [(g["goal_id"], g["tasks_total"]) for g in goals] == [(goal["goal_id"], 1)]


def test_goal_create_refuses_human_without_a_terminal(
    repo: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys, "stdin", io.StringIO())
    rc, error = _run(repo, capsys, "goal", "create", "--title", "Ship it", "--as", "human")
    assert rc != 0
    assert error["code"] == "forbidden"
    rc, goals = _run(repo, capsys, "goal", "list")
    assert (rc, goals) == (0, [])
