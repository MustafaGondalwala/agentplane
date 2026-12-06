"""Workflow vocabulary: task states, goal statuses, gate decisions, review kinds and verdicts.

Ported from the origin plane (provenance in docs/migration.md). ``MASTER_IDS`` is configuration and
is not part of the domain.
"""

from __future__ import annotations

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
