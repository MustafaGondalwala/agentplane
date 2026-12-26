"""Workflow service: goals, 9-stage SDLC tasks, reviews, gates, and sync (services/workflow.py)."""

from __future__ import annotations

import hashlib
import json
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from agentplane.cli import next_step
from agentplane.domain.gates import validate_plan
from agentplane.services import bus
from agentplane.services.checkpoints import list_checkpoints
from agentplane.services.context import pack
from agentplane.services.knowledge import KnowledgeStore, read_bank
from agentplane.services.pulls import PullService
from agentplane.services.workflow import WorkflowEngine
from agentplane.storage.db import read_connection, write_connection
from agentplane.storage.repositories import agents
from agentplane.storage.repositories import events as events_repo
from agentplane.storage.repositories import workflow as workflow_repo
from tests.plan_parts import plain_parts, plain_risks
from tests.task_text import FOR_YOU

START = datetime(2026, 12, 6, 10, 0, tzinfo=UTC)


def _none_knowledge() -> dict[str, object]:
    return {"candidates": [], "none_reason": "Nothing new learned in this change.", "used": []}


class Clock:
    """Deterministic clock for workflow tests."""

    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> datetime:
        return self.now

    def advance(self, minutes: float) -> None:
        self.now = self.now + timedelta(minutes=minutes)


class RecordingKnowledge:
    """Records knowledge hooks invoked by the workflow engine."""

    def __init__(self) -> None:
        self.changed: list[dict[str, Any]] = []
        self.proposed: list[dict[str, Any]] = []
        self.reports: list[dict[str, Any]] = []

    def note_changed(self, conn: object, **kwargs: Any) -> None:
        self.changed.append(kwargs)

    def propose(self, conn: object, **kwargs: Any) -> None:
        self.proposed.append(kwargs)

    def accept_report(self, conn: object, **kwargs: Any) -> None:
        self.reports.append(kwargs)


def _setup(state: Path) -> None:
    with write_connection(state) as conn:
        agents.upsert_agent(
            conn,
            agent_id="master",
            role="coordination",
            tier="master",
            parent_agent=None,
            runtime="claude",
            session_ref=None,
            status="idle",
            owned_paths=[],
            metadata={},
            now=START.isoformat(),
        )
        agents.upsert_agent(
            conn,
            agent_id="ap-core",
            role="coding",
            tier="lead",
            parent_agent="master",
            runtime="claude",
            session_ref=None,
            status="idle",
            owned_paths=["src/"],
            metadata={},
            now=START.isoformat(),
        )
        agents.upsert_agent(
            conn,
            agent_id="ap-qa",
            role="qa",
            tier="qa",
            parent_agent="master",
            runtime="claude",
            session_ref=None,
            status="idle",
            owned_paths=["tests/"],
            metadata={},
            now=START.isoformat(),
        )
    _register(state, "ap-architect")


def _register(state: Path, agent_id: str) -> None:
    with write_connection(state) as conn:
        agents.upsert_agent(
            conn,
            agent_id=agent_id,
            role="coding",
            tier="worker",
            parent_agent="master",
            runtime="claude",
            session_ref=None,
            status="idle",
            owned_paths=[],
            metadata={},
            now=START.isoformat(),
        )


def _valid_plan_kwargs() -> dict[str, Any]:
    return {
        "summary": "Implement feature X",
        "steps": ["Step 1", "Step 2"],
        "inputs": ["docs/spec.md"],
        "outputs": ["src/x.py"],
        "test_plan": ["uv run pytest tests/test_x.py"],
        "files_to_touch": ["src/x.py", "tests/test_x.py"],
        "risks": ["low"],
    }


def test_missing_database_reads_are_empty_or_raise(tmp_path: Path) -> None:
    wf = WorkflowEngine(tmp_path, clock=Clock())
    assert wf.list_goals() == []
    assert wf.list_tasks() == []
    assert wf.pending_gates() == []
    assert wf.board_snapshot()["db_exists"] is False
    assert wf.sync_agent("ap-core")["unread_count"] == 0
    with pytest.raises(KeyError, match="unknown task"):
        wf.get_task("task_missing")


def test_goal_and_full_sdlc_lifecycle(tmp_path: Path) -> None:
    _setup(tmp_path)
    clock = Clock()
    knowledge = RecordingKnowledge()
    wf = WorkflowEngine(tmp_path, clock=clock, knowledge=knowledge)

    goal = wf.create_goal("Ship v0.1", description="Core plane", owner="human")
    assert goal["status"] == "todo"
    assert wf.list_goals(status="todo")[0]["goal_id"] == goal["goal_id"]

    task = wf.create_task(
        "Port workflow",
        "Port WorkflowEngine",
        role="coding",
        goal_id=goal["goal_id"],
        for_you=FOR_YOU,
    )
    assert task["state"] == "intake"
    assert wf.list_goals()[0]["status"] == "doing"

    assigned = wf.assign_task(
        task["task_id"], "ap-core", reviewer="ap-architect", qa_agent="ap-qa", assigned_by="human"
    )
    assert assigned["state"] == "planning"

    bad_plan = wf.submit_plan(
        task["task_id"],
        "ap-core",
        risks=plain_risks(),
        parts=plain_parts(),
        summary="",
        steps=[],
        inputs=[],
        outputs=[],
        test_plan=[],
        files_to_touch=[],
    )
    assert bad_plan["validation"]["valid"] is False
    assert bad_plan["gate"] is None
    assert bad_plan["task"]["state"] == "planning"

    good_plan = wf.submit_plan(
        task["task_id"], "ap-core", parts=plain_parts(), **_valid_plan_kwargs()
    )
    assert good_plan["validation"]["valid"] is True
    assert good_plan["task"]["state"] == "plan_review"
    gate1_id = good_plan["gate"]["gate_id"]
    assert Path(good_plan["artifact_path"]).is_file()

    g1 = wf.decide_gate(gate1_id, decision="approved", decided_by="human", note="lgtm")
    assert g1["task"]["state"] == "in_progress"
    assert g1["task"]["lease_owner"] == "ap-core"

    submitted = wf.submit_work(
        task["task_id"],
        "ap-core",
        summary="Implemented workflow",
        changed_files=["src/x.py"],
        test_summary="10 passed",
        knowledge=_none_knowledge(),
    )
    assert submitted["task"]["state"] == "in_review"
    assert knowledge.changed[0]["files"] == ["src/x.py"]
    assert knowledge.reports[0]["ref_id"] == task["task_id"]
    assert knowledge.reports[0]["report"]["none_reason"]

    rev1 = wf.submit_review(
        task["task_id"],
        "ap-architect",
        kind="code_review",
        verdict="pass",
        summary="Clean layering",
    )
    assert rev1["gate"] is None
    assert rev1["task"]["state"] == "in_review"

    rev2 = wf.submit_review(
        task["task_id"],
        "ap-qa",
        kind="qa_test",
        verdict="pass",
        summary="All tests green",
    )
    assert rev2["task"]["state"] == "final_gate"
    gate2_id = rev2["gate"]["gate_id"]

    g2 = wf.decide_gate(gate2_id, decision="approved", decided_by="human", note="ship it")
    assert g2["task"]["state"] == "done"
    assert knowledge.proposed == []
    assert wf.list_goals(status="done")[0]["progress_pct"] == 100.0

    full = wf.get_task(task["task_id"])
    assert len(full["plans"]) == 2
    assert len(full["reviews"]) == 2
    assert len(full["gates"]) == 2


def test_submit_work_requires_knowledge_report_when_setting_on(tmp_path: Path) -> None:
    _setup(tmp_path)
    wf = WorkflowEngine(tmp_path, clock=Clock())
    task = wf.create_task("Task", "Desc", for_you=FOR_YOU)
    wf.assign_task(
        task["task_id"], "ap-core", reviewer="ap-architect", qa_agent="ap-qa", assigned_by="human"
    )
    plan = wf.submit_plan(task["task_id"], "ap-core", parts=plain_parts(), **_valid_plan_kwargs())
    wf.decide_gate(plan["gate"]["gate_id"], decision="approved")
    with pytest.raises(ValueError, match="knowledge report required"):
        wf.submit_work(task["task_id"], "ap-core", summary="done", test_summary="pytest: passed")


