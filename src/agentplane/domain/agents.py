"""Agent registration vocabulary.

``PLANE_TIERS`` is the origin plane tier list (provenance in docs/migration.md).
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Final

AGENT_ID_RE: Final[re.Pattern[str]] = re.compile(r"\A[a-z0-9][a-z0-9_-]{0,63}\Z")
PLANE_TIERS: Final[tuple[str, ...]] = ("master", "lead", "worker", "human", "qa", "reviewer")

OLD_AFTER: Final[timedelta] = timedelta(days=7)
"""An agent unseen for this long, with no open work, is hidden and may be removed."""


def is_old(last_seen: datetime | None, now: datetime) -> bool:
    """True when ``last_seen`` is ``OLD_AFTER`` or more in the past. Unknown is not old."""
    return last_seen is not None and now - last_seen >= OLD_AFTER


def validate_agent_id(agent_id: str) -> str:
    """Validate an agent id against the safe ``[a-z0-9][a-z0-9_-]{0,63}`` pattern."""
    if not isinstance(agent_id, str) or not AGENT_ID_RE.match(agent_id):
        raise ValueError(
            f"invalid agent id {agent_id!r}: use 1-64 lowercase letters, digits, '-' or '_', "
            "starting with a letter or digit"
        )
    return agent_id
