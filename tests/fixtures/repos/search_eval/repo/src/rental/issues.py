"""Damage reports from riders."""

from __future__ import annotations

CATEGORIES = ("flat tyre", "broken brake", "loose chain", "missing light")


def report_issue(bike_id: str, category: str, photo: str = "") -> dict[str, str]:
    """Record a fault and take the bike out of service."""
    if category not in CATEGORIES:
        raise ValueError(f"unknown category: {category}")
    return {"bike": bike_id, "category": category, "photo": photo, "state": "blocked"}


def priority(category: str) -> int:
    """Brake faults are repaired first."""
    return 0 if category == "broken brake" else 1
