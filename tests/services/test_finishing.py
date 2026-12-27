"""Finishing an agent, on a real database and a real git folder."""

from __future__ import annotations

import os
import shutil
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from agentplane.services import finishing, monitor
from agentplane.services.activity import record_activity
from agentplane.services.checkpoints import write_checkpoint
from agentplane.services.clock import iso
from agentplane.services.roles import registered_master
from agentplane.services.talk import Talk
from agentplane.storage.db import read_connection, write_connection
from agentplane.storage.repositories import agents, events, settings
from agentplane.storage.repositories import monitor as monitor_repo
from tests.services.test_handover import Project, _git
from tests.task_text import FOR_YOU as _FOR_YOU

_LONG_AGO = "2026-01-01T00:00:00+00:00"


class _Listeners:
    def __init__(self, *up: str) -> None:
        self.up = set(up)

    def state(self, agent_id: str) -> Mapping[str, Any]:
        return {"health": "up" if agent_id in self.up else "down", "down_since": None}


class _NoKnowledge:
    def note_changed(self, conn: object, **kwargs: Any) -> None:
        return None

    def propose(self, conn: object, **kwargs: Any) -> None:
        return None

    def accept_report(self, conn: object, **kwargs: Any) -> None:
        return None


def _talk(project: Project) -> Talk:
    return Talk(project.state, knowledge=_NoKnowledge())


def _agent(project: Project, agent_id: str, tier: str = "worker", role: str = "coding") -> None:
    with write_connection(project.state) as conn:
        agents.upsert_agent(
            conn,
            agent_id=agent_id,
            role=role,
            tier=tier,
            parent_agent=None,
            runtime="cli",
            session_ref=None,
            status="idle",
            owned_paths=[],
            metadata={},
            now=_LONG_AGO,
        )


def _order(project: Project, to: str = "dev") -> None:
    """A master gives work that is over at once."""
    talk = _talk(project)
    thread = talk.ask("master", to, "look at it", kind="order")
    talk.close(str(thread["thread_id"]), "master")


def _project(root: Path, *, git: bool = True) -> Project:
    project = Project(root, git=git)
    _order(project)
    return project


def _finish(
    project: Project,
    agent_id: str = "dev",
    actor: str = "master",
    *,
    human: bool = False,
    up: tuple[str, ...] = (),
    later: timedelta = timedelta(),
) -> dict[str, Any]:
    return finishing.finish(
        project.state,
        agent_id,
        actor=actor,
        human_via="terminal" if human else None,
        listener_health=_Listeners(*up),
        clock=lambda: datetime.now(UTC) + later,
    )


def _row(project: Project, agent_id: str = "dev") -> dict[str, Any]:
    with read_connection(project.state) as conn:
        row = agents.get_agent(conn, agent_id)
    assert row is not None
    return row


def _events(project: Project, kind: str) -> list[dict[str, Any]]:
    with read_connection(project.state) as conn:
        rows = conn.execute(
            "SELECT from_agent, to_agent, summary FROM events WHERE kind = ?", (kind,)
        ).fetchall()
    return [dict(row) for row in rows]


def _refused(project: Project, reason: str, **kwargs: Any) -> None:
    before = _row(project, kwargs.get("agent_id", "dev"))["status"]
    with pytest.raises(ValueError, match=reason):
        _finish(project, **kwargs)
    assert _row(project, kwargs.get("agent_id", "dev"))["status"] == before


def test_a_closed_chat_with_nothing_left_is_finished(tmp_path: Path) -> None:
    project = _project(tmp_path)
    project.worktree("dev", "feat/x")

    done = _finish(project)

    assert done["finished_by"] == "master"
    assert done["handover"] == "finished without a handover"
    assert done["undo"] == "agentplane --as master agent reopen --id dev"
    assert _row(project)["status"] == "finished"
    assert _row(project)["metadata"]["finished"]["by"] == "master"
    assert "without a handover" in _events(project, "agent.finished")[0]["summary"]


@pytest.mark.parametrize(
    ("kind", "found"),
    [
        ("changed", "1 changed"),
        ("new", "1 new"),
        ("unpushed", r"1 commit\(s\) only on this machine"),
    ],
)
def test_unsaved_work_refuses(tmp_path: Path, kind: str, found: str) -> None:
    root = tmp_path / "project"
    root.mkdir()
    project = _project(root)
    if kind == "unpushed":
        remote = tmp_path / "remote.git"
        _git(tmp_path, "init", "-q", "--bare", str(remote))
        _git(project.root, "remote", "add", "origin", str(remote))
        _git(project.root, "push", "-q", "origin", "main")
    work = project.worktree("dev", "feat/x")
    if kind == "changed":
        (work / ".gitignore").write_text("other\n", encoding="utf-8")
    else:
        (work / "new.txt").write_text("n\n", encoding="utf-8")
    if kind == "unpushed":
        _git(work, "add", "-A")
        _git(work, "commit", "-qm", "local")

    _refused(project, f"unsaved work in .*dev: {found}. It commits and pushes")
    _refused(project, "unsaved work", actor="human", human=True)


