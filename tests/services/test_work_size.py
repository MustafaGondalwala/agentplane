"""``task show`` sizes the plan; a hand-in sizes the real change."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from agentplane.services import work_size
from agentplane.services.workflow import WorkflowEngine
from agentplane.storage.db import read_connection, write_connection
from agentplane.storage.repositories import settings
from tests.plan_parts import plain_parts, plain_risks
from tests.services.test_workflow_service import (
    Clock,
    RecordingKnowledge,
    _none_knowledge,
    _setup,
)
from tests.task_text import FOR_YOU


def _git(root: Path, *args: str) -> None:
    identity = ("-c", "user.name=t", "-c", "user.email=t@example.com")
    subprocess.run(  # noqa: S603
        ["git", "-C", str(root), *identity, *args],  # noqa: S607
        check=True,
        capture_output=True,
    )


@pytest.fixture
def project(tmp_path: Path) -> tuple[Path, WorkflowEngine]:
    """A git repository with one commit on main, and its plane in ``.agentplane``."""
    _git(tmp_path, "init", "-q", "-b", "main")
    (tmp_path / ".gitignore").write_text(".agentplane/\n")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("one\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-qm", "start")
    state = tmp_path / ".agentplane"
    state.mkdir()
    _setup(state)
    return tmp_path, WorkflowEngine(state, clock=Clock(), knowledge=RecordingKnowledge())


def _approved(wf: WorkflowEngine, files: list[str]) -> str:
    task_id = str(wf.create_task("Change a", "Desc", for_you=FOR_YOU)["task_id"])
    wf.assign_task(
        task_id, "ap-core", reviewer="ap-architect", qa_agent="ap-qa", assigned_by="human"
    )
    plan: dict[str, Any] = {
        "summary": "Change the first source file",
        "steps": ["Step 1"],
        "inputs": ["src/a.py"],
        "outputs": ["src/a.py"],
        "test_plan": ["uv run pytest"],
        "files_to_touch": files,
        "risks": plain_risks(),
        "parts": plain_parts(),
    }
    sent = wf.submit_plan(task_id, "ap-core", **plan)
    assert sent["validation"]["valid"], sent["validation"]["errors"]
    gate = sent["gate"]
    wf.decide_gate(gate["gate_id"], decision="approved", decided_by="human")
    return task_id


def _hand_in(wf: WorkflowEngine, task_id: str, files: list[str]) -> dict[str, Any]:
    return wf.submit_work(
        task_id,
        "ap-core",
        summary="done",
        changed_files=files,
        test_summary="1 passed",
        knowledge=_none_knowledge(),
    )


def test_task_show_gives_the_size_of_the_plan(project: tuple[Path, WorkflowEngine]) -> None:
    root, wf = project
    bare = str(wf.create_task("No plan", "Desc", for_you=FOR_YOU)["task_id"])
    assert wf.get_task(bare)["size"] is None

    task_id = _approved(wf, ["src/a.py"])
    assert wf.get_task(task_id)["size"]["size"] == "small"

    with write_connection(root / ".agentplane") as conn:
        settings.set_setting(conn, "protected.paths", "src/a.py", now="t")
    assert wf.get_task(task_id)["size"]["size"] == "big"


@pytest.mark.parametrize(("added", "size"), [(10, "small"), (400, "big")])
def test_a_hand_in_gives_the_size_of_the_real_change(
    project: tuple[Path, WorkflowEngine], added: int, size: str
) -> None:
    root, wf = project
    task_id = _approved(wf, ["src/a.py", "src/new.py"])
    _git(root, "switch", "-qc", "work")
    (root / "src" / "a.py").write_text("one\n" + "x\n" * added)
    _git(root, "commit", "-qam", "change")
    (root / "src" / "new.py").write_text("untracked\n")

    result = _hand_in(wf, task_id, ["src/a.py", "src/new.py"])

    assert result["size"]["size"] == size, result["size"]
    assert result["event"]["payload"]["size"] == result["size"]
    assert f"{added + 1} changed lines" in result["size"]["reason"]


def test_a_change_that_cannot_be_measured_is_big_and_is_still_handed_in(
    tmp_path: Path,
) -> None:
    _setup(tmp_path)
    wf = WorkflowEngine(tmp_path, clock=Clock(), knowledge=RecordingKnowledge())
    task_id = _approved(wf, ["src/a.py"])

    result = _hand_in(wf, task_id, ["src/a.py"])

    assert result["size"]["size"] == "big"
    assert result["task"]["state"] == "in_review"


def test_a_refused_second_plan_does_not_set_the_size(
    project: tuple[Path, WorkflowEngine],
) -> None:
    _root, wf = project
    task_id = str(wf.create_task("Change a", "Desc", for_you=FOR_YOU)["task_id"])
    wf.assign_task(
        task_id, "ap-core", reviewer="ap-architect", qa_agent="ap-qa", assigned_by="human"
    )
    refused = wf.submit_plan(
        task_id,
        "ap-core",
        summary="",
        steps=[],
        inputs=[],
        outputs=[],
        test_plan=[],
        files_to_touch=["src/a.py"],
    )
    assert refused["validation"]["valid"] is False
    assert wf.get_task(task_id)["size"] is None


@pytest.mark.parametrize("entry", ["src/**", "./src", "src/", "src\\pkg"])
def test_a_whole_folder_in_a_plan_is_big(project: tuple[Path, WorkflowEngine], entry: str) -> None:
    root, _wf = project
    (root / "src" / "pkg").mkdir()
    state = root / ".agentplane"
    plan = {"status": "pending_approval", "files_to_touch": [entry]}
    with read_connection(state) as conn:
        answer = work_size.of_plan(state, conn, [plan])
    assert answer is not None
    assert answer["size"] == "big"


def test_the_size_is_that_of_the_approved_plans_not_of_a_later_one(
    project: tuple[Path, WorkflowEngine],
) -> None:
    root, _wf = project
    state = root / ".agentplane"
    approved = {"status": "approved", "files_to_touch": ["src/a.py"]}
    waiting = {"status": "pending_approval", "files_to_touch": ["uv.lock"]}
    refused = {"status": "validation_failed", "files_to_touch": ["uv.lock"]}
    with read_connection(state) as conn:
        kept = work_size.of_plan(state, conn, [approved, waiting, refused])
        both = work_size.of_plan(
            state, conn, [approved, {"status": "approved", "files_to_touch": ["uv.lock"]}]
        )
        alone = work_size.of_plan(state, conn, [waiting])
    assert kept is not None
    assert kept["size"] == "small"
    assert both is not None
    assert both["size"] == "big"
    assert alone is not None
    assert alone["reason"].endswith("This is the plan waiting for approval.")


def test_task_show_keeps_the_size_of_the_change_after_a_hand_in(
    project: tuple[Path, WorkflowEngine],
) -> None:
    root, wf = project
    task_id = _approved(wf, ["src/a.py"])
    _git(root, "switch", "-qc", "work")
    (root / "src" / "a.py").write_text("one\n" + "x\n" * 400)
    _git(root, "commit", "-qam", "change")

    result = _hand_in(wf, task_id, ["src/a.py"])

    assert result["size"]["size"] == "big"
    assert wf.get_task(task_id)["size"] == result["size"]


def test_work_committed_before_gate_one_is_measured_without_a_file_list(
    project: tuple[Path, WorkflowEngine],
) -> None:
    root, wf = project
    _git(root, "switch", "-qc", "work")
    (root / "src" / "a.py").write_text("one\n" + "x\n" * 400)
    _git(root, "commit", "-qam", "change")
    task_id = _approved(wf, ["src/a.py"])

    result = _hand_in(wf, task_id, [])

    assert result["size"]["size"] == "big", result["size"]
    assert "400 changed lines" in result["size"]["reason"]
    assert wf.get_task(task_id)["size"] == result["size"]


def test_a_wider_plan_after_a_send_back_is_not_hidden_by_the_old_small_change(
    project: tuple[Path, WorkflowEngine],
) -> None:
    root, wf = project
    task_id = _approved(wf, ["src/a.py"])
    _git(root, "switch", "-qc", "work")
    (root / "src" / "a.py").write_text("two\n")
    _git(root, "commit", "-qam", "change")
    handed_in = _hand_in(wf, task_id, ["src/a.py"])["size"]
    wf.submit_review(task_id, "ap-qa", kind="qa_test", verdict="fail", summary="wrong")
    assert wf.get_task(task_id)["size"] == handed_in

    plan: dict[str, Any] = {
        "summary": "Change the CI file too",
        "steps": ["Step 1"],
        "inputs": ["src/a.py"],
        "outputs": ["src/a.py"],
        "test_plan": ["uv run pytest"],
        "files_to_touch": ["src/a.py", ".github/workflows/ci.yml"],
        "risks": plain_risks(),
        "parts": plain_parts(),
    }
    gate = wf.submit_plan(task_id, "ap-core", **plan)["gate"]
    wf.decide_gate(gate["gate_id"], decision="approved", decided_by="human")

    assert wf.get_task(task_id)["size"]["size"] == "big"
