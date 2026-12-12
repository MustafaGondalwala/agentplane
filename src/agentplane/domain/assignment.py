"""Choose an owner for a ready work item. Pure: no I/O and no process launch.

The module lead wins when that agent is eligible. Otherwise the least-loaded
agent whose role matches the module wins. Only a listener that is up is eligible.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

__all__ = ["ELIGIBLE_TIERS", "Candidate", "Proposal", "propose_owner"]

ELIGIBLE_TIERS: Final[tuple[str, ...]] = ("lead", "worker")


@dataclass(frozen=True, slots=True)
class Candidate:
    """One registered agent the proposer may consider."""

    agent_id: str
    role: str
    tier: str
    listener: str
    load: int


@dataclass(frozen=True, slots=True)
class Proposal:
    """``owner`` is null when nobody is eligible. ``reason`` says why."""

    owner: str | None
    reason: str


def propose_owner(
    *,
    module_lead: str | None,
    module_role: str,
    candidates: Sequence[Candidate],
) -> Proposal:
    """Pick an owner. Ties break by agent id so the choice is stable."""
    eligible = [item for item in candidates if _eligible(item, module_role)]
    if not eligible:
        return Proposal(None, "no eligible agent")
    lead = (module_lead or "").strip()
    for item in eligible:
        if lead and item.agent_id == lead:
            return Proposal(item.agent_id, "module lead")
    chosen = min(eligible, key=lambda item: (item.load, item.agent_id))
    return Proposal(chosen.agent_id, "least loaded matching role")


def _eligible(candidate: Candidate, module_role: str) -> bool:
    if candidate.tier not in ELIGIBLE_TIERS:
        return False
    if candidate.role != module_role:
        return False
    return candidate.listener == "up"
