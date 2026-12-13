"""The commands an agent reads on every turn print short text."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from agentplane.cli import render
from agentplane.cli.compose import build_daemon
from agentplane.cli.main import main
from agentplane.cli.project import add_project, ensure_bearer_token
from agentplane.services.workflow import WorkflowEngine
from agentplane.storage.db import write_connection
from agentplane.storage.repositories import agents


def _run(repo: Path, capsys: pytest.CaptureFixture[str], *argv: str) -> str:
    config = str(repo.parent / "config.toml")
    assert main(["--config", config, *argv], env={}, cwd=repo) == 0
    return capsys.readouterr().out


def _project(tmp_path: Path) -> Path:
    (tmp_path / "repo" / ".agentplane").mkdir(parents=True)
    return tmp_path / "repo"


def _agent(repo: Path, agent_id: str, tier: str = "worker") -> None:
    with write_connection(repo / ".agentplane") as conn:
        agents.upsert_agent(
            conn,
            agent_id=agent_id,
            role="coding",
            tier=tier,
            parent_agent=None,
            runtime="cli",
            session_ref=None,
            status="idle",
            owned_paths=[f"src/{agent_id}/a_rather_long_directory_name/module.py"],
            metadata={},
            now=datetime.now(UTC).isoformat(),
        )


def test_the_board_stays_short_with_many_tasks_and_shows_work_in_use_first(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _project(tmp_path)
    flow = WorkflowEngine(repo / ".agentplane")
    for number in range(50):
        flow.create_task(
            f"A task with a long title number {number} about many things",
            "d",
            owned_paths=["src/agentplane/services/workflow.py", "tests/services"],
        )
    busy = str(flow.list_tasks()[-1]["task_id"])
    with write_connection(repo / ".agentplane") as conn:
        conn.execute("UPDATE tasks SET state = 'in_progress' WHERE task_id = ?", (busy,))

    out = _run(repo, capsys, "task", "board")

    assert len(out) < 4000
    assert out.splitlines()[2].startswith(f"{busy} in_progress")
    assert "more open tasks not shown (0 of them in progress or in review)" in out
    whole = json.loads(_run(repo, capsys, "--json", "task", "board"))["result"]
    assert len(whole["tasks"]) == 50 and "by_state" in whole


def test_the_agent_list_stays_short_and_names_the_live_master(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _project(tmp_path)
    for number in range(50):
        _agent(repo, f"worker-{number:02d}")
    _agent(repo, "lead", tier="master")

    out = _run(repo, capsys, "agent", "list")

    assert len(out) < 2000
    assert out.splitlines()[1].startswith("lead coding master")
    assert "more not shown" in out
    assert len(json.loads(_run(repo, capsys, "--json", "agent", "list"))["result"]) == 51


def test_sync_and_thread_show_put_next_first_and_keep_the_last_message(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _project(tmp_path)
    for name in ("lead", "w1"):
        _run(repo, capsys, "--as", name, "agent", "register", "--id", name, "--role", "coding")
    asked = _run(repo, capsys, "--json", "--as", "lead", "ask", "--to", "w1", "--question", "x")
    thread = json.loads(asked)["result"]["thread_id"]
    answer = "first line\nsecond line " + "long " * 80 + "end"
    _run(
        repo, capsys, "--as", "w1", "reply", "--thread", thread, "--status", "answered",
        "--body", answer,
    )  # fmt: skip

    synced = _run(repo, capsys, "--as", "lead", "sync")
    shown = _run(repo, capsys, "--as", "lead", "thread", "show", "--id", thread)

    assert synced.startswith("next: ")
    assert "inbox:" in synced and thread in synced
    assert answer in shown
    assert "  lead asked: x" in shown
    whole = json.loads(
        _run(repo, capsys, "--json", "--as", "lead", "thread", "show", "--id", thread)
    )
    assert whole["result"]["messages"][-1]["body"] == answer


def test_empty_answers_and_a_closed_thread() -> None:
    empty: dict[str, Any] = {"events": [], "unread_count": 0}
    assert render.sync(empty) == "nothing new"
    assert render.agent_list([], set()) == "no agent is listening or working"
    closed = {
        "thread_id": "t",
        "kind": "ask",
        "from_agent": "a",
        "to_agent": "b",
        "status": "closed",
        "decision": "done",
        "messages": [],
    }
    assert render.thread_show(closed).endswith("closed: done")


def test_the_short_text_is_the_same_through_a_daemon(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _project(tmp_path)
    config = tmp_path / "config.toml"
    _run(repo, capsys, "--as", "w1", "agent", "register", "--id", "w1", "--role", "coding")
    flow = WorkflowEngine(repo / ".agentplane")
    task = str(flow.create_task("Over the wire", "d")["task_id"])
    flow.assign_task(task, "w1", assigned_by="human")
    runtime = build_daemon(port=0, config_path=config, interval_s=60.0)
    add_project(repo, project_id="demo", name="Demo", config_path=config)
    ensure_bearer_token(config, port=runtime.port)
    runtime.server.start_background()
    try:
        over = ["--no-fallback", "--as", "w1"]
        assert task in _run(repo, capsys, *over, "task", "board")
        assert "w1 coding" in _run(repo, capsys, *over, "agent", "list")
        assert task in _run(repo, capsys, *over, "sync")
    finally:
        runtime.stop()
