"""Monitor service: recording, sweep, stuck rules, tkt_11df7bb9a9 deaf fix, and ADR-0004 status."""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from agentplane.services import bus, monitor, talk, workflow
from agentplane.storage.db import write_connection
from agentplane.storage.repositories import agents, events, sessions, settings
from agentplane.storage.repositories import monitor as monitor_repo
from tests.task_text import FOR_YOU

START = datetime(2026, 12, 6, 10, 0, tzinfo=UTC)


class Clock:
    """Deterministic clock for monitor tests."""

    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> datetime:
        return self.now

    def advance(self, minutes: float) -> None:
        self.now = self.now + timedelta(minutes=minutes)


class StubListenerHealth:
    """Configurable listener health stub returning ``health`` and ``down_since``."""

    def __init__(self, states: dict[str, dict[str, Any]] | None = None) -> None:
        self.states = states or {}

    def state(self, agent_id: str) -> Mapping[str, Any]:
        return self.states.get(agent_id, {"health": "up", "down_since": None})


class StubBackgroundJobs:
    """Configurable background-jobs stub for ``bg_crashed`` and ``heavy_job``."""

    def __init__(
        self,
        *,
        crashed: dict[str, list[str]] | None = None,
        local_ml: set[str] | None = None,
    ) -> None:
        self._crashed = crashed or {}
        self._local_ml = local_ml or set()

    def crashed_jobs(self) -> Mapping[str, Sequence[str]]:
        return self._crashed

    def local_ml_agents(self) -> set[str]:
        return set(self._local_ml)


EVENT_MAP = {
    "claude": {
        "SessionStart": "session_start",
        "UserPromptSubmit": "prompt",
        "PreToolUse": "pre_tool",
        "PostToolUse": "post_tool",
        "PostToolUseFailure": "tool_fail",
        "Stop": "stop",
        "Notification": "notification",
        "SessionEnd": "session_end",
    }
}


class _NullKnowledge:
    def note_changed(self, conn: object, **kwargs: Any) -> None:
        return None

    def propose(self, conn: object, **kwargs: Any) -> None:
        return None

    def accept_report(self, conn: object, **kwargs: Any) -> None:
        return None


def _setup(state: Path) -> None:
    with write_connection(state) as conn:
        settings.set_setting(conn, "master_address", "master", now=START.isoformat())
        settings.set_setting(conn, "stuck_deaf_minutes", "10", now=START.isoformat())
        settings.set_setting(conn, "stuck_silent_minutes", "10", now=START.isoformat())
        settings.set_setting(conn, "stuck_tool_minutes", "5", now=START.isoformat())
        settings.set_setting(conn, "stuck_waiting_minutes", "5", now=START.isoformat())
        settings.set_setting(conn, "stuck_stale_minutes", "30", now=START.isoformat())
        agents.upsert_agent(
            conn,
            agent_id="master",
            role="coordination",
            tier="master",
            parent_agent=None,
            runtime="claude",
            session_ref=None,
            status="idle",
            owned_paths=[],
            metadata={},
            now=START.isoformat(),
        )
        agents.upsert_agent(
            conn,
            agent_id="ap-core",
            role="coding",
            tier="lead",
            parent_agent="master",
            runtime="claude",
            session_ref=None,
            status="idle",
            owned_paths=["src/"],
            metadata={},
            now=START.isoformat(),
        )
        sessions.bind_session(conn, "sess-1", "ap-core", runtime="claude", now=START.isoformat())


def test_record_hook_writes_allow_listed_fields_only(tmp_path: Path) -> None:
    clock = Clock()
    ok = monitor.record_hook(
        "claude",
        "PreToolUse",
        {
            "session_id": "sess-1",
            "tool_name": "Bash",
            "tool_use_id": "tu_1",
            "tool_input": {"command": "secret"},
            "prompt": "secret prompt",
        },
        state_dir=tmp_path,
        event_map=EVENT_MAP,
        clock=clock,
    )
    assert ok is True
    assert (
        monitor.record_hook(
            "claude", "UnknownEvent", {}, state_dir=tmp_path, event_map=EVENT_MAP, clock=clock
        )
        is False
    )
    raw = (monitor.activity_dir(tmp_path) / f"{START:%Y%m%d}.jsonl").read_text(encoding="utf-8")
    assert "secret" not in raw
    assert '"tool": "Bash"' in raw


