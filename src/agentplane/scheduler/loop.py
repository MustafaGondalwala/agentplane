"""Deterministic scheduler loop: talk sweeps, ticket nudges, monitor sweeps, and controller hook."""

from __future__ import annotations

import logging
import sqlite3
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from agentplane.cli.project import (
    knowledge_store,
    list_projects,
    unreadable_reason,
)
from agentplane.services import controller, finishing, monitor, usage
from agentplane.services.clock import Clock, utc_now
from agentplane.services.knowledge import KnowledgeStore
from agentplane.services.knowledge_freshness import FreshnessSweeper
from agentplane.services.notify import DesktopNotify
from agentplane.services.ports import BackgroundJobs, KnowledgeSink, ListenerHealthFactory
from agentplane.services.talk import Talk
from agentplane.services.tickets import TicketDesk
from agentplane.storage.db import database_file
from agentplane.storage.migrations import NewerDatabaseError, OlderDatabaseError

__all__ = ["DaemonScheduler"]

log = logging.getLogger(__name__)


class DaemonScheduler:
    """Runs periodic deterministic sweeps across every registered project."""

    def __init__(
        self,
        *,
        config_path: Path | None = None,
        interval_s: float = 10.0,
        clock: Clock | None = None,
        knowledge: KnowledgeSink | None = None,
        listeners: ListenerHealthFactory | None = None,
        background_jobs: BackgroundJobs | None = None,
        controller_tick: Callable[[Path], None] | None = None,
        index_refresh: Callable[[Path], None] | None = None,
        desktop_notify: DesktopNotify | None = None,
    ) -> None:
        self._config_path = config_path
        self._interval_s = max(0.1, float(interval_s))
        self._clock = clock or utc_now
        self._knowledge = knowledge
        self._newer_logged: set[str] = set()
        self._older_logged: set[str] = set()
        self._unreadable_logged: set[str] = set()
        self._listeners = listeners
        self._background_jobs = background_jobs
        self._controller_tick = controller_tick
        self._index_refresh = index_refresh
        self._desktop_notify = desktop_notify
        self._freshness: dict[str, FreshnessSweeper] = {}
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def tick_once(self) -> dict[str, Any]:
        """Run one deterministic sweep pass across all registered projects."""
        summary: dict[str, Any] = {"projects": {}}
        for rec in list_projects(self._config_path):
            reason = unreadable_reason(rec.state_dir)
            if reason:
                # Skipped until it can be read again; logged once, not on every sweep.
                if rec.id not in self._unreadable_logged:
                    self._unreadable_logged.add(rec.id)
                    log.warning(
                        "scheduler skips project %s, which cannot be read: %s", rec.id, reason
                    )
                summary["projects"][rec.id] = {"skipped": "unreadable"}
                continue
            self._unreadable_logged.discard(rec.id)
            try:
                if (rec.repo_path / ".agentplane").is_symlink():
                    log.warning("skipping project %s: .agentplane is a symlink", rec.id)
                    continue
                if not database_file(rec.state_dir).exists():
                    continue
                if self._index_refresh is not None:
                    self._index_refresh(rec.repo_path)
                sink = self._knowledge or knowledge_store(
                    rec.repo_path, rec.state_dir, clock=self._clock
                )
                t_svc = Talk(rec.state_dir, knowledge=sink, clock=self._clock)
                overdue = t_svc.sweep_overdue()
                talk_nudges = t_svc.sweep_nudges()
                tk_nudges = TicketDesk(
                    rec.state_dir, knowledge=sink, clock=self._clock
                ).sweep_nudges()
                listener_health = (
                    None if self._listeners is None else self._listeners(rec.state_dir)
                )
                mon = monitor.sweep(
                    state_dir=rec.state_dir,
                    clock=self._clock,
                    listener_health=listener_health,
                    background_jobs=self._background_jobs,
                )
                ctrl: dict[str, Any]
                if self._controller_tick is not None:
                    self._controller_tick(rec.state_dir)
                    ctrl = {"items": [], "dispatched": []}
                else:
                    ctrl = controller.reconcile(
                        rec.state_dir,
                        clock=self._clock,
                        listener_health=listener_health,
                        background_jobs=self._background_jobs,
                        apply=True,
                        project_id=rec.id,
                        repo_path=rec.repo_path,
                    )
                finishing.remove_finished(rec.state_dir, clock=self._clock)
                try:
                    usage.collect(rec.state_dir, clock=self._clock)
                except Exception as exc:  # noqa: BLE001 - counting must not end the sweep
                    # The type only: a message could quote a transcript path.
                    log.warning("token counting failed for %s: %s", rec.id, type(exc).__name__)
                flagged: list[dict[str, Any]] = []
                if isinstance(sink, KnowledgeStore):
                    sweeper = self._freshness.setdefault(
                        rec.id, FreshnessSweeper(clock=self._clock)
                    )
                    flagged = sweeper.tick(sink, rec.repo_path)
                summary["projects"][rec.id] = {
                    "knowledge_flagged": len(flagged),
                    "overdue": overdue,
                    "talk_nudges": talk_nudges,
                    "ticket_nudges": tk_nudges,
                    "monitor": mon,
                    "controller": {
                        "items": len(ctrl["items"]),
                        "dispatched": len(ctrl["dispatched"]),
                    },
                }
            except NewerDatabaseError as exc:
                # Skipped on every sweep; logged once per project, since a retry cannot help.
                if rec.id not in self._newer_logged:
                    self._newer_logged.add(rec.id)
                    log.warning("scheduler skips project %s: %s", rec.id, exc)
                summary["projects"][rec.id] = {"skipped": "newer_database"}
            except OlderDatabaseError as exc:
                if rec.id not in self._older_logged:
                    self._older_logged.add(rec.id)
                    log.warning("scheduler skips project %s: %s", rec.id, exc)
                summary["projects"][rec.id] = {"skipped": "older_database"}
            except (OSError, sqlite3.Error, ValueError, RuntimeError) as exc:
                log.warning("scheduler tick failed for project %s: %s", rec.id, exc)
                summary["projects"][rec.id] = {"error": str(exc)}
        if self._desktop_notify is not None:
            self._desktop_notify.tick(
                (rec.id, rec.name, rec.state_dir) for rec in list_projects(self._config_path)
            )
        return summary

    def start(self) -> None:
        """Start the background scheduler thread."""
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Signal the scheduler loop to stop and wait for it to exit."""
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=3.0)
            self._thread = None

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            self.tick_once()
            self._stop_event.wait(self._interval_s)
