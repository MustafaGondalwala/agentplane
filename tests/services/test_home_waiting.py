"""Home lists everything that waits for someone (1.0.1 item 5)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from agentplane.services import bus
from agentplane.services.home import home_overview
from agentplane.services.talk import Talk
from agentplane.services.workflow import WorkflowEngine
from agentplane.storage.db import write_connection
from agentplane.storage.repositories import agents as agents_repo
from agentplane.storage.repositories import workflow as workflow_repo
from tests.task_text import FOR_YOU

_START = datetime(2026, 12, 14, 10, 0, tzinfo=UTC)
_LATER = _START + timedelta(days=1)


class _Sink:
    def __getattr__(self, name: str) -> object:
        return lambda *args, **kwargs: None


class _Down:
    def state(self, agent_id: str) -> dict[str, object]:
        return {"health": "down", "down_since": _START.isoformat()}


class _BossUp(_Down):
    def state(self, agent_id: str) -> dict[str, object]:
        if agent_id == "boss":
            return {"health": "up", "down_since": None}
        return super().state(agent_id)


def _agent(state: Path, agent_id: str, tier: str = "worker") -> None:
    with write_connection(state) as conn:
        agents_repo.upsert_agent(
            conn,
            agent_id=agent_id,
            role="coding",
            tier=tier,
            parent_agent=None,
            runtime="cli",
            session_ref=None,
            status="idle",
            owned_paths=[],
            metadata={},
            now=_START.isoformat(),
        )


def _attention(state: Path, *, listeners: Any = None) -> list[dict[str, Any]]:
    home = home_overview(
        [("demo", "Demo", state)],
        listener_health_for=lambda _state: listeners,
        background_jobs=None,
        clock=lambda: _LATER,
    )
    return list(home["attention"])


def test_expired_questions_stuck_tasks_and_deaf_chats_are_listed(tmp_path: Path) -> None:
    _agent(tmp_path, "worker-1")
    _agent(tmp_path, "worker-2")
    now = [_START]
    talk = Talk(tmp_path, knowledge=_Sink(), clock=lambda: now[0])  # type: ignore[arg-type]
    expired = talk.ask("worker-1", "worker-2", "which file?")["thread_id"]
    mine = talk.ask("human", "worker-2", "any news?")["thread_id"]
    now[0] = _LATER
    talk.sweep_overdue()
    now[0] = _START
    talk.ask("worker-2", "worker-1", "are you there?")
    engine = WorkflowEngine(tmp_path)
    free = engine.create_task("Free", "nobody has it", for_you=FOR_YOU)["task_id"]
    stuck = engine.create_task("Stuck", "cannot go on", for_you=FOR_YOU)["task_id"]
    with write_connection(tmp_path) as conn:
        workflow_repo.set_task_state(conn, stuck, "blocked", now=_START.isoformat())
        bus.publish(
            conn,
            channel="alert",
            from_agent="worker-1",
            to_agent="all",
            kind="task.blocked",
            summary="blocked",
            now=_START.isoformat(),
            task_id=stuck,
            payload={"reason": "the schema is missing"},
        )

    items = {item["id"]: item for item in _attention(tmp_path, listeners=_Down())}

    assert items[expired]["title"].startswith(
        "Expired ask from worker-1 to worker-2, and no master can be reached. You: answer it"
    )
    assert items[mine]["title"].startswith("Your ask to worker-2 expired. You: extend or close")
    assert items[expired]["link"] == f"/p/demo/talk/{expired}"
    assert items[f"task:demo:{free}"]["title"] == (
        "Task without an owner: Free. "
        "No master can be reached. You: start a master to give it to someone"
    )
    blocked = items[f"task:demo:{stuck}"]["title"]
    assert "(the schema is missing)" in blocked
    assert "You: start a master to unblock it" in blocked
    deaf = items["deaf:demo:worker-1"]["title"]
    assert "You: run agentplane --as worker-1 listen in that chat, or start a master" in deaf


def test_with_a_master_there_a_free_task_does_not_wait_for_you(tmp_path: Path) -> None:
    _agent(tmp_path, "boss", "master")
    WorkflowEngine(tmp_path).create_task("Free", "nobody has it", for_you=FOR_YOU)

    assert _attention(tmp_path, listeners=_BossUp()) == []


def test_nothing_waits_on_a_quiet_project(tmp_path: Path) -> None:
    _agent(tmp_path, "worker-1")

    assert _attention(tmp_path, listeners=_Down()) == []
