"""The five plain parts every plan opens with (task_18afcd8d70), for test plans."""

from __future__ import annotations

from typing import Any


def plain_parts(**overrides: str) -> dict[str, Any]:
    """A valid set of parts with one try-it check; a test overrides a part to break it."""
    parts: dict[str, Any] = {
        "for_you": "The plan says what changes for you in one plain sentence.",
        "notice": "A plan without a part is refused, and the part is named.",
        "risk_and_undo": "A risk is named; undo by reverting the check.",
        "proof": "The planned tests show it.",
        "not_included": "The dashboard display is not included.",
        "try": [
            {
                "do": "Send a plan without one of the parts.",
                "expect": "It is refused and the part is named.",
                "input": "wrong",
            }
        ],
    }
    parts.update(overrides)
    return parts


def plain_risks() -> list[str]:
    """One named risk, which the plan check requires (its undo is in risk_and_undo)."""
    return ["the change may break a caller; undo by reverting the commit"]
