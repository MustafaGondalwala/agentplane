"""The one throttled background job that keeps existing indexes fresh (ADR-0006 §4)."""

from __future__ import annotations

import hashlib
import logging
import sqlite3
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from agentplane.domain.scan import ScanError
from agentplane.embeddings import get_provider, ollama_ready
from agentplane.embeddings.host import loads_local_model, memory_pressure, model_slot
from agentplane.services import index as index_service

__all__ = ["IndexJob"]

log = logging.getLogger(__name__)

_INTERVAL_S = 300.0
_BATCH_PAUSE_S = 0.5


class IndexJob:
    """Refreshes one repository at a time, off the scheduler thread.

    Only repositories that already have an ``index.db`` are touched, and a model
    is loaded only when that index asked for it. Chunks left without vectors by a
    pause or an Ollama outage are embedded once the model is ready.
    """

    def __init__(
        self,
        *,
        lock_path: Path,
        interval_s: float = _INTERVAL_S,
        clock: Callable[[], float] = time.monotonic,
        pressure: Callable[[], bool] = memory_pressure,
    ) -> None:
        self._lock_path = lock_path
        self._interval_s = interval_s
        self._clock = clock
        self._pressure = pressure
        self._checked: dict[Path, float] = {}
        self._indexed: dict[Path, str] = {}
        self._thread: threading.Thread | None = None

    def refresh(self, repo: Path) -> None:
        """Start a refresh of ``repo`` if it is due and no other one is running."""
        if self._thread is not None and self._thread.is_alive():
            return
        if not (repo / ".agentplane" / "index.db").is_file():
            return
        now = self._clock()
        if repo in self._checked and now - self._checked[repo] < self._interval_s:
            return
        self._checked[repo] = now
        self._thread = threading.Thread(target=self.run, args=(repo,), daemon=True)
        self._thread.start()

    def wait(self, timeout: float | None = None) -> None:
        """Block until the running refresh, if any, has finished."""
        if self._thread is not None:
            self._thread.join(timeout)

    def run(self, repo: Path) -> dict[str, Any] | None:
        """Sync ``repo`` when files changed or vectors are missing; None if skipped or failed."""
        if self._pressure():
            return None
        try:
            fingerprint = _fingerprint(repo)
            unchanged = self._indexed.get(repo) == fingerprint
            state_dir = repo / ".agentplane"
            wanted = index_service.wanted_provider(state_dir)
            behind = bool(index_service.stored_providers(state_dir) - {wanted})
            if unchanged and not (wanted == "ollama" and behind):
                return None
            name = "ollama" if wanted == "ollama" and ollama_ready() else "none"
            if unchanged and name == "none":
                return None
            summary = self._sync(repo, name)
        except (OSError, sqlite3.Error, ScanError, ValueError, RuntimeError) as exc:
            log.warning("background index of %s failed: %s", repo, exc)
            return None
        if summary is not None and not summary["paused"]:
            self._indexed[repo] = fingerprint
        return summary

    def _sync(self, repo: Path, name: str) -> dict[str, Any] | None:
        state_dir = repo / ".agentplane"
        provider = get_provider(name)
        if not loads_local_model(name):
            return index_service.sync_index(repo, state_dir=state_dir, provider=provider)
        with model_slot(self._lock_path) as free:
            if not free:
                return None
            return index_service.sync_index(
                repo,
                state_dir=state_dir,
                provider=provider,
                pause_s=_BATCH_PAUSE_S,
                should_pause=self._pressure,
            )


def _fingerprint(repo: Path) -> str:
    """Tracked paths with their size and modification time."""
    try:
        proc = subprocess.run(  # noqa: S603
            ["git", "-C", str(repo), "ls-files", "-z"],  # noqa: S607
            check=True,
            capture_output=True,
        )
    except subprocess.CalledProcessError as exc:
        raise ScanError(f"git ls-files failed in {repo}: {exc}") from exc
    digest = hashlib.sha256()
    for name in proc.stdout.split(b"\0"):
        if not name:
            continue
        path = repo / name.decode("utf-8", errors="surrogateescape")
        stat = path.stat() if path.is_file() else None
        digest.update(name)
        digest.update(f":{stat.st_mtime_ns}:{stat.st_size};".encode() if stat else b":-;")
    return digest.hexdigest()
