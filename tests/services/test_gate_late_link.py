"""A pull request linked after QA passed gets the verdict for its head, or the tester is told."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agentplane.services import roles
from agentplane.services.bus import is_wake_event
from agentplane.services.pulls import PullService
from agentplane.services.workflow import WorkflowEngine
from agentplane.storage.db import read_connection, write_connection
from agentplane.storage.repositories import events
from tests.plan_parts import plain_parts, plain_risks
from tests.task_text import FOR_YOU

NOW = datetime(2026, 12, 14, 10, 0, tzinfo=UTC)
HEAD = "a" * 40
OTHER = "b" * 40
NO_REPORT: dict[str, Any] = {"candidates": [], "none_reason": "Nothing new.", "used": []}


def _in_review(state: Path, *, qa: str | None = "qa") -> tuple[WorkflowEngine, PullService, str]:
    state.mkdir(parents=True, exist_ok=True)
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
                now=NOW.isoformat(),
            )
    flow = WorkflowEngine(state, clock=lambda: NOW)
    task = str(flow.create_task("Ship it", "One change", for_you=FOR_YOU)["task_id"])
    flow.assign_task(task, "worker", reviewer="arch", qa_agent=qa, assigned_by="human")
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
        task, "worker", summary="done", knowledge=NO_REPORT, test_summary="pytest: passed"
    )
    return flow, PullService(state, clock=lambda: NOW), task


def _pass_both(flow: WorkflowEngine, task: str, head: str | None, tester: str = "qa") -> None:
    flow.submit_review(task, "arch", kind="code_review", verdict="pass", summary="ok")
    flow.submit_review(task, tester, kind="qa_test", verdict="pass", summary="ok", head_sha=head)


def _link(pulls: PullService, task: str, head: str, number: int = 7) -> dict[str, Any]:
    return pulls.link(task, number, by="worker", head_sha=head, state="ready", ci="pass")


def _told(state: Path, task: str) -> list[dict[str, Any]]:
    with read_connection(state) as conn:
        _, rows = events.poll_events(
            conn,
            from_seq=0,
            addresses=["qa"],
            exclude_sender="",
            channels=[],
            task_id=task,
            limit=100,
        )
    return [row for row in rows if row["kind"] == "qa.verdict_missing"]


def test_pass_that_named_the_head_is_applied_when_it_is_linked_later(tmp_path: Path) -> None:
    flow, pulls, task = _in_review(tmp_path)
    _pass_both(flow, task, HEAD[:10])
    # Both verdicts and no pull request: Gate 2 is already open.
    assert flow.pending_gates(gate_type="final_go_ahead")

    result = _link(pulls, task, HEAD)

    assert result["gate2_ready"] and "notice" not in result
    qa = result["prs"][0]["qa"]
    assert (qa["verdict"], qa["head_sha"]) == ("PASS", HEAD)
    assert not _told(tmp_path, task)


def test_gate2_opens_when_the_named_head_is_linked_during_review(tmp_path: Path) -> None:
    flow, pulls, task = _in_review(tmp_path)
    flow.submit_review(task, "arch", kind="code_review", verdict="pass", summary="ok")
    pulls.link(task, 7, by="worker", head_sha=OTHER, state="ready", ci="pass")
    pulls.verdict(task, 7, verdict="FAIL", head_sha=OTHER, by="qa")
    pulls.link(task, 7, by="worker", state="closed")
    flow.submit_review(task, "qa", kind="qa_test", verdict="pass", summary="ok", head_sha=HEAD)
    assert not flow.pending_gates(gate_type="final_go_ahead")

    assert _link(pulls, task, HEAD, number=8)["gate2_ready"]
    assert flow.pending_gates(gate_type="final_go_ahead")


def test_another_head_gets_no_verdict_and_the_tester_is_told_once(tmp_path: Path) -> None:
    flow, pulls, task = _in_review(tmp_path)
    _pass_both(flow, task, OTHER)

    result = _link(pulls, task, HEAD)

    assert not result["gate2_ready"] and result["prs"][0]["qa"] is None
    command = f"agentplane --as qa task pr-verdict --id {task} --number 7 --head {HEAD}"
    assert command in result["notice"]
    pulls.link(task, 7, by="worker", ci="pass")
    [told] = _told(tmp_path, task)
    assert told["summary"] == result["notice"] and is_wake_event(told)


def test_a_pass_without_a_head_is_reported_not_applied(tmp_path: Path) -> None:
    flow, pulls, task = _in_review(tmp_path)
    _pass_both(flow, task, None)

    assert "has no QA verdict" in _link(pulls, task, HEAD)["notice"]
    assert _told(tmp_path, task)


def test_nothing_is_said_or_applied_before_qa_passed(tmp_path: Path) -> None:
    _, pulls, task = _in_review(tmp_path)

    result = _link(pulls, task, HEAD)

    assert "notice" not in result and result["prs"][0]["qa"] is None


def test_a_new_submission_forgets_the_old_pass(tmp_path: Path) -> None:
    flow, pulls, task = _in_review(tmp_path)
    flow.submit_review(task, "qa", kind="qa_test", verdict="pass", summary="ok", head_sha=HEAD)
    flow.submit_review(task, "arch", kind="code_review", verdict="fail", summary="no")
    flow.submit_work(
        task, "worker", summary="again", knowledge=NO_REPORT, test_summary="pytest: passed"
    )

    assert _link(pulls, task, HEAD)["prs"][0]["qa"] is None


def test_an_existing_fail_on_the_head_stays(tmp_path: Path) -> None:
    flow, pulls, task = _in_review(tmp_path)
    flow.submit_review(task, "qa", kind="qa_test", verdict="pass", summary="ok", head_sha=HEAD)
    pulls.link(task, 7, by="worker", head_sha=HEAD, state="ready")
    pulls.verdict(task, 7, verdict="FAIL", head_sha=HEAD, by="qa")

    assert _link(pulls, task, HEAD)["prs"][0]["qa"]["verdict"] == "FAIL"


def test_a_short_sha_that_names_two_heads_is_not_applied(tmp_path: Path) -> None:
    flow, pulls, task = _in_review(tmp_path)
    _pass_both(flow, task, HEAD[:7])
    pulls.link(task, 6, by="worker", head_sha=HEAD[:7] + "c" * 33, state="closed")
    pulls.link(task, 6, by="worker", state="ready")

    result = _link(pulls, task, HEAD)

    assert [pr["qa"] for pr in result["prs"] if pr["number"] == 7] == [None]


def test_with_no_tester_the_notice_says_to_name_one(tmp_path: Path) -> None:
    flow, pulls, task = _in_review(tmp_path, qa=None)
    _pass_both(flow, task, None, tester="human")

    assert f"task reassign --id {task} --qa" in _link(pulls, task, HEAD)["notice"]
