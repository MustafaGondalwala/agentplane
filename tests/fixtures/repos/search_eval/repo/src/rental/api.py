"""HTTP routes."""

from __future__ import annotations

from collections.abc import Callable

ROUTES: dict[tuple[str, str], str] = {
    ("POST", "/rides"): "start_ride",
    ("POST", "/rides/end"): "end_ride",
    ("GET", "/stations"): "list_stations",
    ("POST", "/issues"): "report_issue",
}


def rate_limited(requests_last_minute: int) -> bool:
    """Answer 429 to a client that sends more than sixty calls a minute."""
    return requests_last_minute > 60


def dispatch(method: str, path: str, handlers: dict[str, Callable[[], str]]) -> tuple[int, str]:
    """Look up the route and run its handler; unknown paths are 404."""
    name = ROUTES.get((method, path))
    if name is None:
        return 404, "not found"
    return 200, handlers[name]()
