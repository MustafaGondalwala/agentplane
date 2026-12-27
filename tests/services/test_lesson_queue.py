"""Keep, merge, drop, retire and undo: who may, what is checked, what is written."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from agentplane.domain.knowledge import KnowledgeError, evidence_line_hash
from agentplane.services.knowledge import KnowledgeStore, read_bank
from agentplane.services.lesson_queue import LessonQueue
from agentplane.storage.db import write_connection
from agentplane.storage.repositories import agents, settings, workflow

NOW = "2026-12-24T08:00:00+00:00"
CODE = "import os\n\ndef a():\n    return 1\n"
LESSON = "WHEN a is called DO expect one BECAUSE it returns one"
WHY = "It stops a known mistake."


def _project(tmp_path: Path) -> tuple[Path, KnowledgeStore]:
    repo = tmp_path / "demo"
    state = repo / ".agentplane"
    (state / "knowledge").mkdir(parents=True)
    (repo / "app.py").write_text(CODE, encoding="utf-8")
    (repo / "AGENTS.md").write_text("rules\n", encoding="utf-8")
    people = (("boss", "master"), ("chief", "master"), ("tester", "worker"), ("w1", "worker"))
    with write_connection(state) as conn:
        for agent_id, tier in people:
            agents.upsert_agent(
                conn,
                agent_id=agent_id,
                role="coding",
                tier=tier,
                parent_agent=None,
                runtime="cli",
                session_ref=None,
                status="idle",
                owned_paths=[],
                metadata={},
                now=NOW,
            )
        settings.set_setting(conn, "qa_agent", "tester", now=NOW)
        settings.set_setting(conn, "knowledge.master_lessons", "on", now=NOW)
    return repo, KnowledgeStore(state / "knowledge", state)


def _propose(store: KnowledgeStore, **changes: Any) -> str:
    line = {
        "title": "WHEN a is called DO expect one",
        "summary": "BECAUSE it returns one",
        "author": "w1",
        "source": "task",
        "ref_id": "task_1",
        "evidence": [{"path": "app.py"}],
        **changes,
    }
    store.append_candidate(line)
    return str(LessonQueue(store, store.state_dir.parent).waiting()[-1]["id"])


def _files(store: KnowledgeStore) -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in store.knowledge_dir.iterdir()}


def test_keep_makes_one_active_entry_and_one_record(tmp_path: Path) -> None:
    repo, store = _project(tmp_path)
    queue = LessonQueue(store, repo)
    lesson = _propose(store)

    action = queue.keep(lesson, by="boss", rule="useful", reason=WHY)

    assert [row["record_id"] for row in store.active()] == action["made"]
    assert queue.log() == [action]
    assert (action["by"], action["rule"], action["reason"]) == ("boss", "useful", WHY)
    assert queue.waiting() == []
    assert read_bank(repo)["candidates"] == []


def test_every_action_can_be_undone_and_the_undo_is_recorded(tmp_path: Path) -> None:
    repo, store = _project(tmp_path)
    queue = LessonQueue(store, repo)
    first = _propose(store)
    second = _propose(store, title="WHEN a runs DO expect one")
    said = {"by": "boss", "reason": WHY}

    kept = queue.keep(first, rule="useful", **said)
    [entry] = kept["made"]
    merged = queue.merge(second, into=entry, rule="duplicate", **said)
    [joined] = merged["made"]
    assert [row["record_id"] for row in store.active()] == [joined]
    with pytest.raises(KnowledgeError, match="undo that one first"):
        queue.undo(kept["id"], **said)

    queue.undo(merged["id"], **said)
    assert [row["record_id"] for row in store.active()] == [entry]
    assert [row["id"] for row in queue.waiting()] == [second]

    dropped = queue.drop(second, rule="no-use", **said)
    assert queue.waiting() == []
    queue.undo(dropped["id"], **said)
    assert [row["id"] for row in queue.waiting()] == [second]

    retired = queue.retire(entry, rule="outdated", **said)
    assert store.active() == []
    queue.undo(retired["id"], **said)
    assert [row["record_id"] for row in store.active()] == [entry]

    queue.undo(kept["id"], **said)
    assert store.active() == []
    assert {row["id"] for row in queue.waiting()} == {first, second}
    assert [row["action"] for row in queue.log()].count("undo") == 4
    with pytest.raises(KnowledgeError, match="already undone"):
        queue.undo(kept["id"], **said)
    with pytest.raises(KnowledgeError, match="no such action"):
        queue.undo("act_none", **said)


@pytest.mark.parametrize(
    ("changes", "by", "error"),
    [
        ({}, "tester", PermissionError),
        ({"author": "boss"}, "boss", PermissionError),
        ({"evidence": [{"path": "AGENTS.md"}]}, "boss", PermissionError),
        ({"author": "human"}, "boss", PermissionError),
        ({}, "human", PermissionError),
        ({"summary": "since it does"}, "boss", KnowledgeError),
        ({"summary": "BECAUSE " + "word " * 45}, "boss", KnowledgeError),
        ({"evidence": [{"path": "gone.py"}]}, "boss", KnowledgeError),
        ({"evidence": ["ask_1234567"]}, "boss", KnowledgeError),
    ],
)
def test_a_refused_keep_writes_nothing(
    tmp_path: Path, changes: dict[str, Any], by: str, error: type[Exception]
) -> None:
    repo, store = _project(tmp_path)
    lesson = _propose(store, **changes)
    before = _files(store)

    with pytest.raises(error):
        LessonQueue(store, repo).keep(lesson, by=by, rule="useful", reason=WHY)

    assert _files(store) == before


@pytest.mark.parametrize(("rule", "reason"), [("new", WHY), ("useful", ""), ("useful", "A. B.")])
def test_a_keep_needs_a_named_rule_and_one_sentence(tmp_path: Path, rule: str, reason: str) -> None:
    repo, store = _project(tmp_path)
    lesson = _propose(store)
    with pytest.raises(KnowledgeError):
        LessonQueue(store, repo).keep(lesson, by="boss", rule=rule, reason=reason)
    assert store.active() == []


def test_the_tester_and_another_master_may_keep_what_a_master_wrote(tmp_path: Path) -> None:
    repo, store = _project(tmp_path)
    queue = LessonQueue(store, repo)
    for by, title in (("tester", "WHEN x DO y"), ("chief", "WHEN p DO q")):
        lesson = _propose(store, author="boss", title=title)
        assert queue.keep(lesson, by=by, rule="useful", reason=WHY)["by"] == by


def test_what_the_human_kept_stays_the_humans(tmp_path: Path) -> None:
    repo, store = _project(tmp_path)
    human = LessonQueue(store, repo, at_terminal=True)
    lesson = _propose(store, evidence=[{"path": "AGENTS.md"}])
    assert human.waiting()[0]["touches_rules"]
    kept = human.keep(lesson, by="human", rule="useful", reason=WHY)

    agent = LessonQueue(store, repo)
    with pytest.raises(PermissionError, match="human"):
        agent.retire(kept["made"][0], by="boss", rule="outdated", reason=WHY)
    with pytest.raises(PermissionError, match="undo what the human did"):
        agent.undo(kept["id"], by="boss", reason=WHY)
    assert [row["record_id"] for row in store.active()] == kept["made"]


def test_new_wording_and_evidence_may_be_given_but_protected_stays_protected(
    tmp_path: Path,
) -> None:
    repo, store = _project(tmp_path)
    queue = LessonQueue(store, repo)
    said = {"by": "boss", "rule": "useful", "reason": WHY}
    lesson = _propose(store, title="a returns one", summary="it does", evidence=["ask_1234567"])

    with pytest.raises(PermissionError):
        queue.keep(lesson, lesson=LESSON, at=["AGENTS.md"], **said)
    kept = queue.keep(lesson, lesson=LESSON, at=["app.py:3-4"], **said)

    assert kept["made"] == [row["record_id"] for row in store.active()]


def test_changed_lines_are_not_hashed_again_without_being_named(tmp_path: Path) -> None:
    repo, store = _project(tmp_path)
    cited = {"path": "app.py", "start_line": 3, "end_line": 4}
    lesson = _propose(store, evidence=[{**cited, "line_hash": evidence_line_hash(CODE, 3, 4)}])
    (repo / "app.py").write_text(CODE.replace("return 1", "return 2"), encoding="utf-8")

    with pytest.raises(KnowledgeError, match="give --at"):
        LessonQueue(store, repo).keep(lesson, by="boss", rule="useful", reason=WHY)


def test_a_lesson_set_aside_is_in_the_queue_and_can_be_kept_again(tmp_path: Path) -> None:
    repo, store = _project(tmp_path)
    queue = LessonQueue(store, repo)
    said = {"by": "boss", "rule": "useful", "reason": WHY}
    [old] = queue.keep(_propose(store, evidence=["app.py:3-4"]), **said)["made"]
    (repo / "app.py").write_text(CODE.replace("return 1", "return 2"), encoding="utf-8")
    store.sweep_evidence(repo)
    assert [(row["id"], row["status"]) for row in queue.waiting()] == [(old, "needs_review")]

    with pytest.raises(KnowledgeError, match="keeps its wording"):
        queue.keep(old, lesson=LESSON, **said)
    again = queue.keep(old, at=["app.py:3-4"], **said)

    assert [row["record_id"] for row in store.active()] == again["made"]
    queue.undo(again["id"], by="boss", reason=WHY)
    assert [row["id"] for row in queue.waiting()] == [old]


def test_copied_titles_do_not_wait_and_unknown_ids_are_refused(tmp_path: Path) -> None:
    repo, store = _project(tmp_path)
    store.append_candidate({"title": "a ticket", "source": "ticket", "auto": True})
    queue = LessonQueue(store, repo)
    said = {"by": "boss", "reason": WHY}

    assert queue.waiting() == []
    with pytest.raises(KnowledgeError, match="not waiting"):
        queue.drop("know_none", rule="no-use", **said)
    with pytest.raises(KnowledgeError, match="not a kept lesson"):
        queue.retire("know_none", rule="outdated", **said)
    with pytest.raises(KnowledgeError, match="--into is not a kept lesson"):
        queue.merge("a", into="b", rule="duplicate", **said)
    with pytest.raises(KnowledgeError, match="another lesson"):
        queue.merge("a", into="a", rule="duplicate", **said)
    assert not store.actions_path.exists()
    assert json.loads(store.candidates_path.read_text())["title"] == "a ticket"


def test_a_keep_of_a_lesson_that_needs_review_is_logged_as_restore(tmp_path: Path) -> None:
    repo, store = _project(tmp_path)
    queue = LessonQueue(store, repo)
    [entry] = queue.keep(_propose(store), by="boss", rule="useful", reason=WHY)["made"]
    (repo / "app.py").write_text("changed\n", encoding="utf-8")
    store.sweep_evidence(repo)

    action = queue.keep(entry, by="boss", rule="useful", reason=WHY, at=["app.py"])

    assert (action["action"], action["target"]) == ("restore", entry)


def test_with_the_switch_off_the_master_is_refused_and_the_human_is_not(tmp_path: Path) -> None:
    repo, store = _project(tmp_path)
    with write_connection(store.state_dir) as conn:
        settings.set_setting(conn, "knowledge.master_lessons", "off", now=NOW)
    lesson = _propose(store)

    with pytest.raises(PermissionError, match="switched on"):
        LessonQueue(store, repo).keep(lesson, by="boss", rule="useful", reason=WHY)

    LessonQueue(store, repo, at_terminal=True).keep(lesson, by="human", rule="useful", reason=WHY)
    assert LessonQueue(store, repo).waiting() == []


def _masters_task(tmp_path: Path) -> tuple[Path, KnowledgeStore]:
    """``task_1`` is tested by t2, while the ``qa_agent`` setting names ``tester``."""
    repo, store = _project(tmp_path)
    with write_connection(store.state_dir) as conn:
        agents.upsert_agent(
            conn,
            agent_id="t2",
            role="qa",
            tier="worker",
            parent_agent=None,
            runtime="cli",
            session_ref=None,
            status="idle",
            owned_paths=[],
            metadata={},
            now=NOW,
        )
        workflow.insert_task(
            conn,
            task_id="task_1",
            goal_id=None,
            title="t",
            description="d",
            role="coding",
            module=None,
            priority=2,
            owned_paths_json="[]",
            artifacts_dir=str(repo),
            created_by="boss",
            now=NOW,
        )
        conn.execute("UPDATE tasks SET qa_agent = 't2' WHERE task_id = 'task_1'")
    return repo, store


def test_the_tasks_tester_keeps_merges_retires_and_undoes(tmp_path: Path) -> None:
    repo, store = _masters_task(tmp_path)
    queue = LessonQueue(store, repo)
    first = _propose(store, author="boss")
    second = _propose(store, author="boss", title="WHEN a runs DO expect one")
    said = {"reason": WHY}
    [entry] = queue.keep(first, by="t2", rule="useful", **said)["made"]

    for other in ("tester", "w1"):
        with pytest.raises(PermissionError):
            queue.merge(second, into=entry, by=other, rule="duplicate", **said)
    [joined] = queue.merge(second, into=entry, by="t2", rule="duplicate", **said)["made"]

    with pytest.raises(PermissionError):
        queue.retire(joined, by="tester", rule="outdated", **said)
    retired = queue.retire(joined, by="t2", rule="outdated", **said)
    assert store.active() == []

    with pytest.raises(PermissionError):
        queue.undo(retired["id"], by="tester", **said)
    queue.undo(retired["id"], by="t2", **said)
    assert [row["record_id"] for row in store.active()] == [joined]


def test_the_tasks_tester_may_take_back_what_another_retired(tmp_path: Path) -> None:
    repo, store = _masters_task(tmp_path)
    queue = LessonQueue(store, repo)
    [entry] = queue.keep(_propose(store, author="boss"), by="t2", rule="useful", reason=WHY)["made"]
    retired = queue.retire(entry, by="chief", rule="outdated", reason=WHY)

    queue.undo(retired["id"], by="t2", reason=WHY)

    assert [row["record_id"] for row in store.active()] == [entry]


@pytest.mark.parametrize(
    ("listed", "path"),
    [("app.py", "app.py"), ("", "pyproject.toml")],
)
def test_a_file_work_size_protects_is_the_humans_to_keep(
    tmp_path: Path, listed: str, path: str
) -> None:
    repo, store = _project(tmp_path)
    (repo / "pyproject.toml").write_text("[project]\n", encoding="utf-8")
    with write_connection(store.state_dir) as conn:
        settings.set_setting(conn, "protected.paths", listed, now=NOW)
    lesson = _propose(store, evidence=[{"path": path}])
    queue = LessonQueue(store, repo)

    assert queue.waiting()[0]["touches_rules"]
    with pytest.raises(PermissionError, match="only the human"):
        queue.keep(lesson, by="boss", rule="useful", reason=WHY)
    assert store.active() == []
