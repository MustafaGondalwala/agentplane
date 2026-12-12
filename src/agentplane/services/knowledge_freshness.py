"""Re-check knowledge evidence when a project's ``HEAD`` moves (lane C3).

The daemon calls :meth:`FreshnessSweeper.tick` for every project. Cited lines are
hashed from the committed content, so an uncommitted edit flags nothing. No model
is called and no entry is rewritten: drifted entries get a ``needs_review`` event.
"""

from __future__ import annotations

import logging
import sqlite3
import subprocess
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from agentplane.domain.knowledge import CHANNEL
from agentplane.services import bus
from agentplane.services.clock import Clock, iso, utc_now
from agentplane.services.knowledge import KnowledgeStore
from agentplane.storage.db import write_connection
from agentplane.storage.repositories import settings as settings_repo

__all__ = ["FreshnessSweeper"]

_log = logging.getLogger(__name__)
_INTERVAL = timedelta(seconds=60)
_GIT_TIMEOUT_S = 10.0


class FreshnessSweeper:
    """Sweeps one project's evidence at most once a minute, and only for a new commit."""

    def __init__(self, *, clock: Clock = utc_now) -> None:
        self._clock = clock
        self._checked_at: datetime | None = None
        self._swept_head: str | None = None

    def tick(self, store: KnowledgeStore, repo_path: Path) -> list[dict[str, Any]]:
        """Return the entries flagged by this call, usually none.

        Does nothing without an entries file or outside a git checkout. The swept
        commit is kept in memory, so a daemon restart sweeps once. A failure is
        logged and the same commit is tried again a minute later.
        """
        now = self._clock()
        if self._checked_at is not None and now - self._checked_at < _INTERVAL:
            return []
        self._checked_at = now
        if not store.entries_path.is_file():
            return []
        try:
            head = _head(repo_path)
            if head is None or head == self._swept_head:
                return []
            flagged = store.sweep_evidence(repo_path, reader=_committed_reader(repo_path, head))
            if flagged:
                _announce(store.state_dir, flagged, now=iso(now))
        except (OSError, sqlite3.Error, ValueError, subprocess.SubprocessError) as exc:
            _log.warning("knowledge sweep failed for %s: %s", repo_path, exc)
            return []
        self._swept_head = head
        return flagged


def _git(repo_path: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    # Fixed argv, no shell; paths reach git only inside a "<commit>:./<path>" argument.
    return subprocess.run(  # noqa: S603
        ["git", "-C", str(repo_path), *args],  # noqa: S607
        check=False,
        capture_output=True,
        timeout=_GIT_TIMEOUT_S,
    )


def _head(repo_path: Path) -> str | None:
    """The commit ``HEAD`` names, or ``None`` when there is no checkout or no commit."""
    proc = _git(repo_path, "rev-parse", "--verify", "--quiet", "HEAD^{commit}")
    return proc.stdout.decode("ascii").strip() if proc.returncode == 0 else None


def _committed_reader(repo_path: Path, head: str) -> Callable[[str], str | None]:
    def read(path: str) -> str | None:
        proc = _git(repo_path, "cat-file", "blob", f"{head}:./{path}")
        return proc.stdout.decode("utf-8", errors="replace") if proc.returncode == 0 else None

    return read


def _announce(state_dir: Path, flagged: Sequence[dict[str, Any]], *, now: str) -> None:
    """Tell the ``knowledge_agent`` setting, when set, which entries to re-verify."""
    ids = [str(row["id"]) for row in flagged]
    with write_connection(state_dir) as conn:
        curator = settings_repo.get_setting(conn, "knowledge_agent")
        if not curator:
            return
        bus.publish(
            conn,
            channel=CHANNEL,
            from_agent="agent_plane",
            to_agent=curator,
            kind="knowledge.needs_review",
            summary=f"{len(ids)} knowledge entries need review: {', '.join(ids[:5])}",
            payload={"ids": ids},
            now=now,
        )
