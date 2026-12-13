"""Starting and ending rides."""

from __future__ import annotations

from datetime import datetime


class Ride:
    """A trip from unlock to lock."""

    def __init__(self, rider_id: str, bike_id: str, started: datetime) -> None:
        self.rider_id = rider_id
        self.bike_id = bike_id
        self.started = started
        self.ended: datetime | None = None


def start_ride(rider_id: str, bike_id: str, now: datetime, open_rides: list[Ride]) -> Ride:
    """Refuse a second bike while the rider still has one out."""
    if any(r.rider_id == rider_id and r.ended is None for r in open_rides):
        raise RuntimeError("rider already has an active ride")
    ride = Ride(rider_id, bike_id, now)
    open_rides.append(ride)
    return ride


def end_ride(ride: Ride, now: datetime) -> int:
    """Close the trip and return its duration in whole minutes, rounded up."""
    ride.ended = now
    seconds = int((now - ride.started).total_seconds())
    return (seconds + 59) // 60
