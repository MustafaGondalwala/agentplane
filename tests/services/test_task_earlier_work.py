"""``task show`` carries where earlier owners left their work."""

from __future__ import annotations

from pathlib import Path

from agentplane.services.workflow import WorkflowEngine
from tests.services.test_workflow_service import Clock, _setup
from tests.task_text import FOR_YOU


def test_a_reassigned_task_shows_the_earlier_owner(tmp_path: Path) -> None:
    _setup(tmp_path)
    wf = WorkflowEngine(tmp_path, clock=Clock())
    tid = str(wf.create_task("Task", "Desc", for_you=FOR_YOU)["task_id"])
    wf.assign_task(tid, "ap-core", assigned_by="human")
    assert wf.get_task(tid)["earlier_work"] == []

    wf.reassign_task(tid, "human", assignee="ap-other")

    assert [work["agent"] for work in wf.get_task(tid)["earlier_work"]] == ["ap-core"]
