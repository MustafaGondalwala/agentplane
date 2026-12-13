"""Bikes and their condition."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Bike:
    """One bicycle in the fleet."""

    bike_id: str
    frame_size: str
    electric: bool = False
    odometer_km: int = 0


def needs_service(bike: Bike, last_service_km: int) -> bool:
    """A bike is due for maintenance every 500 kilometres."""
    return bike.odometer_km - last_service_km >= 500


def suggest_frame_size(rider_height_cm: int) -> str:
    """Pick a frame for the height of the rider."""
    if rider_height_cm < 165:
        return "S"
    return "M" if rider_height_cm < 180 else "L"
