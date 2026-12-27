"""Pull request records on a task and Gate 2 over them (M13)."""

from __future__ import annotations

import http.client
import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from tests.plan_parts import plain_parts, plain_risks
from tests.task_text import FOR_YOU

from agentplane.api.auth import AuthManager, session_cookie_name
from agentplane.api.errors import ForbiddenError, InvalidTransitionError
from agentplane.api.routes import ApiRouter
from agentplane.api.server import DaemonServer
from agentplane.cli.main import main
from agentplane.cli.project import add_project
from agentplane.domain.pulls import gate2_blockers, head_moved
from agentplane.services import roles
from agentplane.services.pulls import PullService
from agentplane.services.workflow import WorkflowEngine
from agentplane.storage.db import read_connection, write_connection
from agentplane.storage.repositories import pulls as pulls_repo

START = datetime(2026, 12, 6, 10, 0, tzinfo=UTC)
HEAD = "4bd7a10"


def _task_at_gate2(tmp_path: Path) -> tuple[Path, Path, str, str]:
    cfg = tmp_path / "config.toml"
    repo = tmp_path / "demo"
    state = repo / ".agentplane"
    state.mkdir(parents=True)
    add_project(repo, project_id="demo", config_path=cfg)
    with write_connection(state) as conn:
        for agent in ("arch", "qa"):
            roles.register_agent(
                conn,
                agent_id=agent,
                role="review",
                tier=None,
                parent_agent=None,
                runtime="cli",
                session_ref=None,
                status="idle",
                owned_paths=[],
                metadata={},
                human_via=None,
                now=START.isoformat(),
            )
    flow = WorkflowEngine(state, clock=lambda: START)
    task = str(flow.create_task("Ship it", "One change", for_you=FOR_YOU)["task_id"])
    flow.assign_task(task, "worker", reviewer="arch", qa_agent="qa", assigned_by="human")
    gate1 = flow.submit_plan(
        task,
        "worker",
        risks=plain_risks(),
        parts=plain_parts(),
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
        test_summary="pytest: passed",
    )
    flow.submit_review(task, "arch", kind="code_review", verdict="pass", summary="ok")
    flow.submit_review(task, "qa", kind="qa_test", verdict="pass", summary="ok")
    gate2 = str(flow.pending_gates(gate_type="final_go_ahead")[0]["gate_id"])
    return cfg, repo, task, gate2


def _decide_in_dashboard(router: ApiRouter, path: str, **extra: str) -> tuple[int, dict[str, Any]]:
    """Approve a gate as the dashboard does: over HTTP with a session cookie and CSRF token."""
    auth = AuthManager("test-bearer", clock=lambda: START)
    session = auth.exchange_pair_code(auth.create_pair_code())
    server = DaemonServer(port=0, auth=auth, router=router)
    server.start_background()
    conn = http.client.HTTPConnection("127.0.0.1", server.port, timeout=5)
    try:
        conn.request(
            "POST",
            path,
            body=json.dumps({"decision": "approved", "decided_by": "human", **extra}),
            headers={
                "Content-Type": "application/json",
                "Cookie": f"{session_cookie_name(server.port)}={session.session_id}",
                "X-AgentPlane-CSRF": session.csrf_token,
            },
        )
        response = conn.getresponse()
        return response.status, json.loads(response.read())
    finally:
        conn.close()
        server.stop()


