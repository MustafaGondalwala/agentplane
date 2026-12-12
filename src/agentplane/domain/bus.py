"""Event-bus channel vocabulary.

Ported from the origin plane (provenance in docs/migration.md).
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

# Events the plane emits itself. A caller cannot publish them by hand.
_RESERVED_CHANNELS: Final[tuple[str, ...]] = ("gate", "system")
_RESERVED_KIND_PREFIXES: Final[tuple[str, ...]] = ("gate.", "task.")


def is_reserved_event(channel: str, kind: str) -> bool:
    """True when ``channel`` or ``kind`` belongs to the plane, such as a gate decision."""
    return channel.strip().lower() in _RESERVED_CHANNELS or kind.strip().lower().startswith(
        _RESERVED_KIND_PREFIXES
    )
