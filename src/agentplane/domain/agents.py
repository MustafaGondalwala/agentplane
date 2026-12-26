"""Agent registration vocabulary.

``PLANE_TIERS`` is the origin plane tier list (provenance in docs/migration.md).
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Final

AGENT_ID_RE: Final[re.Pattern[str]] = re.compile(r"\A[a-z0-9][a-z0-9_-]{0,63}\Z")
PLANE_TIERS: Final[tuple[str, ...]] = ("master", "lead", "worker", "human", "qa", "reviewer")

OLD_AFTER: Final[timedelta] = timedelta(days=7)
"""An agent unseen for this long, with no open work, is hidden and may be removed."""


FINISHED: Final = "finished"
"""The status, and the metadata key, of an agent whose work a master says is done."""


@dataclass(frozen=True)
class FinishFacts:
    """What is known about an agent when someone wants to finish it."""

    agent_id: str
    actor: str
    by_human: bool
    is_master: bool = False
    quarantined: bool = False
    named_in: str = ""
    """The setting that names it, or empty."""
    waits_for_human: tuple[str, ...] = ()
    from_a_master: bool = True
    """Whether a master gave it work."""
    unsaved: str = ""
    """Where it has unsaved work and how much, or empty."""
    open_work: tuple[str, ...] = ()
    busy: bool = False
    owes_handover: bool = False
    """It can still be reached and has written no handover for its last work."""


def finished_record(agent: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """When, by whom and with which handover an agent was finished; None when it was not."""
    metadata = agent.get("metadata")
    record = metadata.get(FINISHED) if isinstance(metadata, Mapping) else None
    return record if isinstance(record, Mapping) else None


def finish_refusal(facts: FinishFacts) -> str | None:
    """Why the agent may not be finished, the first reason that applies, or None.

    The human may finish a master or an agent no master gave work to, and needs no
    handover. Every other limit holds for the human too.
    """
    checks = (
        (facts.actor == facts.agent_id, "you cannot finish yourself"),
        (facts.is_master and not facts.by_human, "only the human can finish a master"),
        (facts.quarantined, "it is quarantined; release it first"),
        (
            bool(facts.named_in),
            f"it is named in the setting {facts.named_in}; the human names another first",
        ),
        (
            bool(facts.waits_for_human),
            f"it waits for the human: {', '.join(facts.waits_for_human)}",
        ),
        (
            not facts.from_a_master and not facts.by_human,
            "no master gave it work; only the human can finish it",
        ),
        (
            bool(facts.unsaved),
            f"unsaved work in {facts.unsaved}. It commits and pushes, or you name who saves it",
        ),
        (
            bool(facts.open_work),
            f"it has open work: {', '.join(facts.open_work)}; reassign it first",
        ),
        (facts.busy, "it is busy; try again when it stops"),
        (
            facts.owes_handover and not facts.by_human,
            "ask it to run agentplane checkpoint first",
        ),
    )
    return next((reason for applies, reason in checks if applies), None)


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