def test_human_approves_gate2_once_the_linked_pr_is_cleared(tmp_path: Path) -> None:
    cfg, _, task, gate2 = _task_at_gate2(tmp_path)
    router = ApiRouter(config_path=cfg, clock=lambda: START)
    base = f"/v1/projects/demo/tasks/{task}/pulls"
    decide = f"/v1/projects/demo/gates/{gate2}/actions/decide"

    def call(method: str, path: str, **body: Any) -> dict[str, Any]:
        return router.handle(method, path, body=body or None, auth="session").body

    empty = call("GET", base)
    assert (empty["prs"], empty["gate2_ready"], empty["gate2_blockers"]) == ([], True, [])

    # What the dashboard sends: only the number. It is a draft until someone says more.
    linked = call("POST", base, number=20, task_id=task)
    assert linked["prs"][0]["state"] == "draft"
    assert linked["gate2_blockers"] == [
        "#20 is a draft",
        "#20 has pending CI",
        "#20 has no QA verdict",
    ]
    status, refused = _decide_in_dashboard(router, decide)
    assert status == 409
    assert "#20 is a draft" in refused["error"]["message"]

    call("POST", base, number=20, state="ready", head_sha=HEAD, ci="pass", title="Core")
    cleared = call("POST", f"{base}/20/actions/verdict", verdict="PASS", head_sha=HEAD, actor="qa")
    assert cleared["gate2_ready"] is True
    assert cleared["prs"][0]["title"] == "Core"

    # The head moves: the verdict is stale, CI resets to pending, and the gate closes again.
    same = call("POST", base, number=20, head_sha=HEAD)
    assert same["prs"][0]["ci"]["status"] == "pass"
    moved = call("POST", base, number=20, head_sha="8e0d1b3")
    assert moved["prs"][0]["stale"] is True
    assert moved["prs"][0]["ci"]["status"] == "pending"
    assert moved["gate2_blockers"] == ["#20 has pending CI", "#20 has a stale QA verdict"]
    call("POST", f"{base}/20/actions/verdict", verdict="PASS", head_sha="8e0d1b3", actor="qa")
    call("POST", base, number=20, head_sha="8e0d1b3", ci="pass")

    status, approved = _decide_in_dashboard(router, decide)
    assert status == 200
    assert approved["task"]["state"] == "done"


def test_gate2_refuses_a_head_that_moved_after_the_page_was_loaded(tmp_path: Path) -> None:
    cfg, repo, task, gate2 = _task_at_gate2(tmp_path)
    router = ApiRouter(config_path=cfg, clock=lambda: START)
    decide = f"/v1/projects/demo/gates/{gate2}/actions/decide"
    service = PullService(repo / ".agentplane", clock=lambda: START)
    service.link(task, 20, by="worker", head_sha=HEAD, state="ready", ci="pass")
    service.verdict(task, 20, verdict="PASS", head_sha=HEAD, by="qa")
    # A new commit lands and passes QA and CI while the human still looks at the old one.
    service.link(task, 20, by="worker", head_sha="8e0d1b3", ci="pass")
    service.verdict(task, 20, verdict="PASS", head_sha="8e0d1b3", by="qa")

    status, refused = _decide_in_dashboard(router, decide, expected_head_sha=HEAD)
    assert status == 409
    assert "head changed" in refused["error"]["message"]

    status, approved = _decide_in_dashboard(router, decide, expected_head_sha="8e0d1b3")
    assert status == 200
    assert approved["task"]["state"] == "done"


@pytest.mark.parametrize(
    ("records", "moved"),
    [
        ([("ready", "a")], False),
        ([("ready", "b")], True),
        ([("ready", "a"), ("draft", "b")], True),
        ([("merged", "a")], False),
        ([("merged", "old"), ("merged", "a")], False),
        ([("closed", "a")], True),
        ([], True),
    ],
)
def test_head_moved(records: list[tuple[str, str]], moved: bool) -> None:
    rows = [{"state": state, "head_sha": head} for state, head in records]
    assert head_moved(rows, "a") is moved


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
    # Short SHA < 7 chars is refused; >= 7-char prefix resolves to full head_sha (not stale)
    full_sha = "1234567890abcdef1234567890abcdef12345678"
    service.link(task, 21, by="worker", head_sha=full_sha, state="ready")
    with pytest.raises(ValueError, match="link the current head"):
        service.verdict(task, 21, verdict="PASS", head_sha=full_sha[:6], by="qa")
    res = service.verdict(task, 21, verdict="PASS", head_sha=full_sha[:7], by="qa")
    pr21 = next(pr for pr in res["prs"] if pr["number"] == 21)
    assert pr21["qa"]["head_sha"] == full_sha
    assert pr21["stale"] is False
    # Ambiguous 7-char prefix across two linked PRs is refused on pr-verdict too
    service.link(
        task, 22, by="worker", head_sha="1234567fffffffffffffffffffffffffffffffff", state="ready"
    )
    with pytest.raises(ValueError, match="ambiguous across linked PRs"):
        service.verdict(task, 21, verdict="PASS", head_sha=full_sha[:7], by="qa")
    with pytest.raises(ValueError, match="invalid QA verdict"):
        service.verdict(task, 20, verdict="maybe", head_sha=HEAD, by="qa")
    for bad in ({"number": 0}, {"number": 1, "state": "open"}, {"number": 1, "ci": "red"}):
        with pytest.raises(ValueError, match=r"pull request|CI result"):
            service.link(task, by="worker", **bad)  # type: ignore[arg-type]
    with pytest.raises(KeyError, match="unknown task"):
        service.records("task_missing")


