"""Tests for the deterministic DaemonScheduler loop (scheduler/loop.py)."""

from __future__ import annotations

import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

from agentplane.cli.project import add_project
from agentplane.scheduler.loop import DaemonScheduler
from agentplane.services import controller
from agentplane.services.talk import Talk
from agentplane.storage.db import write_connection
from agentplane.storage.repositories import agents as agents_repo

START = datetime(2026, 12, 6, 10, 0, tzinfo=UTC)


class Clock:
    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> datetime:
        return self.now

    def advance(self, minutes: float) -> None:
        self.now = self.now + timedelta(minutes=minutes)


class _NullKnowledge:
    def note_changed(self, conn: object, **kwargs: object) -> None:
        return None

    def propose(self, conn: object, **kwargs: object) -> None:
        return None

    def accept_report(self, conn: object, **kwargs: object) -> None:
        return None


def test_scheduler_tick_once_runs_sweeps_and_controller_hook(tmp_path: Path) -> None:
    cfg = tmp_path / "config.toml"
    repo = tmp_path / "demo"
    (repo / ".agentplane").mkdir(parents=True)
    clock = Clock()

    with write_connection(repo / ".agentplane") as conn:
        for aid in ("master", "ap-core"):
            agents_repo.upsert_agent(
                conn,
                agent_id=aid,
                role="coding",
                tier="master" if aid == "master" else "lead",
                parent_agent=None,
                runtime="claude",
                session_ref=None,
                status="idle",
                owned_paths=[],
                metadata={},
                now=START.isoformat(),
            )
    add_project(repo, project_id="demo", config_path=cfg)

    Talk(repo / ".agentplane", knowledge=_NullKnowledge(), clock=clock).ask(
        "master", "ap-core", "ping?", deadline_minutes=10
    )
    clock.advance(15)

    controller_calls: list[Path] = []
    sched = DaemonScheduler(
        config_path=cfg,
        interval_s=0.1,
        clock=clock,
        controller_tick=controller_calls.append,
    )
    res = sched.tick_once()
    assert "demo" in res["projects"]
    assert len(res["projects"]["demo"]["overdue"]) == 1
    assert controller_calls == [(repo / ".agentplane").resolve()]

    # Background start/stop exits cleanly
    sched.start()
    sched.stop()


def test_scheduler_reconciles_controller_with_apply(tmp_path: Path) -> None:
    cfg = tmp_path / "config.toml"
    repo = tmp_path / "demo"
    state = repo / ".agentplane"
    state.mkdir(parents=True)
    clock = Clock()
    with write_connection(state) as conn:
        agents_repo.upsert_agent(
            conn,
            agent_id="ap-core",
            role="coding",
            tier="lead",
            parent_agent=None,
            runtime="cli",
            session_ref=None,
            status="idle",
            owned_paths=[],
            metadata={"worktree": str(repo), "bound_project": "other"},
            now=START.isoformat(),
        )
    add_project(repo, project_id="demo", config_path=cfg)
    sched = DaemonScheduler(config_path=cfg, interval_s=10.0, clock=clock)
    res = sched.tick_once()
    ctrl = res["projects"]["demo"]["controller"]
    assert ctrl["items"] >= 1
    assert ctrl["dispatched"] >= 1
    st = controller.status(state, clock=clock)
    healths = {item["health"] for item in st["items"]}
    assert "wrong_worktree" in healths
    assert "wrong_project" in healths


