"""The scope refusal as the CLI and the REST route give it."""

from __future__ import annotations

import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest
from tests.plan_parts import plain_parts, plain_risks
from tests.task_text import FOR_YOU

from agentplane.api.errors import ApiError
from agentplane.api.routes import ApiRouter
from agentplane.cli.main import main
from agentplane.cli.next_step import _task_lines
from agentplane.cli.project import add_project
from agentplane.services.workflow import WorkflowEngine
from agentplane.storage.db import read_connection

NOW = datetime(2026, 12, 13, tzinfo=UTC)


def _git(repo: Path, *args: str) -> None:
    identity = ["-c", "user.name=t", "-c", "user.email=t@t.local", "-c", "commit.gpgsign=false"]
    subprocess.run(["git", "-C", str(repo), *identity, *args], check=True, capture_output=True)  # noqa: S603, S607


def test_submit_work_exits_1_with_the_files_and_the_next_step(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".gitignore").write_text(".agentplane/\n", encoding="utf-8")
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base")
    (repo / ".agentplane").mkdir()
    flow = WorkflowEngine(repo / ".agentplane")
    tid = str(flow.create_task("Change a", "d", for_you=FOR_YOU)["task_id"])
    flow.assign_task(tid, "dev", assigned_by="human")
    gate = flow.submit_plan(
        tid,
        "dev",
        risks=plain_risks(),
        parts=plain_parts(),
        summary="Make the one change the task asks for",
        steps=["Edit a.py"],
        inputs=["a.py"],
        outputs=["a.py"],
        test_plan=["pytest"],
        files_to_touch=["a.py"],
    )["gate"]["gate_id"]
    flow.decide_gate(gate, decision="approved", decided_by="human")
    (repo / "extra.py").write_text("x\n", encoding="utf-8")
    report = json.dumps({"candidates": [], "none_reason": "Nothing new.", "used": []})

    argv = ["--config", str(tmp_path / "config.toml"), "--as", "dev", "task", "submit-work"]
    argv += ["--id", tid, "--summary", "done", "--knowledge-json", report]
    rc = main(argv, env={}, cwd=repo)

    err = capsys.readouterr().err
    assert rc == 1
    assert "extra.py" in err
    assert "ask --to" in err
    assert "submit-plan --id" in err
    assert flow.get_task(tid)["state"] == "in_progress"
    assert main([*argv[:4], "task", "show", "--id", tid], env={}, cwd=repo) == 0
    assert "baseline" not in capsys.readouterr().out

    wider = flow.submit_plan(
        tid,
        "dev",
        risks=plain_risks(),
        parts=plain_parts(),
        summary="Make the wider change the task turned out to need",
        steps=["Edit"],
        inputs=["a.py"],
        outputs=["a.py"],
        test_plan=["pytest"],
        files_to_touch=["a.py", "extra.py"],
    )["gate"]["gate_id"]
    flow.decide_gate(wider, decision="rejected", note="keep it small")
    with read_connection(repo / ".agentplane") as conn:
        lines = _task_lines(conn, tid, "dev")
    assert 'did not approve the wider plan: "keep it small"' in lines[0][1]


def test_the_rest_route_refuses_extra_changes(tmp_path: Path) -> None:
    cfg = tmp_path / "config.toml"
    repo = tmp_path / "demo"
    (repo / ".agentplane").mkdir(parents=True)
    add_project(repo, project_id="demo", config_path=cfg)
    (repo / ".gitignore").write_text(".agentplane/\n", encoding="utf-8")
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base")
    flow = WorkflowEngine(repo / ".agentplane")
    tid = str(flow.create_task("Change a", "d", for_you=FOR_YOU)["task_id"])
    flow.assign_task(tid, "dev", assigned_by="human")
    gate = flow.submit_plan(
        tid,
        "dev",
        risks=plain_risks(),
        parts=plain_parts(),
        summary="Make the one change the task asks for",
        steps=["Edit a.py"],
        inputs=["a.py"],
        outputs=["a.py"],
        test_plan=["pytest"],
        files_to_touch=["a.py"],
    )["gate"]["gate_id"]
    flow.decide_gate(gate, decision="approved", decided_by="human")
    (repo / "extra.py").write_text("x\n", encoding="utf-8")
    router = ApiRouter(config_path=cfg, clock=lambda: NOW)
    body = {"author": "dev", "summary": "done"}

    path = f"/v1/projects/demo/tasks/{tid}/actions/submit-work"
    with pytest.raises((ApiError, ValueError), match=r"not in the approved plan: extra\.py"):
        router.handle("POST", path, body=body, auth="bearer")
    assert flow.get_task(tid)["state"] == "in_progress"


def test_the_command_checks_the_worktree_it_is_run_in(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".gitignore").write_text(".agentplane/\n.worktrees/\n", encoding="utf-8")
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base")
    (repo / ".agentplane").mkdir()
    flow = WorkflowEngine(repo / ".agentplane")
    tid = str(flow.create_task("Change a", "d", for_you=FOR_YOU)["task_id"])
    flow.assign_task(tid, "dev", assigned_by="human")
    gate = flow.submit_plan(
        tid,
        "dev",
        risks=plain_risks(),
        parts=plain_parts(),
        summary="Make the one change the task asks for",
        steps=["Edit a.py"],
        inputs=["a.py"],
        outputs=["a.py"],
        test_plan=["pytest"],
        files_to_touch=["a.py"],
    )["gate"]["gate_id"]
    flow.decide_gate(gate, decision="approved", decided_by="human")
    tree = repo / ".worktrees" / "dev-second"
    _git(repo, "worktree", "add", "-q", "-b", "second", str(tree))
    (tree / "a.py").write_text("x\n", encoding="utf-8")
    (tree / "extra.py").write_text("x\n", encoding="utf-8")
    report = json.dumps({"candidates": [], "none_reason": "Nothing new.", "used": []})
    argv = ["--config", str(tmp_path / "c.toml"), "--as", "dev", "task", "submit-work"]
    argv += ["--id", tid, "--summary", "done", "--files", "a.py", "--knowledge-json", report]

    assert main(argv, env={}, cwd=tree) == 1

    err = capsys.readouterr().err
    assert "extra.py" in err and "(second)" in err
