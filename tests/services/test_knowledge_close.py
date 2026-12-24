"""A closing knowledge report is taken inside the caller's write transaction."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from agentplane.services.knowledge import KnowledgeStore
from agentplane.services.tickets import TicketDesk
from agentplane.services.workflow import WorkflowEngine
from agentplane.storage.db import write_connection
from agentplane.storage.repositories import agents, settings, workflow

_NOW = "2026-12-12T06:00:00Z"
_REPORT: dict[str, Any] = {
    "candidates": [
        {
            "kind": "gotcha",
            "scopes": ["api"],
            "title": "Close inside one transaction",
            "summary": "A second writer on the same database waits for the first.",
            "evidence": [{"path": "src/a.py"}],
        }
    ],
    "none_reason": None,
    "used": [{"id": "gotcha-v1", "verdict": "wrong"}],
}


def _setup(tmp_path: Path) -> tuple[Path, KnowledgeStore]:
    state = tmp_path / "state"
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
    store = KnowledgeStore(tmp_path / "knowledge", state)
    store.append_entry(
        {
            "id": "gotcha-v1",
            "kind": "gotcha",
            "scopes": ["api"],
            "title": "An entry that turns out wrong",
            "summary": "Used by the ticket, then reported wrong.",
            "evidence": [{"path": "src/a.py", "line_hash": "0" * 64}],
            "author": "worker",
            "verified_at": _NOW,
            "status": "active",
        }
    )
    return state, store


def _fixed_ready_ticket(desk: TicketDesk) -> str:
    ticket = desk.report("ap-qa", "broken", "steps", severity="major", evidence=["log:1"])
    ticket_id = str(ticket["ticket_id"])
    desk.triage(
        ticket_id, "master", owner="worker", root_cause="missing check", acceptance="passes"
    )
    return ticket_id


def _lines(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def _assert_recorded_once(store: KnowledgeStore) -> None:
    assert [row["record_id"] for row in store.needs_review_queue()] == ["gotcha-v1"]
    assert len(_lines(store.candidates_path)) == 1
    assert len([row for row in _lines(store.entries_path) if row.get("type") == "status"]) == 1


def test_mark_fixed_records_a_wrong_entry(tmp_path: Path) -> None:
    state, store = _setup(tmp_path)
    desk = TicketDesk(state, knowledge=store)
    ticket_id = _fixed_ready_ticket(desk)
    fixed = desk.mark_fixed(ticket_id, "worker", note="patched", knowledge=_REPORT)
    assert fixed["state"] == "fixed"
    _assert_recorded_once(store)


def test_submit_work_records_a_wrong_entry(tmp_path: Path) -> None:
    state, store = _setup(tmp_path)
    with write_connection(state) as conn:
        workflow.insert_task(
            conn,
            task_id="task_1",
            goal_id=None,
            title="Task",
            description="",
            role="coding",
            module=None,
            priority=1,
            owned_paths_json="[]",
            artifacts_dir=str(tmp_path / "artifacts"),
            created_by="master",
            now=_NOW,
        )
        workflow.set_task_state(conn, "task_1", "in_progress", now=_NOW)
    engine = WorkflowEngine(state, knowledge=store)
    result = engine.submit_work(
        "task_1", "worker", summary="done", knowledge=_REPORT, test_summary="pytest: passed"
    )
    assert result["task"]["state"] == "in_review"
    _assert_recorded_once(store)


def test_retry_after_a_rolled_back_close_does_not_duplicate_lines(tmp_path: Path) -> None:
    state, store = _setup(tmp_path)

    class FailsOnce(KnowledgeStore):
        failed = False

        def accept_report(self, conn: object, **kwargs: Any) -> None:
            super().accept_report(conn, **kwargs)
            if not self.failed:
                self.failed = True
                raise RuntimeError("the close fails after the lines are written")

    flaky = FailsOnce(store.knowledge_dir, state)
    desk = TicketDesk(state, knowledge=flaky)
    ticket_id = _fixed_ready_ticket(desk)
    with pytest.raises(RuntimeError):
        desk.mark_fixed(ticket_id, "worker", note="patched", knowledge=_REPORT)
    fixed = desk.mark_fixed(ticket_id, "worker", note="patched", knowledge=_REPORT)
    assert fixed["state"] == "fixed"
    _assert_recorded_once(store)


@pytest.mark.parametrize("name", ["entries.jsonl", "candidates.jsonl"])
def test_a_merge_marker_does_not_block_the_close(tmp_path: Path, name: str) -> None:
    state, store = _setup(tmp_path)
    with (store.knowledge_dir / name).open("a", encoding="utf-8") as handle:
        handle.write("<<<<<<< HEAD\n[1]\n")
    desk = TicketDesk(state, knowledge=store)
    ticket_id = _fixed_ready_ticket(desk)
    fixed = desk.mark_fixed(ticket_id, "worker", note="patched", knowledge=_REPORT)
    assert fixed["state"] == "fixed"
    text = store.candidates_path.read_text(encoding="utf-8")
    assert text.count("Close inside one transaction") == 1
    # A broken entries file takes no status event; it stays as it was for a person to repair.
    flagged = store.entries_path.read_text(encoding="utf-8").count('"needs_review"')
    assert flagged == (0 if name == "entries.jsonl" else 1)


def _use_rows(state: Path) -> list[dict[str, Any]]:
    path = state / "local" / "knowledge-use.jsonl"
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    return [json.loads(line) for line in text.splitlines()]


def test_a_held_verdict_is_logged_and_never_touches_entries(tmp_path: Path) -> None:
    state, store = _setup(tmp_path)
    entries = store.entries_path
    before = entries.read_bytes() if entries.is_file() else b""
    report = {
        "candidates": [],
        "none_reason": "Nothing new",
        "used": [{"id": "gotcha-v1", "verdict": "held"}],
    }

    with write_connection(state) as conn:
        store.accept_report(
            conn,
            actor="worker",
            source="work",
            ref_id="task_1",
            report=report,
            parent_agent=None,
            now=_NOW,
        )

    assert _use_rows(state) == [
        {
            "id": "gotcha-v1",
            "verdict": "held",
            "by": "worker",
            "source": "work",
            "ref_id": "task_1",
            "at": _NOW,
        }
    ]
    after = entries.read_bytes() if entries.is_file() else b""
    assert after == before


def test_a_retry_writes_no_second_use_line(tmp_path: Path) -> None:
    state, store = _setup(tmp_path)
    report = {
        "candidates": [],
        "none_reason": "Nothing new",
        "used": [{"id": "gotcha-v1", "verdict": "held"}],
    }
    for _ in range(2):
        with write_connection(state) as conn:
            store.accept_report(
                conn,
                actor="worker",
                source="work",
                ref_id="task_1",
                report=report,
                parent_agent=None,
                now=_NOW,
            )

    assert len(_use_rows(state)) == 1


def test_suggest_reports_saved_then_known(tmp_path: Path) -> None:
    state, store = _setup(tmp_path)
    args: dict[str, Any] = {
        "source": "mcp",
        "ref_id": "event-1",
        "author": "worker",
        "title": "Saved once",
        "summary": "The same event twice.",
        "kind_hint": "gotcha",
        "evidence": ["src/a.py:1-2"],
        "now": _NOW,
    }
    with write_connection(state) as conn:
        first = store.suggest(conn, **args)
        second = store.suggest(conn, **args)

    assert (first, second) == ("saved", "known")


def test_suggest_reports_not_saved_when_the_write_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state, store = _setup(tmp_path)

    def broken(_line: Any) -> bool:
        raise OSError("disk full")

    monkeypatch.setattr(store, "_append_new_candidate", broken)
    with write_connection(state) as conn:
        outcome = store.suggest(
            conn,
            source="mcp",
            ref_id="event-2",
            author="worker",
            title="Cannot write",
            summary="The write fails.",
            kind_hint="gotcha",
            evidence=["src/a.py:1-2"],
            now=_NOW,
        )

    assert outcome == "not_saved"


def test_a_failing_use_log_does_not_block_the_close(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state, store = _setup(tmp_path)
    entries = store.entries_path
    before = entries.read_bytes() if entries.is_file() else b""

    def unwritable(*_args: Any, **_kwargs: Any) -> None:
        raise OSError("read-only file system")

    monkeypatch.setattr("agentplane.services.knowledge._append_line", unwritable)
    report = {
        "candidates": [],
        "none_reason": "Nothing new",
        "used": [{"id": "gotcha-v1", "verdict": "held"}],
    }
    with write_connection(state) as conn:
        store.accept_report(
            conn,
            actor="worker",
            source="work",
            ref_id="task_1",
            report=report,
            parent_agent=None,
            now=_NOW,
        )

    assert (entries.read_bytes() if entries.is_file() else b"") == before
