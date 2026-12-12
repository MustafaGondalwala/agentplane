"""Work items derived from an approved plan's structured steps.

The ready rule is pure: an item is ready when every dependency is done.
Module ownership is supplied by the caller, usually ``ModuleMap.primary``.
When no resolver is passed, ``module`` stays unset. This module does no I/O
and does not start a process.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from typing import Final

from agentplane.domain.work_spec import WorkStep, validate_steps

__all__ = ["WORK_ITEM_STATUSES", "WorkItem", "items_from_steps", "statuses_after"]

WORK_ITEM_STATUSES: Final[tuple[str, ...]] = ("ready", "blocked", "done")


@dataclass(frozen=True, slots=True)
class WorkItem:
    """One plan step tracked until its acceptance check has passed."""

    step_index: int
    file: str
    acceptance: str
    depends_on: tuple[int, ...]
    module: str | None = None
    status: str = "ready"


def items_from_steps(
    raw: object,
    *,
    module_of: Callable[[str], str | None] | None = None,
) -> tuple[WorkItem, ...]:
    """Build items from structured steps. A bad step list raises ``ValueError``.

    ``depends_on`` may name only earlier steps, so a cycle cannot be stored.
    Items with no dependencies start ``ready``; the rest start ``blocked``.
    """
    result = validate_steps(raw)
    if not result.ok:
        raise ValueError("; ".join(result.errors))
    return tuple(_item(index, step, module_of) for index, step in enumerate(result.steps, start=1))


def statuses_after(items: Sequence[WorkItem], done: set[int]) -> tuple[WorkItem, ...]:
    """Return items with status recomputed from the set of finished step indexes."""
    updated: list[WorkItem] = []
    for item in items:
        if item.step_index in done:
            status = "done"
        elif all(dependency in done for dependency in item.depends_on):
            status = "ready"
        else:
            status = "blocked"
        updated.append(replace(item, status=status))
    return tuple(updated)


def _item(
    index: int,
    step: WorkStep,
    module_of: Callable[[str], str | None] | None,
) -> WorkItem:
    module = None if module_of is None else module_of(step.file)
    status = "ready" if not step.depends_on else "blocked"
    return WorkItem(
        step_index=index,
        file=step.file,
        acceptance=step.check,
        depends_on=step.depends_on,
        module=module,
        status=status,
    )