@pytest.mark.skipif(os.name != "posix" or os.geteuid() == 0, reason="needs a folder mode")
def test_a_folder_that_cannot_be_opened_counts_as_unsaved(tmp_path: Path) -> None:
    project = _project(tmp_path)
    work = project.worktree("dev", "feat/x")
    closed = work / "closed"
    closed.mkdir()
    (closed / "unsaved.txt").write_text("n\n", encoding="utf-8")
    closed.chmod(0)
    try:
        _refused(project, "unsaved work in .*dev: unknown, git could not list everything")
    finally:
        closed.chmod(0o755)


def test_work_set_aside_with_git_stash_counts_as_unsaved(tmp_path: Path) -> None:
    project = _project(tmp_path)
    work = project.worktree("dev", "feat/x")
    (work / ".gitignore").write_text("other\n", encoding="utf-8")
    _git(work, "stash", "push", "-q")

    _refused(project, r"unsaved work in .*dev: 1 stash\(es\) to take back or drop\. It commits")
    _git(work, "stash", "drop", "-q")
    assert _finish(project)["finished_by"] == "master"


def test_the_folder_of_the_last_warning_is_read_when_it_has_no_other(tmp_path: Path) -> None:
    root = tmp_path / "p"
    root.mkdir()
    project = _project(root)
    elsewhere = tmp_path / "elsewhere"
    _git(project.root, "worktree", "add", "-q", str(elsewhere), "-b", "feat/away")
    (elsewhere / "new.txt").write_text("n\n", encoding="utf-8")
    with write_connection(project.state) as conn:
        events.insert_event(
            conn,
            task_id=None,
            channel="task",
            from_agent="dev",
            to_agent="master",
            kind="git.work_at_risk",
            summary="at risk",
            payload={"folder": str(elsewhere)},
            ts=_LONG_AGO,
        )

    _refused(project, "unsaved work in .*elsewhere: 1 new")

    shutil.rmtree(elsewhere)
    assert _finish(project)["agent_id"] == "dev"


@pytest.mark.parametrize("git", [True, False])
def test_no_git_and_no_remote_do_not_refuse(tmp_path: Path, git: bool) -> None:
    project = _project(tmp_path, git=git)
    if git:
        work = project.worktree("dev", "feat/x")
        (work / "a.txt").write_text("a\n", encoding="utf-8")
        _git(work, "add", "-A")
        _git(work, "commit", "-qm", "kept here")

    checked = _finish(project)["checked"]

    if git:
        assert Path(checked).resolve() == work.resolve()
    else:
        assert checked == "no folder of its own found, unsaved files were not checked"


def test_open_work_refuses(tmp_path: Path) -> None:
    project = _project(tmp_path)
    task = str(project.wf.create_task("T", "d", for_you=_FOR_YOU)["task_id"])
    project.wf.assign_task(task, "dev", assigned_by="master")

    _refused(project, f"it has open work: {task}; reassign it first")

    project.wf.cancel_task(task, "not needed", actor="master")
    assert _finish(project)["agent_id"] == "dev"


def test_a_busy_agent_is_not_finished(tmp_path: Path) -> None:
    project = _project(tmp_path)
    record_activity(project.state, "dev")

    _refused(project, "it is busy; try again when it stops")


def test_an_agent_that_can_be_reached_writes_a_handover_first(tmp_path: Path) -> None:
    project = Project(tmp_path)
    write_checkpoint(
        root=project.root,
        agent="dev",
        module="m",
        done=["older"],
        clock=lambda: datetime.now(UTC) - timedelta(days=1),
    )
    _order(project)

    _refused(project, "ask it to run agentplane checkpoint first", up=("dev",))

    written = write_checkpoint(root=project.root, agent="dev", module="m", done=["all of it"])
    assert _finish(project, up=("dev",))["handover"] == written.path


def test_the_human_needs_no_handover(tmp_path: Path) -> None:
    project = _project(tmp_path)

    done = _finish(project, actor="human", human=True, up=("dev",))

    assert done["finished_by"] == "human"
    assert done["undo"] == "agentplane agent reopen --id dev"


