"""Count successful ``skill show`` runs for one project."""

from __future__ import annotations

from pathlib import Path

from agentplane.services.clock import Clock, iso, utc_now
from agentplane.storage.db import read_connection, write_connection
from agentplane.storage.repositories import skill_counts as repo

__all__ = ["counts", "record_show"]


def record_show(
    state_dir: Path,
    skill: str,
    agent_id: str,
    *,
    clock: Clock = utc_now,
) -> None:
    """Store one successful show. The caller decides whether a missing project skips this."""
    with write_connection(state_dir) as conn:
        repo.insert_show(conn, skill=skill, agent_id=agent_id, shown_at=iso(clock()))


def counts(state_dir: Path) -> dict[str, int]:
    """How many times each skill has been shown in this project."""
    with read_connection(state_dir) as conn:
        return repo.counts(conn)
