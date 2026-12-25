"""Activity-monitor vocabulary and the pure filter for inbox items.

Ported from the origin plane (provenance in docs/migration.md). The stuck rules that read the
database (``_conditions``, ``_evaluate``) move to ``services/monitor.py`` in PR-3,
together with the ``deaf`` fix (ticket ``tkt_11df7bb9a9``).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Final

FIELDS: Final[tuple[str, ...]] = ("ts", "sid", "ag", "ev", "tool", "tuid", "ms", "nt", "rt")
RULES: Final[tuple[str, ...]] = (
    "silent",
    "long_tool",
    "waiting",
    "deaf",
    "bg_crashed",
    "stale",
    "host",
)
INBOX_RULES: Final[tuple[str, ...]] = ("silent", "long_tool", "waiting", "deaf", "bg_crashed")
# Hook event (after per-runtime mapping) -> activity state.
STATE_FOR: Final[Mapping[str, str]] = {
    "session_start": "idle",
    "prompt": "busy",
    "pre_tool": "in_tool",
    "post_tool": "busy",
    "tool_fail": "busy",
    "stop": "idle",
    "session_end": "offline",
}
RAW_RETENTION_DAYS: Final = 7
ROLLUP_RETENTION_DAYS: Final = 30
FYI_RETENTION_DAYS: Final = 90
# A listener exits on every wake and starts again, and a chat works in between: so much
# silence is normal, and says nothing about the agent.
LISTENING_WINDOW_MINUTES: Final = 10.0


def listening(health: object, *, ended_min_ago: float) -> bool:
    """True when a listener runs now, or ended within the window."""
    return health == "up" or ended_min_ago < LISTENING_WINDOW_MINUTES


def recently_active(*ages_min: float) -> bool:
    """True when the last command or hook event of an agent is within the window."""
    return any(age < LISTENING_WINDOW_MINUTES for age in ages_min)


AGENT_STATUSES: Final[tuple[str, ...]] = ("working", "waiting", "not reachable", "gone")
"""The one status of an agent, from what it did; what it declares does not count."""
GONE_AFTER_MINUTES: Final = 24 * 60.0
# A summary of quiet agents wakes the master at most this often.
ALARM_SUMMARY_MINUTES: Final = 30.0
SUMMARISED_RULES: Final[tuple[str, ...]] = ("deaf", "stale")


def agent_status(
    *,
    state: str,
    listener_up: bool,
    listening_now: bool,
    active_age_min: float,
    ended: bool,
) -> str:
    """One of ``AGENT_STATUSES``.

    ``state`` is the hook state (``unknown`` without hooks), ``listener_up`` counts a
    listener that just ended, ``listening_now`` only one that runs, ``active_age_min`` is
    the age of the last command or hook event, ``ended`` means the session ended after it.
    """
    if state in ("busy", "in_tool"):
        return "working"
    if ended:
        return "gone"
    if (state == "waiting_human" and active_age_min < GONE_AFTER_MINUTES) or (
        listening_now and state == "idle"
    ):
        return "waiting"
    if recently_active(active_age_min):
        return "working"
    if listener_up:
        return "waiting"
    if active_age_min >= GONE_AFTER_MINUTES:
        return "gone"
    return "not reachable"


def personal_items(items: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """Keep only inbox items that one specific agent must act on.

    Shared master work (triage or close a ticket, moderate a thread) is excluded: any
    master can take it, so one absent master is not "deaf".
    """
    return [
        it
        for it in items
        if not (
            it.get("action") == "moderate"
            or (it.get("kind") == "ticket" and it.get("action") in ("triage", "close"))
        )
    ]