def test_sweep_collects_activity_and_detects_silent_and_long_tool(tmp_path: Path) -> None:
    _setup(tmp_path)
    clock = Clock()
    monitor.record(
        "pre_tool", state_dir=tmp_path, sid="sess-1", tool="pytest", runtime="claude", clock=clock
    )
    res1 = monitor.sweep(
        state_dir=tmp_path,
        clock=clock,
        listener_health=StubListenerHealth(),
        token_counter=lambda conn: 42,
    )
    assert res1["applied"] == 1
    assert res1["tokens"] == 42
    assert res1["opened"] == []

    clock.advance(6)
    res2 = monitor.sweep(state_dir=tmp_path, clock=clock, listener_health=StubListenerHealth())
    assert "ap-core:long_tool" in res2["opened"]

    clock.advance(1)
    monitor.record(
        "post_tool", state_dir=tmp_path, sid="sess-1", tool="pytest", runtime="claude", clock=clock
    )
    res3 = monitor.sweep(state_dir=tmp_path, clock=clock, listener_health=StubListenerHealth())
    assert "ap-core:long_tool" in res3["cleared"]

    clock.advance(11)
    res4 = monitor.sweep(state_dir=tmp_path, clock=clock, listener_health=StubListenerHealth())
    assert "ap-core:silent" in res4["opened"]


def test_deaf_short_restart_gap_does_not_alert(tmp_path: Path) -> None:
    """tkt_11df7bb9a9: short listener restart gap must not fire deaf even with old inbox."""
    _setup(tmp_path)
    clock = Clock()
    t = talk.Talk(tmp_path, knowledge=_NullKnowledge(), clock=clock)
    t.ask("master", "ap-core", "please check PR #27")

    # 20 minutes later the inbox item is old, but listener only went down 1 minute ago.
    clock.advance(20)
    down_since = (clock() - timedelta(minutes=1)).isoformat()
    lh = StubListenerHealth({"ap-core": {"health": "down", "down_since": down_since}})
    res = monitor.sweep(state_dir=tmp_path, clock=clock, listener_health=lh)
    assert "ap-core:deaf" not in res["opened"]


def test_deaf_real_outage_alerts_once_and_rearms_only_when_listener_up(tmp_path: Path) -> None:
    """tkt_11df7bb9a9: deaf fires once per episode and re-arms only after listener comes back up."""
    _setup(tmp_path)
    clock = Clock()
    t = talk.Talk(tmp_path, knowledge=_NullKnowledge(), clock=clock)
    th = t.ask("master", "ap-core", "please check PR #27")

    down_since = clock().isoformat()
    clock.advance(12)
    lh = StubListenerHealth({"ap-core": {"health": "down", "down_since": down_since}})

    res1 = monitor.sweep(state_dir=tmp_path, clock=clock, listener_health=lh)
    assert res1["opened"] == ["ap-core:deaf"]

    # Subsequent sweep during same outage does not re-open.
    clock.advance(5)
    res2 = monitor.sweep(state_dir=tmp_path, clock=clock, listener_health=lh)
    assert res2["opened"] == []

    # Even if the inbox item is answered while listener is still down, episode stays open.
    t.reply(th["thread_id"], "ap-core", status="answered", body="done")
    res3 = monitor.sweep(state_dir=tmp_path, clock=clock, listener_health=lh)
    assert "ap-core:deaf" not in res3["cleared"]

    # Once listener comes back up, the alert clears and re-arms.
    res4 = monitor.sweep(
        state_dir=tmp_path,
        clock=clock,
        listener_health=StubListenerHealth({"ap-core": {"health": "up", "down_since": None}}),
    )
    assert "ap-core:deaf" in res4["cleared"]


