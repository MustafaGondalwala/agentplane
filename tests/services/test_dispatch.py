"""Dispatch service: an approved plan becomes work items. Nothing is launched."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from agentplane.services.dispatch import DispatchService
from agentplane.services.workflow import WorkflowEngine

START = datetime(2026, 12, 12, 10, 0, tzinfo=UTC)

MODULES = """
[modules.alpha]
paths = ["src/alpha/**"]

[modules.beta]
paths = ["src/beta/**"]
tests = ["tests/beta/**"]
"""


def _steps() -> list[dict[str, Any]]:
    def step(
        file: str,
        action: str = "modify",
        depends_on: list[int] | None = None,
    ) -> dict[str, Any]:
        return {
            "file": file,
            "action": action,
            "where": "new module",
            "what": "Add the step.",
            "how": "src/agentplane/domain/workflow.py:11-26",
            "check": "uv run pytest tests/services/test_dispatch.py -q",
            "standards": [],
            "depends_on": depends_on or [],
        }

    return [
        step("src/alpha/a.py"),
        step("src/alpha/b.py", depends_on=[1]),
        step("src/beta/c.py"),
        step("tests/beta/test_c.py", action="test", depends_on=[3]),
    ]


def _approve(tmp_path: Path, steps: list[Any]) -> str:
    wf = WorkflowEngine(tmp_path, clock=lambda: START)
    task = wf.create_task("Split the goal", "Four steps, two modules")
    wf.assign_task(task["task_id"], "ap-core")
    submitted = wf.submit_plan(
        task["task_id"],
        "ap-core",
        summary="Turn the goal into work items",
        steps=steps,
        inputs=["docs/product/roadmap-v0.2.md"],
        outputs=["src/agentplane/services/dispatch.py"],
        test_plan=["uv run pytest tests/services/test_dispatch.py"],
        files_to_touch=[step["file"] if isinstance(step, dict) else "src/x.py" for step in steps],
    )
    assert submitted["validation"]["valid"] is True
    wf.decide_gate(submitted["gate"]["gate_id"], decision="approved", decided_by="human")
    return str(task["task_id"])


def test_one_plan_yields_four_items_across_two_modules(tmp_path: Path) -> None:
    task_id = _approve(tmp_path, _steps())
    service = DispatchService(tmp_path, clock=lambda: START, modules_toml=MODULES)
    items = service.materialize(task_id)
    assert len(items) == 4
    assert {item["module"] for item in items} == {"alpha", "beta"}
    ready = service.ready()
    assert [item["step_index"] for item in ready] == [1, 3]
    assert [item["step_index"] for item in service.ready(module="alpha")] == [1]

    again = service.materialize(task_id)
    assert [item["item_id"] for item in again] == [item["item_id"] for item in items]

    first = next(item for item in items if item["step_index"] == 1)
    service.complete(str(first["item_id"]))
    assert [item["step_index"] for item in service.ready()] == [2, 3]


def test_free_text_plan_cannot_be_materialized(tmp_path: Path) -> None:
    task_id = _approve(tmp_path, ["write the service", "write the test"])
    service = DispatchService(tmp_path, clock=lambda: START)
    with pytest.raises(ValueError, match="step must be an object"):
        service.materialize(task_id)


def test_complete_unknown_item_raises(tmp_path: Path) -> None:
    service = DispatchService(tmp_path, clock=lambda: START)
    with pytest.raises(KeyError, match="unknown work item"):
        service.complete("item_missing")


def test_materialize_requires_an_approved_plan(tmp_path: Path) -> None:
    wf = WorkflowEngine(tmp_path, clock=lambda: START)
    task = wf.create_task("Not approved", "Still planning")
    service = DispatchService(tmp_path, clock=lambda: START)
    with pytest.raises(ValueError, match="no approved plan"):
        service.materialize(task["task_id"])
