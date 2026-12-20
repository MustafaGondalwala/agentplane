"""Handovers agentplane writes for an agent, so the next chat can continue.

One is written when a task's work or verdict is accepted, and one when a session
ends with work still open. They are checkpoints under
``<repo>/.agentplane/knowledge/checkpoints/auto/``, which git ignores: they hold
task titles, questions and paths as typed. Writing one never fails the call
that led to it.
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Sequence
from pathlib import Path

from agentplane.services.checkpoints import (
    Checkpoint,
    list_checkpoints,
    next_steps_of,
    write_checkpoint,
)
from agentplane.services.clock import Clock, utc_now
from agentplane.storage.db import database_file, read_connection
from agentplane.storage.repositories import talk as talk_repo
from agentplane.storage.repositories import tickets as ticket_repo
from agentplane.storage.repositories import workflow as workflow_repo

__all__ = ["after_task", "at_session_end"]

_log = logging.getLogger(__name__)
_OWNED_STATES = ("assigned", "planning", "plan_review", "in_progress", "blocked")
_GENERAL = "general"
_ITEM_LIMIT = 200
_SESSION_ENDED = "Session ended with work open"


def after_task(
    state_dir: Path,
    agent: str,
    task_id: str,
    *,
    done: str,
    tests: str = "",
    open_items: Sequence[str] = (),
    files: Sequence[str] = (),
    clock: Clock = utc_now,
) -> Checkpoint | None:
    """Record what ``agent`` did on ``task_id`` and what it still has open."""
    root = _repository(state_dir)
    if root is None:
        return None
    try:
        with read_connection(state_dir) as conn:
            task = workflow_repo.get_task(conn, task_id)
            still_open, _ = _open_work(conn, agent)
        module = str((task or {}).get("module") or "").strip() or _GENERAL
        return write_checkpoint(
            root=root,
            agent=agent,
            module=module,
            done=[_line(f"{task_id}: {done}")],
            state=[_line(f"tests: {tests}")] if tests.strip() else [],
            next_steps=[*(_line(item) for item in open_items), *still_open],
            files=[_line(item) for item in files],
            automatic=True,
            clock=clock,
        )
    except (OSError, ValueError, sqlite3.Error) as exc:
        _log.warning("no handover for %s after %s: %s", agent, task_id, exc)
        return None


def at_session_end(state_dir: Path, agent: str, *, clock: Clock = utc_now) -> Checkpoint | None:
    """Record what ``agent`` leaves open. Nothing open, or nothing new, writes nothing."""
    root = _repository(state_dir)
    if root is None:
        return None
    try:
        with read_connection(state_dir) as conn:
            still_open, module = _open_work(conn, agent)
        if not still_open:
            return None
        last = list_checkpoints(root, agent=agent, limit=1)
        listed = bool(last) and last[0].summary.startswith(_SESSION_ENDED)
        if listed and next_steps_of(root, last[0]) == still_open:
            return None
        return write_checkpoint(
            root=root,
            agent=agent,
            module=module,
            done=[f"{_SESSION_ENDED}: {len(still_open)} item(s), first {still_open[0]}"],
            next_steps=still_open,
            automatic=True,
            clock=clock,
        )
    except (OSError, ValueError, sqlite3.Error) as exc:
        _log.warning("no handover for %s at the end of its session: %s", agent, exc)
        return None


def _repository(state_dir: Path) -> Path | None:
    """The repository of ``state_dir``, or None when there is no project to write in."""
    if state_dir.name != ".agentplane" or not database_file(state_dir).exists():
        return None
    return state_dir.parent


def _line(text: str) -> str:
    """``text`` on one line, so it cannot start a heading of its own in the file."""
    return " ".join(str(text).split())


def _item(text: str) -> str:
    """One open item, short enough to scan."""
    return _line(text)[:_ITEM_LIMIT].rstrip()


def _open_work(conn: sqlite3.Connection, agent: str) -> tuple[list[str], str]:
    """What the board says ``agent`` still owes, and the module of its first open task."""
    items: list[str] = []
    module = ""
    for state in _OWNED_STATES:
        for task in workflow_repo.list_tasks(
            conn, state=state, assignee=agent, goal_id=None, limit=100
        ):
            items.append(_item(f"{task['task_id']} [{state}] {task['title']}"))
            module = module or str(task.get("module") or "").strip()
    for ticket in ticket_repo.list_tickets(
        conn, state=None, owner=agent, module=None, include_closed=False, limit=100
    ):
        if ticket["state"] in ("assigned", "fixing"):
            title = f"{ticket['ticket_id']} [{ticket['state']}] {ticket['title']}"
            items.append(_item(title))
    for thread in talk_repo.list_threads(conn, agent_id=agent, status="open", kind=None, limit=100):
        if thread["to_agent"] == agent:
            title = f"{thread['thread_id']} [{thread['kind']}] {thread['subject']}"
            items.append(_item(title))
    return items, module or _GENERAL
