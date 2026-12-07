"""Tests for the deterministic DaemonScheduler loop (scheduler/loop.py)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from agentplane.cli.project import add_project
from agentplane.scheduler.loop import DaemonScheduler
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
