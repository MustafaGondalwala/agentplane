"""Ports: what services need from the outside world, implemented outside the services layer.

Knowledge capture lives in its own service (not in this PR). Tickets reach it through
this port, so the ticket service does not import the knowledge service.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from typing import Protocol

__all__ = ["KnowledgeSink"]


class KnowledgeSink(Protocol):
    """Receives knowledge events from the ticket service, inside the caller's transaction."""

    def note_changed(
        self,
        conn: sqlite3.Connection,
        *,
        actor: str,
        files: Sequence[str],
        source: str,
        ref_id: str,
        now: str,
    ) -> None:
        """Record that files changed for a reason (for example a ticket fix)."""

    def propose(
        self,
        conn: sqlite3.Connection,
        *,
        source: str,
        ref_id: str,
        author: str,
        title: str,
        summary: str,
        kind_hint: str,
        evidence: Sequence[str],
        now: str,
    ) -> None:
        """Propose a knowledge entry (for example the lesson from a verified fix)."""
