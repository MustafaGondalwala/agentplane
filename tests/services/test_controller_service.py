"""Tests for Master Controller service and repository (services/controller.py)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from agentplane.services import controller, monitor, pulls, talk, tickets, workflow
from agentplane.storage.db import write_connection
from agentplane.storage.repositories import agents as agents_repo
from agentplane.storage.repositories import settings as settings_repo
from tests.plan_parts import plain_parts
from tests.task_text import FOR_YOU

START = datetime(2026, 12, 6, 10, 0, tzinfo=UTC)


class Clock:
    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> datetime:
        return self.now

    def advance(self, minutes: float) -> None:
        self.now = self.now + timedelta(minutes=minutes)


class _NullKnowledge:
    def note_changed(self, conn: object, **kwargs: Any) -> None:
        return None

    def propose(self, conn: object, **kwargs: Any) -> None:
        return None

    def accept_report(self, conn: object, **kwargs: Any) -> None:
        return None


class _StubListenerHealth:
    def __init__(self, states: dict[str, dict[str, Any]] | None = None) -> None:
        self.states = states or {}

    def state(self, agent_id: str) -> Mapping[str, Any]:
        return self.states.get(agent_id, {"health": "up", "down_since": None})


class _StubBackgroundJobs:
    def crashed_jobs(self) -> Mapping[str, Sequence[str]]:
        return {}

    def local_ml_agents(self) -> set[str]:
        return set()


def _setup(state: Path) -> None:
    with write_connection(state) as conn:
        settings_repo.set_setting(conn, "master_address", "master", now=START.isoformat())
        settings_repo.set_setting(conn, "qa_agent", "ap-qa", now=START.isoformat())
        settings_repo.set_setting(
            conn, "controller_nudge_cooldown_min", "10", now=START.isoformat()
        )
        settings_repo.set_setting(conn, "controller_max_nudges", "2", now=START.isoformat())
        for aid, tier in (("master", "master"), ("ap-core", "lead"), ("ap-qa", "qa")):
            agents_repo.upsert_agent(
                conn,
                agent_id=aid,
                role="coding",
                tier=tier,
                parent_agent=None,
                runtime="claude",
                session_ref=None,
                status="idle",
                owned_paths=[],
                metadata={},
                now=START.isoformat(),
            )


def test_missing_db_reads_are_empty(tmp_path: Path) -> None:
    assert controller.current_lease(tmp_path) is None
    assert controller.reconcile(tmp_path)["items"] == []
    assert controller.status(tmp_path)["items"] == []


def test_controller_lease_lifecycle(tmp_path: Path) -> None:
    _setup(tmp_path)
    clock = Clock()
    lease = controller.acquire_lease(tmp_path, "master", ttl_sec=60, clock=clock)
    assert lease["owner"] == "master"
    with pytest.raises(PermissionError, match="held by master"):
        controller.acquire_lease(tmp_path, "other", ttl_sec=60, clock=clock)
    forced = controller.acquire_lease(tmp_path, "other", ttl_sec=60, force=True, clock=clock)
    assert forced["owner"] == "other"


def test_reconcile_detects_mismatches_overdue_etas_and_dedupes_nudges(tmp_path: Path) -> None:
    _setup(tmp_path)
    clock = Clock()
    t_svc = talk.Talk(tmp_path, knowledge=_NullKnowledge(), clock=clock)
    tk_svc = tickets.TicketDesk(tmp_path, knowledge=_NullKnowledge(), clock=clock)
    wf_svc = workflow.WorkflowEngine(tmp_path, clock=clock, knowledge=_NullKnowledge())

    # 1. Agent declares busy with no activity
    t_svc.post_status("ap-core", "busy", "working")

    # 2. Thread with overdue ETA
    th = t_svc.ask("master", "ap-core", "status?")
    t_svc.reply(th["thread_id"], "ap-core", status="working", eta_minutes=5, body="checking")

    # 3. Ticket with overdue ETA
    tk = tk_svc.report("ap-qa", "bug", severity="minor", evidence=["e"])
    tk_svc.triage(tk["ticket_id"], "master", root_cause="r", acceptance=["a"])
    tk_svc.assign(tk["ticket_id"], "master", owner="ap-core")
    tk_svc.start(tk["ticket_id"], "ap-core", eta_minutes=5)

    # 4. Pending gate
    task = wf_svc.create_task("Task", "Desc", for_you=FOR_YOU)
    wf_svc.assign_task(task["task_id"], "ap-core", assigned_by="human")
    wf_svc.submit_plan(
        task["task_id"],
        "ap-core",
        parts=plain_parts(),
        summary="Implement controller service",
        steps=["Step 1", "Step 2"],
        inputs=["in"],
        outputs=["out"],
        test_plan=["pytest"],
        files_to_touch=["src/a.py"],
        risks=["low"],
    )

    clock.advance(15)
    lh = _StubListenerHealth({"ap-core": {"health": "down", "down_since": START.isoformat()}})
    monitor.sweep(
        state_dir=tmp_path, clock=clock, listener_health=lh, background_jobs=_StubBackgroundJobs()
    )

    res1 = controller.reconcile(
        tmp_path,
        clock=clock,
        listener_health=lh,
        background_jobs=_StubBackgroundJobs(),
        apply=True,
    )
    kinds = {it["health"] for it in res1["items"]}
    assert "overdue_eta" in kinds
    assert "waiting_human" in kinds
    assert "deaf" in kinds
    assert len(res1["dispatched"]) >= 1

    # Immediate re-run within cooldown dispatches nothing
    res2 = controller.reconcile(
        tmp_path,
        clock=clock,
        listener_health=lh,
        background_jobs=_StubBackgroundJobs(),
        apply=True,
    )
    assert res2["dispatched"] == []

    # After cooldown, second nudge fires and triggers escalation
    clock.advance(11)
    res3 = controller.reconcile(
        tmp_path,
        clock=clock,
        listener_health=lh,
        background_jobs=_StubBackgroundJobs(),
        apply=True,
    )
    assert len(res3["dispatched"]) >= 1

    st = controller.status(
        tmp_path, clock=clock, listener_health=lh, background_jobs=_StubBackgroundJobs()
    )
    assert len(st["items"]) == len(res3["items"])
    assert "[CONTROLLER" in controller.format_status(st)


def test_quarantine_releases_tickets_and_task_leases(tmp_path: Path) -> None:
    _setup(tmp_path)
    clock = Clock()
    tk_svc = tickets.TicketDesk(tmp_path, knowledge=_NullKnowledge(), clock=clock)
    wf_svc = workflow.WorkflowEngine(tmp_path, clock=clock, knowledge=_NullKnowledge())

    tk = tk_svc.report("ap-qa", "bug", severity="minor", evidence=["e"])
    tk_svc.triage(tk["ticket_id"], "master", root_cause="r", acceptance=["a"])
    tk_svc.assign(tk["ticket_id"], "master", owner="ap-core")
    task = wf_svc.create_task("Task", "Desc", for_you=FOR_YOU)
    wf_svc.assign_task(task["task_id"], "ap-core", assigned_by="human")
    wf_svc.acquire_lease(task["task_id"], "ap-core")

    with pytest.raises(PermissionError, match="moderator"):
        controller.quarantine_agent(tmp_path, "ap-core", reason="dead", actor="ap-core")

    res = controller.quarantine_agent(
        tmp_path, "ap-core", reason="listener dead 15m", actor="master", clock=clock
    )
    assert res["status"] == "quarantined"
    assert tk["ticket_id"] in res["tickets"]
    assert task["task_id"] in res["tasks"]
    assert tk_svc.show(tk["ticket_id"])["state"] == "triaged"
    assert wf_svc.get_task(task["task_id"])["lease_owner"] is None


def test_quarantine_and_release_keep_old_last_seen(tmp_path: Path) -> None:
    _setup(tmp_path)
    clock = Clock()
    old = "2026-12-01T00:00:00+00:00"
    with write_connection(tmp_path) as conn:
        conn.execute("UPDATE agents SET last_seen = ? WHERE agent_id = ?", (old, "ap-core"))

    controller.quarantine_agent(
        tmp_path, "ap-core", reason="listener dead 15m", actor="master", clock=clock
    )
    with write_connection(tmp_path) as conn:
        quarantined = agents_repo.get_agent(conn, "ap-core")
    assert quarantined is not None
    assert quarantined["status"] == "quarantined"
    assert quarantined["last_seen"] == old

    controller.release_agent(tmp_path, "ap-core", actor="master", clock=clock)
    with write_connection(tmp_path) as conn:
        released = agents_repo.get_agent(conn, "ap-core")
    assert released is not None
    assert released["status"] == "idle"
    assert released["last_seen"] == old


def _rewrite_agent(state: Path, agent_id: str, *, metadata: dict[str, Any]) -> None:
    with write_connection(state) as conn:
        row = agents_repo.get_agent(conn, agent_id)
        assert row is not None
        agents_repo.upsert_agent(
            conn,
            agent_id=agent_id,
            role=str(row["role"]),
            tier=str(row["tier"]),
            parent_agent=row["parent_agent"],
            runtime=str(row["runtime"]),
            session_ref=row["session_ref"],
            status=str(row["status"]),
            owned_paths=list(row["owned_paths"]),
            metadata=metadata,
            now=START.isoformat(),
        )


def test_reconcile_flags_k11_k14_k15_and_owned_paths(tmp_path: Path) -> None:
    _setup(tmp_path)
    clock = Clock()
    wf_svc = workflow.WorkflowEngine(tmp_path, clock=clock, knowledge=_NullKnowledge())
    task = wf_svc.create_task(
        "Paths", "Stay in owned paths", owned_paths=["src/agentplane/cli/"], for_you=FOR_YOU
    )
    wf_svc.assign_task(task["task_id"], "ap-core", assigned_by="human")
    pr_svc = pulls.PullService(tmp_path, clock=clock)
    pr_svc.link(task["task_id"], 7, by="ap-core", head_sha="abc", state="ready")
    _rewrite_agent(
        tmp_path,
        "ap-core",
        metadata={
            "worktree": str(tmp_path / "shared"),
            "bound_project": "other-board",
            "changed_files": ["src/agentplane/api/routes.py"],
        },
    )
    _rewrite_agent(
        tmp_path,
        "ap-qa",
        metadata={
            "worktree": str(tmp_path / ".worktrees" / "ap-qa"),
            "bound_project": "demo",
            "changed_files": ["src/agentplane/cli/main.py"],
        },
    )
    _rewrite_agent(
        tmp_path,
        "master",
        metadata={"worktree": str(tmp_path / "shared"), "bound_project": "other-board"},
    )

    res = controller.reconcile(
        tmp_path, clock=clock, apply=False, project_id="demo", repo_path=tmp_path
    )
    by_owner: dict[str, set[str]] = {}
    for item in res["items"]:
        if item["health"] in {"wrong_worktree", "wrong_project", "pr_not_draft", "unowned_paths"}:
            by_owner.setdefault(str(item["owner"]), set()).add(str(item["health"]))
    assert by_owner["ap-core"] == {
        "wrong_worktree",
        "wrong_project",
        "pr_not_draft",
        "unowned_paths",
    }
    assert "ap-qa" not in by_owner
    assert "master" not in by_owner
    with write_connection(tmp_path) as conn:
        conn.execute("UPDATE tasks SET qa_agent = 'ap-qa'")
    pr_svc.verdict(task["task_id"], 7, verdict="PASS", head_sha="abc", by="ap-qa")
    cleared = controller.reconcile(
        tmp_path, clock=clock, apply=False, project_id="demo", repo_path=tmp_path
    )
    healths = {item["health"] for item in cleared["items"] if item["owner"] == "ap-core"}
    assert "pr_not_draft" not in healths
    assert "wrong_worktree" in healths
    assert "unowned_paths" in healths

    pr_svc.link(task["task_id"], 7, by="ap-core", head_sha="def")
    moved = controller.reconcile(
        tmp_path, clock=clock, apply=False, project_id="demo", repo_path=tmp_path
    )
    (k15,) = [item for item in moved["items"] if item["health"] == "pr_not_draft"]
    assert k15["details"] == {
        "prs": [7],
        "tasks": [task["task_id"]],
        "rule": "K15",
        "cycle": f"{task['task_id']}#7@def:PASS",
    }

    pr_svc.link(task["task_id"], 7, by="ap-core", state="draft")
    drafted = controller.reconcile(
        tmp_path, clock=clock, apply=False, project_id="demo", repo_path=tmp_path
    )
    assert not [item for item in drafted["items"] if item["health"] == "pr_not_draft"]


def test_owned_paths_judges_each_submission_against_its_own_task(tmp_path: Path) -> None:
    _setup(tmp_path)
    clock = Clock()
    wf_svc = workflow.WorkflowEngine(tmp_path, clock=clock, knowledge=_NullKnowledge())

    def start(title: str, owned: str) -> str:
        task_id = str(
            wf_svc.create_task(title, title, owned_paths=[owned], for_you=FOR_YOU)["task_id"]
        )
        wf_svc.assign_task(task_id, "ap-core", assigned_by="human")
        return task_id

    def submit(task_id: str, path: str) -> None:
        with write_connection(tmp_path) as conn:
            conn.execute("UPDATE tasks SET state = 'in_progress' WHERE task_id = ?", (task_id,))
        wf_svc.submit_work(
            task_id,
            "ap-core",
            summary="done",
            changed_files=[path],
            knowledge={"candidates": [], "none_reason": "test"},
            test_summary="pytest: passed",
        )

    def unowned() -> list[list[str]]:
        res = controller.reconcile(tmp_path, clock=clock, apply=False, repo_path=tmp_path)
        return [i["details"]["paths"] for i in res["items"] if i["health"] == "unowned_paths"]

    first = start("First", "src/a/")
    submit(first, "src/a/one.py")
    second = start("Second", "src/b/")
    assert unowned() == []

    with write_connection(tmp_path) as conn:
        conn.execute("UPDATE tasks SET state = 'done' WHERE task_id = ?", (first,))
    assert unowned() == []

    submit(second, "src/a/stray.py")
    assert unowned() == [["src/a/stray.py"]]


@pytest.mark.parametrize("changed_files", [5, "src/a.py"])
def test_reconcile_ignores_non_list_changed_files_metadata(
    tmp_path: Path, changed_files: object
) -> None:
    _setup(tmp_path)
    clock = Clock()
    _rewrite_agent(tmp_path, "ap-core", metadata={"changed_files": changed_files})
    wf_svc = workflow.WorkflowEngine(tmp_path, clock=clock, knowledge=_NullKnowledge())
    task = wf_svc.create_task(
        "Paths", "Stay in owned paths", owned_paths=["src/b/"], for_you=FOR_YOU
    )
    wf_svc.assign_task(task["task_id"], "ap-core", assigned_by="human")

    res = controller.reconcile(tmp_path, clock=clock, apply=False, repo_path=tmp_path)

    assert not [item for item in res["items"] if item["health"] == "unowned_paths"]


def _setup_master1(state: Path) -> None:
    """Like ``_setup`` but the master is registered as ``master-1`` and no alias is set."""
    _setup(state)
    with write_connection(state) as conn:
        conn.execute("DELETE FROM agents WHERE agent_id = 'master'")
        conn.execute("DELETE FROM settings WHERE key = 'master_address'")
        agents_repo.upsert_agent(
            conn, agent_id="master-1", role="coordination", tier="master", parent_agent=None,
            runtime="claude", session_ref=None, status="idle", owned_paths=[],
            metadata={}, now=START.isoformat(),
        )  # fmt: skip


def _in_review_task(tmp_path: Path, clock: Clock, *, reviewer: str | None = None) -> str:
    wf_svc = workflow.WorkflowEngine(tmp_path, clock=clock, knowledge=_NullKnowledge())
    task_id = str(wf_svc.create_task("Waiting", "Waiting", for_you=FOR_YOU)["task_id"])
    wf_svc.assign_task(task_id, "ap-core", reviewer=reviewer, assigned_by="human")
    with write_connection(tmp_path) as conn:
        conn.execute("UPDATE tasks SET state = 'in_progress' WHERE task_id = ?", (task_id,))
    wf_svc.submit_work(
        task_id,
        "ap-core",
        summary="done",
        changed_files=[],
        knowledge={"candidates": [], "none_reason": "test"},
        test_summary="pytest: passed",
    )
    return task_id


def _nudges_to(tmp_path: Path, agent: str) -> list[dict[str, Any]]:
    with write_connection(tmp_path) as conn:
        rows = conn.execute(
            "SELECT * FROM events WHERE to_agent = ? AND kind = 'controller.nudge'", (agent,)
        ).fetchall()
    return [dict(r) for r in rows]


def test_in_review_task_is_tracked_and_reviewer_nudged_after_wait(tmp_path: Path) -> None:
    _setup(tmp_path)
    clock = Clock()
    task_id = _in_review_task(tmp_path, clock, reviewer="ap-rev")
    with write_connection(tmp_path) as conn:
        agents_repo.upsert_agent(
            conn, agent_id="ap-rev", role="review", tier="lead", parent_agent=None,
            runtime="claude", session_ref=None, status="idle", owned_paths=[],
            metadata={}, now=START.isoformat(),
        )  # fmt: skip

    def run() -> dict[str, Any]:
        return controller.reconcile(
            tmp_path, clock=clock, listener_health=_StubListenerHealth(),
            background_jobs=_StubBackgroundJobs(), apply=True,
        )  # fmt: skip

    early = run()
    (item,) = [i for i in early["items"] if i["item_id"] == f"{task_id}:code_review"]
    assert item["next_actor"] == "ap-rev"
    assert _nudges_to(tmp_path, "ap-rev") == []

    clock.advance(6)
    run()
    (sent,) = _nudges_to(tmp_path, "ap-rev")
    assert sent["task_id"] == task_id
    clock.advance(1)
    run()
    assert len(_nudges_to(tmp_path, "ap-rev")) == 1  # cooldown dedupe


def test_in_review_waits_on_master_when_no_reviewer_named_registered_master(tmp_path: Path) -> None:
    _setup_master1(tmp_path)
    clock = Clock()
    task_id = _in_review_task(tmp_path, clock)
    clock.advance(6)
    controller.reconcile(
        tmp_path, clock=clock, listener_health=_StubListenerHealth(),
        background_jobs=_StubBackgroundJobs(), apply=True,
    )  # fmt: skip
    (sent,) = _nudges_to(tmp_path, "master-1")
    assert sent["task_id"] == task_id and sent["from_agent"] == "controller"


def test_in_review_human_only_review_is_not_nudged(tmp_path: Path) -> None:
    _setup(tmp_path)
    with write_connection(tmp_path) as conn:
        settings_repo.set_setting(conn, "qa_agent", "", now=START.isoformat())
    clock = Clock()
    wf_svc = workflow.WorkflowEngine(tmp_path, clock=clock, knowledge=_NullKnowledge())
    task_id = _in_review_task(tmp_path, clock, reviewer="ap-qa")
    wf_svc.submit_review(task_id, "ap-qa", kind="code_review", verdict="pass", summary="ok")
    clock.advance(6)
    res = controller.reconcile(
        tmp_path, clock=clock, listener_health=_StubListenerHealth(),
        background_jobs=_StubBackgroundJobs(), apply=True,
    )  # fmt: skip
    (item,) = [i for i in res["items"] if i["item_id"] == f"{task_id}:qa_test"]
    assert item["next_actor"] == "human" and item["auto_action"] is None
    assert res["dispatched"] == []


def test_in_review_down_listener_alerts_the_human(tmp_path: Path) -> None:
    _setup_master1(tmp_path)
    clock = Clock()
    _in_review_task(tmp_path, clock)
    clock.advance(11)
    down = _StubListenerHealth({"master-1": {"health": "down", "down_since": START.isoformat()}})
    controller.reconcile(
        tmp_path, clock=clock, listener_health=down,
        background_jobs=_StubBackgroundJobs(), apply=True,
    )  # fmt: skip
    with write_connection(tmp_path) as conn:
        rows = conn.execute(
            "SELECT * FROM events WHERE to_agent = 'human' AND kind = 'alert.raised'"
        ).fetchall()
    assert len(rows) == 1


def test_repeated_master_nudges_escalate_to_the_human(tmp_path: Path) -> None:
    _setup_master1(tmp_path)
    clock = Clock()
    task_id = _in_review_task(tmp_path, clock)
    for _ in range(3):
        clock.advance(11)
        controller.reconcile(
            tmp_path, clock=clock, listener_health=_StubListenerHealth(),
            background_jobs=_StubBackgroundJobs(), apply=True,
        )  # fmt: skip
    with write_connection(tmp_path) as conn:
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT from_agent, to_agent FROM events WHERE kind = 'controller.escalated'"
            ).fetchall()
        ]
    # ap-qa's repeated nudges go to the master; the master's own go to the human.
    assert {"from_agent": "controller", "to_agent": "human"} in rows
    assert all(r["from_agent"] != r["to_agent"] for r in rows)
    assert len(_nudges_to(tmp_path, "master-1")) == 3
    assert task_id


def test_controller_nudge_reaches_master1_next_line(tmp_path: Path) -> None:
    from agentplane.cli import next_step

    _setup_master1(tmp_path)
    clock = Clock()
    task_id = _in_review_task(tmp_path, clock)
    with write_connection(tmp_path) as conn:
        task = dict(conn.execute("SELECT * FROM tasks").fetchone())
        pending = workflow.pending_reviews(conn, task, "master-1")
        assert next_step._master_id(conn, "ap-core") == "master-1"
    assert pending[0] == ("code_review", "submit-review", "master-1")
    assert task_id


def test_stored_removed_settings_do_not_break(tmp_path: Path) -> None:
    _setup(tmp_path)
    with write_connection(tmp_path) as conn:
        settings_repo.set_setting(conn, "controller_interval_s", "30", now=START.isoformat())
        settings_repo.set_setting(conn, "controller_nudge_after_m", "7", now=START.isoformat())
        assert settings_repo.all_settings(conn)["controller_interval_s"] == "30"
    assert controller.reconcile(tmp_path, clock=Clock())["items"] == []


def _round(tmp_path: Path, clock: Clock, health: _StubListenerHealth | None = None) -> None:
    clock.advance(11)
    controller.reconcile(
        tmp_path, clock=clock, listener_health=health or _StubListenerHealth(),
        background_jobs=_StubBackgroundJobs(), apply=True,
    )  # fmt: skip


def _human_alerts(tmp_path: Path) -> int:
    with write_connection(tmp_path) as conn:
        return len(
            conn.execute(
                "SELECT 1 FROM events WHERE to_agent = 'human' AND kind = 'alert.raised'"
            ).fetchall()
        )


def test_dead_listener_alert_stops_until_something_changes(tmp_path: Path) -> None:
    _setup_master1(tmp_path)
    clock = Clock()
    _in_review_task(tmp_path, clock)
    down = _StubListenerHealth({"master-1": {"health": "down", "down_since": START.isoformat()}})
    for _ in range(5):
        _round(tmp_path, clock, down)
    assert _human_alerts(tmp_path) == 2  # controller_max_nudges
    _round(tmp_path, clock)  # listener back up: a nudge, and the alert count starts over
    assert len(_nudges_to(tmp_path, "master-1")) == 1
    _round(tmp_path, clock, down)
    assert _human_alerts(tmp_path) == 3


def test_rework_resets_wait_and_nudge_count(tmp_path: Path) -> None:
    _setup_master1(tmp_path)
    clock = Clock()
    task_id = _in_review_task(tmp_path, clock)
    for _ in range(2):
        _round(tmp_path, clock)

    def escalations() -> int:
        with write_connection(tmp_path) as conn:
            return len(
                conn.execute(
                    "SELECT 1 FROM events WHERE kind = 'controller.escalated' "
                    "AND to_agent = 'human'"
                ).fetchall()
            )

    assert escalations() == 1
    wf = workflow.WorkflowEngine(tmp_path, clock=clock, knowledge=_NullKnowledge())
    wf.submit_review(task_id, "master-1", kind="code_review", verdict="fail", summary="redo")
    with write_connection(tmp_path) as conn:
        conn.execute("UPDATE tasks SET state = 'in_progress' WHERE task_id = ?", (task_id,))
    wf.submit_work(
        task_id, "ap-core", summary="again", changed_files=[],
        knowledge={"candidates": [], "none_reason": "test"}, test_summary="pytest: passed",
    )  # fmt: skip
    before = len(_nudges_to(tmp_path, "master-1"))
    controller.reconcile(
        tmp_path, clock=clock, listener_health=_StubListenerHealth(),
        background_jobs=_StubBackgroundJobs(), apply=True,
    )  # fmt: skip
    assert len(_nudges_to(tmp_path, "master-1")) == before  # the wait restarted
    for _ in range(2):
        _round(tmp_path, clock)
    assert len(_nudges_to(tmp_path, "master-1")) == before + 2
    assert escalations() == 2


def _add_live_master(tmp_path: Path, clock: Clock) -> None:
    with write_connection(tmp_path) as conn:
        agents_repo.upsert_agent(
            conn, agent_id="master-2", role="coordination", tier="master", parent_agent=None,
            runtime="claude", session_ref=None, status="idle", owned_paths=[],
            metadata={}, now=clock().isoformat(),
        )  # fmt: skip


def test_the_live_master_is_nudged_when_the_old_one_is_gone(tmp_path: Path) -> None:
    _setup_master1(tmp_path)
    clock = Clock()
    _in_review_task(tmp_path, clock)
    clock.advance(90)
    _add_live_master(tmp_path, clock)
    down = _StubListenerHealth({"master-1": {"health": "down", "down_since": START.isoformat()}})
    for _ in range(4):
        _round(tmp_path, clock, down)
    assert _nudges_to(tmp_path, "master-2")
    assert not _nudges_to(tmp_path, "master-1")
    assert _human_alerts(tmp_path) == 0


def test_the_plan_line_names_the_live_master(tmp_path: Path) -> None:
    from agentplane.cli import next_step

    _setup_master1(tmp_path)
    wf_svc = workflow.WorkflowEngine(tmp_path, knowledge=_NullKnowledge())
    task_id = str(wf_svc.create_task("Plan", "Plan", for_you=FOR_YOU)["task_id"])
    wf_svc.assign_task(task_id, "ap-core", assigned_by="human")
    with write_connection(tmp_path) as conn:
        conn.execute("UPDATE tasks SET state = 'plan_review' WHERE task_id = ?", (task_id,))
    with write_connection(tmp_path) as conn:
        agents_repo.upsert_agent(
            conn, agent_id="master-2", role="coordination", tier="master", parent_agent=None,
            runtime="claude", session_ref=None, status="idle", owned_paths=[],
            metadata={}, now=datetime.now(UTC).isoformat(),
        )  # fmt: skip
        ((who, _line), _wait) = next_step._task_lines(conn, task_id, "ap-core")
    assert who == "master-2"


def _ready_pull(tmp_path: Path, clock: Clock) -> tuple[pulls.PullService, str]:
    """A ready pull request of ap-core that has no QA pass yet (K15)."""
    wf_svc = workflow.WorkflowEngine(tmp_path, clock=clock, knowledge=_NullKnowledge())
    task_id = str(wf_svc.create_task("Unchecked", "Unchecked", for_you=FOR_YOU)["task_id"])
    wf_svc.assign_task(task_id, "ap-core", qa_agent="ap-qa", assigned_by="human")
    service = pulls.PullService(tmp_path, clock=clock)
    service.link(task_id, 7, by="ap-core", head_sha="a" * 40, state="ready")
    return service, task_id


def _reminders(tmp_path: Path) -> int:
    sent = _nudges_to(tmp_path, "ap-core")
    return sum("agent:ap-core:k15" in row["payload_json"] for row in sent)


def _reminder_escalations(tmp_path: Path) -> int:
    with write_connection(tmp_path) as conn:
        return len(
            conn.execute(
                "SELECT 1 FROM events WHERE kind = 'controller.escalated' "
                "AND summary LIKE '%agent:ap-core:k15%'"
            ).fetchall()
        )


def test_the_reminder_about_a_missing_pass_backs_off_and_stops(tmp_path: Path) -> None:
    _setup(tmp_path)
    clock = Clock()
    _ready_pull(tmp_path, clock)
    with write_connection(tmp_path) as conn:
        settings_repo.set_setting(conn, "controller_max_nudges", "3", now=START.isoformat())
    sent: list[int] = []
    for minute in range(0, 200, 5):
        clock.now = START + timedelta(minutes=minute)
        before = _reminders(tmp_path)
        controller.reconcile(
            tmp_path, clock=clock, listener_health=_StubListenerHealth(),
            background_jobs=_StubBackgroundJobs(), apply=True,
        )  # fmt: skip
        if _reminders(tmp_path) > before:
            sent.append(minute)
    assert sent == [0, 10, 30]  # the wait doubles, then nothing more
    assert _reminder_escalations(tmp_path) == 1


def test_the_reminder_starts_again_for_a_new_head_or_verdict(tmp_path: Path) -> None:
    _setup(tmp_path)
    clock = Clock()
    service, task_id = _ready_pull(tmp_path, clock)
    for _ in range(6):
        _round(tmp_path, clock)
    assert _reminders(tmp_path) == 2  # controller_max_nudges

    service.link(task_id, 7, by="ap-core", head_sha="b" * 40)
    for _ in range(6):
        _round(tmp_path, clock)
    assert _reminders(tmp_path) == 4

    service.verdict(task_id, 7, verdict="FAIL", head_sha="b" * 40, by="ap-qa")
    for _ in range(6):
        _round(tmp_path, clock)
    assert _reminders(tmp_path) == 6
