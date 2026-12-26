"""A failed test on a pull request takes a waiting result back from Gate 2."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from agentplane.cli import next_step
from agentplane.services.pulls import PullService
from agentplane.services.workflow import WorkflowEngine
from agentplane.storage.db import read_connection
from agentplane.storage.repositories import events
from tests.services.test_gate_late_link import (
    HEAD,
    NOW,
    OTHER,
    _in_review,
    _link,
    _pass_both,
)


def _later(state: Path, minutes: int) -> tuple[WorkflowEngine, PullService]:
    """Services whose clock is ``minutes`` after the hand-in, so that records keep their order."""

    def clock() -> Any:
        return NOW + timedelta(minutes=minutes)

    return WorkflowEngine(state, clock=clock), PullService(state, clock=clock)


def _waiting(state: Path) -> tuple[WorkflowEngine, PullService, str]:
    """A result with a ready pull request, both passes and Gate 2 waiting for the human."""
    _, _, task = _in_review(state)
    flow, pulls = _later(state, 1)
    _link(pulls, task, HEAD)
    _pass_both(flow, task, HEAD)
    assert flow.pending_gates(gate_type="final_go_ahead")
    flow, pulls = _later(state, 2)
    return flow, pulls, task


def _fail(pulls: PullService, task: str, head: str = HEAD, number: int = 7) -> None:
    pulls.verdict(task, number, verdict="FAIL", head_sha=head, by="qa")


def _sent_to_worker(state: Path, task: str) -> list[dict[str, Any]]:
    with read_connection(state) as conn:
        _, rows = events.poll_events(
            conn,
            from_seq=0,
            addresses=["worker"],
            exclude_sender="",
            channels=[],
            task_id=task,
            limit=100,
        )
    return [row for row in rows if row["kind"] == "review.failed"]


def test_a_fail_on_the_waiting_head_sends_the_work_back(tmp_path: Path) -> None:
    flow, pulls, task = _waiting(tmp_path)

    _fail(pulls, task)

    shown = flow.get_task(task)
    assert shown["state"] == "in_progress"
    assert not flow.pending_gates()
    [gate] = [g for g in shown["gates"] if g["gate_type"] == "final_go_ahead"]
    assert (gate["status"], gate["decided_by"]) == ("changes_requested", "qa")
    [failed] = [r for r in shown["reviews"] if r["verdict"] == "fail"]
    assert (failed["kind"], failed["reviewer"]) == ("qa_test", "qa")
    assert failed["summary"] == f"PR #7 failed the test at {HEAD}."
    assert len(_sent_to_worker(tmp_path, task)) == 1
    with read_connection(tmp_path) as conn:
        line = next_step._start_of_work(conn, task)
    assert line.startswith("Sent back by qa at QA: ")


def test_an_older_head_is_refused_and_the_result_keeps_waiting(tmp_path: Path) -> None:
    flow, pulls, task = _waiting(tmp_path)

    with pytest.raises(ValueError, match="link the current head first"):
        _fail(pulls, task, OTHER)

    assert flow.get_task(task)["state"] == "final_gate"
    assert flow.pending_gates(gate_type="final_go_ahead")
    assert not _sent_to_worker(tmp_path, task)


def test_a_fail_on_a_closed_pull_request_leaves_the_result_waiting(tmp_path: Path) -> None:
    flow, pulls, task = _waiting(tmp_path)
    pulls.link(task, 8, by="worker", head_sha=OTHER, state="closed")

    _fail(pulls, task, OTHER, number=8)

    assert flow.get_task(task)["state"] == "final_gate"
    assert flow.pending_gates(gate_type="final_go_ahead")


def test_a_fail_before_the_gate_opens_does_not_move_the_task(tmp_path: Path) -> None:
    flow, pulls, task = _in_review(tmp_path)
    _link(pulls, task, HEAD)

    _fail(pulls, task)

    assert flow.get_task(task)["state"] == "in_review"
    assert not _sent_to_worker(tmp_path, task)


def test_the_tester_may_still_say_why_and_cannot_pass_it(tmp_path: Path) -> None:
    _, pulls, task = _waiting(tmp_path)
    _fail(pulls, task)
    flow, _ = _later(tmp_path, 3)

    flow.submit_review(
        task, "qa", kind="qa_test", verdict="fail", summary="the empty case", head_sha=HEAD
    )

    assert len(_sent_to_worker(tmp_path, task)) == 2
    with read_connection(tmp_path) as conn:
        assert "the empty case" in next_step._start_of_work(conn, task)
    with pytest.raises(ValueError, match="must be 'in_review'"):
        flow.submit_review(task, "qa", kind="qa_test", verdict="pass", summary="ok", head_sha=HEAD)
    with pytest.raises(ValueError, match="must be 'in_review'"):
        flow.submit_review(task, "arch", kind="code_review", verdict="fail", summary="no")


def test_a_pull_request_fail_after_submit_qa_says_nothing_twice(tmp_path: Path) -> None:
    flow, pulls, task = _waiting(tmp_path)
    flow.submit_review(task, "qa", kind="qa_test", verdict="fail", summary="no", head_sha=HEAD)

    _fail(pulls, task)

    assert flow.get_task(task)["state"] == "in_progress"
    assert len(_sent_to_worker(tmp_path, task)) == 1


def test_only_a_failed_test_lets_the_tester_add_to_work_in_progress(tmp_path: Path) -> None:
    flow, _, task = _in_review(tmp_path)
    flow.submit_review(task, "arch", kind="code_review", verdict="fail", summary="no")

    with pytest.raises(ValueError, match="must be 'in_review'"):
        flow.submit_review(task, "qa", kind="qa_test", verdict="fail", summary="no")
