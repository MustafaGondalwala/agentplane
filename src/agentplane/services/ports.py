"""Ports: what services need from the outside world, implemented outside the services layer.

Knowledge capture lives in its own service (not in this PR). Tickets reach it through
this port, so the ticket service does not import the knowledge service.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Literal, Protocol, runtime_checkable

# What happened to a suggestion: saved, known (already recorded) or not_saved.
SuggestionOutcome = Literal["saved", "known", "not_saved"]

__all__ = [
    "BackgroundJobs",
    "EmbeddingProvider",
    "KnowledgeSink",
    "ListenerHealth",
    "ListenerHealthFactory",
]


class ListenerHealth(Protocol):
    """Reports listener liveness and when it went down (from pidfile exit/mtime)."""

    def state(self, agent_id: str) -> Mapping[str, Any]:
        """Return ``{"health": "up"|"down"|"hung", "down_since": "<iso>"|None}``."""


ListenerHealthFactory = Callable[[Path], ListenerHealth]
"""Builds the ``ListenerHealth`` of one project from its state directory.

The daemon serves many projects and listener pidfiles live per project, so
interfaces receive a factory instead of one adapter.
"""


class BackgroundJobs(Protocol):
    """Reports crashed background jobs and active ``local-ml`` resource leases."""

    def crashed_jobs(self) -> Mapping[str, Sequence[str]]:
        """Return ``{agent_id: [job_summary, ...]}`` for dead running jobs."""

    def local_ml_agents(self) -> set[str]:
        """Return agent ids currently holding a ``local-ml`` resource lease."""


class EmbeddingProvider(Protocol):
    """Embeds text chunks over HTTP or locally; implemented outside ``services`` (ADR-0006)."""

    @property
    def name(self) -> str:
        """Provider id such as ``stub``, ``ollama``, ``none``."""

    @property
    def dim(self) -> int:
        """Embedding dimensionality."""

    def embed(self, texts: Sequence[str]) -> Sequence[Sequence[float]]:
        """Return one float vector per input string, same order and length."""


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

    def accept_report(
        self,
        conn: sqlite3.Connection,
        *,
        actor: str,
        source: str,
        ref_id: str,
        report: Mapping[str, Any],
        parent_agent: str | None,
        now: str,
    ) -> None:
        """Record a closing knowledge report (candidates + used verdicts)."""


@runtime_checkable
class SuggestionSink(Protocol):
    """A knowledge sink that reports what happened to a suggestion.

    Separate from KnowledgeSink so that the ticket, task and talk services keep their
    ``propose`` contract. Only the MCP caller needs the outcome.
    """

    def suggest(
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
    ) -> SuggestionOutcome:
        """Save a candidate and return ``saved``, ``known`` or ``not_saved``."""
