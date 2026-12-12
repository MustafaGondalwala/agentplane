"""Pull request records on a task and Gate 2 over them (M13)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from agentplane.api.errors import InvalidTransitionError
from agentplane.api.routes import ApiRouter
from agentplane.cli.main import main
from agentplane.cli.project import add_project
from agentplane.domain.pulls import gate2_blockers
from agentplane.services.pulls import PullService
from agentplane.services.workflow import WorkflowEngine

START = datetime(2026, 12, 6, 10, 0, tzinfo=UTC)
HEAD = "4bd7a10"


def _task_at_gate2(tmp_path: Path) -> tuple[Path, Path, str, str]:
    cfg = tmp_path / "config.toml"
    repo = tmp_path / "demo"
    state = repo / ".agentplane"
    state.mkdir(parents=True)
    add_project(repo, project_id="demo", config_path=cfg)
    flow = WorkflowEngine(state, clock=lambda: START)
    task = str(flow.create_task("Ship it", "One change")["task_id"])
    flow.assign_task(task, "worker", reviewer="arch", qa_agent="qa")
    gate1 = flow.submit_plan(
        task,
        "worker",
        summary="Make the one change the task asks for",
        steps=["Edit src/a.py"],
        inputs=["src/a.py"],
        outputs=["src/a.py"],
        test_plan=["pytest"],
        files_to_touch=["src/a.py"],
    )["gate"]["gate_id"]
    flow.decide_gate(gate1, decision="approved", decided_by="human")
    flow.submit_work(
        task,
        "worker",
        summary="done",
        knowledge={"candidates": [], "none_reason": "Nothing new.", "used": []},
    )
    flow.submit_review(task, "arch", kind="code_review", verdict="pass", summary="ok")
    flow.submit_review(task, "qa", kind="qa_test", verdict="pass", summary="ok")
    gate2 = str(flow.pending_gates(gate_type="final_go_ahead")[0]["gate_id"])
    return cfg, repo, task, gate2


def test_human_approves_gate2_once_the_linked_pr_is_cleared(tmp_path: Path) -> None:
    cfg, _, task, gate2 = _task_at_gate2(tmp_path)
    router = ApiRouter(config_path=cfg, clock=lambda: START)
    base = f"/v1/projects/demo/tasks/{task}/pulls"
    decide = f"/v1/projects/demo/gates/{gate2}/actions/decide"

    def call(method: str, path: str, **body: Any) -> dict[str, Any]:
        return router.handle(method, path, body=body or None).body

    empty = call("GET", base)
    assert (empty["prs"], empty["gate2_ready"]) == ([], False)

    # What the dashboard sends: only the number. It is a draft until someone says more.
    linked = call("POST", base, number=20, task_id=task)
    assert linked["prs"][0]["state"] == "draft"
    assert linked["gate2_blockers"] == ["#20 is a draft", "#20 has no QA verdict"]
    with pytest.raises(InvalidTransitionError, match="#20 is a draft"):
        call("POST", decide, decision="approved", decided_by="human")

    call("POST", base, number=20, state="ready", head_sha=HEAD, ci="pass", title="Core")
    cleared = call("POST", f"{base}/20/actions/verdict", verdict="PASS", head_sha=HEAD, actor="qa")
    assert cleared["gate2_ready"] is True
    assert cleared["prs"][0]["title"] == "Core"

    # The head moves: the verdict is stale and the gate closes again.
    same = call("POST", base, number=20, head_sha=HEAD)
    assert same["prs"][0]["ci"]["status"] == "pass"
    moved = call("POST", base, number=20, head_sha="8e0d1b3")
    assert moved["prs"][0]["stale"] is True
    assert moved["prs"][0]["ci"]["status"] == "pending"
    assert moved["gate2_blockers"] == ["#20 has a stale QA verdict"]
    call("POST", f"{base}/20/actions/verdict", verdict="PASS", head_sha="8e0d1b3", actor="qa")

    approved = router.handle("POST", decide, body={"decision": "approved", "decided_by": "human"})
    assert approved.status == 200
    assert approved.body["task"]["state"] == "done"


def test_verdicts_come_from_the_qa_agent_on_the_linked_head(tmp_path: Path) -> None:
    _, repo, task, _ = _task_at_gate2(tmp_path)
    service = PullService(repo / ".agentplane", clock=lambda: START)
    with pytest.raises(KeyError, match="not linked"):
        service.verdict(task, 20, verdict="PASS", head_sha=HEAD, by="qa")
    service.link(task, 20, by="worker", head_sha=HEAD, state="ready")
    for actor in ("worker", "arch", "human", ""):
        with pytest.raises(PermissionError):
            service.verdict(task, 20, verdict="PASS", head_sha=HEAD, by=actor)
    with pytest.raises(ValueError, match="link the current head"):
        service.verdict(task, 20, verdict="PASS", head_sha="other", by="qa")
    with pytest.raises(ValueError, match="invalid QA verdict"):
        service.verdict(task, 20, verdict="maybe", head_sha=HEAD, by="qa")
    for bad in ({"number": 0}, {"number": 1, "state": "open"}, {"number": 1, "ci": "red"}):
        with pytest.raises(ValueError, match=r"pull request|CI result"):
            service.link(task, by="worker", **bad)  # type: ignore[arg-type]
    with pytest.raises(KeyError, match="unknown task"):
        service.records("task_missing")


def test_closed_pulls_do_not_count_and_failures_block() -> None:
    record = {
        "number": 1,
        "state": "merged",
        "ci_status": "fail",
        "head_sha": HEAD,
        "qa_verdict": "FAIL",
        "qa_head_sha": HEAD,
    }
    assert gate2_blockers([record]) == ["#1 has failing CI", "#1 failed QA"]
    assert gate2_blockers([{**record, "state": "closed"}]) == [
        "Gate 2 needs at least one pull request."
    ]


def test_cli_links_a_pull_request_and_records_the_verdict(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg, repo, task, _ = _task_at_gate2(tmp_path)

    def run(actor: str, *argv: str) -> None:
        full = ["--json", "--config", str(cfg), "--as", actor, "task", *argv]
        assert main(full, env={}, cwd=repo, clock=lambda: START) == 0

    run("worker", "link-pr", "--id", task, "--number", "20", "--head", HEAD, "--state", "ready")
    run("qa", "pr-verdict", "--id", task, "--number", "20", "--verdict", "PASS", "--head", HEAD)
    capsys.readouterr()
    assert PullService(repo / ".agentplane").records(task)["gate2_ready"] is True
