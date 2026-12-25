"""One goal from planning to done: gates, dispatch, work items, QA, knowledge.

Roadmap exit criteria "submit-work requires a knowledge report" and "dispatch
packets go to agents and subagents without starting a process" (N1).

Two steps have no CLI, REST or MCP entry on main, so they call the service:
creating a goal, and closing a work item (``work close`` is used once it exists).
"""

from __future__ import annotations

import json
import os
import subprocess
from typing import Any, NoReturn

import pytest

from agentplane.services.dispatch import DispatchService
from agentplane.services.workflow import WorkflowEngine
from tests.plan_parts import plain_parts, plain_risks
from tests.task_text import FOR_YOU

from .harness import Plane

MASTER = "ap-master"
LEAD = "ap-lead"
REPORT = {"candidates": [], "none_reason": "nothing new to record", "used": []}
MODULES = """\
[modules.app]
title = "App"
role = "coding"
lead = "ap-lead"
summary = "The application"
paths = ["src/**"]
"""


def _step(file: str, depends_on: list[int]) -> dict[str, Any]:
    return {
        "file": file,
        "action": "create",
        "where": "module top level",
        "what": f"add {file}",
        "how": "write one function",
        "check": f"pytest passes for {file}",
        "depends_on": depends_on,
    }


def _refuse_processes(*_args: object, **_kwargs: object) -> NoReturn:
    raise AssertionError("dispatch must not start a process (N1)")


def _close_item(plane: Plane, project: str, item_id: str) -> None:
    repo = plane.repos[project]
    rc, out = plane.cli(
        "--as",
        LEAD,
        "work",
        "close",
        "--item",
        item_id,
        "--knowledge-json",
        json.dumps(REPORT),
        cwd=repo,
    )
    if rc == 64:  # the verb does not exist yet
        DispatchService(repo / ".agentplane", clock=plane.clock).complete(item_id)
        return
    assert rc == 0, out


def _states(plane: Plane, project: str, task_id: str) -> str:
    state: str = plane.api("GET", project, f"tasks/{task_id}")["task"]["state"]
    return state


