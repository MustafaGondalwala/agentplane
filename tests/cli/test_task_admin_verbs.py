"""Master and human admin verbs: reassign, cancel, block and unblock a task.

Each verb runs in process and through the daemon. Only a master or the human may use
them; a worker is refused and the task does not change.
"""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path
from typing import Any

import pytest
from tests.task_text import FOR_YOU

from agentplane.cli.compose import build_daemon
from agentplane.cli.main import main
from agentplane.cli.project import add_project, ensure_bearer_token
from agentplane.services.workflow import WorkflowEngine
from agentplane.storage.db import write_connection
from agentplane.storage.repositories import agents


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "repo" / ".agentplane").mkdir(parents=True)
    with write_connection(tmp_path / "repo" / ".agentplane") as conn:
        agents.upsert_agent(
            conn,
            agent_id="master",
            role="coordination",
            tier="master",
            parent_agent=None,
            runtime="cli",
            session_ref=None,
            status="idle",
            owned_paths=[],
            metadata={},
            now="2026-12-13T00:00:00+00:00",
        )
    return tmp_path / "repo"


def _task(repo: Path) -> str:
    flow = WorkflowEngine(repo / ".agentplane")
    tid = flow.create_task("Admin target", "d", for_you=FOR_YOU)["task_id"]
    flow.assign_task(tid, "dev", reviewer="rev", qa_agent="qa1", assigned_by="human")
    return tid


def _run(
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    *argv: str,
) -> tuple[int, Any]:
    cfg = str(repo.parent / "config.toml")
    rc = main(["--json", "--config", cfg, *argv], env={}, cwd=repo)
    captured = capsys.readouterr()
    stream = captured.out if rc == 0 else captured.err
    if rc == 0:
        return rc, json.loads(stream[stream.index('{"project"') :])["result"]
    return rc, stream


def _task_state(repo: Path, tid: str) -> dict[str, Any]:
    return WorkflowEngine(repo / ".agentplane").get_task(tid)


@pytest.fixture(params=[False, True], ids=["in-process", "daemon"])
def over_http(request: pytest.FixtureRequest) -> bool:
    return bool(request.param)


class _Plane:
    """Runs the CLI in process, or through a running daemon with --no-fallback."""

    def __init__(self, repo: Path, capsys: pytest.CaptureFixture[str], over_http: bool) -> None:
        self.repo = repo
        self.capsys = capsys
        self.flags: list[str] = []
        self.runtime: Any = None
        if over_http:
            cfg = repo.parent / "config.toml"
            self.runtime = build_daemon(port=0, config_path=cfg, interval_s=60.0)
            add_project(repo, project_id="demo", name="Demo", config_path=cfg)
            ensure_bearer_token(cfg, port=self.runtime.port)
            self.runtime.server.start_background()
            self.flags = ["--no-fallback"]

    def run(self, *argv: str) -> tuple[int, Any]:
        return _run(self.repo, self.capsys, *self.flags, *argv)

    def close(self) -> None:
        if self.runtime is not None:
            self.runtime.stop()


@pytest.fixture
def plane(repo: Path, capsys: pytest.CaptureFixture[str], over_http: bool) -> Any:
    p = _Plane(repo, capsys, over_http)
    try:
        yield p
    finally:
        p.close()


def test_master_changes_the_tester_and_the_board_names_the_new_one(
    repo: Path, plane: _Plane
) -> None:
    tid = _task(repo)
    rc, out = plane.run(
        "--as", "master", "task", "reassign", "--id", tid, "--qa", "qa2", "--note", "handoff"
    )
    assert rc == 0, out
    assert _task_state(repo, tid)["qa_agent"] == "qa2"


def test_master_blocks_and_unblocks_a_task(repo: Path, plane: _Plane) -> None:
    tid = _task(repo)
    before = _task_state(repo, tid)["state"]
    rc, out = plane.run("--as", "master", "task", "block", "--id", tid, "--reason", "wait")
    assert rc == 0, out
    assert _task_state(repo, tid)["state"] == "blocked"

    rc, out = plane.run("--as", "master", "task", "unblock", "--id", tid)
    assert rc == 0, out
    assert _task_state(repo, tid)["state"] == before


class _Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


def test_human_cancels_a_task(
    repo: Path, plane: _Plane, monkeypatch: pytest.MonkeyPatch, over_http: bool
) -> None:
    # Acting as the human needs an interactive terminal (ADR-0008).
    monkeypatch.setattr(sys, "stdin", _Terminal())
    tid = _task(repo)
    rc, out = plane.run("--as", "human", "task", "cancel", "--id", tid, "--reason", "not needed")
    if over_http:
        # A bearer token is never the human, so the daemon refuses the same command.
        assert rc != 0, out
        assert _task_state(repo, tid)["state"] != "cancelled"
    else:
        assert rc == 0, out
        assert _task_state(repo, tid)["state"] == "cancelled"


def test_a_worker_is_refused_and_the_task_does_not_change(repo: Path, plane: _Plane) -> None:
    tid = _task(repo)
    before = _task_state(repo, tid)
    attempts = [
        ["task", "reassign", "--id", tid, "--qa", "dev"],
        ["task", "block", "--id", tid, "--reason", "x"],
        ["task", "cancel", "--id", tid, "--reason", "x"],
    ]
    for argv in attempts:
        rc, out = plane.run("--as", "dev", *argv)
        assert rc != 0, (argv, out)
    after = _task_state(repo, tid)
    assert (after["state"], after["qa_agent"], after["assignee"]) == (
        before["state"],
        before["qa_agent"],
        before["assignee"],
    )
