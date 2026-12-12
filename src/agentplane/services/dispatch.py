"""Turn an approved plan into work items and list the ones that are ready.

This service stores and lists. It does not assign an owner and it does not
start a process (N1). Assignment is an order through the talk service.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

from agentplane.domain.modules import parse_modules
from agentplane.domain.work_items import WorkItem, items_from_steps, statuses_after
from agentplane.services.clock import Clock, iso, new_id, utc_now
from agentplane.storage.db import read_connection, write_connection
from agentplane.storage.repositories import work_items as items_repo
from agentplane.storage.repositories import workflow as plans_repo

__all__ = ["DispatchService"]

log = logging.getLogger(__name__)


class DispatchService:
    """Materialize plan steps and answer ``ready`` from stored dependencies.

    ``modules_toml`` is the text of a module map. When it is omitted, items
    are stored with ``module`` unset. The caller reads the file.
    """

    def __init__(
        self,
        state_dir: Path,
        *,
        clock: Clock | None = None,
        modules_toml: str | None = None,
    ) -> None:
        self.state_dir = state_dir
        self._clock = clock or utc_now
        self._modules_toml = modules_toml

    def materialize(self, task_id: str) -> list[dict[str, Any]]:
        """Create one item per step of the approved plan. A second call returns the same rows.

        Free-text steps and a task with no approved plan raise ``ValueError``.
        """
        now = iso(self._clock())
        with write_connection(self.state_dir) as conn:
            plan = _approved_plan(conn, task_id)
            existing = items_repo.list_for_plan(conn, plan["plan_id"])
            if existing:
                return existing
            drafted = items_from_steps(plan["steps"], module_of=self._module_of())
            for item in drafted:
                items_repo.insert_item(
                    conn,
                    item_id=new_id("item"),
                    task_id=task_id,
                    plan_id=plan["plan_id"],
                    step_index=item.step_index,
                    file=item.file,
                    module=item.module,
                    acceptance=item.acceptance,
                    depends_on=list(item.depends_on),
                    status=item.status,
                    created_at=now,
                )
            stored = items_repo.list_for_plan(conn, plan["plan_id"])
            log.debug("materialized %s work items for %s", len(stored), task_id)
            return stored

    def ready(self, module: str | None = None) -> list[dict[str, Any]]:
        """Items whose dependencies are done, optionally for one module."""
        with read_connection(self.state_dir) as conn:
            return items_repo.list_by_status(conn, "ready", module=module)

    def complete(self, item_id: str) -> list[dict[str, Any]]:
        """Mark one item done and recompute the rest of its task."""
        with write_connection(self.state_dir) as conn:
            target = items_repo.get_item(conn, item_id)
            if target is None:
                raise KeyError(f"unknown work item: {item_id}")
            rows = items_repo.list_for_task(conn, str(target["task_id"]))
            done = {int(row["step_index"]) for row in rows if row["status"] == "done"}
            done.add(int(target["step_index"]))
            updated = statuses_after(_as_domain(rows), done)
            by_index = {item.step_index: item.status for item in updated}
            for row in rows:
                items_repo.set_status(conn, str(row["item_id"]), by_index[int(row["step_index"])])
            return items_repo.list_for_task(conn, str(target["task_id"]))

    def _module_of(self) -> Callable[[str], str | None] | None:
        if not self._modules_toml:
            return None
        return parse_modules(self._modules_toml).primary


def _approved_plan(conn: Any, task_id: str) -> dict[str, Any]:
    plans = plans_repo.plans_for_task(conn, task_id)
    approved = [plan for plan in plans if plan["status"] == "approved"]
    if not approved:
        raise ValueError(f"task {task_id} has no approved plan")
    return max(approved, key=lambda plan: int(plan["version"]))


def _as_domain(rows: list[dict[str, Any]]) -> tuple[WorkItem, ...]:
    return tuple(
        WorkItem(
            step_index=int(row["step_index"]),
            file=str(row["file"]),
            acceptance=str(row["acceptance"]),
            depends_on=tuple(int(dep) for dep in row["depends_on"]),
            module=None if row["module"] is None else str(row["module"]),
            status=str(row["status"]),
        )
        for row in rows
    )