def test_goal_is_planned_dispatched_and_closed(
    plane: Plane, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = plane.add_repo("app")
    repo = plane.repos[project]
    (repo / ".agentplane").mkdir()
    (repo / ".agentplane" / "modules.toml").write_text(MODULES, encoding="utf-8")
    plane.register(project, MASTER, tier="master")
    for agent in (LEAD, "ap-review", "ap-qa"):
        plane.register(project, agent, parent=MASTER)
    plane.set_setting(project, "master_address", MASTER)

    # Only an agent with a live listener is proposed as an owner.
    listeners = repo / ".agentplane" / "listeners"
    listeners.mkdir()
    (listeners / f"{LEAD}.pid").write_text(f"{os.getpid()}\n", encoding="utf-8")

    workflow = WorkflowEngine(repo / ".agentplane", clock=plane.clock)
    goal_id = workflow.create_goal("Ship the app", created_by="human")["goal_id"]
    task_id = plane.api(
        "POST",
        project,
        "tasks",
        {
            "title": "Two files",
            "for_you": FOR_YOU,
            "description": "d",
            "goal_id": goal_id,
            "module": "app",
            "created_by": MASTER,
        },
    )["task"]["task_id"]
    plane.api(
        "POST",
        project,
        f"tasks/{task_id}/actions/assign",
        {"assignee": LEAD, "reviewer": "ap-review", "qa_agent": "ap-qa", "assigned_by": MASTER},
    )
    submitted = plane.api(
        "POST",
        project,
        f"tasks/{task_id}/actions/submit-plan",
        {
            "author": LEAD,
            "summary": "Two files, the second needs the first",
            "steps": [_step("src/a.py", []), _step("src/b.py", [1])],
            "inputs": ["the task"],
            "outputs": ["two files"],
            "test_plan": ["pytest"],
            "files_to_touch": ["src/a.py", "src/b.py"],
            "risks": plain_risks(),
            "parts": plain_parts(),
        },
    )
    assert submitted["validation"]["valid"], submitted["validation"]

    rc, early = plane.cli("work", "materialize", "--task", task_id, cwd=repo)
    assert rc != 0, f"work items before Gate 1: {early}"
    plane.decide_gate(project, submitted["gate"]["gate_id"])
    assert _states(plane, project, task_id) == "in_progress"

    with monkeypatch.context() as patched:
        patched.setattr(subprocess, "Popen", _refuse_processes)
        rc, made = plane.cli("work", "materialize", "--task", task_id, cwd=repo)
        assert rc == 0, made
        first, second = made["result"]["items"]
        assert (first["status"], second["status"]) == ("ready", "blocked")

        rc, proposal = plane.cli("work", "assign", "--item", first["item_id"], cwd=repo)
        assert rc == 0, proposal
        assert proposal["result"]["proposal"]["owner"] == LEAD
        rc, ordered = plane.cli(
            "--as", MASTER, "work", "assign", "--item", first["item_id"], "--owner", LEAD, cwd=repo
        )
        assert rc == 0, ordered
        order_id = ordered["result"]["item"]["order_thread_id"]
        order = plane.api("GET", project, f"threads/{order_id}")["thread"]
        assert (order["kind"], order["to_agent"]) == ("order", LEAD)
        plane.api(
            "POST",
            project,
            f"threads/{order_id}/replies",
            {"author": LEAD, "status": "working", "body": "starting", "eta_minutes": 10},
        )

        rc, packed = plane.cli(
            "work", "packet", "--item", first["item_id"], "--plane-id", "ap-lead-sub1", cwd=repo
        )
        assert rc == 0, packed
        packet = packed["result"]["packet"]
        assert packet["files"] == ["src/a.py"]
        assert packet["plane_id"] == "ap-lead-sub1"

        _close_item(plane, project, first["item_id"])
        rc, ready = plane.cli("work", "ready", cwd=repo)
        assert rc == 0, ready
        assert [item["item_id"] for item in ready["result"]["items"]] == [second["item_id"]]
        rc, ordered = plane.cli(
            "--as", MASTER, "work", "assign", "--item", second["item_id"], "--owner", LEAD, cwd=repo
        )
        assert rc == 0, ordered
        _close_item(plane, project, second["item_id"])
        rc, ready = plane.cli("work", "ready", cwd=repo)
        assert (rc, ready["result"]["items"]) == (0, [])

    work = {
        "author": LEAD,
        "summary": "both files done",
        "test_summary": "pytest: passed",
        "changed_files": ["src/a.py", "src/b.py"],
    }
    status, refused = plane.request(
        "POST", f"/v1/projects/{project}/tasks/{task_id}/actions/submit-work", work
    )
    assert 400 <= status < 500, refused
    assert "knowledge report" in refused["error"]["message"]
    assert _states(plane, project, task_id) == "in_progress"
    plane.api(
        "POST", project, f"tasks/{task_id}/actions/submit-work", {**work, "knowledge": REPORT}
    )

    for reviewer, kind in (("ap-review", "qa_test"), ("nobody", "code_review")):
        status, refused = plane.request(
            "POST",
            f"/v1/projects/{project}/tasks/{task_id}/actions/submit-review",
            {"reviewer": reviewer, "kind": kind, "verdict": "pass", "summary": "ok"},
        )
        assert status == 403, refused

    reviews: dict[str, Any] = {}
    for reviewer, kind in (("ap-review", "code_review"), ("ap-qa", "qa_test")):
        reviews = plane.api(
            "POST",
            project,
            f"tasks/{task_id}/actions/submit-review",
            {"reviewer": reviewer, "kind": kind, "verdict": "pass", "summary": "ok"},
        )
    assert _states(plane, project, task_id) == "final_gate"
    plane.decide_gate(project, reviews["gate"]["gate_id"])

    assert _states(plane, project, task_id) == "done"
    (goal,) = workflow.list_goals()
    assert (goal["goal_id"], goal["status"], goal["progress_pct"]) == (goal_id, "done", 100.0)
