"""`agentplane usage` lists the tasks with the agent rows."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from agentplane.cli.main import main
from agentplane.storage.db import write_connection
from agentplane.storage.repositories import agents, sessions
from agentplane.storage.repositories import usage as repo


def _project(tmp_path: Path, at: datetime) -> Path:
    """One task its agent is working on, with one answer of 7 output tokens."""
    state = tmp_path / "demo" / ".agentplane"
    state.mkdir(parents=True)
    start = (at - timedelta(minutes=5)).isoformat()
    with write_connection(state) as conn:
        agents.upsert_agent(
            conn,
            agent_id="w1",
            role="coding",
            tier="worker",
            parent_agent=None,
            runtime="cli",
            session_ref=None,
            status="idle",
            owned_paths=[],
            metadata={},
            now=start,
        )
        sessions.bind_session(conn, "chat-1", "w1", runtime="claude", now=start)
        repo.set_offset(conn, "chat-1", "file", 1)
        conn.execute(
            "INSERT INTO tasks (task_id, title, description, role, state, owned_paths_json, "
            "created_by, created_at, updated_at) VALUES ('t1', 'one', '', 'coding', "
            "'in_progress', '[]', 'human', ?, ?)",
            (start, start),
        )
        conn.execute(
            "INSERT INTO events (ts, channel, from_agent, to_agent, task_id, kind, summary, "
            "payload_json) VALUES (?, 'task', 'human', 'w1', 't1', 'task.assigned', '', ?)",
            (start, '{"assignee": "w1", "state": "planning"}'),
        )
        repo.upsert_answer(
            conn,
            message_id="m1",
            at=at.isoformat(),
            agent_id="w1",
            client="claude",
            model="model-a",
            counts=(1, 2, 3, 7),
        )
    return state


def test_usage_lists_the_tasks(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    state = _project(tmp_path, datetime.now(UTC))
    assert main(["usage", "--project", str(state.parent), "--json"]) == 0
    tasks = json.loads(capsys.readouterr().out)["result"]["tasks"]
    assert [(t["task_id"], t["known"], t["output"]) for t in tasks] == [("t1", True, 7)]