def test_submit_work_warns_when_report_missing_and_mode_warn(tmp_path: Path) -> None:
    from agentplane.storage.db import read_connection, write_connection
    from agentplane.storage.repositories import settings

    _setup(tmp_path)
    with write_connection(tmp_path) as conn:
        settings.set_setting(conn, "knowledge.require_report", "warn", now=START.isoformat())
    wf = WorkflowEngine(tmp_path, clock=Clock())
    task = wf.create_task("Task", "Desc", for_you=FOR_YOU)
    wf.assign_task(
        task["task_id"], "ap-core", reviewer="ap-architect", qa_agent="ap-qa", assigned_by="human"
    )
    plan = wf.submit_plan(task["task_id"], "ap-core", parts=plain_parts(), **_valid_plan_kwargs())
    wf.decide_gate(plan["gate"]["gate_id"], decision="approved")
    submitted = wf.submit_work(
        task["task_id"], "ap-core", summary="done", test_summary="pytest: passed"
    )
    assert submitted["task"]["state"] == "in_review"
    with read_connection(tmp_path) as conn:
        kinds = [
            str(row["kind"])
            for row in conn.execute("SELECT kind FROM events ORDER BY seq").fetchall()
        ]
    assert "knowledge.report.missing" in kinds


def test_review_failure_and_gate_rework_return_to_in_progress(tmp_path: Path) -> None:
    _setup(tmp_path)
    wf = WorkflowEngine(tmp_path, clock=Clock())
    task = wf.create_task("Task", "Desc", for_you=FOR_YOU)
    wf.assign_task(
        task["task_id"], "ap-core", reviewer="ap-architect", qa_agent="ap-qa", assigned_by="human"
    )
    plan = wf.submit_plan(task["task_id"], "ap-core", parts=plain_parts(), **_valid_plan_kwargs())
    wf.decide_gate(plan["gate"]["gate_id"], decision="changes_requested", note="add tests")
    assert wf.get_task(task["task_id"])["state"] == "planning"

    plan2 = wf.submit_plan(task["task_id"], "ap-core", parts=plain_parts(), **_valid_plan_kwargs())
    wf.decide_gate(plan2["gate"]["gate_id"], decision="approved")
    wf.submit_work(
        task["task_id"],
        "ap-core",
        summary="done",
        knowledge=_none_knowledge(),
        test_summary="pytest: passed",
    )

    with pytest.raises(ValueError, match="independent reviewer required"):
        wf.submit_review(
            task["task_id"], "ap-core", kind="code_review", verdict="pass", summary="self"
        )

    failed = wf.submit_review(
        task["task_id"],
        "ap-architect",
        kind="code_review",
        verdict="changes_requested",
        summary="fix lint",
        findings=["line 10"],
    )
    assert failed["task"]["state"] == "in_progress"


def _in_review(wf: WorkflowEngine, **roles: str) -> str:
    tid = str(wf.create_task("Task", "Desc", for_you=FOR_YOU)["task_id"])
    wf.assign_task(tid, "ap-core", assigned_by="human", **roles)
    plan = wf.submit_plan(tid, "ap-core", parts=plain_parts(), **_valid_plan_kwargs())
    wf.decide_gate(plan["gate"]["gate_id"], decision="approved")
    wf.submit_work(
        tid, "ap-core", summary="done", knowledge=_none_knowledge(), test_summary="pytest: passed"
    )
    return tid


def _review(wf: WorkflowEngine, tid: str, by: str, kind: str) -> dict[str, Any]:
    return wf.submit_review(tid, by, kind=kind, verdict="pass", summary="ok")


@pytest.mark.parametrize(
    ("by", "kind", "reason"),
    [
        ("ap-other", "code_review", "task's reviewer"),
        ("ap-qa", "code_review", "task's reviewer"),
        ("nobody", "code_review", "task's reviewer"),
        ("ap-other", "qa_test", "task's QA agent"),
        ("ap-architect", "qa_test", "task's QA agent"),
        ("nobody", "qa_test", "task's QA agent"),
    ],
)
def test_a_review_from_an_agent_without_the_role_is_refused(
    tmp_path: Path, by: str, kind: str, reason: str
) -> None:
    _setup(tmp_path)
    _register(tmp_path, "ap-other")
    wf = WorkflowEngine(tmp_path, clock=Clock())
    tid = _in_review(wf, reviewer="ap-architect", qa_agent="ap-qa")

    with pytest.raises(PermissionError, match=reason):
        _review(wf, tid, by, kind)
    assert wf.get_task(tid)["reviews"] == []


@pytest.mark.parametrize(
    ("roles", "by", "kind"),
    [
        ({"reviewer": "ghost"}, "ghost", "code_review"),
        ({"qa_agent": "ghost"}, "ghost", "qa_test"),
        ({}, "ghost", "code_review"),
    ],
)
def test_an_unregistered_agent_cannot_record_a_review(
    tmp_path: Path, roles: dict[str, str], by: str, kind: str
) -> None:
    _setup(tmp_path)
    wf = WorkflowEngine(tmp_path, clock=Clock())
    tid = _in_review(wf, **roles)

    with pytest.raises(PermissionError, match="register it"):
        _review(wf, tid, by, kind)


def test_the_project_qa_agent_covers_a_task_that_names_none(tmp_path: Path) -> None:
    from agentplane.storage.repositories import settings

    _setup(tmp_path)
    wf = WorkflowEngine(tmp_path, clock=Clock())
    tid = _in_review(wf)
    with pytest.raises(PermissionError, match="not set"):
        _review(wf, tid, "ap-qa", "qa_test")
    with write_connection(tmp_path) as conn:
        settings.set_setting(conn, "qa_agent", "ap-qa", now=START.isoformat())

    _review(wf, tid, "ap-architect", "code_review")
    assert _review(wf, tid, "ap-qa", "qa_test")["task"]["state"] == "final_gate"


def test_the_human_may_record_both_reviews(tmp_path: Path) -> None:
    _setup(tmp_path)
    wf = WorkflowEngine(tmp_path, clock=Clock())
    tid = _in_review(wf, reviewer="ap-architect", qa_agent="ap-qa")

    _review(wf, tid, "human", "code_review")
    assert _review(wf, tid, "human", "qa_test")["task"]["state"] == "final_gate"


def test_a_reviewer_only_reassign_does_not_hide_the_old_work(tmp_path: Path) -> None:
    _setup(tmp_path)
    wf = WorkflowEngine(tmp_path, clock=Clock())
    tid = str(wf.create_task("Task", "Desc", for_you=FOR_YOU)["task_id"])
    wf.assign_task(tid, "ap-core", assigned_by="human")
    wf.reassign_task(tid, "human", assignee="ap-other")
    wf.reassign_task(tid, "human", reviewer="ap-architect")

    with write_connection(tmp_path) as conn:
        moved, kept = [
            json.loads(row["payload_json"])
            for row in conn.execute(
                "SELECT payload_json FROM events WHERE kind = 'task.reassigned' AND task_id = ? "
                "ORDER BY seq",
                (tid,),
            )
        ]
        found = events_repo.previous_work(conn, tid)

    assert moved["old_work"]["agent"] == "ap-core"
    assert "old_work" not in kept
    assert found == [moved["old_work"]]


def test_leases_block_unblock_reassign_and_cancel(tmp_path: Path) -> None:
    _setup(tmp_path)
    clock = Clock()
    wf = WorkflowEngine(tmp_path, clock=clock)
    task = wf.create_task("Task", "Desc", for_you=FOR_YOU)
    tid = task["task_id"]
    wf.assign_task(tid, "ap-core", assigned_by="human")

    wf.acquire_lease(tid, "ap-core", ttl_sec=60)
    with pytest.raises(PermissionError, match="lease held by ap-core"):
        wf.acquire_lease(tid, "ap-qa", ttl_sec=60)
    with pytest.raises(PermissionError, match="cannot release lease"):
        wf.release_lease(tid, "ap-qa")
    wf.release_lease(tid, "ap-core")

    blocked = wf.block_task(tid, "waiting on ADR", actor="master")
    assert blocked["state"] == "blocked"
    unblocked = wf.unblock_task(tid, actor="master")
    assert unblocked["state"] == "planning"

    reassigned = wf.reassign_task(tid, "master", assignee="ap-qa", note="handoff")
    assert reassigned["assignee"] == "ap-qa"

    cancelled = wf.cancel_task(tid, "obsolete", actor="human")
    assert cancelled["state"] == "cancelled"


