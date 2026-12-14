"""A task held by its pull requests names who must act; the gate list carries why."""

from __future__ import annotations

from typing import Any

import pytest

from agentplane.services.task_next import held_action


def _pr(number: int = 14, **more: Any) -> dict[str, Any]:
    return {
        "number": number,
        "state": "ready",
        "head_sha": "abc",
        "ci_status": "pass",
        "qa_verdict": "PASS",
        "qa_head_sha": "abc",
        **more,
    }


@pytest.mark.parametrize(
    ("record", "sentence"),
    [
        (_pr(state="draft"), "Waiting for bob to mark pull request #14 ready."),
        (
            _pr(head_sha="def"),
            "Waiting for qa-1 to test pull request #14 again: it changed after the last test.",
        ),
        (_pr(qa_verdict=None, qa_head_sha=None), "Waiting for qa-1 to test pull request #14."),
        (_pr(qa_verdict="FAIL"), "Waiting for bob to fix pull request #14: it failed QA."),
        (_pr(ci_status="fail"), "Waiting for bob to fix the failing CI of pull request #14."),
        (_pr(state="closed"), "Waiting for bob to link an open pull request."),
        (_pr(), ""),
    ],
)
def test_who_must_do_what(record: dict[str, Any], sentence: str) -> None:
    assert held_action([record], worker="bob", tester="qa-1") == sentence


def test_a_failure_comes_before_marking_ready_and_nothing_linked_holds_nothing() -> None:
    records = [_pr(12, state="draft"), _pr(15, ci_status="fail")]
    assert "failing CI of pull request #15" in held_action(records, worker="bob", tester="qa-1")
    assert held_action([], worker="bob", tester="qa-1") == ""