def test_deaf_never_alerts_agent_about_itself(tmp_path: Path) -> None:
    """tkt_11df7bb9a9: never fire deaf for the master agent itself."""
    _setup(tmp_path)
    clock = Clock()
    t = talk.Talk(tmp_path, knowledge=_NullKnowledge(), clock=clock)
    t.ask("ap-core", "master", "question for master")

    down_since = clock().isoformat()
    clock.advance(15)
    lh = StubListenerHealth({"master": {"health": "down", "down_since": down_since}})
    res = monitor.sweep(state_dir=tmp_path, clock=clock, listener_health=lh)
    assert "master:deaf" not in res["opened"]


def test_bg_crashed_host_and_adr0004_status_view(tmp_path: Path) -> None:
    _setup(tmp_path)
    clock = Clock()
    monitor.record("prompt", state_dir=tmp_path, sid="sess-1", runtime="claude", clock=clock)
    bg = StubBackgroundJobs(crashed={"ap-core": ["job_1: crashed"]}, local_ml={"ap-core"})
    res = monitor.sweep(
        state_dir=tmp_path,
        clock=clock,
        listener_health=StubListenerHealth(),
        background_jobs=bg,
        health_fn=lambda: {"safe_for_local_ml": False},
    )
    assert "ap-core:bg_crashed" in res["opened"]
    assert "host:host" in res["opened"]

    st = monitor.status(
        state_dir=tmp_path,
        clock=clock,
        listener_health=StubListenerHealth(),
        background_jobs=bg,
    )
    core_row = next(a for a in st["agents"] if a["agent_id"] == "ap-core")
    assert core_row["declared_status"] == "idle"
    assert core_row["observed_activity"] == "active"
    assert core_row["heavy_job"] is True
    assert "bg_crashed" in core_row["alerts"]
    rendered = monitor.format_status(st)
    assert "[heavy]" in rendered

    with write_connection(tmp_path) as conn:
        assert len(monitor.inbox_items(conn, "master")) == 1
        assert monitor.inbox_items(conn, "ap-core") == []


def _stale_alerts(tmp_path: Path, clock: Clock) -> list[Any]:
    down = StubListenerHealth({"ap-core": {"health": "down", "down_since": START.isoformat()}})
    res = monitor.sweep(state_dir=tmp_path, clock=clock, listener_health=down)
    return [a for a in res["opened"] if "stale" in str(a)]


def test_idle_agent_with_no_open_work_is_not_flagged_stale(tmp_path: Path) -> None:
    _setup(tmp_path)
    clock = Clock()
    clock.advance(120)
    assert _stale_alerts(tmp_path, clock) == []


def test_idle_agent_with_open_task_is_flagged_stale(tmp_path: Path) -> None:
    _setup(tmp_path)
    wf = workflow.WorkflowEngine(tmp_path, clock=Clock(), knowledge=_NullKnowledge())
    task = wf.create_task("Open", "Open", for_you=FOR_YOU)
    wf.assign_task(task["task_id"], "ap-core", assigned_by="human")
    clock = Clock()
    clock.advance(120)
    assert _stale_alerts(tmp_path, clock) != []


def test_listening_agent_without_hook_events_shows_listening_not_offline(tmp_path: Path) -> None:
    _setup(tmp_path)
    clock = Clock()
    up = StubListenerHealth({"ap-core": {"health": "up"}})
    st_up = monitor.status(state_dir=tmp_path, clock=clock, listener_health=up)
    row_up = next(a for a in st_up["agents"] if a["agent_id"] == "ap-core")
    assert row_up["observed_activity"] == "listening"

    down = StubListenerHealth({"ap-core": {"health": "down"}})
    clock.advance(15)
    st_down = monitor.status(state_dir=tmp_path, clock=clock, listener_health=down)
    row_down = next(a for a in st_down["agents"] if a["agent_id"] == "ap-core")
    assert row_down["observed_activity"] == "offline"


