"""Closing a thread, verifying a ticket and approving Gate 2 copy no title into the candidates.

What an agent suggests itself is still saved, and old automatic copies are not shown.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from agentplane.services.knowledge import KnowledgeStore, read_bank
from agentplane.services.talk import Talk
from agentplane.services.tickets import TicketDesk
from agentplane.services.workflow import WorkflowEngine
from agentplane.storage.db import write_connection
from agentplane.storage.repositories import agents, events, settings
from tests.plan_parts import plain_parts
from tests.task_text import FOR_YOU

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


def test_a_closed_thread_writes_no_candidate(tmp_path: Path) -> None:
    state, store = _setup(tmp_path)
    _decision(state, store)
    assert not store.candidates_path.exists()
    assert _announced(state) == 0


def test_a_verified_ticket_writes_no_candidate(tmp_path: Path) -> None:
    state, store = _setup(tmp_path)
    desk = TicketDesk(state, knowledge=store)
    ticket = desk.report(
        "ap-qa", "Route drops the body", "steps", severity="major", evidence=["src/api/routes.py"]
    )
    ticket_id = str(ticket["ticket_id"])
    desk.triage(ticket_id, "master", owner="worker", root_cause="no read", acceptance="passes")
    desk.mark_fixed(ticket_id, "worker", note="read it", knowledge=_NONE)
    desk.verify(ticket_id, "ap-qa", passed=True, note="re-ran the steps")

    assert not store.candidates_path.exists()


def _final_gate(state: Path, engine: WorkflowEngine) -> str:
    task_id = str(engine.create_task("Add the route", "Route work", for_you=FOR_YOU)["task_id"])
    engine.assign_task(task_id, "worker", reviewer="master", qa_agent="ap-qa", assigned_by="human")
    plan = engine.submit_plan(
        task_id,
        "worker",
        parts=plain_parts(),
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


def test_a_gate_two_approval_writes_no_candidate(tmp_path: Path) -> None:
    state, store = _setup(tmp_path)
    engine = WorkflowEngine(state, knowledge=store)
    engine.decide_gate(_final_gate(state, engine), decision="approved", decided_by="human")

    assert not store.candidates_path.exists()


def _suggest(state: Path, store: KnowledgeStore, **changes: Any) -> str:
    body: dict[str, Any] = {
        "source": "mcp",
        "ref_id": "s1",
        "author": "worker",
        "title": "Which store wins?",
        "summary": "The JSONL files win.",
        "kind_hint": "gotcha",
        "evidence": ["src/api/routes.py:10-12"],
        "now": _NOW,
        **changes,
    }
    with write_connection(state) as conn:
        return str(store.suggest(conn, **body))


def test_what_an_agent_suggests_is_saved_once_and_announced(tmp_path: Path) -> None:
    state, store = _setup(tmp_path)

    assert _suggest(state, store) == "saved"
    assert _suggest(state, store, ref_id="s2", title="WHICH store wins?") == "known"
    [line] = _lines(store)
    assert line["scopes"] == ["api"]
    assert _announced(state) == 1


def test_old_automatic_copies_are_not_shown_and_stay_in_the_file(tmp_path: Path) -> None:
    state, _ = _setup(tmp_path)
    root = state.parent
    bank = KnowledgeStore(root / ".agentplane" / "knowledge", state)
    for source in ("thread", "ticket", "task"):
        bank.append_candidate({"title": f"copy of a {source}", "source": source, "auto": True})
    bank.append_candidate({"title": "from a report", "source": "task"})
    bank.append_candidate({"title": "from a chat", "source": "mcp", "auto": True})
    before = bank.candidates_path.read_bytes()

    shown = read_bank(root)

    assert sorted(row["title"] for row in shown["candidates"]) == ["from a chat", "from a report"]
    assert shown["total_candidates"] == 2
    assert bank.candidates_path.read_bytes() == before
    # A copy of a title does not stop an agent from suggesting the lesson itself.
    assert _suggest(state, bank, title="copy of a thread") == "saved"


@pytest.mark.parametrize("broken", ["knowledge folder", "modules.toml"])
def test_a_suggestion_that_cannot_be_saved_is_reported(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, broken: str
) -> None:
    state, store = _setup(tmp_path)
    if broken == "knowledge folder":
        store.knowledge_dir.write_text("not a folder", encoding="utf-8")
    else:
        (state / "modules.toml").write_text("[modules", encoding="utf-8")

    assert _suggest(state, store) == "not_saved"
    assert "no knowledge candidate for mcp" in caplog.text
    assert _announced(state) == 0


def test_nothing_to_say_writes_nothing(tmp_path: Path) -> None:
    state, store = _setup(tmp_path)

    assert _suggest(state, store, title="  ") == "not_saved"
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
