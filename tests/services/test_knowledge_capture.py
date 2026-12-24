"""Automatic candidates from a closed thread, a verified ticket and a Gate 2 approval."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from agentplane.services.knowledge import KnowledgeStore
from agentplane.services.talk import Talk
from agentplane.services.tickets import TicketDesk
from agentplane.services.workflow import WorkflowEngine
from agentplane.storage.db import write_connection
from agentplane.storage.repositories import agents, events, settings

_NOW = "2026-12-12T06:00:00+00:00"
_MODULES = '[modules.api]\npaths = ["src/api/**"]\n[modules.core]\npaths = ["src/**"]\n'
_NONE: dict[str, Any] = {"candidates": [], "none_reason": "Nothing new.", "used": []}


def _setup(tmp_path: Path) -> tuple[Path, KnowledgeStore]:
    state = tmp_path / "project" / "state"
    with write_connection(state) as conn:
        for agent_id, tier in (("master", "master"), ("worker", "lead"), ("ap-qa", "lead")):
            agents.upsert_agent(
                conn,
                agent_id=agent_id,
                role="coding",
                tier=tier,
                parent_agent=None,
                runtime="claude",
                session_ref=None,
                status="active",
                owned_paths=[],
                metadata={},
                now=_NOW,
            )
        settings.set_setting(conn, "qa_agent", "ap-qa", now=_NOW)
        settings.set_setting(conn, "knowledge_agent", "curator", now=_NOW)
    (state / "modules.toml").write_text(_MODULES, encoding="utf-8")
    return state, KnowledgeStore(tmp_path / "project" / "knowledge", state)


def _lines(store: KnowledgeStore) -> list[dict[str, Any]]:
    text = store.candidates_path.read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines()]


def _announced(state: Path) -> int:
    with write_connection(state) as conn:
        rows = events.list_after_seq(conn, from_seq=0)
    return sum(1 for row in rows if row["kind"] == "knowledge.candidate")


def _decision(state: Path, store: KnowledgeStore, subject: str = "Which store wins?") -> str:
    talk = Talk(state, knowledge=store)
    thread_id = str(talk.ask("master", "worker", subject)["thread_id"])
    closed = talk.close(thread_id, "master", note="The JSONL files win.")
    assert closed["status"] == "closed"
    return thread_id


def test_closed_decision_thread_writes_one_candidate(tmp_path: Path) -> None:
    state, store = _setup(tmp_path)
    thread_id = _decision(state, store)
    [line] = _lines(store)
    assert line["kind"] == "decision"
    assert (line["source"], line["ref_id"], line["auto"]) == ("thread", thread_id, True)
    assert line["scopes"] == ["general"]
    assert line["evidence"] == []
    assert _announced(state) == 1
    assert store.active() == []

    _decision(state, store, "WHICH store wins?")
    assert len(_lines(store)) == 1
    assert _announced(state) == 1


def test_verified_ticket_writes_one_candidate_with_file_evidence(tmp_path: Path) -> None:
    state, store = _setup(tmp_path)
    desk = TicketDesk(state, knowledge=store)
    ticket = desk.report(
        "ap-qa",
        "Route drops the body",
        "steps",
        severity="major",
        evidence=["src/api/routes.py:10-12", "log 1", "src/api/routes.py:10-12"],
    )
    ticket_id = str(ticket["ticket_id"])
    desk.triage(ticket_id, "master", owner="worker", root_cause="no read", acceptance="passes")
    desk.mark_fixed(ticket_id, "worker", note="read it", knowledge=_NONE)
    desk.verify(ticket_id, "ap-qa", passed=True, note="re-ran the steps")

    [line] = _lines(store)
    assert line["kind"] == "gotcha"
    assert line["author"] == "worker"
    assert line["scopes"] == ["api"]
    assert line["evidence"] == [{"path": "src/api/routes.py", "start_line": 10, "end_line": 12}]
    assert "Root cause: no read" in line["summary"]
    with write_connection(state) as conn:
        store.propose(
            conn,
            source="ticket",
            ref_id=ticket_id,
            author="worker",
            title="Another title",
            summary="retry",
            kind_hint="gotcha",
            evidence=[],
            now=_NOW,
        )
    assert len(_lines(store)) == 1


def _final_gate(state: Path, engine: WorkflowEngine) -> str:
    task_id = str(engine.create_task("Add the route", "Route work")["task_id"])
    engine.assign_task(task_id, "worker", reviewer="master", qa_agent="ap-qa", assigned_by="human")
    plan = engine.submit_plan(
        task_id,
        "worker",
        summary="Add the new route",
        steps=["write"],
        inputs=["spec"],
        outputs=["route"],
        test_plan=["pytest"],
        files_to_touch=["src/x.py"],
        risks=["low"],
    )
    assert plan["validation"]["valid"], plan["validation"]
    engine.decide_gate(plan["gate"]["gate_id"], decision="approved", decided_by="human")
    engine.submit_work(
        task_id,
        "worker",
        summary="Route added",
        changed_files=["src/x.py"],
        knowledge=_NONE,
        test_summary="pytest: passed",
    )
    engine.submit_review(task_id, "master", kind="code_review", verdict="pass", summary="ok")
    passed = engine.submit_review(task_id, "ap-qa", kind="qa_test", verdict="pass", summary="ok")
    return str(passed["gate"]["gate_id"])


def test_gate_two_approval_writes_one_candidate(tmp_path: Path) -> None:
    state, store = _setup(tmp_path)
    engine = WorkflowEngine(state, knowledge=store)
    engine.decide_gate(_final_gate(state, engine), decision="approved", decided_by="human")
    [line] = _lines(store)
    assert line["source"] == "task"
    assert line["scopes"] == ["core"]
    assert line["evidence"] == [{"path": "src/x.py"}]


@pytest.mark.parametrize("broken", ["knowledge folder", "modules.toml"])
def test_capture_failure_never_blocks_the_action(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, broken: str
) -> None:
    state, store = _setup(tmp_path)
    if broken == "knowledge folder":
        store.knowledge_dir.write_text("not a folder", encoding="utf-8")
    else:
        (state / "modules.toml").write_text("[modules", encoding="utf-8")
    _decision(state, store)
    assert "no knowledge candidate for thread" in caplog.text
    assert not store.candidates_path.exists()
    assert _announced(state) == 0


def test_nothing_to_say_writes_nothing(tmp_path: Path) -> None:
    state, store = _setup(tmp_path)
    with write_connection(state) as conn:
        store.propose(
            conn,
            source="thread",
            ref_id="ask_1",
            author="worker",
            title="  ",
            summary="x",
            kind_hint="decision",
            evidence=[],
            now=_NOW,
        )
    assert not store.candidates_path.exists()


def _reminders(state: Path) -> list[dict[str, Any]]:
    with write_connection(state) as conn:
        rows = events.list_after_seq(conn, from_seq=0)
    return [row for row in rows if row["kind"] == "knowledge.publish_reminder"]


@pytest.mark.parametrize(
    ("patterns", "expected"),
    [("docs/*, src/api/*", ["src/api/routes.py"]), ("docs/*", None), ("", None)],
)
def test_changed_contract_path_reminds_its_author(
    tmp_path: Path, patterns: str, expected: list[str] | None
) -> None:
    state, store = _setup(tmp_path)
    with write_connection(state) as conn:
        settings.set_setting(conn, "contract_paths", patterns, now=_NOW)
    desk = TicketDesk(state, knowledge=store)
    ticket = desk.report("ap-qa", "broken", "steps", severity="major", evidence=["log 1"])
    ticket_id = str(ticket["ticket_id"])
    desk.triage(ticket_id, "master", owner="worker", root_cause="x", acceptance="passes")
    desk.mark_fixed(
        ticket_id,
        "worker",
        note="patched",
        changed_files=["./src/api/routes.py", "src/x.py"],
        knowledge=_NONE,
    )
    found = _reminders(state)
    if expected is None:
        assert found == []
        return
    [event] = found
    assert event["to_agent"] == "worker"
    assert event["payload"]["files"] == expected


def test_contract_reminder_without_an_author_is_only_logged(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    state, store = _setup(tmp_path)
    with write_connection(state) as conn:
        settings.set_setting(conn, "contract_paths", "src/*", now=_NOW)
        store.note_changed(
            conn, actor="", files=["src/x.py"], source="task", ref_id="task_1", now=_NOW
        )
    assert "no publish reminder for task task_1" in caplog.text
    assert _reminders(state) == []
