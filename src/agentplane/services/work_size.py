"""The size of a task's work: read what the rules need, then ask ``domain/work_size.py``."""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from agentplane.domain import protected, work_size
from agentplane.domain.modules import ModuleMapError, parse_modules
from agentplane.services.scope import line_changes
from agentplane.storage.db import read_connection
from agentplane.storage.repositories import settings
from agentplane.storage.repositories import workflow as repo

__all__ = ["of_change", "of_plan"]

_LOG = logging.getLogger(__name__)

_STANDING = ("pending_approval", "approved")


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
    state_dir: Path, conn: sqlite3.Connection, plans: Sequence[dict[str, Any]]
) -> dict[str, str] | None:
    """The size promised by the latest plan that stands, or ``None`` when none does.

    A plan the check refused, or the human sent back, promises nothing.
    """
    standing = [p for p in plans if p["status"] in _STANDING]
    if not standing:
        return None
    files = [str(p) for p in standing[-1]["files_to_touch"]]
    root = state_dir.absolute().parent
    return work_size.plan_size(
        files,
        extra=_project_list(conn),
        built=_built_outputs(state_dir),
        folders={f.strip() for f in files if (root / f.strip()).is_dir()},
    )


def of_change(state_dir: Path, task_id: str, folder: Path | None) -> dict[str, str]:
    """The size of the real change under ``folder``. A failure to measure reads as big."""
    unmeasured = work_size.big("Big: the change could not be measured.")
    if folder is None:
        return unmeasured
    try:
        with read_connection(state_dir) as conn:
            approved = [p for p in repo.plans_for_task(conn, task_id) if p["status"] == "approved"]
            if not approved:
                return work_size.big("Big: there is no approved plan to compare with.")
            baseline = repo.first_approval(conn, task_id)[1]
            extra = _project_list(conn)
        changes = line_changes(folder, baseline)
        if changes is None:
            return unmeasured
        return work_size.change_size(
            changes,
            planned=[str(p) for p in approved[-1]["files_to_touch"]],
            extra=extra,
            built=_built_outputs(state_dir),
        )
    except (OSError, ValueError, KeyError, sqlite3.Error) as exc:
        _LOG.warning("could not measure the change of %s: %s", task_id, exc)
        return unmeasured
