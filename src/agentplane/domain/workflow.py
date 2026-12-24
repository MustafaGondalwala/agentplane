"""Workflow vocabulary: task states, goal statuses, gate decisions, review kinds and verdicts.

Ported from the origin plane (provenance in docs/migration.md). ``MASTER_IDS`` is configuration and
is not part of the domain.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Final

TASK_STATES: Final[tuple[str, ...]] = (
    "intake",
    "assigned",
    "planning",
    "plan_review",
    "in_progress",
    "in_review",
    "final_gate",
    "done",
    "blocked",
    "cancelled",
)
GOAL_STATUSES: Final[tuple[str, ...]] = ("todo", "doing", "blocked", "done", "cancelled")
GATE_DECISIONS: Final[tuple[str, ...]] = ("approved", "changes_requested", "rejected")
REVIEW_KINDS: Final[tuple[str, ...]] = ("code_review", "qa_test")
REVIEW_VERDICTS: Final[tuple[str, ...]] = ("pass", "fail", "changes_requested")

_PLACEHOLDER = re.compile(r"<[^<>]*>")
_ITEM_SHOWN = 80
_ITEMS_NAMED = 5


def evidence_refusal(test_plan: Sequence[object], tests: str) -> str | None:
    """Why a hand-in lacks evidence, or None when every test plan item has its line.

    Line ``n`` of ``tests`` answers item ``n``: the command and what it showed. An empty
    line, or one that is only a ``<...>`` placeholder, answers nothing. Only the count
    can be checked, not that a command was run.
    """
    lines = [line.strip() for line in tests.rstrip().splitlines()]
    missing = [
        (number, " ".join(str(item).split()))
        for number, item in enumerate(test_plan, start=1)
        if number > len(lines) or not lines[number - 1] or _PLACEHOLDER.fullmatch(lines[number - 1])
    ]
    if not missing:
        return None
    named = "; ".join(f"{number}. {item[:_ITEM_SHOWN]}" for number, item in missing[:_ITEMS_NAMED])
    more = f"; and {len(missing) - _ITEMS_NAMED} more" if len(missing) > _ITEMS_NAMED else ""
    return (
        "--tests needs one line per test plan item, in order: the command and what it showed. "
        f"No line for: {named}{more}. next: give --tests one value per item"
    )
