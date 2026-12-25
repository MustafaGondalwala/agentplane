"""Dispatch service: an approved plan becomes work items. Nothing is launched."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from agentplane.services.dispatch import DispatchService
from agentplane.services.talk import Talk
from agentplane.services.workflow import WorkflowEngine
from agentplane.storage.db import read_connection, write_connection
from agentplane.storage.repositories import agents as agent_repo
from agentplane.storage.repositories import settings as settings_repo
from agentplane.storage.repositories import work_items as items_repo
from tests.plan_parts import plain_parts, plain_risks
from tests.task_text import FOR_YOU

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


class _Sink:
    def note_changed(self, conn: object, **kwargs: object) -> None:
        return None

    def propose(self, conn: object, **kwargs: object) -> None:
        return None

    def accept_report(self, conn: object, **kwargs: object) -> None:
        return None


_REPORT: dict[str, Any] = {"candidates": [], "none_reason": "Nothing new.", "used": []}


class _Reports(_Sink):
    def __init__(self) -> None:
        self.reports: list[dict[str, Any]] = []

    def accept_report(self, conn: object, **kwargs: Any) -> None:
        self.reports.append(kwargs)


def _closable(tmp_path: Path, sink: _Reports | None) -> tuple[DispatchService, dict[int, str]]:
    task_id = _approve(tmp_path, _steps())
    service = DispatchService(tmp_path, clock=lambda: START, knowledge=sink)
    items = service.materialize(task_id)
    return service, {int(item["step_index"]): str(item["item_id"]) for item in items}


def test_complete_refuses_without_a_report_and_records_one_with_it(tmp_path: Path) -> None:
    sink = _Reports()
    service, ids = _closable(tmp_path, sink)

    with pytest.raises(ValueError, match="knowledge report required"):
        service.complete(ids[1], by="human")
    assert [item["step_index"] for item in service.ready()] == [1, 3]

    service.complete(ids[1], by="human", knowledge=_REPORT)

    assert [(r["source"], r["ref_id"], r["actor"]) for r in sink.reports] == [
        ("work", ids[1], "human")
    ]
    with pytest.raises(ValueError, match="not ready"):
        service.complete(ids[1], by="human", knowledge=_REPORT)
    with pytest.raises(ValueError, match="not ready"):
        service.complete(ids[4], by="human", knowledge=_REPORT)


def test_complete_is_for_the_owner_its_parent_or_a_moderator(tmp_path: Path) -> None:
    sink = _Reports()
    service, ids = _closable(tmp_path, sink)
    _register(tmp_path, "lead", tier="lead", parent=None)
    _register(tmp_path, "worker", tier="worker", parent="lead")
    _register(tmp_path, "other", tier="lead", parent=None)
    with write_connection(tmp_path) as conn:
        for step in (1, 3):
            items_repo.set_owner(conn, ids[step], owner="worker", order_thread_id="t")

    with pytest.raises(PermissionError, match="may not close"):
        service.complete(ids[1], by="other", knowledge=_REPORT)
    with pytest.raises(ValueError, match="by is required"):
        service.complete(ids[1], by=" ", knowledge=_REPORT)
    service.complete(ids[1], by="worker", knowledge=_REPORT)
    service.complete(ids[3], by="lead", knowledge=_REPORT)

    assert [r["parent_agent"] for r in sink.reports] == ["lead", None]


def test_complete_in_warn_mode_alerts_the_master(tmp_path: Path) -> None:
    service, ids = _closable(tmp_path, None)
    with write_connection(tmp_path) as conn:
        settings_repo.set_setting(conn, "knowledge.require_report", "warn", now=START.isoformat())

    service.complete(ids[1], by="human")

    with read_connection(tmp_path) as conn:
        rows = conn.execute("SELECT kind, summary FROM events").fetchall()
    assert any(row[0] == "knowledge.report.missing" and ids[1] in row[1] for row in rows)


def test_complete_never_drops_a_report_when_there_is_no_sink(tmp_path: Path) -> None:
    service, ids = _closable(tmp_path, None)

    with pytest.raises(ValueError, match="no knowledge sink"):
        service.complete(ids[1], by="human", knowledge=_REPORT)

    assert [item["step_index"] for item in service.ready()] == [1, 3]


def _approve(tmp_path: Path, steps: list[Any]) -> str:
    wf = WorkflowEngine(tmp_path, clock=lambda: START)
    task = wf.create_task("Split the goal", "Four steps, two modules", for_you=FOR_YOU)
    wf.assign_task(task["task_id"], "ap-core", assigned_by="human")
    submitted = wf.submit_plan(
        task["task_id"],
        "ap-core",
        risks=plain_risks(),
        parts=plain_parts(),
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
    service = DispatchService(
        tmp_path, clock=lambda: START, modules_toml=MODULES, knowledge=_Sink()
    )
    items = service.materialize(task_id)
    assert len(items) == 4
    assert {item["module"] for item in items} == {"alpha", "beta"}
    ready = service.ready()
    assert [item["step_index"] for item in ready] == [1, 3]
    assert [item["step_index"] for item in service.ready(module="alpha")] == [1]

    again = service.materialize(task_id)
    assert [item["item_id"] for item in again] == [item["item_id"] for item in items]

    first = next(item for item in items if item["step_index"] == 1)
    service.complete(str(first["item_id"]), by="human", knowledge=_REPORT)
    assert [item["step_index"] for item in service.ready()] == [2, 3]


def test_free_text_plan_cannot_be_materialized(tmp_path: Path) -> None:
    task_id = _approve(tmp_path, ["write the service", "write the test"])
    service = DispatchService(tmp_path, clock=lambda: START)
    with pytest.raises(ValueError, match="step must be an object"):
        service.materialize(task_id)


def test_complete_unknown_item_raises(tmp_path: Path) -> None:
    service = DispatchService(tmp_path, clock=lambda: START)
    with pytest.raises(KeyError, match="unknown work item"):
        service.complete("item_missing", by="human")


class _Listeners:
    """Listener health for assignment tests. Missing agents are down."""

    def __init__(self, up: set[str]) -> None:
        self.up = up

    def state(self, agent_id: str) -> dict[str, str | None]:
        health = "up" if agent_id in self.up else "down"
        return {"health": health, "down_since": None}


def _register(
    state: Path,
    agent_id: str,
    *,
    tier: str,
    parent: str | None,
    role: str = "coding",
) -> None:
    with write_connection(state) as conn:
        agent_repo.upsert_agent(
            conn,
            agent_id=agent_id,
            role=role,
            tier=tier,
            parent_agent=parent,
            runtime="cursor",
            session_ref=None,
            status="idle",
            owned_paths=[],
            metadata={},
            now=START.isoformat(),
        )


def test_assign_proposes_the_lead_and_confirm_sends_one_order(tmp_path: Path) -> None:
    modules = """
