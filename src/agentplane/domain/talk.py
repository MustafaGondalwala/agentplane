"""Thread vocabulary and turn rules for ask and order threads.

Ported from the origin plane (provenance in docs/migration.md). The asker-settles-thread fix
(ticket ``tkt_9c8485d4b6``) is a service change and is not made here.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

THREAD_KINDS: Final[tuple[str, ...]] = ("ask", "order")
THREAD_STATUSES: Final[tuple[str, ...]] = ("open", "answered", "escalated", "closed")
REPLY_STATUSES: Final[tuple[str, ...]] = ("working", "blocked", "done", "answered", "declined")
SETTLING_STATUSES: Final[tuple[str, ...]] = ("done", "answered", "declined")
HUMAN: Final = "human"

__all__ = [
    "HUMAN",
    "REPLY_STATUSES",
    "SETTLING_STATUSES",
    "THREAD_KINDS",
    "THREAD_STATUSES",
    "turn_for",
]


def turn_for(th: Mapping[str, Any], last: Mapping[str, Any] | None, agent_id: str) -> str | None:
    """Return what ``agent_id`` should do on this thread: reply, close, moderate, or None (wait)."""
    status = th["status"]
    if status == "closed":
        return None
    if status == "escalated":
        return "moderate"
    if status == "answered":
        return "close" if th["from_agent"] == agent_id else None
    last_author = (last or {}).get("author")
    last_status = (last or {}).get("status_line")
    if agent_id == th["to_agent"]:
        return "reply" if last_author != agent_id else None
    if agent_id == th["from_agent"]:
        # The receiver is still working -> wait; blocked -> the asker must unblock it.
        return "reply" if last_author == th["to_agent"] and last_status == "blocked" else None
    return None
