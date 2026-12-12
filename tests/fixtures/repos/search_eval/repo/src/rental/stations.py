"""Docking stations and how full they are."""

from __future__ import annotations


class Station:
    """A dock with a fixed number of slots."""

    def __init__(self, name: str, slots: int) -> None:
        self.name = name
        self.slots = slots
        self.parked: set[str] = set()

    def dock(self, bike_id: str) -> None:
        """Return a bike to a free slot, or refuse when the station is full."""
        if len(self.parked) >= self.slots:
            raise StationFullError(self.name)
        self.parked.add(bike_id)

    def undock(self, bike_id: str) -> None:
        """Release a bike to a rider."""
        self.parked.remove(bike_id)


class StationFullError(Exception):
    """No empty slot is left."""


def rebalance_plan(stations: list[Station]) -> list[tuple[str, str]]:
    """Pairs of (crowded, empty) stations for the van to move bikes between."""
    crowded = [s.name for s in stations if len(s.parked) > s.slots * 0.8]
    empty = [s.name for s in stations if len(s.parked) < s.slots * 0.2]
    return list(zip(crowded, empty, strict=False))
