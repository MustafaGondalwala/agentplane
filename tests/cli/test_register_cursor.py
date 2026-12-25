"""A new agent starts at the latest event and still sees what waits for it."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from tests.task_text import FOR_YOU

from agentplane.cli.main import main
from agentplane.services.workflow import WorkflowEngine
from agentplane.storage.db import read_connection
from agentplane.storage.repositories import events


def _run(repo: Path, capsys: pytest.CaptureFixture[str], *argv: str) -> Any:
    config = str(repo.parent / "config.toml")
    assert main(["--json", "--config", config, *argv], env={}, cwd=repo) == 0
    out = capsys.readouterr().out.strip().splitlines()
    return json.loads(out[-1])["result"]


def _register(repo: Path, capsys: pytest.CaptureFixture[str], agent: str) -> Any:
    return _run(repo, capsys, "--as", agent, "agent", "register", "--id", agent, "--role", "coding")


def test_a_new_agent_reads_no_history_and_still_sees_its_work(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "repo"
    (repo / ".agentplane").mkdir(parents=True)
    state = repo / ".agentplane"
    _register(repo, capsys, "lead")
    _register(repo, capsys, "other")
    for number in range(30):
        _run(repo, capsys, "--as", "lead", "ask", "--to", "other", "--question", f"old {number}")
    # A task may be given to an id before that agent registers.
    flow = WorkflowEngine(state)
    task = str(flow.create_task("Waiting", "d", for_you=FOR_YOU)["task_id"])
    flow.assign_task(task, "w1", assigned_by="human")

    registered = _register(repo, capsys, "w1")

    assert task in " ".join(registered["next"])
    synced = _run(repo, capsys, "--as", "w1", "sync")
    assert {event["task_id"] for event in synced["events"]} == {task}
    assert task in {t["task_id"] for t in synced["actionable_tasks"]}
    config = str(tmp_path.parent / tmp_path.name / "config.toml")
    listen = ["--config", config, "--as", "w1", "listen", "--timeout", "1"]
    assert main(listen, env={}, cwd=repo) == 0
    _run(repo, capsys, "--as", "w1", "sync", "--advance")
    assert main(listen, env={}, cwd=repo) == 2


def test_an_ask_from_before_registration_shows_and_wakes_a_listen(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "repo"
    (repo / ".agentplane").mkdir(parents=True)
    _register(repo, capsys, "lead")
    # ``master`` is the one address that takes an ask before anyone has registered.
    asked = _run(repo, capsys, "--as", "lead", "ask", "--to", "master", "--question", "there?")

    registered = _register(repo, capsys, "master")

    assert asked["thread_id"] in " ".join(registered["next"])
    synced = _run(repo, capsys, "--as", "master", "sync")
    assert synced["events"] == []
    assert asked["thread_id"] in {i["id"] for i in synced["inbox"]}
    config = str(tmp_path / "config.toml")
    listen = ["--config", config, "--as", "master", "listen", "--timeout", "5"]
    assert main(listen, env={}, cwd=repo) == 0
    assert asked["thread_id"] in capsys.readouterr().out


def test_registering_again_keeps_the_cursor(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "repo"
    (repo / ".agentplane").mkdir(parents=True)
    _register(repo, capsys, "w1")
    with read_connection(repo / ".agentplane") as conn:
        first = events.get_cursor(conn, "w1")
    _register(repo, capsys, "lead")
    _run(repo, capsys, "--as", "lead", "ask", "--to", "w1", "--question", "new")
    _register(repo, capsys, "w1")
    with read_connection(repo / ".agentplane") as conn:
        assert events.get_cursor(conn, "w1") == first
    assert _run(repo, capsys, "--as", "w1", "sync")["events"]