[modules.alpha]
role = "coding"
lead = "alpha-lead"
paths = ["src/alpha/**"]

[modules.beta]
paths = ["src/beta/**"]
tests = ["tests/beta/**"]
"""
    task_id = _approve(tmp_path, _steps())
    _register(tmp_path, "master-1", tier="master", parent=None, role="coordination")
    _register(tmp_path, "alpha-lead", tier="lead", parent="master-1")
    _register(tmp_path, "worker-1", tier="worker", parent="master-1")
    service = DispatchService(
        tmp_path,
        clock=lambda: START,
        modules_toml=modules,
        listener_health=_Listeners({"alpha-lead", "master-1"}),
    )
    item = next(row for row in service.materialize(task_id) if row["step_index"] == 1)
    proposal = service.propose(str(item["item_id"]))
    assert proposal["owner"] == "alpha-lead"
    assert proposal["reason"] == "module lead"

    with pytest.raises(PermissionError, match="may not order"):
        service.confirm(str(item["item_id"]), "alpha-lead", by="worker-1")

    assigned = service.confirm(str(item["item_id"]), "alpha-lead", by="master-1")
    assert assigned["owner"] == "alpha-lead"
    again = service.confirm(str(item["item_id"]), "alpha-lead", by="master-1")
    assert again["order_thread_id"] == assigned["order_thread_id"]
    talk = Talk(tmp_path, knowledge=_Sink(), clock=lambda: START)
    orders = talk.list(kind="order")
    assert len(orders) == 1
    assert "Acknowledge with status working and an ETA" in str(orders[0]["subject"])


def test_a_failed_send_clears_the_claim(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    service, item_id = _alpha(tmp_path)

    def boom(*args: object, **kwargs: object) -> dict[str, str]:
        raise RuntimeError("talk down")

    monkeypatch.setattr(Talk, "ask", boom)
    with pytest.raises(RuntimeError, match="talk down"):
        service.confirm(item_id, "alpha-lead", by="master-1")
    with read_connection(tmp_path) as conn:
        item = items_repo.get_item(conn, item_id)
    assert item is not None
    assert item["order_thread_id"] is None
    assert item["owner"] is None

    monkeypatch.undo()
    assigned = service.confirm(item_id, "alpha-lead", by="master-1")
    assert assigned["order_thread_id"]
    assert assigned["order_thread_id"] != items_repo.ORDER_CLAIM
    talk = Talk(tmp_path, knowledge=_Sink(), clock=lambda: START)
    assert len(talk.list(kind="order")) == 1


def test_a_failed_store_does_not_send_a_second_order(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, item_id = _alpha(tmp_path)
    real_set = items_repo.set_owner
    failed = {"once": False}

    def flaky(conn: object, row_id: str, *, owner: str, order_thread_id: str) -> None:
        if not failed["once"]:
            failed["once"] = True
            raise sqlite3.OperationalError("disk full")
        real_set(conn, row_id, owner=owner, order_thread_id=order_thread_id)

    monkeypatch.setattr(
        "agentplane.services.dispatch.items_repo.set_owner",
        flaky,
    )
    with pytest.raises(sqlite3.OperationalError, match="disk full"):
        service.confirm(item_id, "alpha-lead", by="master-1")
    assigned = service.confirm(item_id, "alpha-lead", by="master-1")
    assert assigned["owner"] == "alpha-lead"
    assert str(assigned["order_thread_id"]).startswith("order_")
    talk = Talk(tmp_path, knowledge=_Sink(), clock=lambda: START)
    assert len(talk.list(kind="order")) == 1


def _alpha(tmp_path: Path) -> tuple[DispatchService, str]:
    modules = """