def test_unblock_returns_only_to_the_state_the_task_was_blocked_in(tmp_path: Path) -> None:
    _setup(tmp_path)
    wf = WorkflowEngine(tmp_path, clock=Clock())
    tid = wf.create_task("Task", "Desc", for_you=FOR_YOU)["task_id"]
    wf.assign_task(tid, "ap-core", assigned_by="human")
    wf.block_task(tid, "waiting", actor="master")

    with pytest.raises(ValueError, match="already blocked"):
        wf.block_task(tid, "still waiting", actor="master")
    for target in ("in_progress", "final_gate", "done"):
        with pytest.raises(ValueError, match="can only be unblocked to 'planning'"):
            wf.unblock_task(tid, actor="master", target_state=target)
    assert wf.get_task(tid)["state"] == "blocked"
    with pytest.raises(PermissionError, match="only a master or the human"):
        wf.unblock_task(tid, actor="ap-core", target_state="planning")

    assert wf.unblock_task(tid, actor="master", target_state="planning")["state"] == "planning"


def test_sync_agent_and_board_snapshot(tmp_path: Path) -> None:
    _setup(tmp_path)
    wf = WorkflowEngine(tmp_path, clock=Clock())
    goal = wf.create_goal("Goal 1")
    task = wf.create_task("Task 1", "Desc", goal_id=goal["goal_id"], for_you=FOR_YOU)
    wf.assign_task(task["task_id"], "ap-core", assigned_by="human")

    snap = wf.board_snapshot()
    assert snap["db_exists"] is True
    assert len(snap["tasks"]) == 1
    assert len(snap["agents"]) == 4

    sync = wf.sync_agent("ap-core", advance_cursor=True)
    assert len(sync["actionable_tasks"]) == 1
    assert sync["unread_count"] >= 1
    assert wf.sync_agent("ap-core", advance_cursor=False)["unread_count"] == 0


def _spec_steps() -> list[dict[str, Any]]:
    return [
        {
            "file": "src/x.py",
            "action": "modify",
            "where": "after main",
            "what": "Add the helper.",
            "how": "src/x.py:1-4",
            "check": "uv run pytest tests/test_x.py -q",
            "standards": [],
            "depends_on": [],
        },
        {
            "file": "tests/test_x.py",
            "action": "test",
            "where": "new module",
            "what": "Cover the helper.",
            "how": "tests/test_x.py:1-4",
            "check": "uv run pytest tests/test_x.py -q",
            "standards": [],
            "depends_on": [1],
        },
    ]


def _write_sources(root: Path) -> None:
    """The files ``_spec_steps`` anchors into."""
    (root / "src").mkdir(parents=True, exist_ok=True)
    (root / "tests").mkdir(exist_ok=True)
    body = "LIMIT = 3\n\n\ndef main() -> None:\n    pass\n"
    (root / "src" / "x.py").write_text(body, encoding="utf-8")
    (root / "tests" / "test_x.py").write_text(body, encoding="utf-8")


def test_require_spec_rejects_free_text_and_accepts_a_structured_plan(tmp_path: Path) -> None:
    _setup(tmp_path)
    _write_sources(tmp_path / "repo")
    wf = WorkflowEngine(tmp_path, clock=Clock())
    task = wf.create_task(
        "Spec the change",
        "Require a work spec",
        owned_paths=["src/**", "tests/**"],
        for_you=FOR_YOU,
    )
    wf.assign_task(task["task_id"], "ap-core", assigned_by="human")

    free_text = wf.submit_plan(
        task["task_id"],
        "ap-core",
        parts=plain_parts(),
        **_valid_plan_kwargs(),
        require_spec=True,
    )
    assert free_text["validation"]["valid"] is False
    assert free_text["gate"] is None
    assert any("step must be an object" in error for error in free_text["validation"]["errors"])

    structured = wf.submit_plan(
        task["task_id"],
        "ap-core",
        risks=plain_risks(),
        parts=plain_parts(),
        summary="Implement feature X with a work spec",
        steps=_spec_steps(),
        inputs=["docs/spec.md"],
        outputs=["src/x.py"],
        test_plan=["uv run pytest tests/test_x.py"],
        files_to_touch=["src/x.py", "tests/test_x.py"],
        require_spec=True,
        repo_root=tmp_path / "repo",
    )
    assert structured["validation"]["valid"] is True
    assert structured["plan"]["status"] == "pending_approval"
    assert structured["plan"]["require_spec"] is True
    assert structured["task"]["state"] == "plan_review"
    # A later read of the stored plan still enforces the flag, with no extra argument.
    assert validate_plan(structured["plan"])["valid"] is True
    assert free_text["plan"]["require_spec"] is True
    assert validate_plan(free_text["plan"])["valid"] is False


def _submit_spec(
    wf: WorkflowEngine, task_id: str, ref: str, repo_root: Path | None = None
) -> dict[str, Any]:
    steps = _spec_steps()
    steps[0]["standards"] = [ref]
    return wf.submit_plan(
        task_id,
        "ap-core",
        risks=plain_risks(),
        parts=plain_parts(),
        summary="Implement feature X with a work spec",
        steps=steps,
        inputs=["docs/spec.md"],
        outputs=["src/x.py"],
        test_plan=["uv run pytest tests/test_x.py"],
        files_to_touch=["src/x.py", "tests/test_x.py"],
        require_spec=True,
        repo_root=repo_root,
    )


def _write_standard(root: Path) -> None:
    directory = root / "docs" / "standards"
    directory.mkdir(parents=True)
    (directory / "style.md").write_text("# Style\n\n## 1. Runtime and typing\n", encoding="utf-8")


@pytest.mark.parametrize(
    "ref",
    ["docs/standards/style.md#no-such-heading", "docs/standards/missing.md#style"],
)
def test_require_spec_rejects_a_standards_ref_that_does_not_resolve(
    tmp_path: Path, ref: str
) -> None:
    _setup(tmp_path)
    _write_standard(tmp_path / "repo")
    _write_sources(tmp_path / "repo")
    wf = WorkflowEngine(tmp_path, clock=Clock())
    task_id = wf.create_task("Spec the change", "Require a work spec", for_you=FOR_YOU)["task_id"]
    wf.assign_task(task_id, "ap-core", assigned_by="human")

    bad = _submit_spec(wf, task_id, ref, tmp_path / "repo")

    assert bad["plan"]["status"] == "validation_failed"
    assert bad["gate"] is None
    assert any("standards" in error for error in bad["validation"]["errors"])

    good = _submit_spec(
        wf, task_id, "docs/standards/style.md#1-runtime-and-typing", tmp_path / "repo"
    )

    assert good["plan"]["status"] == "pending_approval"


def test_require_spec_reads_standards_from_the_repo_holding_the_state_dir(
    tmp_path: Path,
) -> None:
    state = tmp_path / ".agentplane"
    _setup(state)
    _write_standard(tmp_path)
    _write_sources(tmp_path)
    wf = WorkflowEngine(state, clock=Clock())
    task_id = wf.create_task("Spec the change", "Require a work spec", for_you=FOR_YOU)["task_id"]
    wf.assign_task(task_id, "ap-core", assigned_by="human")

    result = _submit_spec(wf, task_id, "docs/standards/style.md#1-runtime-and-typing")

    assert result["validation"]["errors"] == []


def _spec_task(tmp_path: Path) -> tuple[WorkflowEngine, str, Path]:
    repo = tmp_path / "repo"
    _setup(repo / ".agentplane")
    _write_sources(repo)
    wf = WorkflowEngine(repo / ".agentplane", clock=Clock())
    task_id = wf.create_task("Spec the change", "Require a work spec", for_you=FOR_YOU)["task_id"]
    wf.assign_task(task_id, "ap-core", assigned_by="human")
    return wf, task_id, repo


def _submit_steps(
    wf: WorkflowEngine, task_id: str, steps: list[dict[str, Any]], *, require_spec: bool = True
) -> dict[str, Any]:
    return wf.submit_plan(
        task_id,
        "ap-core",
        risks=plain_risks(),
        parts=plain_parts(),
        summary="Implement feature X with a work spec",
        steps=steps,
        inputs=["docs/spec.md"],
        outputs=["src/x.py"],
        test_plan=["uv run pytest tests/test_x.py"],
        files_to_touch=[step["file"] for step in steps],
        require_spec=require_spec,
    )


