"""``task show`` carries what was handed in and who reviewed and tested it."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from agentplane.services.pulls import PullService
from agentplane.services.workflow import WorkflowEngine
from tests.plan_parts import plain_parts
from tests.services.test_workflow_service import Clock, _setup, _valid_plan_kwargs
from tests.task_text import FOR_YOU

SHA = "a" * 40
NEW_SHA = "b" * 40
NONE = {"candidates": [], "none_reason": "nothing new", "used": []}


def _working(tmp_path: Path) -> tuple[WorkflowEngine, Clock, str]:
    _setup(tmp_path)
    clock = Clock()
    wf = WorkflowEngine(tmp_path, clock=clock)
    tid = str(wf.create_task("Task", "Desc", for_you=FOR_YOU)["task_id"])
    wf.assign_task(tid, "ap-core", reviewer="ap-architect", qa_agent="ap-qa", assigned_by="human")
    plan = wf.submit_plan(tid, "ap-core", parts=plain_parts(), **_valid_plan_kwargs())
    wf.decide_gate(plan["gate"]["gate_id"], decision="approved", decided_by="human")
    return wf, clock, tid


def _hand_in(wf: WorkflowEngine, clock: Clock, tid: str, summary: str) -> None:
    clock.advance(1)
    wf.submit_work(
        tid,
        "ap-core",
        summary=summary,
        changed_files=["a.py"],
        test_summary="pytest: passed",
        knowledge=NONE,
    )
    clock.advance(1)


def _check(wf: WorkflowEngine, tid: str, by: str, kind: str, verdict: str, **more: Any) -> None:
    wf.submit_review(tid, by, kind=kind, verdict=verdict, summary=f"{kind} {verdict}", **more)


def test_the_hand_in_and_the_verdicts_name_who_and_when(tmp_path: Path) -> None:
    wf, clock, tid = _working(tmp_path)
    assert wf.get_task(tid)["delivered"]["hand_in"] is None

    _hand_in(wf, clock, tid, "Built the page.\n\nMore notes.")
    waiting = wf.get_task(tid)["delivered"]
    assert waiting["hand_in"]["summary"] == "Built the page.\n\nMore notes."
    assert waiting["hand_in"]["by"] == "ap-core"
    assert waiting["hand_in"]["changed_files"] == ["a.py"]
    assert waiting["hand_in"]["test_summary"] == "pytest: passed"
    assert (waiting["review"]["verdict"], waiting["review"]["who"]) == ("", "ap-architect")
    assert (waiting["test"]["verdict"], waiting["test"]["who"]) == ("", "ap-qa")

    _check(wf, tid, "ap-architect", "code_review", "pass")
    _check(wf, tid, "ap-qa", "qa_test", "pass")
    passed = wf.get_task(tid)["delivered"]
    for name, by in (("review", "ap-architect"), ("test", "ap-qa")):
        assert passed[name]["verdict"] == "pass"
        assert passed[name]["by"] == by
        assert passed[name]["at"]
        assert passed[name]["older"] is False


def test_a_verdict_before_the_newest_hand_in_is_never_a_plain_pass(tmp_path: Path) -> None:
    wf, clock, tid = _working(tmp_path)
    _hand_in(wf, clock, tid, "first")
    _check(wf, tid, "ap-architect", "code_review", "pass")
    _check(wf, tid, "ap-qa", "qa_test", "fail")
    failed = wf.get_task(tid)["delivered"]
    assert (failed["test"]["verdict"], failed["test"]["note"]) == ("fail", "qa_test fail")

    _hand_in(wf, clock, tid, "second")
    again = wf.get_task(tid)["delivered"]
    assert again["hand_in"]["summary"] == "second"
    assert (again["review"]["verdict"], again["review"]["older"]) == ("pass", True)
    assert again["test"]["verdict"] == ""


def test_a_moved_pull_request_head_makes_the_pass_older(tmp_path: Path) -> None:
    wf, clock, tid = _working(tmp_path)
    _hand_in(wf, clock, tid, "done")
    pulls = PullService(tmp_path, clock=clock)
    pulls.link(tid, 7, by="ap-core", head_sha=SHA, state="ready", ci="pass")
    _check(wf, tid, "ap-qa", "qa_test", "pass", head_sha=SHA)
    assert wf.get_task(tid)["delivered"]["test"]["older"] is False

    pulls.link(tid, 7, by="ap-core", head_sha=NEW_SHA)
    assert wf.get_task(tid)["delivered"]["test"]["older"] is True


def test_a_verdict_given_only_on_the_pull_request_counts(tmp_path: Path) -> None:
    wf, clock, tid = _working(tmp_path)
    _hand_in(wf, clock, tid, "done")
    pulls = PullService(tmp_path, clock=clock)
    pulls.link(tid, 7, by="ap-core", head_sha=SHA, state="ready", ci="pass")
    pulls.verdict(tid, 7, verdict="PASS", head_sha=SHA, by="ap-qa")
    test = wf.get_task(tid)["delivered"]["test"]
    assert (test["verdict"], test["by"], test["older"]) == ("pass", "ap-qa", False)

    clock.advance(1)
    pulls.verdict(tid, 7, verdict="FAIL", head_sha=SHA, by="ap-qa")
    assert wf.get_task(tid)["delivered"]["test"]["verdict"] == "fail"


def test_a_second_pull_request_that_failed_hides_no_fail(tmp_path: Path) -> None:
    wf, clock, tid = _working(tmp_path)
    _hand_in(wf, clock, tid, "done")
    pulls = PullService(tmp_path, clock=clock)
    pulls.link(tid, 7, by="ap-core", head_sha=SHA, state="ready", ci="pass")
    pulls.link(tid, 8, by="ap-core", head_sha=NEW_SHA, state="ready", ci="pass")
    pulls.verdict(tid, 7, verdict="FAIL", head_sha=SHA, by="ap-qa")
    clock.advance(1)
    pulls.verdict(tid, 8, verdict="PASS", head_sha=NEW_SHA, by="ap-qa")

    assert wf.get_task(tid)["delivered"]["test"]["verdict"] == "fail"
