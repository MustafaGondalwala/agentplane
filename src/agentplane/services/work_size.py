"""The size of a task's work: read what the rules need, then ask ``domain/work_size.py``."""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from agentplane.domain import protected, work_size
from agentplane.domain.modules import ModuleMapError, parse_modules
from agentplane.services.scope import commit_changes, line_changes
from agentplane.storage.db import read_connection
from agentplane.storage.repositories import settings
from agentplane.storage.repositories import workflow as repo

__all__ = ["of_change", "of_commit", "of_plan", "of_task"]

_LOG = logging.getLogger(__name__)

# States in which the work is not handed in, so a plan approved since may widen it.
_NOT_HANDED_IN = ("planning", "plan_review", "in_progress", "blocked")


def _project_list(conn: sqlite3.Connection) -> tuple[str, ...]:
    return protected.parse_protected_list(settings.get_setting(conn, protected.SETTING))


def _built_outputs(state_dir: Path) -> tuple[str, ...]:
    """The ``outputs`` of the module map; none when the project has no readable map."""
    try:
        text = (state_dir / "modules.toml").read_text(encoding="utf-8")
        return tuple(out for module in parse_modules(text).modules for out in module.outputs)
    except (OSError, UnicodeDecodeError, ModuleMapError):
        return ()


def of_plan(
    state_dir: Path,
    conn: sqlite3.Connection,
    plans: Sequence[dict[str, Any]],
    *,
    built_outputs: bool = True,
) -> dict[str, str] | None:
    """The size of all approved plans together; with none, of the waiting one, and it says so.

    A plan the check refused, or the human sent back, promises nothing.
    """
    standing = [p for p in plans if p["status"] == "approved"]
    waiting = not standing
    if waiting:
        standing = [p for p in plans if p["status"] == "pending_approval"][-1:]
    if not standing:
        return None
    files = list(dict.fromkeys(str(f) for p in standing for f in p["files_to_touch"]))
    root = state_dir.absolute().parent
    spelled = (work_size.normal_path(f) for f in files)
    answer = work_size.plan_size(
        files,
        extra=_project_list(conn),
        built=_built_outputs(state_dir) if built_outputs else (),
        folders={f for f in spelled if f and (root / f).is_dir()},
    )
    if waiting:
        answer["reason"] += " This is the plan waiting for approval."
    return answer


def of_task(
    state_dir: Path, conn: sqlite3.Connection, task: dict[str, Any]
) -> dict[str, str] | None:
    """What a task's size is now: of the change last handed in, else of the plan.

    After a send-back the plan may have grown since, so a big plan outweighs a small change.
    """
    planned = of_plan(state_dir, conn, task["plans"])
    handed_in = repo.latest_ready_for_review(conn, task["task_id"])
    measured = json.loads(handed_in["payload_json"]).get("size") if handed_in else None
    if not measured:
        return planned
    grown = planned is not None and planned["size"] == "big" and measured["size"] == "small"
    return planned if grown and task["state"] in _NOT_HANDED_IN else dict(measured)


def of_change(state_dir: Path, task_id: str, folder: Path | None) -> dict[str, str]:
    """The size of the real change under ``folder``. A failure to measure reads as big."""
    unmeasured = work_size.big("Big: the change could not be measured.")
    if folder is None:
        return unmeasured
    try:
        with read_connection(state_dir) as conn:
            planned = repo.approved_files(conn, task_id)
            if not planned:
                return work_size.big("Big: there is no approved plan to compare with.")
            baseline = repo.first_approval(conn, task_id)[1]
            extra = _project_list(conn)
        changes = line_changes(folder, baseline)
        if changes is None:
            return unmeasured
        return work_size.change_size(
            changes,
            planned=planned,
            extra=extra,
            built=_built_outputs(state_dir),
        )
    except (OSError, ValueError, KeyError, sqlite3.Error) as exc:
        _LOG.warning("could not measure the change of %s: %s", task_id, exc)
        return unmeasured


def of_commit(state_dir: Path, task_id: str, head: str) -> dict[str, str] | None:
    """The size of what commit ``head`` changes, for a decision nobody else looks at.

    Built outputs count like any file: the module map that names them is not the human's.
    ``None`` when the change cannot be measured.
    """
    try:
        with read_connection(state_dir) as conn:
            planned = repo.approved_files(conn, task_id)
            extra = _project_list(conn)
        changes = commit_changes(state_dir.absolute().parent, head)
        if changes is None:
            return None
        if not planned:
            return work_size.big("Big: there is no approved plan to compare with.")
        return work_size.change_size(changes, planned=planned, extra=extra)
    except (OSError, ValueError, KeyError, sqlite3.Error) as exc:
        _LOG.warning("could not measure commit %s of %s: %s", head, task_id, exc)
        return None
