"""Where bikes may be left."""

from __future__ import annotations

import math


def distance_m(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Great-circle distance between two latitude and longitude points."""
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2
    h += math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 6_371_000 * 2 * math.asin(math.sqrt(h))


def inside_service_area(point: tuple[float, float], centre: tuple[float, float]) -> bool:
    """Parking is allowed within three kilometres of the city centre."""
    return distance_m(point, centre) <= 3000


def nearest_station(point: tuple[float, float], stations: dict[str, tuple[float, float]]) -> str:
    """The closest dock to walk to."""
    return min(stations, key=lambda name: distance_m(point, stations[name]))
