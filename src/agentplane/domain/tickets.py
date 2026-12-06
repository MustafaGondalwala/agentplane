"""Ticket vocabulary: states, terminal states, severities and concern statuses.

Ported from ``demon:src/agent_plane/tickets.py``.
"""

from __future__ import annotations

from typing import Final

TICKET_STATES: Final[tuple[str, ...]] = (
    "reported",
    "triaged",
    "assigned",
    "fixing",
    "fixed",
    "verified",
    "closed",
    "rejected",
    "duplicate",
)
TERMINAL_STATES: Final[tuple[str, ...]] = ("closed", "rejected", "duplicate")
SEVERITIES: Final[tuple[str, ...]] = ("blocker", "major", "minor", "trivial")
CONCERN_STATUSES: Final[tuple[str, ...]] = ("open", "accepted", "declined")