@pytest.mark.parametrize(
    ("overrides", "refusal"),
    [
        ({"where": "after `missing`"}, "where anchor not in the symbol map: missing"),
        ({"how": "src/x.py:1-99"}, "how range 1-99 is outside src/x.py (5 lines)"),
        ({"how": "src/gone.py:1-2"}, "how file src/gone.py is not in the line map"),
        ({"how": "../secret.py:1-1"}, "../secret.py resolves outside the repository"),
        ({"how": "link.py:1-1"}, "link.py resolves outside the repository"),
        ({"file": "link.py"}, "link.py resolves outside the repository"),
        ({"file": "src/gone.py"}, "modify needs an existing file: src/gone.py"),
        ({"file": "src/gone.py", "action": "delete"}, "delete needs an existing file"),
        ({"file": "src"}, "modify needs an existing file: src"),
        ({"how": "a" * 5000 + ":1-1"}, "is not in the line map"),
    ],
)
def test_require_spec_refuses_an_anchor_the_repository_lacks(
    tmp_path: Path, overrides: dict[str, str], refusal: str
) -> None:
    wf, task_id, repo = _spec_task(tmp_path)
    (tmp_path / "secret.py").write_text("main = 1\n", encoding="utf-8")
    (repo / "link.py").symlink_to(tmp_path / "secret.py")
    steps = _spec_steps()
    steps[0].update(overrides)

    result = _submit_steps(wf, task_id, steps)

    assert result["plan"]["status"] == "validation_failed"
    assert result["gate"] is None
    assert any(refusal in error for error in result["validation"]["errors"]), result["validation"]


def test_require_spec_accepts_anchors_that_are_there_or_come_from_earlier_steps(
    tmp_path: Path,
) -> None:
    wf, task_id, repo = _spec_task(tmp_path)
    (repo / "src" / "broken.py").write_text("def (:\n", encoding="utf-8")
    steps = _spec_steps()
    steps[0]["where"] = "after `LIMIT`, e.g. near `main()` in x.py"
    extra = [
        {"file": "src/new.py", "action": "create", "where": "new module"},
        {"file": "src/new.py", "action": "modify", "where": "after `later`"},
        {"file": "src/broken.py", "action": "modify", "where": "after `unknown_name`"},
    ]
    steps.extend({**steps[0], **step} for step in extra)

    result = _submit_steps(wf, task_id, steps)

    assert result["validation"]["errors"] == []


