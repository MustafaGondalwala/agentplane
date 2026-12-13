"""``agentplane task`` write verbs. Gate decisions have no CLI command."""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path
from typing import Any

import pytest

from agentplane.cli.main import main
from agentplane.services.workflow import WorkflowEngine
from agentplane.storage.db import write_connection
from agentplane.storage.repositories import agents, settings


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
            now="2026-12-12T00:00:00+00:00",
        )
    return tmp_path / "repo"


def _run(
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    *argv: str,
    env: dict[str, str] | None = None,
) -> tuple[int, Any]:
    cfg = str(repo.parent / "config.toml")
    rc = main(["--json", "--config", cfg, *argv], env=env or {}, cwd=repo)
    captured = capsys.readouterr()
    stream = captured.out if rc == 0 else captured.err
    if rc == 64:
        return rc, stream
    body = json.loads(stream[stream.index('{"project"') :])
    return rc, body["result"] if rc == 0 else body["error"]


def _plan_args(task_id: str) -> list[str]:
    one = json.dumps(["x"])
    return [
        "task",
        "submit-plan",
        "--id",
        task_id,
        "--summary",
        "add the module and its tests",
        "--steps-json",
        one,
        "--inputs-json",
        one,
        "--outputs-json",
        one,
        "--test-plan-json",
        one,
        "--files",
        "src/a.py",
    ]


def _planned_task(repo: Path, capsys: pytest.CaptureFixture[str]) -> tuple[str, str]:
    rc, task = _run(repo, capsys, "--as", "master", "task", "create", "--title", "T")
    assert rc == 0, task
    tid = task["task_id"]
    rc, out = _run(
        repo, capsys, "--as", "master", "task", "assign", "--id", tid, "--assignee", "dev"
    )
    assert rc == 0, out
    rc, out = _run(repo, capsys, "--as", "dev", *_plan_args(tid))
    assert rc == 0, out
    assert out["validation"]["valid"], out["validation"]
    return tid, out["gate"]["gate_id"]


def test_the_cli_cannot_decide_a_gate(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    tid, gate = _planned_task(repo, capsys)
    rc, _ = _run(repo, capsys, "task", "gate-decide", "--gate", gate, "--decision", "approved")
    assert rc == 64
    rc, task = _run(repo, capsys, "task", "show", "--id", tid)
    assert task["state"] == "plan_review"


def test_task_runs_from_create_to_final_gate(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for agent in ("rev", "qa"):
        rc, out = _run(repo, capsys, "agent", "register", "--id", agent, "--role", "coding")
        assert rc == 0, out
    # Only the human sets qa_agent, at a terminal; write the setting directly.
    with write_connection(repo / ".agentplane") as conn:
        settings.set_setting(conn, "qa_agent", "qa", now="2026-12-12T00:00:00+00:00")
    tid, gate = _planned_task(repo, capsys)
    # The human decides on the dashboard; stand in for that with the service.
    WorkflowEngine(repo / ".agentplane").decide_gate(gate, decision="approved")

    rc, out = _run(
        repo,
        capsys,
        "--as",
        "dev",
        "task",
        "submit-work",
        "--id",
        tid,
        "--summary",
        "done",
        "--files",
        "src/a.py",
        "--knowledge-json",
        json.dumps({"candidates": [], "none_reason": "nothing new was learned"}),
    )
    assert rc == 0, out
    assert out["task"]["state"] == "in_review"

    for actor, verb in (("nobody", "submit-review"), ("rev", "submit-qa")):
        rc, out = _run(
            repo, capsys, "--as", actor, "task", verb, "--id", tid, "--verdict", "pass",
            "--summary", "ok",
        )  # fmt: skip
        assert rc != 0, out

    for actor, verb in (("rev", "submit-review"), ("qa", "submit-qa")):
        rc, out = _run(
            repo,
            capsys,
            "--as",
            actor,
            "task",
            verb,
            "--id",
            tid,
            "--verdict",
            "pass",
            "--summary",
            "ok",
        )
        assert rc == 0, out
    rc, gates = _run(repo, capsys, "task", "pending-gates")
    assert [g["gate_type"] for g in gates] == ["final_go_ahead"]


def test_write_verbs_need_an_identity_and_valid_json(
    repo: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    rc, err = _run(repo, capsys, "task", "create", "--title", "T")
    assert rc == 1
    assert "identity required" in err["message"]

    monkeypatch.setattr(sys, "stdin", io.StringIO())
    rc, err = _run(repo, capsys, "--as", "human", "task", "create", "--title", "T")
    assert err["code"] == "forbidden"

    for bad in ("{", "{}"):
        assert _run(repo, capsys, *_plan_args("task_x"), "--risks-json", bad)[0] == 64
    for bad in ("[", "[]"):
        rc, _ = _run(
            repo,
            capsys,
            "task",
            "submit-work",
            "--id",
            "t",
            "--summary",
            "s",
            "--knowledge-json",
            bad,
        )
        assert rc == 64
