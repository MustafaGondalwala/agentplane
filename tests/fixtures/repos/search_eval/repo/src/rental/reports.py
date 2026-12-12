"""Numbers for the operator."""

from __future__ import annotations

import csv
from pathlib import Path


def revenue_by_day(charges: list[tuple[str, int]]) -> dict[str, int]:
    """Sum the money taken on each date."""
    totals: dict[str, int] = {}
    for day, cents in charges:
        totals[day] = totals.get(day, 0) + cents
    return totals


def export_csv(rows: list[tuple[str, int]], path: Path) -> None:
    """Write a spreadsheet the accountant can open."""
    with path.open("w", newline="") as handle:
        csv.writer(handle).writerows([("day", "cents"), *rows])


def busiest_hour(start_hours: list[int]) -> int:
    """The hour of day with the most departures."""
    return max(set(start_hours), key=start_hours.count)