def test_listening_agent_without_hook_events_is_listening_not_offline(tmp_path: Path) -> None:
    _setup(tmp_path)
    up = StubListenerHealth({"ap-core": {"health": "up"}})
    st_up = monitor.status(state_dir=tmp_path, clock=Clock(), listener_health=up)
    row_up = next(a for a in st_up["agents"] if a["agent_id"] == "ap-core")
    assert row_up["observed_activity"] == "listening"

    down = StubListenerHealth({"ap-core": {"health": "down", "down_since": START.isoformat()}})
    later = Clock()
    later.advance(15)
    st_down = monitor.status(state_dir=tmp_path, clock=later, listener_health=down)
    row_down = next(a for a in st_down["agents"] if a["agent_id"] == "ap-core")
    assert row_down["observed_activity"] == "offline"


def _row(state: Path, clock: Clock, lh: StubListenerHealth) -> dict[str, Any]:
    rows = monitor.status(state_dir=state, clock=clock, listener_health=lh)["agents"]
    return next(row for row in rows if row["agent_id"] == "ap-core")


@pytest.mark.parametrize(("ended", "shown"), [(3, "up"), (15, "down")])
def test_a_listener_that_just_ended_still_counts(tmp_path: Path, ended: int, shown: str) -> None:
    _setup(tmp_path)
    clock = Clock()
    clock.advance(30)
    since = (clock() - timedelta(minutes=ended)).isoformat()
    lh = StubListenerHealth({"ap-core": {"health": "down", "down_since": since}})

    assert _row(tmp_path, clock, lh)["listener"] == shown


def _ran_a_command(state: Path, at: datetime) -> None:
    with write_connection(state) as conn:
        conn.execute(
            "UPDATE agents SET last_seen = ? WHERE agent_id = 'ap-core'", (at.isoformat(),)
        )


@pytest.mark.parametrize("with_hooks", [False, True])
def test_an_agent_that_just_ran_a_command_is_not_offline_stale_or_deaf(
    tmp_path: Path, with_hooks: bool
) -> None:
    _setup(tmp_path)
    clock = Clock()
    talk.Talk(tmp_path, knowledge=_NullKnowledge(), clock=clock).ask("master", "ap-core", "look")
    with write_connection(tmp_path) as conn:
        if with_hooks:
            _hook_event(conn, clock())
    clock.advance(60)
    _ran_a_command(tmp_path, clock() - timedelta(minutes=1))
    lh = StubListenerHealth({"ap-core": {"health": "down", "down_since": START.isoformat()}})

    result = monitor.sweep(
        state_dir=tmp_path, clock=clock, listener_health=lh, background_jobs=StubBackgroundJobs()
    )
    row = _row(tmp_path, clock, lh)

    assert not [name for name in result["opened"] if name.startswith("ap-core:")]
    assert row["observed_activity"] == "quiet"
    assert row["listener"] == "down"


def _hook_event(conn: sqlite3.Connection, at: datetime) -> None:
    ts = at.isoformat()
    monitor_repo.upsert_presence(
        conn,
        agent_id="ap-core",
        session_id=None,
        runtime="claude",
        state="idle",
        state_since=ts,
        last_event="stop",
        last_event_at=ts,
        last_tool=None,
        tool_started_at=None,
        last_mcp_at=None,
        updated_at=ts,
    )


def test_a_session_that_ended_after_the_last_command_stays_offline(tmp_path: Path) -> None:
    _setup(tmp_path)
    clock = Clock()
    clock.advance(30)
    _ran_a_command(tmp_path, clock() - timedelta(minutes=5))
    with write_connection(tmp_path) as conn:
        _hook_event(conn, clock() - timedelta(minutes=2))
        conn.execute("UPDATE presence SET state = 'offline' WHERE agent_id = 'ap-core'")
    down = StubListenerHealth({"ap-core": {"health": "down"}})

    assert _row(tmp_path, clock, down)["observed_activity"] == "offline"