def test_a_plan_without_require_spec_reads_no_repository_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    wf, task_id, _ = _spec_task(tmp_path)

    def refuse(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("the repository must not be read")

    monkeypatch.setattr("agentplane.services.workflow._read_anchors", refuse)
    steps = _spec_steps()
    steps[0]["where"] = "after `missing`"

    result = _submit_steps(wf, task_id, steps, require_spec=False)

    assert result["plan"]["status"] == "pending_approval"


def test_only_a_moderator_can_assign_a_task(tmp_path: Path) -> None:
    _setup(tmp_path)
    wf = WorkflowEngine(tmp_path, clock=Clock())
    tid = wf.create_task("Guarded", "Assign needs a moderator", for_you=FOR_YOU)["task_id"]

    for by in (None, "", "ap-core", "nobody"):
        with pytest.raises(PermissionError, match="only a master or the human"):
            wf.assign_task(tid, "ap-core", reviewer="ap-core", assigned_by=by)
    untouched = wf.get_task(tid)
    assert (untouched["state"], untouched["assignee"], untouched["reviewer"]) == (
        "intake",
        None,
        None,
    )

    assert wf.assign_task(tid, "ap-core", assigned_by="master")["assignee"] == "ap-core"


def test_a_revised_plan_can_add_a_file_inside_the_assigned_paths(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _setup(repo / ".agentplane")
    _write_sources(repo)
    wf = WorkflowEngine(repo / ".agentplane", clock=Clock())
    assigned = ["src/**", "tests/**"]
    task_id = wf.create_task(
        "Spec the change", "Require a work spec", owned_paths=assigned, for_you=FOR_YOU
    )["task_id"]
    wf.assign_task(task_id, "ap-core", assigned_by="human")

    only_test = {**_spec_steps()[1], "depends_on": []}
    first = _submit_steps(wf, task_id, [only_test])
    assert first["plan"]["status"] == "pending_approval", first["validation"]
    changed = wf.decide_gate(
        first["gate"]["gate_id"], decision="changes_requested", decided_by="human"
    )
    assert changed["task"]["owned_paths"] == assigned

    second = _submit_steps(wf, task_id, _spec_steps())
    assert second["plan"]["status"] == "pending_approval", second["validation"]

    approved = wf.decide_gate(second["gate"]["gate_id"], decision="approved", decided_by="human")
    assert approved["task"]["owned_paths"] == ["src/x.py", "tests/test_x.py"]


def test_submit_qa_sets_pr_verdict_and_withholds_gate2_until_blockers_clear(
    tmp_path: Path,
) -> None:
    from agentplane.services.pulls import PullService

    sdir = tmp_path / ".agentplane"
    _setup(sdir)
    wf = WorkflowEngine(sdir, clock=Clock())
    pulls = PullService(sdir, clock=Clock())

    tid = wf.create_task("PR Gate 2", "Test submit-qa + blockers", for_you=FOR_YOU)["task_id"]
    wf.assign_task(tid, "ap-core", assigned_by="human")
    plan = wf.submit_plan(
        tid,
        risks=plain_risks(),
        parts=plain_parts(),
        author="ap-core",
        summary="Plan for testing Gate 2 blockers",
        steps=["step 1"],
        inputs=["a.py"],
        outputs=["b.py"],
        test_plan=["pytest"],
        files_to_touch=["b.py"],
    )
    wf.decide_gate(plan["gate"]["gate_id"], decision="approved", decided_by="human")
    wf.submit_work(
        tid,
        author="ap-core",
        summary="done",
        changed_files=["b.py"],
        test_summary="pytest",
        knowledge={"candidates": [], "none_reason": "none", "used": []},
    )
    pulls.link(tid, 44, by="ap-core", head_sha="abc1234", state="draft")
    wf.submit_review(tid, "human", kind="code_review", verdict="pass", summary="ok")

    # submit-qa requires matching head_sha when PRs with head_sha are linked
    with pytest.raises(ValueError, match="requires --head"):
        wf.submit_review(tid, "human", kind="qa_test", verdict="pass", summary="ok")
    with pytest.raises(ValueError, match="is for head"):
        wf.submit_review(
            tid, "human", kind="qa_test", verdict="pass", summary="ok", head_sha="wrong000"
        )

    # submit-qa records PASS on PR #44, but Gate 2 waits while draft and CI is pending
    qa_res = wf.submit_review(
        tid, "human", kind="qa_test", verdict="pass", summary="ok", head_sha="abc1234"
    )
    assert qa_res["gate"] is None
    assert qa_res["task"]["state"] == "in_review"
    assert qa_res["gate2_blockers"] == ["#44 is a draft", "#44 has pending CI"]
    pr_rec = pulls.records(tid)["prs"][0]
    assert pr_rec["qa"]["verdict"] == "PASS"
    assert pr_rec["qa"]["head_sha"] == "abc1234"

    # Marking PR #44 ready still withholds Gate 2 while CI is pending
    pulls.link(tid, 44, by="ap-core", state="ready")
    assert wf.get_task(tid)["state"] == "in_review"

    # Reporting passing CI opens Gate 2 automatically
    pulls.link(tid, 44, by="ap-core", ci="pass")
    task_after = wf.get_task(tid)
    assert task_after["state"] == "final_gate"
    assert any(
        g["gate_type"] == "final_go_ahead" and g["status"] == "pending" for g in task_after["gates"]
    )


def test_submit_qa_resolves_short_sha_to_full_head_and_refuses_stale_head(tmp_path: Path) -> None:
    from agentplane.services.pulls import PullService

    sdir = tmp_path / ".agentplane"
    _setup(sdir)
    wf = WorkflowEngine(sdir, clock=Clock())
    pulls = PullService(sdir, clock=Clock())

    tid = wf.create_task("Short SHA QA", "Test short sha matching on submit-qa", for_you=FOR_YOU)[
        "task_id"
    ]
    wf.assign_task(tid, "ap-core", assigned_by="human")
    plan = wf.submit_plan(
        tid,
        risks=plain_risks(),
        parts=plain_parts(),
        author="ap-core",
        summary="Plan for testing short SHA QA",
        steps=["step 1"],
        inputs=["a.py"],
        outputs=["b.py"],
        test_plan=["pytest"],
        files_to_touch=["b.py"],
    )
    wf.decide_gate(plan["gate"]["gate_id"], decision="approved", decided_by="human")
    wf.submit_work(
        tid,
        author="ap-core",
        summary="done",
        changed_files=["b.py"],
        test_summary="pytest",
        knowledge={"candidates": [], "none_reason": "none", "used": []},
    )
    full_sha = "deadbeef0123456789abcdef0123456789abcdef"
    pulls.link(tid, 45, by="ap-core", head_sha=full_sha, state="ready", ci="pass")
    wf.submit_review(tid, "human", kind="code_review", verdict="pass", summary="ok")

    with pytest.raises(ValueError, match="is for head"):
        wf.submit_review(
            tid, "human", kind="qa_test", verdict="pass", summary="ok", head_sha=full_sha[:6]
        )

    res = wf.submit_review(
        tid, "human", kind="qa_test", verdict="pass", summary="ok", head_sha=full_sha[:8]
    )
    pr_rec = pulls.records(tid)["prs"][0]
    assert pr_rec["qa"]["head_sha"] == full_sha
    assert pr_rec["stale"] is False
    assert res["task"]["state"] == "final_gate"


def test_gate_2_stores_each_linked_head_without_record(tmp_path: Path) -> None:
    sdir = tmp_path / ".agentplane"
    _setup(sdir)
    wf = WorkflowEngine(sdir, clock=Clock())
    pulls = PullService(sdir, clock=Clock())
    tid = wf.create_task("Store heads", "Gate 2 stores heads", for_you=FOR_YOU)["task_id"]
    wf.assign_task(tid, "ap-core", assigned_by="human")
    plan = wf.submit_plan(
        tid,
        risks=plain_risks(),
        parts=plain_parts(),
        author="ap-core",
        summary="Plan for storing Gate 2 heads",
        steps=["step 1"],
        inputs=["a.py"],
        outputs=["b.py"],
        test_plan=["pytest"],
        files_to_touch=["b.py"],
    )
    wf.decide_gate(plan["gate"]["gate_id"], decision="approved", decided_by="human")
    wf.submit_work(
        tid,
        author="ap-core",
        summary="done",
        changed_files=["b.py"],
        test_summary="pytest",
        knowledge={"candidates": [], "none_reason": "none", "used": []},
    )
    head = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    pulls.link(tid, 1, by="ap-core", head_sha=head, state="ready", ci="pass")
    pulls.link(tid, 2, by="ap-core", head_sha=head, state="ready", ci="pass")
    wf.submit_review(tid, "human", kind="code_review", verdict="pass", summary="ok")
    wf.submit_review(tid, "human", kind="qa_test", verdict="pass", summary="ok", head_sha=head)
    pending = [g for g in wf.get_task(tid)["gates"] if g["status"] == "pending"]
    decided = wf.decide_gate(
        pending[-1]["gate_id"],
        decision="approved",
        decided_by="human",
        expected_head_sha=head,
    )
    payload = decided["gate"]["payload"]
    assert payload["heads"]["1"] == head
    assert payload["heads"]["2"] == head


def test_submit_qa_refuses_ambiguous_short_sha_across_linked_prs(tmp_path: Path) -> None:
    from agentplane.services.pulls import PullService

    sdir = tmp_path / ".agentplane"
    _setup(sdir)
    wf = WorkflowEngine(sdir, clock=Clock())
    pulls = PullService(sdir, clock=Clock())

    tid = wf.create_task(
        "Ambiguous SHA QA", "Refuse shared prefix across two PRs", for_you=FOR_YOU
    )["task_id"]
    wf.assign_task(tid, "ap-core", assigned_by="human")
    plan = wf.submit_plan(
        tid,
        risks=plain_risks(),
        parts=plain_parts(),
        author="ap-core",
        summary="Plan for testing ambiguous short SHA",
        steps=["step 1"],
        inputs=["a.py"],
        outputs=["b.py"],
        test_plan=["pytest"],
        files_to_touch=["b.py"],
    )
    wf.decide_gate(plan["gate"]["gate_id"], decision="approved", decided_by="human")
    wf.submit_work(
        tid,
        author="ap-core",
        summary="done",
        changed_files=["b.py"],
        test_summary="pytest",
        knowledge={"candidates": [], "none_reason": "none", "used": []},
    )
    sha_a = "1234567890abcdef1234567890abcdef12345678"
    sha_b = "1234567fffffffffffffffffffffffffffffffff"
    pulls.link(tid, 80, by="ap-core", head_sha=sha_a, state="ready")
    pulls.link(tid, 81, by="ap-core", head_sha=sha_b, state="ready")
    wf.submit_review(tid, "human", kind="code_review", verdict="pass", summary="ok")

    with pytest.raises(ValueError, match="ambiguous across linked PRs"):
        wf.submit_review(
            tid, "human", kind="qa_test", verdict="pass", summary="ok", head_sha="1234567"
        )
    assert all(pr["qa"] is None for pr in pulls.records(tid)["prs"])


def test_submit_qa_accepts_each_of_two_different_heads(tmp_path: Path) -> None:
    from agentplane.services.pulls import PullService

    sdir = tmp_path / ".agentplane"
    _setup(sdir)
    wf = WorkflowEngine(sdir, clock=Clock())
    pulls = PullService(sdir, clock=Clock())

    tid = wf.create_task("Two heads QA", "Pass each linked head on its own", for_you=FOR_YOU)[
        "task_id"
    ]
    wf.assign_task(tid, "ap-core", assigned_by="human")
    plan = wf.submit_plan(
        tid,
        risks=plain_risks(),
        parts=plain_parts(),
        author="ap-core",
        summary="Plan for two different heads",
        steps=["step 1"],
        inputs=["a.py"],
        outputs=["b.py"],
        test_plan=["pytest"],
        files_to_touch=["b.py"],
    )
    wf.decide_gate(plan["gate"]["gate_id"], decision="approved", decided_by="human")
    wf.submit_work(
        tid,
        author="ap-core",
        summary="done",
        changed_files=["b.py"],
        test_summary="pytest",
        knowledge={"candidates": [], "none_reason": "none", "used": []},
    )
    head_a = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    head_b = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    pulls.link(tid, 90, by="ap-core", head_sha=head_a, state="ready", ci="pass")
    pulls.link(tid, 91, by="ap-core", head_sha=head_b, state="ready", ci="pass")
    wf.submit_review(tid, "human", kind="code_review", verdict="pass", summary="ok")

    with pytest.raises(ValueError, match="requires --head"):
        wf.submit_review(tid, "human", kind="qa_test", verdict="pass", summary="ok")
    with pytest.raises(ValueError, match="no linked PR matches"):
        wf.submit_review(
            tid, "human", kind="qa_test", verdict="pass", summary="ok", head_sha="ccccccc"
        )

    first = wf.submit_review(
        tid, "human", kind="qa_test", verdict="pass", summary="ok", head_sha=head_a
    )
    assert first["gate"] is None
    assert first["task"]["state"] == "in_review"
    by_number = {pr["number"]: pr for pr in pulls.records(tid)["prs"]}
    assert by_number[90]["qa"]["verdict"] == "PASS"
    assert by_number[90]["qa"]["head_sha"] == head_a
    assert by_number[91]["qa"] is None

    second = wf.submit_review(
        tid, "human", kind="qa_test", verdict="pass", summary="ok", head_sha=head_b
    )
    by_number = {pr["number"]: pr for pr in pulls.records(tid)["prs"]}
    assert by_number[91]["qa"]["verdict"] == "PASS"
    assert by_number[91]["qa"]["head_sha"] == head_b
    assert second["task"]["state"] == "final_gate"


def test_cancel_closes_pending_gates_and_refuses_stale_gate_decisions(tmp_path: Path) -> None:
    sdir = tmp_path / ".agentplane"
    _setup(sdir)
    wf = WorkflowEngine(sdir, clock=Clock())

    # 1) Cancel during Gate 1 closes the pending Gate 1 and refuses later decision
    t1 = wf.create_task("Gate 1 cancel", "Cancel during plan_review", for_you=FOR_YOU)["task_id"]
    wf.assign_task(t1, "ap-core", assigned_by="human")
    p1 = wf.submit_plan(
        t1,
        risks=plain_risks(),
        parts=plain_parts(),
        author="ap-core",
        summary="Plan for t1",
        steps=["step 1"],
        inputs=["a.py"],
        outputs=["b.py"],
        test_plan=["pytest"],
        files_to_touch=["b.py"],
    )
    g1_id = p1["gate"]["gate_id"]
    wf.cancel_task(t1, "no longer needed", actor="human")
    assert wf.get_task(t1)["state"] == "cancelled"
    assert wf.get_task(t1)["gates"][0]["status"] == "cancelled"
    with pytest.raises(ValueError, match="already decided"):
        wf.decide_gate(g1_id, decision="approved", decided_by="human")
    assert wf.get_task(t1)["state"] == "cancelled"

    # 2) Blocking a task with a pending gate refuses gate decision without changing task/gate
    t2 = wf.create_task("Gate 1 block", "Block during plan_review", for_you=FOR_YOU)["task_id"]
    wf.assign_task(t2, "ap-core", assigned_by="human")
    p2 = wf.submit_plan(
        t2,
        risks=plain_risks(),
        parts=plain_parts(),
        author="ap-core",
        summary="Plan for t2",
        steps=["step 1"],
        inputs=["a.py"],
        outputs=["b.py"],
        test_plan=["pytest"],
        files_to_touch=["b.py"],
    )
    g2_id = p2["gate"]["gate_id"]
    wf.block_task(t2, "waiting on dependency", actor="human")
    with pytest.raises(ValueError, match="cannot decide Gate 1"):
        wf.decide_gate(g2_id, decision="approved", decided_by="human")
    assert wf.get_task(t2)["state"] == "blocked"
    assert wf.get_task(t2)["gates"][0]["status"] == "pending"

    # 3) Cancel during Gate 2 closes the pending Gate 2
    t3 = wf.create_task("Gate 2 cancel", "Cancel during final_gate", for_you=FOR_YOU)["task_id"]
    wf.assign_task(t3, "ap-core", assigned_by="human")
    p3 = wf.submit_plan(
        t3,
        risks=plain_risks(),
        parts=plain_parts(),
        author="ap-core",
        summary="Plan for t3",
        steps=["step 1"],
        inputs=["a.py"],
        outputs=["b.py"],
        test_plan=["pytest"],
        files_to_touch=["b.py"],
    )
    wf.decide_gate(p3["gate"]["gate_id"], decision="approved", decided_by="human")
    wf.submit_work(
        t3,
        author="ap-core",
        summary="done",
        changed_files=["b.py"],
        test_summary="pytest",
        knowledge={"candidates": [], "none_reason": "none", "used": []},
    )
    wf.submit_review(t3, "human", kind="code_review", verdict="pass", summary="ok")
    qa_res = wf.submit_review(t3, "human", kind="qa_test", verdict="pass", summary="ok")
    g3_id = qa_res["gate"]["gate_id"]
    assert wf.get_task(t3)["state"] == "final_gate"
    wf.cancel_task(t3, "superseded", actor="human")
    assert wf.get_task(t3)["state"] == "cancelled"
    gates_t3 = {g["gate_id"]: g for g in wf.get_task(t3)["gates"]}
    assert gates_t3[g3_id]["status"] == "cancelled"
    with pytest.raises(ValueError, match="already decided"):
        wf.decide_gate(g3_id, decision="approved", decided_by="human")
    assert wf.get_task(t3)["state"] == "cancelled"

    # 4) Blocking during Gate 2 refuses Gate 2 decision without changing task/gate
    t4 = wf.create_task("Gate 2 block", "Block during final_gate", for_you=FOR_YOU)["task_id"]
    wf.assign_task(t4, "ap-core", assigned_by="human")
    p4 = wf.submit_plan(
        t4,
        risks=plain_risks(),
        parts=plain_parts(),
        author="ap-core",
        summary="Plan for t4",
        steps=["step 1"],
        inputs=["a.py"],
        outputs=["b.py"],
        test_plan=["pytest"],
        files_to_touch=["b.py"],
    )
    wf.decide_gate(p4["gate"]["gate_id"], decision="approved", decided_by="human")
    wf.submit_work(
        t4,
        author="ap-core",
        summary="done",
        changed_files=["b.py"],
        test_summary="pytest",
        knowledge={"candidates": [], "none_reason": "none", "used": []},
    )
    wf.submit_review(t4, "human", kind="code_review", verdict="pass", summary="ok")
    qa4 = wf.submit_review(t4, "human", kind="qa_test", verdict="pass", summary="ok")
    g4_id = qa4["gate"]["gate_id"]
    wf.block_task(t4, "freeze", actor="human")
    with pytest.raises(ValueError, match="cannot decide Gate 2"):
        wf.decide_gate(g4_id, decision="approved", decided_by="human")
    assert wf.get_task(t4)["state"] == "blocked"
    gates_t4 = {g["gate_id"]: g for g in wf.get_task(t4)["gates"]}
    assert gates_t4[g4_id]["status"] == "pending"


LESSON = "WHEN you change a guard DO try the bypass BECAUSE QA tries it first"


def _git(repo: Path, *args: str) -> str:
    identity = ["-c", "user.name=t", "-c", "user.email=t@t.local", "-c", "commit.gpgsign=false"]
    done = subprocess.run(  # noqa: S603
        ["git", "-C", str(repo), *identity, *args],  # noqa: S607
        check=True,
        capture_output=True,
    )
    return done.stdout.decode().strip()


def _reviewable(tmp_path: Path) -> tuple[WorkflowEngine, KnowledgeStore, str, Path]:
    """A task in review whose work is a commit on a branch that main does not have."""
    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "a.py").write_text("old = 1\n", encoding="utf-8")
    (repo / ".gitignore").write_text(".agentplane/\n", encoding="utf-8")
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base")
    state = repo / ".agentplane"
    _setup(state)
    store = KnowledgeStore(state / "knowledge", state)
    wf = WorkflowEngine(state, knowledge=store)
    tid = _in_review(wf, reviewer="master", qa_agent="qa")
    _git(repo, "checkout", "-q", "-b", "work")
    (repo / "src" / "a.py").write_text("new = 2\n", encoding="utf-8")
    _git(repo, "commit", "-q", "-am", "fix")
    commit = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "-q", "main")
    with write_connection(state) as conn:
        bus.publish(
            conn,
            channel="review",
            from_agent="dev",
            to_agent="master",
            kind="task.ready_for_review",
            summary="Work ready for review",
            now=START.isoformat(),
            task_id=tid,
            payload={"commit": commit},
        )
    return wf, store, tid, repo