def test_who_may_finish_whom(tmp_path: Path) -> None:
    project = Project(tmp_path)
    _agent(project, "boss", "master")

    for actor in ("qa", "dev", "human", ""):
        with pytest.raises(PermissionError, match="only a master or the human"):
            _finish(project, actor=actor)
    _refused(project, "you cannot finish yourself", agent_id="boss", actor="boss")
    _refused(project, "only the human can finish a master", agent_id="boss")
    _refused(project, "no master gave it work; only the human can finish it")
    with pytest.raises(KeyError, match="unknown agent: nobody"):
        _finish(project, "nobody")

    assert _finish(project, "boss", actor="human", human=True)["agent_id"] == "boss"
    assert _finish(project, actor="human", human=True)["agent_id"] == "dev"


def test_work_given_by_the_human_does_not_count(tmp_path: Path) -> None:
    project = Project(tmp_path)
    task = str(project.wf.create_task("T", "d", for_you=_FOR_YOU)["task_id"])
    project.wf.assign_task(task, "dev", assigned_by="human")
    project.wf.cancel_task(task, "not needed")

    _refused(project, "no master gave it work")


def test_a_named_a_quarantined_and_a_waiting_agent_stay(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _agent(project, "would-be", role="master")
    _order(project, "would-be")
    with write_connection(project.state) as conn:
        settings.set_setting(conn, "qa_agent", "dev", now=_LONG_AGO)
    _refused(project, "it is named in the setting qa_agent", actor="human", human=True)
    _refused(project, "it waits for the human: permission to be master", agent_id="would-be")

    with write_connection(project.state) as conn:
        settings.set_setting(conn, "qa_agent", "", now=_LONG_AGO)
    question = _talk(project).ask("dev", "human", "may I?")["thread_id"]
    _refused(project, f"it waits for the human: {question}", actor="human", human=True)

    with write_connection(project.state) as conn:
        conn.execute("UPDATE agents SET status = 'quarantined' WHERE agent_id = 'dev'")
    _refused(project, "it is quarantined; release it first", actor="human", human=True)


def test_waiting_messages_move_to_the_master(tmp_path: Path) -> None:
    project = _project(tmp_path)
    talk = _talk(project)
    from_master = str(talk.ask("master", "dev", "still there?")["thread_id"])
    from_qa = str(talk.ask("qa", "dev", "which file?")["thread_id"])
    by_dev = str(talk.ask("dev", "qa", "done?")["thread_id"])

    done = _finish(project)

    assert done["passed_on"] == [from_qa]
    assert done["closed"] == sorted([from_master, by_dev])
    passed = talk.show(from_qa)
    assert passed["to_agent"] == "master" and passed["status"] == "open"
    assert talk.show(by_dev)["status"] == "closed"
    assert talk.show(by_dev)["decision"] == "dev is finished"
    assert any(from_qa in event["summary"] for event in _events(project, "ask.new"))


def test_the_human_hands_messages_to_a_master(tmp_path: Path) -> None:
    project = _project(tmp_path)
    talk = _talk(project)
    question = str(talk.ask("qa", "dev", "which file?")["thread_id"])

    _finish(project, actor="human", human=True)

    assert talk.show(question)["to_agent"] == "master"


def test_no_master_to_take_the_messages_refuses(tmp_path: Path) -> None:
    project = _project(tmp_path)
    with write_connection(project.state) as conn:
        settings.set_setting(conn, "master_address", "chief", now=_LONG_AGO)
    question = str(_talk(project).ask("qa", "master", "which file?")["thread_id"])

    _refused(project, "no master can take them", agent_id="master", actor="human", human=True)

    assert _talk(project).show(question)["to_agent"] == "master"


def _alarms(project: Project) -> list[str]:
    opened = monitor.sweep(
        state_dir=project.state,
        listener_health=_Listeners(),
        clock=lambda: datetime.now(UTC) + timedelta(hours=3),
    )["opened"]
    return [str(alarm) for alarm in opened if str(alarm).startswith("dev:")]


def _status_row(project: Project) -> dict[str, Any]:
    report = monitor.status(state_dir=project.state, listener_health=_Listeners())
    return next(row for row in report["agents"] if row["agent_id"] == "dev")


def test_a_finished_agent_raises_no_alarm_until_it_has_work_again(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _finish(project)
    with write_connection(project.state) as conn:
        monitor_repo.upsert_presence(
            conn,
            agent_id="dev",
            session_id="s",
            runtime="claude",
            state="in_tool",
            state_since=_LONG_AGO,
            last_event="pre_tool",
            last_event_at=iso(datetime.now(UTC)),
            last_tool="Bash",
            tool_started_at=_LONG_AGO,
            last_mcp_at=None,
            updated_at=_LONG_AGO,
        )

    assert _alarms(project) == []
    with read_connection(project.state) as conn:
        assert "dev" not in monitor_repo.active_agents(conn)
    assert _status_row(project)["finished"] is True
    report = monitor.status(state_dir=project.state, listener_health=_Listeners())
    text = monitor.format_status(report)
    assert "  dev " not in text and "hidden (finished, or " in text

    task = str(project.wf.create_task("T", "d", for_you=_FOR_YOU)["task_id"])
    project.wf.assign_task(task, "dev", assigned_by="master")

    assert _status_row(project)["finished"] is False
    assert _alarms(project) == ["dev:stale"]


class _Stopped:
    """A listener that ended long ago."""

    def state(self, agent_id: str) -> Mapping[str, Any]:
        return {"health": "down", "down_since": _LONG_AGO}


def _stopped_chats(project: Project) -> dict[str, int]:
    """What Home shows as stopped chat rows."""
    with read_connection(project.state) as conn:
        return monitor.deaf_agents(
            conn, listener_health=_Stopped(), now=datetime.now(UTC) + timedelta(hours=1)
        )


def test_a_finished_agent_is_no_stopped_chat(tmp_path: Path) -> None:
    project = _project(tmp_path)
    talk = _talk(project)
    question = str(talk.ask("dev", "human", "may I?")["thread_id"])
    talk.reply(question, "human", status="answered", body="yes")

    assert "dev" in _stopped_chats(project), "an answer waits for it"

    _finish(project)

    assert "dev" not in _stopped_chats(project)


def test_a_command_during_the_check_refuses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _project(tmp_path)

    def busy_reading(
        folders: list[Path], clock: object, leftovers: object = None
    ) -> tuple[str, list[str]]:
        record_activity(project.state, "dev")
        return "", []

    monkeypatch.setattr(finishing, "_unsaved", busy_reading)

    _refused(project, "it ran a command while being checked; nothing changed, run it again")


def test_only_a_command_begun_after_the_finish_brings_it_back(tmp_path: Path) -> None:
    project = _project(tmp_path)
    before = datetime.now(UTC)
    _finish(project)

    record_activity(project.state, "dev", started=before)
    record_activity(project.state, "dev", revives=False)
    assert _row(project)["status"] == "finished"
    assert _events(project, "agent.returned") == []

    record_activity(project.state, "dev")
    assert _row(project)["status"] == "idle"
    assert "finished" not in _row(project)["metadata"]
    assert _events(project, "agent.returned") == [
        {"from_agent": "dev", "to_agent": "master", "summary": "dev is back"}
    ]


def test_reopen_and_finishing_twice(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _finish(project)

    _refused(project, "dev is already finished")
    with pytest.raises(PermissionError, match="only a master or the human"):
        finishing.reopen(project.state, "dev", actor="qa", human_via=None)

    again = finishing.reopen(project.state, "dev", actor="master", human_via=None)

    assert again == {"agent_id": "dev", "reopened_by": "master"}
    assert _row(project)["status"] == "idle"
    with pytest.raises(ValueError, match="dev is not finished"):
        finishing.reopen(project.state, "dev", actor="master", human_via=None)


def _removed(project: Project, days: float) -> list[str]:
    return finishing.remove_finished(
        project.state, clock=lambda: datetime.now(UTC) + timedelta(days=days)
    )


def test_a_finished_agent_is_removed_after_seven_days(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _agent(project, "boss", "master")
    _finish(project)
    _finish(project, "boss", actor="human", human=True)

    assert _removed(project, 6.9) == []
    assert _removed(project, 7.1) == ["dev"]

    with read_connection(project.state) as conn:
        assert agents.get_agent(conn, "dev") is None
        assert agents.get_agent(conn, "boss") is not None
    assert _events(project, "order.new"), "history stays"
    assert "dev" in _events(project, "agent.removed")[0]["summary"]


def test_one_given_work_again_is_not_removed(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _finish(project)
    task = str(project.wf.create_task("T", "d", for_you=_FOR_YOU)["task_id"])
    project.wf.assign_task(task, "dev", assigned_by="master")

    assert _removed(project, 8) == []


def test_a_finished_master_is_not_the_one_addressed(tmp_path: Path) -> None:
    project = Project(tmp_path)
    _agent(project, "boss", "master")
    with write_connection(project.state) as conn:
        agents.set_finished(conn, "master", {"at": _LONG_AGO, "by": "human", "handover": None})
    with read_connection(project.state) as conn:
        assert registered_master(conn) == "boss"


@pytest.mark.parametrize("blocked", [False, True])
@pytest.mark.parametrize("by_human", [False, True])
def test_a_question_of_the_human_passes_on_and_stays_theirs(
    tmp_path: Path, blocked: bool, by_human: bool
) -> None:
    project = _project(tmp_path)
    talk = _talk(project)
    question = str(talk.ask("human", "dev", "which file?")["thread_id"])
    if blocked:
        talk.reply(question, "dev", status="blocked", body="I need the name")

    done = _finish(project, actor="human" if by_human else "master", human=by_human)

    assert done["passed_on"] == [question] and done["closed"] == []
    passed = talk.show(question)
    assert passed["from_agent"] == "human"
    assert (passed["to_agent"], passed["status"]) == ("master", "open")
    talk.reply(question, "master", status="answered", body="a.py")
    assert talk.show(question)["status"] == "answered"


@pytest.mark.parametrize("swept", [False, True])
def test_an_expired_question_passed_on_is_answered_at_once(tmp_path: Path, swept: bool) -> None:
    project = _project(tmp_path)
    talk = _talk(project)
    question = str(talk.ask("qa", "dev", "which file?")["thread_id"])
    with write_connection(project.state) as conn:
        conn.execute(
            "UPDATE threads SET deadline_at = ? WHERE thread_id = ?", (_LONG_AGO, question)
        )
    if swept:
        assert talk.sweep_overdue() == [question]

    _finish(project)

    assert talk.sweep_overdue() == []
    talk.reply(question, "master", status="answered", body="a.py")
    assert talk.show(question)["status"] == "answered"


def test_unsaved_work_in_a_work_tree_named_after_it_refuses(tmp_path: Path) -> None:
    root = tmp_path / "p"
    root.mkdir()
    project = _project(root)
    project.worktree("dev", "feat/x")
    side = project.worktree("dev-fix", "feat/side")
    (side / "new.txt").write_text("n\n", encoding="utf-8")

    _refused(project, "unsaved work in .*dev-fix: 1 new. It commits and pushes")
    _refused(project, "unsaved work", actor="human", human=True)


def test_a_work_tree_of_an_agent_with_a_longer_name_is_left_to_it(tmp_path: Path) -> None:
    root = tmp_path / "p"
    root.mkdir()
    project = _project(root)
    _agent(project, "dev-2")
    for name, branch in (("dev-2", "feat/a"), ("dev-2-fix", "feat/b"), ("devops", "feat/c")):
        work = project.worktree(name, branch)
        (work / "new.txt").write_text("n\n", encoding="utf-8")

    assert _finish(project)["checked"] == (
        "no folder of its own found, unsaved files were not checked"
    )


def test_the_answer_names_the_folders_it_read(tmp_path: Path) -> None:
    root = tmp_path / "p"
    root.mkdir()
    project = _project(root)
    own = project.worktree("dev", "feat/x")
    side = project.worktree("dev-fix", "feat/y")
    deleted = project.worktree("dev-gone", "feat/z")
    shutil.rmtree(deleted)

    done = _finish(project)

    read = [Path(folder).resolve() for folder in done["checked"].split(", ")]
    assert read == [own.resolve(), side.resolve()]


def test_a_passed_question_does_not_keep_the_finished_eta(tmp_path: Path) -> None:
    project = _project(tmp_path)
    talk = _talk(project)
    question = str(talk.ask("qa", "dev", "which file?")["thread_id"])
    talk.reply(question, "dev", status="working", body="looking", eta_minutes=30)
    with write_connection(project.state) as conn:
        conn.execute("UPDATE threads SET eta_at = ? WHERE thread_id = ?", (_LONG_AGO, question))

    _finish(project)

    passed = talk.show(question)
    assert passed["to_agent"] == "master"
    assert not passed.get("eta_at")
    assert talk.sweep_overdue() == []


def test_a_leftover_folder_of_an_agent_no_longer_registered_is_named(tmp_path: Path) -> None:
    root = tmp_path / "p"
    root.mkdir()
    project = _project(root)
    _agent(project, "dev-2")
    talk = _talk(project)
    talk.ask("master", "dev-2", "look at it", kind="order")
    side = project.worktree("dev-2", "feat/gone")
    (side / "new.txt").write_text("n\n", encoding="utf-8")
    with write_connection(project.state) as conn:
        agents.delete_agent(conn, "dev-2", now=_LONG_AGO)

    _refused(project, "leftover folder of dev-2, no longer registered; save or remove it")
    _refused(
        project,
        "leftover folder of dev-2, no longer registered; save or remove it",
        actor="human",
        human=True,
    )