def _quiet_agents(state: Path, clock: Clock, *names: str) -> StubListenerHealth:
    """Agents with work waiting and a dead listener, an hour after their last command."""
    _setup(state)
    with write_connection(state) as conn:
        for name in names:
            agents.upsert_agent(
                conn,
                agent_id=name,
                role="coding",
                tier="worker",
                parent_agent=None,
                runtime="claude",
                session_ref=None,
                status="idle",
                owned_paths=[],
                metadata={},
                now=START.isoformat(),
            )
    for name in names:
        talk.Talk(state, knowledge=_NullKnowledge(), clock=clock).ask(
            "master", name, "do it", kind="order"
        )
    clock.advance(60)
    down = {"health": "down", "down_since": START.isoformat()}
    return StubListenerHealth({name: down for name in names})


def _master_wakes(state: Path) -> list[tuple[str, str]]:
    with write_connection(state) as conn:
        _, rows = events.poll_events(
            conn,
            from_seq=0,
            addresses=["master"],
            exclude_sender="master",
            channels=["alert"],
            task_id=None,
            limit=100,
        )
    return [(row["kind"], row["summary"]) for row in rows if bus.is_wake_event(row)]


def _sweep(state: Path, clock: Clock, lh: StubListenerHealth) -> None:
    monitor.sweep(
        state_dir=state, clock=clock, listener_health=lh, background_jobs=StubBackgroundJobs()
    )


def test_quiet_agents_that_block_nobody_reach_the_master_as_one_summary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = Clock()
    lh = _quiet_agents(tmp_path, clock, "dev-1", "dev-2")
    monkeypatch.setattr(monitor, "_blocks_someone", lambda _conn, _agent: False)

    _sweep(tmp_path, clock, lh)

    [(kind, summary)] = _master_wakes(tmp_path)
    assert kind == "agent.stuck.summary"
    assert "dev-1 (deaf)" in summary and "dev-2 (deaf)" in summary

    clock.advance(5)
    _sweep(tmp_path, clock, lh)

    assert len(_master_wakes(tmp_path)) == 1


def test_a_quiet_agent_that_blocks_someone_wakes_the_master_at_once(tmp_path: Path) -> None:
    clock = Clock()
    lh = _quiet_agents(tmp_path, clock, "dev-1")
    with write_connection(tmp_path) as conn:
        settings.set_setting(conn, "stuck_deaf_minutes", "2", now=START.isoformat())

    _sweep(tmp_path, clock, lh)

    assert [kind for kind, _ in _master_wakes(tmp_path)] == ["agent.stuck.deaf"]
    assert "listener down >= 10m" in _master_wakes(tmp_path)[0][1]


def test_each_status_row_has_the_one_status(tmp_path: Path) -> None:
    clock = Clock()
    lh = _quiet_agents(tmp_path, clock, "dev-1")

    rows = monitor.status(state_dir=tmp_path, clock=clock, listener_health=lh)["agents"]
    found = {row["agent_id"]: row["agent_status"] for row in rows}

    assert found["dev-1"] == "not reachable"


def test_a_gone_agent_that_blocks_nobody_raises_no_alarm(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = Clock()
    lh = _quiet_agents(tmp_path, clock, "dev-1")
    monkeypatch.setattr(monitor, "_blocks_someone", lambda _conn, _agent: False)
    clock.advance(25 * 60)

    _sweep(tmp_path, clock, lh)

    assert _master_wakes(tmp_path) == []


def test_an_alarm_that_starts_to_block_someone_wakes_the_master_once(tmp_path: Path) -> None:
    clock = Clock()
    lh = _quiet_agents(tmp_path, clock, "dev-1")
    blocks = {"now": False}
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(monitor, "_blocks_someone", lambda _conn, _agent: blocks["now"])
        patch.setattr(monitor, "_unheard", lambda *_args, **_kwargs: 1)
        _sweep(tmp_path, clock, lh)
        assert [kind for kind, _ in _master_wakes(tmp_path)] == ["agent.stuck.summary"]

        blocks["now"] = True
        clock.advance(1)
        _sweep(tmp_path, clock, lh)
        clock.advance(1)
        _sweep(tmp_path, clock, lh)

    assert [kind for kind, _ in _master_wakes(tmp_path)] == [
        "agent.stuck.summary",
        "agent.stuck.deaf",
    ]