@pytest.mark.parametrize(
    ("suffix", "body"),
    [
        ("", {}),
        ("", {"number": "20"}),
        ("", {"number": [20]}),
        ("", {"number": True}),
        ("", {"number": 2**63}),
        ("", {"number": 1, "head_sha": 123}),
        ("", {"number": 1, "title": ["x"]}),
        ("", {"number": 1, "state": []}),
        ("", {"number": 1, "ci": {}}),
        ("", {"number": 1, "actor": 7}),
        ("/1/actions/verdict", {"verdict": ["PASS"], "head_sha": HEAD, "actor": "qa"}),
        ("/1/actions/verdict", {"verdict": "PASS", "head_sha": 123, "actor": "qa"}),
        (f"/{2**63}/actions/verdict", {"verdict": "PASS", "head_sha": HEAD, "actor": "qa"}),
    ],
)
def test_wrong_input_types_are_refused_and_nothing_is_linked(
    tmp_path: Path, suffix: str, body: dict[str, Any]
) -> None:
    cfg, repo, task, _ = _task_at_gate2(tmp_path)
    router = ApiRouter(config_path=cfg, clock=lambda: START)
    with pytest.raises(InvalidTransitionError):
        router.handle(
            "POST", f"/v1/projects/demo/tasks/{task}/pulls{suffix}", body=body, auth="session"
        )
    assert PullService(repo / ".agentplane").records(task)["prs"] == []


def test_only_a_dashboard_session_links_a_pull_request_as_human(tmp_path: Path) -> None:
    cfg, repo, task, _ = _task_at_gate2(tmp_path)
    router = ApiRouter(config_path=cfg, clock=lambda: START)
    path = f"/v1/projects/demo/tasks/{task}/pulls"
    state = repo / ".agentplane"

    def linked_by(number: int) -> str | None:
        with read_connection(state) as conn:
            row = pulls_repo.get_pull(conn, task, number)
        return None if row is None else str(row["linked_by"])

    for body in ({"number": 20}, {"number": 20, "actor": "  "}, {"number": 20, "actor": "human"}):
        with pytest.raises(ForbiddenError):
            router.handle("POST", path, body=body, auth="bearer")
    assert linked_by(20) is None

    router.handle("POST", path, body={"number": 20, "actor": "worker"}, auth="bearer")
    router.handle("POST", path, body={"number": 21}, auth="session")
    assert (linked_by(20), linked_by(21)) == ("worker", "human")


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
        "every linked pull request is closed"
    ]
    assert gate2_blockers([]) == []


def test_a_task_with_no_linked_pull_request_is_ready_and_approved(tmp_path: Path) -> None:
    cfg, repo, task, gate2 = _task_at_gate2(tmp_path)
    assert PullService(repo / ".agentplane").records(task)["gate2_ready"] is True

    router = ApiRouter(config_path=cfg, clock=lambda: START)
    status, approved = _decide_in_dashboard(
        router, f"/v1/projects/demo/gates/{gate2}/actions/decide"
    )
    assert status == 200
    assert approved["task"]["state"] == "done"


