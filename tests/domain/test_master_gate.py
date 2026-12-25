"""Each rule alone keeps the gate with the human and says why."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from agentplane.domain.master_gate import Facts, Verdict, refusals, shared_files

HEAD = "a" * 40
SMALL = {"size": "small", "reason": "Small."}
RECORD: dict[str, Any] = {
    "number": 7,
    "state": "ready",
    "head_sha": HEAD,
    "ci_status": "pass",
    "linked_by": "tester",
    "qa_verdict": "PASS",
    "qa_head_sha": HEAD,
}


def _facts(gate_type: str) -> Facts:
    return Facts(
        gate_type=gate_type,
        approver="boss",
        approver_is_master=True,
        permission="approve",
        assignee="worker",
        plan_authors=["worker"],
        size=SMALL,
        plan_checks=(13, 13),
        shared=[],
        review=Verdict("critic", True, HEAD),
        test=Verdict("tester", True, HEAD),
        pulls=[RECORD],
        remote_head=HEAD,
    )


PLAN = _facts("plan_approval")
RESULT = _facts("final_go_ahead")


def _pull(**changes: Any) -> dict[str, Any]:
    return {"pulls": [{**RECORD, **changes}]}


def test_nothing_is_refused_when_every_check_passes() -> None:
    assert refusals(PLAN) == []
    assert refusals(RESULT) == []
    assert refusals(replace(PLAN, permission="approve_and_merge")) == []


@pytest.mark.parametrize(
    ("changes", "words"),
    [
        ({"permission": "off"}, "permission is off"),
        ({"permission": None}, "permission is off"),
        ({"approver_is_master": False}, "is not the master"),
        ({"assignee": None}, "Nobody is named"),
        ({"assignee": "boss"}, "master's own work"),
        ({"plan_authors": ["boss"]}, "master's own work"),
        ({"size": None}, "could not be measured"),
        ({"size": {"size": "big", "reason": "Big: 9 files."}}, "Big: 9 files."),
    ],
)
def test_one_failing_check_of_both_gates(changes: dict[str, Any], words: str) -> None:
    for facts in (PLAN, RESULT):
        found = refusals(replace(facts, **changes))
        assert len(found) == 1, found
        assert words in found[0]


@pytest.mark.parametrize(
    ("changes", "words"),
    [
        ({"plan_checks": None}, "plan check did not pass"),
        ({"plan_checks": (12, 13)}, "plan check did not pass"),
        ({"plan_checks": (7, 7)}, "plan check did not pass"),
        ({"shared": None}, "could not be read"),
        ({"shared": ["a.py is also in the open plan of task_x"]}, "Plans overlap"),
    ],
)
def test_one_failing_check_of_a_plan(changes: dict[str, Any], words: str) -> None:
    found = refusals(replace(PLAN, **changes))
    assert len(found) == 1, found
    assert words in found[0]


@pytest.mark.parametrize(
    ("changes", "words"),
    [
        ({"plan_waiting": True}, "still waits at Gate 1"),
        ({"ci_required": False}, "CI is switched off"),
        ({"review": None}, "No code review has passed"),
        ({"review": Verdict("critic", False, HEAD)}, "No code review has passed"),
        ({"review": Verdict("worker", True, HEAD)}, "by the worker"),
        ({"review": Verdict("tester", True, HEAD)}, "same agent"),
        ({"review": Verdict("critic", True, "")}, "does not name the current head"),
        ({"review": Verdict("critic", True, "b" * 40)}, "does not name the current head"),
        ({"test": None}, "No test has passed"),
        ({"test": Verdict("boss", True, HEAD)}, "test is by the master"),
        ({"test": Verdict("tester", True, "b" * 40)}, "test does not name"),
        ({"pulls": None}, "could not be read"),
        ({"pulls": []}, "exactly one open pull request"),
        ({"pulls": [RECORD, {**RECORD, "number": 8}]}, "exactly one open pull request"),
        (_pull(state="draft"), "not marked ready"),
        (_pull(ci_status="pending"), "no passing CI"),
        (_pull(ci_status=None), "no passing CI"),
        (_pull(linked_by="worker"), "recorded by the worker"),
        (_pull(linked_by="boss"), "recorded by the worker or the master"),
        (_pull(qa_head_sha="b" * 40), "no test pass on its current head"),
        (_pull(qa_verdict=None), "no test pass on its current head"),
        ({"remote_head": None}, "could not be confirmed"),
        ({"remote_head": "b" * 40}, "could not be confirmed"),
    ],
)
def test_one_failing_check_of_a_result(changes: dict[str, Any], words: str) -> None:
    found = refusals(replace(RESULT, **changes))
    assert found, changes
    assert any(words in sentence for sentence in found), found


def test_a_head_that_is_not_recorded_is_refused() -> None:
    assert "no head commit" in refusals(replace(RESULT, **_pull(head_sha="")))[0]


def test_a_gate_of_another_kind_is_never_the_masters() -> None:
    assert "does not decide" in refusals(replace(PLAN, gate_type="other"))[0]


def test_shared_files_sees_folders_and_globs() -> None:
    others = [{"task_id": "task_b", "files": ["src/app", "docs/*.md"]}]
    assert shared_files(["src/app/a.py"], others) == [
        "src/app/a.py is also in the open plan of task_b"
    ]
    assert shared_files(["docs/x.md"], others)
    assert shared_files(["src/apple.py"], others) == []