def _pass(wf: WorkflowEngine, tid: str, **more: Any) -> dict[str, Any]:
    return wf.submit_review(tid, "master", kind="code_review", verdict="pass", summary="ok", **more)


def _lines(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text("utf-8").splitlines() if line.strip()]


def _entries(store: KnowledgeStore) -> list[dict[str, Any]]:
    return _lines(store.entries_path)


def _proposals(store: KnowledgeStore) -> list[dict[str, Any]]:
    return [row for row in _lines(store.candidates_path) if row.get("source") == "review"]


def test_a_pass_with_a_lesson_proposes_it_and_keeps_nothing(tmp_path: Path) -> None:
    wf, store, tid, repo = _reviewable(tmp_path)
    done = _pass(wf, tid, lesson=LESSON, at="src/a.py:1")

    assert done["review"]["verdict"] == "pass"
    (proposal,) = _proposals(store)
    assert proposal["id"] == done["lesson_proposed"]
    assert (proposal["author"], proposal["ref_id"], proposal["auto"]) == ("master", tid, False)
    assert proposal["title"] == "WHEN you change a guard DO try the bypass"
    assert proposal["summary"] == "BECAUSE QA tries it first"
    (cited,) = proposal["evidence"]
    assert (cited["path"], cited["start_line"], cited["end_line"]) == ("src/a.py", 1, 1)
    # The hash is of the reviewed lines, which main does not hold yet.
    assert cited["line_hash"] == hashlib.sha256(b"new = 2").hexdigest()
    # A proposal is not a kept lesson: no entry, nothing active, nothing in a pack.
    assert _entries(store) == []
    assert store.active() == []
    packed = pack("dev", task=tid, section="knowledge", root=repo, state_dir=repo / ".agentplane")
    assert "try the bypass" not in packed.text
    # Not an automatic copy, so the hiding of K1 leaves it in the waiting list.
    assert [row["id"] for row in read_bank(repo)["candidates"]] == [done["lesson_proposed"]]