def test_cli_links_a_pull_request_and_records_the_verdict(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg, repo, task, _ = _task_at_gate2(tmp_path)

    def run(actor: str, *argv: str) -> None:
        full = ["--json", "--config", str(cfg), "--as", actor, "task", *argv]
        assert main(full, env={}, cwd=repo, clock=lambda: START) == 0

    run(
        "worker",
        "link-pr",
        "--id",
        task,
        "--number",
        "20",
        "--head",
        HEAD,
        "--state",
        "ready",
        "--ci",
        "pass",
    )
    run("qa", "pr-verdict", "--id", task, "--number", "20", "--verdict", "PASS", "--head", HEAD)
    capsys.readouterr()
    assert PullService(repo / ".agentplane").records(task)["gate2_ready"] is True


def test_a_held_gate2_names_who_must_act_and_lists_after_ready_ones(tmp_path: Path) -> None:
    cfg, _, task, gate2 = _task_at_gate2(tmp_path)
    router = ApiRouter(config_path=cfg, clock=lambda: START)
    project = "/v1/projects/demo"

    def get(path: str) -> dict[str, Any]:
        return router.handle("GET", path, auth="session").body

    [listed] = get(f"{project}/gates")["gates"]
    assert (listed["gate_id"], listed["blockers"]) == (gate2, [])
    [ready] = get("/v1/projects")["attention"]
    assert (ready["held"], ready["title"]) == (False, "Final approval: Ship it")

    router.handle(
        "POST",
        f"{project}/tasks/{task}/pulls",
        body={"number": 20, "task_id": task},
        auth="session",
    )

    [listed] = get(f"{project}/gates")["gates"]
    assert listed["blockers"] == ["#20 is a draft", "#20 has pending CI", "#20 has no QA verdict"]
    home = get("/v1/projects")
    assert home["attention"] == []
    [held] = home["not_for_you"]
    assert (held["group"], held["title"]) == ("not_ready", "Result: Ship it")
    [row] = [t for t in get(f"{project}/tasks")["tasks"] if t["task_id"] == task]
    assert row["next_action"] == "Waiting for qa to test pull request #20."


def test_pending_and_unknown_ci_block_unless_ci_is_disabled(tmp_path: Path) -> None:
    from agentplane.storage.repositories import settings as settings_repo

    pending = {
        "number": 7,
        "state": "ready",
        "ci_status": "pending",
        "head_sha": HEAD,
        "qa_verdict": "PASS",
        "qa_head_sha": HEAD,
    }
    unknown = {**pending, "ci_status": "unknown"}
    failing = {**pending, "ci_status": "fail"}

    assert gate2_blockers([pending]) == ["#7 has pending CI"]
    assert gate2_blockers([unknown]) == ["#7 has unknown CI"]
    assert gate2_blockers([pending], ci_required=False) == []
    assert gate2_blockers([unknown], ci_required=False) == []
    assert gate2_blockers([failing], ci_required=False) == ["#7 has failing CI"]

    _, repo, task, _ = _task_at_gate2(tmp_path)
    state = repo / ".agentplane"
    pulls = PullService(state, clock=lambda: START)
    pulls.link(task, 7, by="worker", head_sha=HEAD, state="ready", ci="pending")
    pulls.verdict(task, 7, verdict="PASS", head_sha=HEAD, by="qa")
    assert pulls.records(task)["gate2_blockers"] == ["#7 has pending CI"]

    with write_connection(state) as conn:
        settings_repo.set_setting(conn, "ci.enabled", "false", now=START.isoformat())
    assert pulls.records(task)["gate2_ready"] is True

    pulls.link(task, 7, by="worker", head_sha=HEAD, ci="fail")
    assert pulls.records(task)["gate2_blockers"] == ["#7 has failing CI"]


def test_link_pr_reads_ci_from_gh_when_omitted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import subprocess

    from agentplane.cli import task_verbs

    cfg, repo, task, _ = _task_at_gate2(tmp_path)
    monkeypatch.setattr(task_verbs.shutil, "which", lambda name: "/usr/bin/gh")

    def fake_run(checks: list[dict[str, str]], rc: int = 0) -> Any:
        def _runner(*_args: Any, **_kwargs: Any) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(
                args=[], returncode=rc, stdout=json.dumps({"statusCheckRollup": checks}), stderr=""
            )

        return _runner

    def link() -> str:
        full = [
            "--json",
            "--config",
            str(cfg),
            "--as",
            "worker",
            "task",
            "link-pr",
            "--id",
            task,
            "--number",
            "25",
            "--head",
            HEAD,
            "--state",
            "ready",
        ]
        assert main(full, env={}, cwd=repo, clock=lambda: START) == 0
        capsys.readouterr()
        return str(PullService(repo / ".agentplane").records(task)["prs"][0]["ci"]["status"])

    monkeypatch.setattr(
        task_verbs.subprocess,
        "run",
        fake_run([{"status": "COMPLETED", "conclusion": "SUCCESS"}]),
    )
    assert link() == "pass"

    monkeypatch.setattr(
        task_verbs.subprocess,
        "run",
        fake_run([{"status": "IN_PROGRESS", "conclusion": ""}]),
    )
    assert link() == "pending"

    monkeypatch.setattr(
        task_verbs.subprocess,
        "run",
        fake_run([{"state": "FAILURE"}]),
    )
    assert link() == "fail"

    # When gh fails, keep the existing value (or fall back to pending on a new link).
    monkeypatch.setattr(task_verbs.subprocess, "run", fake_run([], rc=1))
    assert link() == "fail"


def _run(workflow: str, name: str, conclusion: str, started: str) -> dict[str, str]:
    status = "COMPLETED" if conclusion else "IN_PROGRESS"
    return {
        "__typename": "CheckRun",
        "workflowName": workflow,
        "name": name,
        "status": status,
        "conclusion": conclusion,
        "startedAt": f"2026-12-24T{started}:00Z",
    }


@pytest.mark.parametrize(
    ("checks", "expected"),
    [
        (
            [_run("CI", "check", "FAILURE", "11:14"), _run("CI", "check", "SUCCESS", "11:23")],
            "pass",
        ),
        (
            [_run("CI", "check", "SUCCESS", "11:23"), _run("CI", "check", "FAILURE", "11:14")],
            "pass",
        ),
        (
            [_run("CI", "check", "SUCCESS", "11:14"), _run("CI", "check", "FAILURE", "11:23")],
            "fail",
        ),
        ([_run("CI", "check", "SUCCESS", "11:14"), _run("CI", "check", "", "11:23")], "pending"),
        (
            [_run("CI", "check", "SUCCESS", "11:23"), _run("Docs", "check", "FAILURE", "11:14")],
            "fail",
        ),
    ],
    ids=["old-fail-new-pass", "unordered", "old-pass-new-fail", "newer-running", "two-workflows"],
)
def test_link_pr_judges_only_the_newest_run_of_each_check(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    checks: list[dict[str, str]],
    expected: str,
) -> None:
    import subprocess

    from agentplane.cli import task_verbs

    cfg, repo, task, _ = _task_at_gate2(tmp_path)
    monkeypatch.setattr(task_verbs.shutil, "which", lambda name: "/usr/bin/gh")
    rollup = json.dumps({"statusCheckRollup": checks})
    monkeypatch.setattr(
        task_verbs.subprocess,
        "run",
        lambda *_a, **_k: subprocess.CompletedProcess(args=[], returncode=0, stdout=rollup),
    )
    full = ["--json", "--config", str(cfg), "--as", "worker", "task", "link-pr", "--id", task]
    full += ["--number", "25", "--head", HEAD, "--state", "ready"]
    assert main(full, env={}, cwd=repo, clock=lambda: START) == 0
    capsys.readouterr()

    assert PullService(repo / ".agentplane").records(task)["prs"][0]["ci"]["status"] == expected


@pytest.mark.parametrize(
    ("origin", "page"),
    [
        (None, None),
        ("git@github.com:acme/app.git", "https://github.com/acme/app/pull/7"),
        ("/srv/git/app.git", None),
    ],
)
def test_a_record_carries_the_page_of_its_pull_request_on_github(
    tmp_path: Path, origin: str | None, page: str | None
) -> None:
    _, repo, task, _ = _task_at_gate2(tmp_path)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)  # noqa: S603, S607
    if origin:
        add = ["git", "-C", str(repo), "remote", "add", "origin", origin]
        subprocess.run(add, check=True)  # noqa: S603
    service = PullService(repo / ".agentplane", clock=lambda: START)

    record = service.link(task, 7, by="worker", head_sha=HEAD)["prs"][0]

    assert record.get("url") == page
    assert ("url" in record) is (page is not None)