def test_scheduler_sweeps_knowledge_evidence_after_a_commit(tmp_path: Path) -> None:
    cfg = tmp_path / "config.toml"
    repo = tmp_path / "demo"
    knowledge = repo / ".agentplane" / "knowledge"
    knowledge.mkdir(parents=True)
    with write_connection(repo / ".agentplane"):
        pass
    (knowledge / "entries.jsonl").write_text(
        '{"id":"gone-v1","status":"active","evidence":["src/gone.py"]}\n', encoding="utf-8"
    )
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    for args in (["init", "-q"], ["commit", "-q", "--allow-empty", "--no-gpg-sign", "-m", "c"]):
        subprocess.run(["git", "-C", str(repo), *identity, *args], check=True)  # noqa: S603, S607
    add_project(repo, project_id="demo", config_path=cfg)
    clock = Clock()
    hook_calls: list[Path] = []

    sched = DaemonScheduler(config_path=cfg, clock=clock, controller_tick=hook_calls.append)
    assert sched.tick_once()["projects"]["demo"]["knowledge_flagged"] == 1
    clock.advance(2)
    assert sched.tick_once()["projects"]["demo"]["knowledge_flagged"] == 0

    injected = DaemonScheduler(
        config_path=cfg, clock=clock, knowledge=_NullKnowledge(), controller_tick=hook_calls.append
    )
    assert injected.tick_once()["projects"]["demo"]["knowledge_flagged"] == 0


def test_scheduler_notifies_only_when_desktop_notify_is_wired(tmp_path: Path) -> None:
    from agentplane.services.notify import DesktopNotify

    cfg = tmp_path / "config.toml"
    repo = tmp_path / "demo"
    (repo / ".agentplane").mkdir(parents=True)
    with write_connection(repo / ".agentplane") as conn:
        agents_repo.upsert_agent(
            conn,
            agent_id="dev",
            role="coding",
            tier="lead",
            parent_agent=None,
            runtime="cli",
            session_ref=None,
            status="idle",
            owned_paths=[],
            metadata={},
            now=START.isoformat(),
        )
    add_project(repo, project_id="demo", config_path=cfg)
    sent: list[tuple[str, str]] = []
    notify = DesktopNotify(notify=lambda title, body: sent.append((title, body)))
    sched = DaemonScheduler(config_path=cfg, clock=Clock(), desktop_notify=notify)

    sched.tick_once()
    Talk(repo / ".agentplane", knowledge=_NullKnowledge(), clock=Clock()).ask(
        "dev", "human", "Please look"
    )
    sched.tick_once()

    assert sent
    quiet = DaemonScheduler(config_path=cfg, clock=Clock())
    quiet.tick_once()
    assert sent


def test_scheduler_thread_survives_an_unreadable_project(tmp_path: Path) -> None:
    import sqlite3
    import time

    from agentplane.services.notify import DesktopNotify

    cfg = tmp_path / "config.toml"
    good = tmp_path / "good"
    bad = tmp_path / "bad"
    for repo, pid in ((good, "good"), (bad, "bad")):
        (repo / ".agentplane").mkdir(parents=True)
        with write_connection(repo / ".agentplane") as conn:
            agents_repo.upsert_agent(
                conn,
                agent_id="dev",
                role="coding",
                tier="lead",
                parent_agent=None,
                runtime="cli",
                session_ref=None,
                status="idle",
                owned_paths=[],
                metadata={},
                now=START.isoformat(),
            )
        add_project(repo, project_id=pid, config_path=cfg)
    db = bad / ".agentplane" / "plane.db"
    with sqlite3.connect(db) as conn:
        conn.execute("PRAGMA user_version = 99")
        conn.commit()

    sent: list[tuple[str, str]] = []
    notify = DesktopNotify(notify=lambda title, body: sent.append((title, body)))
    sched = DaemonScheduler(config_path=cfg, interval_s=0.1, clock=Clock(), desktop_notify=notify)
    sched.start()
    try:
        time.sleep(0.4)
        assert sched._thread is not None and sched._thread.is_alive()
        Talk(good / ".agentplane", knowledge=_NullKnowledge(), clock=Clock()).ask(
            "dev", "human", "Please look"
        )
        time.sleep(0.4)
        assert sched._thread is not None and sched._thread.is_alive()
        assert sent
    finally:
        sched.stop()