def test_a_pass_without_a_lesson_proposes_nothing(tmp_path: Path) -> None:
    wf, store, tid, _ = _reviewable(tmp_path)
    done = _pass(wf, tid)
    assert "lesson_proposed" not in done
    assert _entries(store) == []
    assert _proposals(store) == []


@pytest.mark.parametrize(
    "more",
    [
        {"lesson": LESSON},
        {"at": "src/a.py:1"},
        {"lesson": "remember this", "at": "src/a.py:1"},
        {"lesson": "WHEN <what> DO <what> BECAUSE <why>", "at": "src/a.py:1"},
        {"lesson": f"WHEN {'x' * 200} DO y BECAUSE z", "at": "src/a.py:1"},
        {"lesson": LESSON, "at": "src/a.py:9"},
        {"lesson": LESSON, "at": "src/none.py:1"},
    ],
)
def test_a_bad_lesson_records_no_verdict(tmp_path: Path, more: dict[str, str]) -> None:
    wf, store, tid, _ = _reviewable(tmp_path)
    with pytest.raises(ValueError):
        _pass(wf, tid, **more)
    assert wf.get_task(tid)["state"] == "in_review"
    assert wf.get_task(tid)["reviews"] == []
    assert _entries(store) == []
    assert _proposals(store) == []
    assert _pass(wf, tid)["review"]["verdict"] == "pass"


@pytest.mark.parametrize(
    ("kind", "verdict", "by"), [("code_review", "fail", "master"), ("qa_test", "pass", "qa")]
)
def test_only_a_passing_review_proposes_a_lesson(
    tmp_path: Path, kind: str, verdict: str, by: str
) -> None:
    wf, store, tid, _ = _reviewable(tmp_path)
    with pytest.raises(ValueError, match="passing submit-review"):
        wf.submit_review(
            tid, by, kind=kind, verdict=verdict, summary="s", lesson=LESSON, at="src/a.py:1"
        )
    assert wf.get_task(tid)["reviews"] == []
    assert _proposals(store) == []


def test_a_lesson_already_proposed_is_not_proposed_again(tmp_path: Path) -> None:
    wf, store, tid, _ = _reviewable(tmp_path)
    store.propose_lesson(store.prepare_lesson(LESSON, "src/a.py:1", author="lead", task_id="t0"))
    done = _pass(wf, tid, lesson=LESSON, at="src/a.py:1")
    assert done["review"]["verdict"] == "pass"
    assert "already kept or proposed" in done["warnings"][0]
    assert "lesson_proposed" not in done
    assert len(_proposals(store)) == 1


def test_a_lesson_already_kept_is_not_proposed(tmp_path: Path) -> None:
    wf, store, tid, repo = _reviewable(tmp_path)
    proposal = store.prepare_lesson(LESSON, "src/a.py:1", author="lead", task_id="t0")
    kept = {key: proposal[key] for key in ("kind", "title", "summary", "scopes", "evidence")}
    # Same WHEN and DO in other letter case.
    kept["title"] = kept["title"].replace("guard", "GUARD")
    store.append_entry({**kept, "author": "lead", "status": "active", "verified_at": "2026-12-24"})
    done = _pass(wf, tid, lesson=LESSON, at="src/a.py:1")
    assert "already kept or proposed" in done["warnings"][0]
    assert _proposals(store) == []
    assert len(_entries(store)) == 1
    # A kept lesson does reach the pack, so the check above can fail.
    packed = pack("dev", task=tid, section="knowledge", root=repo, state_dir=repo / ".agentplane")
    assert "try the bypass" in packed.text


def _planned(wf: WorkflowEngine, title: str, files: list[str]) -> tuple[str, dict[str, Any]]:
    tid = str(wf.create_task(title, "d", for_you=FOR_YOU)["task_id"])
    wf.assign_task(tid, "dev", assigned_by="human")
    result = wf.submit_plan(
        tid,
        "dev",
        parts=plain_parts(),
        **{**_valid_plan_kwargs(), "files_to_touch": files},
    )
    return tid, result


@pytest.mark.parametrize("stage", ["waiting", "approved", "done", "cancelled"])
def test_gate_1_names_another_open_task_that_plans_the_same_file(
    tmp_path: Path, stage: str
) -> None:
    _setup(tmp_path)
    wf = WorkflowEngine(tmp_path)
    first, planned = _planned(wf, "First", ["src/a.py"])
    if stage != "waiting":
        wf.decide_gate(planned["gate"]["gate_id"], decision="approved")
    if stage in ("done", "cancelled"):
        with write_connection(tmp_path) as conn:
            workflow_repo.set_task_state(conn, first, stage, now=START.isoformat())

    _, second = _planned(wf, "Second", ["src"])

    assert second["gate"] is not None
    expected = [f"also in the open plan of {first} (First): src"]
    assert second["validation"]["warnings"] == (
        expected if stage in ("waiting", "approved") else []
    )


@pytest.mark.parametrize(
    "tests", ["", "ruff: ok", "ruff: ok\n<command: what it showed>", "ruff: ok\n \n"]
)
def test_a_hand_in_without_a_line_for_every_test_plan_item_is_refused(
    tmp_path: Path, tests: str
) -> None:
    _setup(tmp_path)
    wf = WorkflowEngine(tmp_path, clock=Clock())
    tid = str(wf.create_task("Task", "Desc", for_you=FOR_YOU)["task_id"])
    wf.assign_task(tid, "ap-core", assigned_by="human")
    plan = wf.submit_plan(
        tid,
        "ap-core",
        parts=plain_parts(),
        **{**_valid_plan_kwargs(), "test_plan": ["ruff", "pytest"]},
    )
    wf.decide_gate(plan["gate"]["gate_id"], decision="approved")

    with pytest.raises(ValueError, match=r"No line for: (1\. ruff|2\. pytest)"):
        wf.submit_work(
            tid, "ap-core", summary="done", test_summary=tests, knowledge=_none_knowledge()
        )

    assert wf.get_task(tid)["state"] == "in_progress"
    handed = wf.submit_work(
        tid,
        "ap-core",
        summary="done",
        test_summary="ruff: ok\npytest: 3 passed",
        knowledge=_none_knowledge(),
    )
    assert handed["task"]["state"] == "in_review"
    assert handed["event"]["payload"]["test_summary"] == "ruff: ok\npytest: 3 passed"


def test_submitted_work_and_verdicts_leave_a_handover(tmp_path: Path) -> None:
    state = tmp_path / ".agentplane"
    _setup(state)
    wf = WorkflowEngine(state, clock=Clock())
    tid = str(wf.create_task("Task", "Desc", for_you=FOR_YOU)["task_id"])
    wf.assign_task(tid, "ap-core", reviewer="ap-architect", qa_agent="ap-qa", assigned_by="human")
    plan = wf.submit_plan(tid, "ap-core", parts=plain_parts(), **_valid_plan_kwargs())
    wf.decide_gate(plan["gate"]["gate_id"], decision="approved")

    wf.submit_work(
        tid,
        "ap-core",
        summary="built it",
        test_summary="pytest: passed",
        knowledge={**_none_knowledge(), "open": ["Write the guide"]},
    )
    _review(wf, tid, "ap-architect", "code_review")

    rows = list_checkpoints(tmp_path)
    by_agent = {row.agent: row for row in rows}
    assert by_agent["ap-core"].summary == f"{tid}: built it"
    assert by_agent["ap-core"].next == ("Write the guide",)
    assert by_agent["ap-architect"].summary == f"{tid}: code_review pass: ok"


def _waiting(wf: WorkflowEngine) -> tuple[str, str]:
    """A task whose first plan waits at Gate 1: the task and the gate."""
    tid = str(wf.create_task("Task", "Desc", for_you=FOR_YOU)["task_id"])
    wf.assign_task(tid, "ap-core", assigned_by="human")
    gate = wf.submit_plan(tid, "ap-core", parts=plain_parts(), **_valid_plan_kwargs())["gate"]
    return tid, str(gate["gate_id"])


