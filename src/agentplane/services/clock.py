"""Clock, identifiers and small text helpers shared by services.

The clock is injected so tests can fix time. Production uses UTC.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime

__all__ = ["Clock", "clip", "hhmm", "iso", "new_id", "parse_iso", "utc_now"]

Clock = Callable[[], datetime]


def utc_now() -> datetime:
    return datetime.now(UTC)


def iso(moment: datetime) -> str:
    return moment.isoformat()


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}"


def parse_iso(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw)
    except (TypeError, ValueError):
        return None


def hhmm(raw: str | None) -> str:
    moment = parse_iso(raw)
    return moment.strftime("%H:%M UTC") if moment else "?"


def clip(text: str | None, n: int = 140) -> str:
    flat = " ".join(str(text or "").split())
    return flat if len(flat) <= n else flat[: n - 1] + "…"
