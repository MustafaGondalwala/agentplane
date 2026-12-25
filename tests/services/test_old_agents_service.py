"""Old agents are hidden from lists, and a master or the human can remove them."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from agentplane.services import home, monitor, roster
from agentplane.services.clock import iso
from agentplane.services.roles import grant_tier, register_agent
from agentplane.services.talk import Talk
from agentplane.services.tickets import TicketDesk
from agentplane.services.workflow import WorkflowEngine
from agentplane.storage.db import read_connection, write_connection
from agentplane.storage.repositories import agents, events, sessions, settings
from tests.task_text import FOR_YOU

NOW = datetime(2026, 12, 20, 10, 0, tzinfo=UTC)
LONG_AGO = NOW - timedelta(days=8)


class _Listeners:
    def __init__(self, *up: str) -> None:
        self.up = set(up)

    def state(self, agent_id: str) -> Mapping[str, Any]:
        return {"health": "up" if agent_id in self.up else "down", "down_since": None}


class _NoKnowledge:
    def note_changed(self, conn: object, **kwargs: Any) -> None:
        return None

    def propose(self, conn: object, **kwargs: Any) -> None:
        return None

    def accept_report(self, conn: object, **kwargs: Any) -> None:
        return None


def _talk(state: Path) -> Talk:
    return Talk(state, knowledge=_NoKnowledge(), clock=_long_ago)


def _now() -> datetime:
    return NOW


def _long_ago() -> datetime:
    return LONG_AGO


def _register(state: Path, agent_id: str, *, seen: datetime = LONG_AGO) -> None:
    with write_connection(state) as conn:
        register_agent(
            conn,
            agent_id=agent_id,
            role="coding",
            tier=None,
            parent_agent=None,
            runtime="cli",
            session_ref=None,
            status="idle",
            owned_paths=[],
            metadata={},
            human_via=None,
            now=iso(seen),
        )


def _master(state: Path, agent_id: str, *, seen: datetime = NOW) -> None:
    _register(state, agent_id, seen=seen)
    with write_connection(state) as conn:
        grant_tier(conn, agent_id, "master", human_via="terminal", now=iso(seen))


def _rows(state: Path, *up: str) -> dict[str, dict[str, Any]]:
    status = monitor.status(state_dir=state, clock=_now, listener_health=_Listeners(*up))
    return {row["agent_id"]: row for row in status["agents"]}


def _remove(state: Path, agent_id: str, actor: str = "boss", *, human: bool = False) -> Any:
    return roster.remove_agent(
        state, agent_id, actor=actor, human_via="dashboard" if human else None, clock=_now
    )


def _known(state: Path, agent_id: str) -> bool:
    with read_connection(state) as conn:
        return agents.get_agent(conn, agent_id) is not None


@pytest.fixture
def state(tmp_path: Path) -> Path:
    with write_connection(tmp_path):
        pass
    return tmp_path


def test_an_agent_is_hidden_from_seven_days_on(state: Path) -> None:
    _register(state, "week", seen=NOW - timedelta(days=7))
    _register(state, "nearly", seen=NOW - timedelta(days=7) + timedelta(seconds=1))

    rows = _rows(state)

    assert rows["week"]["hidden"] is True
    assert rows["nearly"]["hidden"] is False


def test_a_listening_agent_is_not_hidden(state: Path) -> None:
    _register(state, "waiting")

    assert _rows(state, "waiting")["waiting"]["hidden"] is False


def _task(state: Path, agent: str) -> str:
    flow = WorkflowEngine(state, clock=_long_ago)
    task = str(flow.create_task("T", "d", for_you=FOR_YOU)["task_id"])
    flow.assign_task(task, agent, assigned_by="human")
    return task


def _review(state: Path, agent: str) -> str:
    _register(state, "doer", seen=NOW)
    flow = WorkflowEngine(state, clock=_long_ago)
    task = str(flow.create_task("T", "d", for_you=FOR_YOU)["task_id"])
    flow.assign_task(task, "doer", reviewer=agent, assigned_by="human")
    return task


def _ticket(state: Path, agent: str) -> str:
    desk = TicketDesk(state, knowledge=_NoKnowledge(), clock=_long_ago)
    ticket_id = str(
        desk.report("human", "broken", severity="minor", evidence=["a.py"])["ticket_id"]
    )
    desk.triage(ticket_id, "human", root_cause="r", acceptance=["a"], owner=agent)
    return ticket_id


def _ask(state: Path, agent: str) -> str:
    _register(state, "asker", seen=NOW)
    return str(_talk(state).ask("asker", agent, "there?")["thread_id"])


def _qa_setting(state: Path, agent: str) -> str:
    with write_connection(state) as conn:
        settings.set_setting(conn, "qa_agent", agent, now=iso(NOW))
    return "setting qa_agent"


@pytest.mark.parametrize("hold", [_task, _review, _ticket, _ask, _qa_setting])
def test_open_work_keeps_an_agent_listed_and_registered(state: Path, hold: Any) -> None:
    _master(state, "boss")
    _register(state, "gone")
    item = hold(state, "gone")

    assert _rows(state)["gone"]["hidden"] is False
    with pytest.raises(ValueError, match=item):
        _remove(state, "gone")
    assert roster.remove_old_agents(state, actor="boss", human_via=None, clock=_now) == {
        "removed": [],
        "kept": [],
    }
    assert _known(state, "gone")


def test_removal_forgets_the_agent_and_keeps_its_history(state: Path) -> None:
    _master(state, "boss")
    _register(state, "gone")
    task = _task(state, "gone")
    WorkflowEngine(state, clock=_long_ago).cancel_task(task, "no")
    with write_connection(state) as conn:
        sessions.bind_session(conn, "s1", "gone", runtime="cli", now=iso(LONG_AGO))
        before = [row["seq"] for row in events.list_after_seq(conn, from_seq=0)]

    assert _remove(state, "gone") == {"removed": ["gone"]}

    assert "gone" not in _rows(state)
    assert WorkflowEngine(state).get_task(task)["assignee"] == "gone"
    with read_connection(state) as conn:
        assert sessions.resolve_session(conn, "s1") is None
        after = events.list_after_seq(conn, from_seq=0)
    assert [row["seq"] for row in after][: len(before)] == before
    removed = after[-1]
    assert (removed["kind"], removed["from_agent"]) == ("agent.removed", "boss")
    assert removed["payload"]["agents"][0]["agent_id"] == "gone"
    _register(state, "gone", seen=NOW)
    assert _rows(state)["gone"]["hidden"] is False


def test_an_answered_thread_does_not_hold_an_agent(state: Path) -> None:
    _master(state, "boss")
    _register(state, "gone")
    thread = _ask(state, "gone")
    _talk(state).reply(thread, "gone", status="answered", body="yes")

    assert _remove(state, "gone") == {"removed": ["gone"]}


@pytest.mark.parametrize("actor", ["", "human", "helper", "nobody"])
def test_only_a_master_or_the_human_removes(state: Path, actor: str) -> None:
    _register(state, "helper", seen=NOW)
    _register(state, "gone")

    with pytest.raises(PermissionError):
        _remove(state, "gone", actor)
    with pytest.raises(PermissionError):
        roster.remove_old_agents(state, actor=actor, human_via=None, clock=_now)

    assert _known(state, "gone")


def test_a_recent_or_unknown_agent_is_refused(state: Path) -> None:
    _master(state, "boss")
    _register(state, "here", seen=NOW)

    with pytest.raises(ValueError, match="last 7 days"):
        _remove(state, "here")
    with pytest.raises(KeyError):
        _remove(state, "nobody")


def test_only_the_human_removes_a_master_or_a_quarantined_agent(state: Path) -> None:
    _master(state, "boss")
    _master(state, "old-boss", seen=LONG_AGO)
    _register(state, "held")
    _register(state, "gone")
    with write_connection(state) as conn:
        agents.set_status_and_metadata(
            conn, "held", status="quarantined", metadata_json="{}", now=iso(LONG_AGO)
        )

    for agent_id in ("old-boss", "held"):
        with pytest.raises(PermissionError, match="only the human"):
            _remove(state, agent_id)
    result = roster.remove_old_agents(state, actor="boss", human_via=None, clock=_now)

    assert result["removed"] == ["gone"]
    assert [item["agent_id"] for item in result["kept"]] == ["held", "old-boss"]
    assert _remove(state, "held", "", human=True) == {"removed": ["held"]}
    everyone = roster.remove_old_agents(state, actor="", human_via="dashboard", clock=_now)
    assert everyone == {"removed": ["old-boss"], "kept": []}


def test_the_status_text_hides_old_agents_until_asked(state: Path) -> None:
    _register(state, "gone-agent")
    _register(state, "here-agent", seen=NOW)
    status = monitor.status(state_dir=state, clock=_now)

    short = monitor.format_status(status)
    full = monitor.format_status(status, show_all=True)

    assert "gone-agent" not in short and "here-agent" in short
    assert "1 hidden" in short and "status --all" in short
    assert "gone-agent" in full and "hidden" not in full


def test_home_counts_leave_old_agents_out(state: Path) -> None:
    _register(state, "gone")
    _register(state, "here", seen=NOW)

    row = home.project_overview(
        "p", "P", state, listener_health=_Listeners(), background_jobs=None, clock=_now
    )

    assert (row["agents_total"], row["listeners_total"], row["agents_hidden"]) == (1, 1, 1)