def test_a_second_plan_replaces_the_one_that_waits(tmp_path: Path) -> None:
    _setup(tmp_path)
    wf = WorkflowEngine(tmp_path, clock=Clock())
    tid, old = _waiting(wf)
    fixed = {**_valid_plan_kwargs(), "files_to_touch": ["src/y.py"]}
    new = wf.submit_plan(tid, "ap-core", parts=plain_parts(), **fixed)
    assert new["task"]["state"] == "plan_review"
    assert [g["gate_id"] for g in wf.pending_gates()] == [new["gate"]["gate_id"]]
    assert [p["status"] for p in wf.get_task(tid)["plans"]] == ["replaced", "pending_approval"]
    with pytest.raises(ValueError, match="already decided: replaced"):
        wf.decide_gate(old, decision="approved")
    done = wf.decide_gate(new["gate"]["gate_id"], decision="approved")["task"]
    assert done["owned_paths"] == ["src/y.py"]


def test_a_refused_second_plan_keeps_the_waiting_one(tmp_path: Path) -> None:
    _setup(tmp_path)
    _register(tmp_path, "ap-other")
    wf = WorkflowEngine(tmp_path, clock=Clock())
    tid, gate = _waiting(wf)
    docs = {**_valid_plan_kwargs(), "files_to_touch": ["changes/x.md"]}
    refused = wf.submit_plan(tid, "ap-core", parts=plain_parts(), **docs)
    assert refused["gate"] is None
    assert refused["task"]["state"] == "plan_review"
    with pytest.raises(ValueError, match="cannot submit plan"):
        wf.submit_plan(tid, "ap-other", parts=plain_parts(), **_valid_plan_kwargs())
    assert [g["gate_id"] for g in wf.pending_gates()] == [gate]
    assert wf.get_task(tid)["plans"][0]["status"] == "pending_approval"


def test_a_tester_fail_sends_the_result_back_from_gate_2(tmp_path: Path) -> None:
    _setup(tmp_path)
    wf = WorkflowEngine(tmp_path, clock=Clock())
    tid = _in_review(wf, reviewer="ap-architect", qa_agent="ap-qa")
    _review(wf, tid, "ap-architect", "code_review")
    gate = _review(wf, tid, "ap-qa", "qa_test")["gate"]["gate_id"]
    with pytest.raises(ValueError, match="cannot submit review"):
        _review(wf, tid, "ap-qa", "qa_test")
    with pytest.raises(ValueError, match="cannot submit review"):
        wf.submit_review(tid, "ap-architect", kind="code_review", verdict="fail", summary="no")

    back = wf.submit_review(tid, "ap-qa", kind="qa_test", verdict="fail", summary="it crashes")

    assert back["task"]["state"] == "in_progress"
    assert wf.pending_gates() == []
    closed = next(g for g in wf.get_task(tid)["gates"] if g["gate_id"] == gate)
    assert closed["status"] == "changes_requested"
    assert closed["decision_note"] == "QA fail by ap-qa: it crashes"


def test_a_plan_is_answered_with_matching_lessons_and_review_sees_the_same(
    tmp_path: Path,
) -> None:
    state = tmp_path / ".agentplane"
    _setup(state)
    bank = state / "knowledge" / "entries.jsonl"
    bank.parent.mkdir(exist_ok=True)
    lesson = {
        "id": "know_backoff",
        "kind": "gotcha",
        "scopes": ["general"],
        "title": "WHEN you retry an upload DO use backoff",
        "summary": "BECAUSE the server throttles",
        "author": "dev",
        "status": "active",
        "evidence": [{"path": "src/x.py"}],
    }
    bank.write_text(json.dumps(lesson) + "\n", encoding="utf-8")
    wf = WorkflowEngine(state)
    tid = str(wf.create_task("Retry", "d", for_you=FOR_YOU)["task_id"])
    wf.assign_task(tid, "ap-core", assigned_by="human", reviewer="master", qa_agent="qa")
    words = {**_valid_plan_kwargs(), "summary": "Retry the upload with backoff"}

    sent = wf.submit_plan(tid, "ap-core", parts=plain_parts(), **words)

    [line] = sent["validation"]["lessons"]
    assert line.startswith("lesson know_backoff, learned by an agent, not a rule:")
    assert sent["gate"]["payload"]["validation"]["lessons"] == [line]
    # Retired after the plan: review still sees what the assignee saw.
    bank.write_text("", encoding="utf-8")
    wf.decide_gate(sent["gate"]["gate_id"], decision="approved")
    wf.submit_work(
        tid, "ap-core", summary="done", knowledge=_none_knowledge(), test_summary="pytest: passed"
    )
    with read_connection(state) as conn:
        task = workflow_repo.get_task(conn, tid)
        assert task is not None
        shown = next_step._review_lines(conn, task, "master")
    assert shown and all(text.endswith(f" | {line}") for _, text in shown)


def test_a_plan_no_lesson_matches_says_nothing_about_lessons(tmp_path: Path) -> None:
    _setup(tmp_path)
    wf = WorkflowEngine(tmp_path)
    tid = str(wf.create_task("Task", "d", for_you=FOR_YOU)["task_id"])
    wf.assign_task(tid, "ap-core", assigned_by="human")
    sent = wf.submit_plan(tid, "ap-core", parts=plain_parts(), **_valid_plan_kwargs())
    assert "lessons" not in sent["validation"]


def test_the_task_list_carries_what_a_card_shows(tmp_path: Path) -> None:
    _setup(tmp_path)
    wf = WorkflowEngine(tmp_path)
    tid = str(wf.create_task("Task", "d", for_you=FOR_YOU)["task_id"])
    wf.assign_task(tid, "ap-core", assigned_by="human")
    wf.submit_plan(tid, "ap-core", parts=plain_parts(), **_valid_plan_kwargs())
    (tmp_path / "artifacts" / tid / "notes.md").write_text("found\n", encoding="utf-8")

    (card,) = wf.list_tasks()

    assert card["size"]["size"] in ("small", "big")
    assert card["pr"] is None
    assert card["files"] == 1

    PullService(tmp_path).link(tid, number=4, state="draft", by="ap-core")

    assert wf.list_tasks()[0]["pr"] == {"number": 4, "state": "draft"}


@pytest.mark.parametrize(
    ("role", "refused"), [("coding", True), ("core", True), ("docs", False), ("qa", False)]
)
def test_a_plan_of_documents_only_is_refused_for_a_role_that_builds(
    tmp_path: Path, role: str, refused: bool
) -> None:
    _setup(tmp_path)
    wf = WorkflowEngine(tmp_path)
    tid = str(wf.create_task("Task", "d", role=role, for_you=FOR_YOU)["task_id"])
    wf.assign_task(tid, "ap-core", assigned_by="human")
    words = {**_valid_plan_kwargs(), "files_to_touch": ["docs/x.md"]}

    sent = wf.submit_plan(tid, "ap-core", parts=plain_parts(), **words)

    assert (sent["gate"] is None) is refused


def test_work_sent_back_needs_a_new_commit_to_be_handed_in_again(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".gitignore").write_text(".agentplane/\n", encoding="utf-8")
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base")
    state = repo / ".agentplane"
    _setup(state)
    wf = WorkflowEngine(state)
    tid = str(wf.create_task("Task", "Desc", for_you=FOR_YOU)["task_id"])
    wf.assign_task(tid, "ap-core", assigned_by="human", reviewer="master", qa_agent="qa")
    plan = wf.submit_plan(tid, "ap-core", parts=plain_parts(), **_valid_plan_kwargs())
    wf.decide_gate(plan["gate"]["gate_id"], decision="approved")

    def hand_in() -> dict[str, Any]:
        return wf.submit_work(
            tid,
            "ap-core",
            summary="done",
            knowledge=_none_knowledge(),
            test_summary="pytest: passed",
            folder=repo,
        )

    hand_in()
    wf.submit_review(tid, "master", kind="code_review", verdict="fail", summary="no")

    with pytest.raises(ValueError, match="no new commit"):
        hand_in()
    assert wf.get_task(tid)["state"] == "in_progress"

    _git(repo, "commit", "-q", "--allow-empty", "-m", "nothing to change, because")

    assert hand_in()["task"]["state"] == "in_review"