[modules.alpha]
role = "coding"
lead = "alpha-lead"
paths = ["src/alpha/**"]

[modules.beta]
paths = ["src/beta/**"]
tests = ["tests/beta/**"]
"""
    task_id = _approve(tmp_path, _steps())
    _register(tmp_path, "master-1", tier="master", parent=None, role="coordination")
    _register(tmp_path, "alpha-lead", tier="lead", parent="master-1")
    _register(tmp_path, "worker-1", tier="worker", parent="master-1")
    service = DispatchService(
        tmp_path,
        clock=lambda: START,
        modules_toml=modules,
        listener_health=_Listeners({"alpha-lead", "master-1"}),
    )
    item = next(row for row in service.materialize(task_id) if row["step_index"] == 1)
    return service, str(item["item_id"])


def test_packet_returns_one_step_json_for_a_subagent(tmp_path: Path) -> None:
    service, item_id = _alpha(tmp_path)
    packet = service.packet(
        item_id,
        plane_id="ap-dispatch-sub-1",
        context_pack={"text": "module alpha", "tokens": 4},
        standards=[{"ref": "docs/standards/python-style.md#1-runtime-and-typing", "text": ""}],
    )
    assert packet["plane_id"] == "ap-dispatch-sub-1"
    assert packet["files"] == ["src/alpha/a.py"]
    assert packet["step"]["file"] == "src/alpha/a.py"
    assert "Run the step check." in packet["stop_rules"]
    assert packet["context_pack"] == {"text": "module alpha", "tokens": 4}
    assert packet["standards"][0]["ref"].endswith("#1-runtime-and-typing")


def test_block_asks_the_planner_and_does_not_launch(tmp_path: Path) -> None:
    service, item_id = _alpha(tmp_path)
    _register(tmp_path, "planner-1", tier="lead", parent="master-1")
    blocked = service.block(
        item_id,
        by="alpha-lead",
        reason="where anchor MissingThing is gone",
        planner="planner-1",
    )
    assert blocked["planner"] == "planner-1"
    talk = Talk(tmp_path, knowledge=_Sink(), clock=lambda: START)
    asks = talk.list(kind="ask")
    assert len(asks) == 1
    assert asks[0]["thread_id"] == blocked["thread_id"]
    assert "Blocked on work item" in str(asks[0]["subject"])
    # Item stays ready so a revised packet can be issued.
    assert any(row["item_id"] == item_id for row in service.ready())


def test_materialize_requires_an_approved_plan(tmp_path: Path) -> None:
    wf = WorkflowEngine(tmp_path, clock=lambda: START)
    task = wf.create_task("Not approved", "Still planning", for_you=FOR_YOU)
    service = DispatchService(tmp_path, clock=lambda: START)
    with pytest.raises(ValueError, match="no approved plan"):
        service.materialize(task["task_id"])
