"""One line of evidence for each item of the approved test plan."""

from __future__ import annotations

import pytest

from agentplane.domain.workflow import evidence_refusal

PLAN = ["ruff", "pytest", "manual run"]


@pytest.mark.parametrize(
    "tests", ["a: ok\nb: ok\nc: ok", "a: ok\r\nb: 3 passed <1s\r\nc: ok\n\n", "1\n2\n3\nextra"]
)
def test_a_line_for_every_item_is_accepted(tests: str) -> None:
    assert evidence_refusal(PLAN, tests) is None


@pytest.mark.parametrize(
    ("tests", "named"),
    [
        ("", "No line for: 1. ruff; 2. pytest; 3. manual run."),
        ("a: ok\nb: ok", "No line for: 3. manual run."),
        ("a: ok\n\nc: ok", "No line for: 2. pytest."),
        ("a: ok\n   \nc: ok", "No line for: 2. pytest."),
        ("a: ok\n<command: what it showed>\nc: ok", "No line for: 2. pytest."),
    ],
)
def test_a_missing_empty_or_placeholder_line_names_its_item(tests: str, named: str) -> None:
    refusal = evidence_refusal(PLAN, tests)

    assert refusal is not None
    assert named in refusal


def test_a_long_plan_is_summed_up_and_an_item_cannot_start_a_line() -> None:
    refusal = evidence_refusal(["x\nnext: run this " + "y" * 200, *"bcdefg"], "")

    assert refusal is not None
    assert "\n" not in refusal
    assert "and 2 more" in refusal
    assert len(refusal) < 500


def test_a_plan_with_no_items_asks_for_nothing() -> None:
    assert evidence_refusal([], "") is None
