"""Handovers agentplane writes itself: after a task and at the end of a session."""

from __future__ import annotations

import sqlite3
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest

from agentplane.services import signoff
from agentplane.services.checkpoints import list_checkpoints, write_checkpoint
from agentplane.services.workflow import WorkflowEngine
from agentplane.storage.db import write_connection
from agentplane.storage.repositories import agents, talk
from tests.task_text import FOR_YOU

_NOW = datetime(2026, 12, 14, 9, 0, tzinfo=UTC)


def _clock() -> datetime:
    return _NOW


def _board(repo: Path) -> Path:
    """Two tasks assigned to ada: one in the cards module, one in none."""
    state = repo / ".agentplane"
    with write_connection(state) as conn:
        for agent, tier in (("boss", "master"), ("ada", "worker")):
            agents.upsert_agent(
                conn,
                agent_id=agent,
                role="coding",
                tier=tier,
                parent_agent=None,
                runtime="claude",
                session_ref=None,
                status="idle",
                owned_paths=[],
                metadata={},
                now=_NOW.isoformat(),
            )
    engine = WorkflowEngine(state, clock=_clock)
    for title, module in (("first", "cards"), ("second", None)):
        task = engine.create_task(title, "d", module=module, for_you=FOR_YOU)
        engine.assign_task(task["task_id"], "ada", assigned_by="boss")
    return state


def _task_id(state: Path, title: str) -> str:
    return next(
        str(task["task_id"])
        for task in WorkflowEngine(state).list_tasks()
        if task["title"] == title
    )


def _text(repo: Path) -> str:
    folder = repo / ".agentplane" / "knowledge" / "checkpoints"
    return "".join(p.read_text(encoding="utf-8") for p in sorted(folder.rglob("*.md")))


def test_after_a_task_the_work_and_what_is_open_are_written(tmp_path: Path) -> None:
    state = _board(tmp_path)

    written = signoff.after_task(
        state,
        "ada",
        _task_id(state, "first"),
        done="Parser done\n## Decisions\nnot a heading",
        tests="12 passed",
        open_items=["Wire the CLI"],
        files=["src/a.py"],
        clock=_clock,
    )

    assert written is not None
    assert written.module == "cards"
    assert written.summary.endswith(": Parser done ## Decisions not a heading")
    assert written.next[0] == "Wire the CLI"
    assert any(item.endswith("[planning] second") for item in written.next)
    assert "- tests: 12 passed" in _text(tmp_path)
    assert "`src/a.py`" in _text(tmp_path)


def test_a_session_end_writes_open_work_once(tmp_path: Path) -> None:
    state = _board(tmp_path)
    with write_connection(state) as conn:
        talk.insert_thread(
            conn,
            thread_id="ask_1",
            kind="ask",
            from_agent="boss",
            to_agent="ada",
            subject="Which parser?",
            options_json="[]",
            max_rounds=3,
            deadline_at=None,
            ref_id=None,
            now=_NOW.isoformat(),
        )

    first = signoff.at_session_end(state, "ada", clock=_clock)
    again = signoff.at_session_end(state, "ada", clock=_clock)

    assert first is not None
    assert first.summary.startswith("Session ended with work open: 3 item(s)")
    assert any("ask_1 [ask] Which parser?" in item for item in first.next)
    assert again is None
    assert len(list_checkpoints(tmp_path, agent="ada")) == 1


def test_nothing_open_or_no_project_writes_nothing(tmp_path: Path) -> None:
    state = _board(tmp_path / "repo")

    assert signoff.at_session_end(state, "bea") is None
    assert signoff.at_session_end(tmp_path / "other" / ".agentplane", "ada") is None
    assert signoff.after_task(tmp_path, "ada", "task_a", done="x") is None
    assert not (tmp_path / "repo" / ".agentplane" / "knowledge").exists()


def test_a_failed_write_is_logged_and_not_raised(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    state = _board(tmp_path)

    def broken(**_kwargs: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr("agentplane.services.signoff.write_checkpoint", broken)

    assert signoff.after_task(state, "ada", _task_id(state, "first"), done="x") is None
    assert signoff.at_session_end(state, "ada") is None
    assert caplog.text.count("disk full") == 2

    def locked(_path: Path) -> None:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr("agentplane.services.signoff.read_connection", locked)
    assert signoff.at_session_end(state, "ada") is None


def _git(repo: Path, *args: str) -> str:
    command = ["git", "-C", str(repo), *args]
    done = subprocess.run(command, check=True, capture_output=True, text=True)  # noqa: S603
    return done.stdout


def test_git_add_all_never_stages_a_handover_agentplane_wrote(tmp_path: Path) -> None:
    state = _board(tmp_path)
    _git(tmp_path, "init", "-q")

    signoff.after_task(state, "ada", _task_id(state, "first"), done="x")
    signoff.at_session_end(state, "ada")
    own = write_checkpoint(root=tmp_path, agent="ada", module="cards", done=["by hand"])
    _git(tmp_path, "add", "-A")

    staged = _git(tmp_path, "diff", "--cached", "--name-only").split()
    assert [name for name in staged if "checkpoints" in name] == [own.path]
    assert len(list_checkpoints(tmp_path, agent="ada")) == 3


def test_work_added_later_is_written_and_a_long_item_only_once(tmp_path: Path) -> None:
    state = _board(tmp_path)
    engine = WorkflowEngine(state, clock=_clock)
    long = engine.create_task("t" * 300, "d", for_you=FOR_YOU)
    engine.assign_task(long["task_id"], "ada", assigned_by="boss")

    assert signoff.at_session_end(state, "ada", clock=_clock) is not None
    assert signoff.at_session_end(state, "ada", clock=_clock) is None
    extra = engine.create_task("added later", "d", for_you=FOR_YOU)
    engine.assign_task(extra["task_id"], "ada", assigned_by="boss")
    for _ in range(4):
        task = engine.create_task("more", "d", for_you=FOR_YOU)
        engine.assign_task(task["task_id"], "ada", assigned_by="boss")
        assert signoff.at_session_end(state, "ada", clock=_clock) is not None
    assert signoff.at_session_end(state, "ada", clock=_clock) is None
