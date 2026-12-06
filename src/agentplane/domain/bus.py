"""Event-bus channel vocabulary.

Ported from ``demon:src/agent_plane/bus.py``.
"""

from __future__ import annotations

from typing import Final

VALID_CHANNELS: Final[tuple[str, ...]] = (
    "chat",
    "task",
    "plan",
    "review",
    "qa",
    "gate",
    "alert",
    "goal",
    "system",
    "ask",
    "order",
    "ticket",
    "knowledge",
)
# Channels whose direct (non-broadcast) events wake a listening agent.
WAKE_CHANNELS: Final[tuple[str, ...]] = ("ask", "order", "ticket")
