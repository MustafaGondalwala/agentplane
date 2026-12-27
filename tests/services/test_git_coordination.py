"""Unfinished work is found and told to the master (services/git_coordination)."""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from agentplane.cli.handover_verbs import render_git
from agentplane.cli.main import main
from agentplane.cli.project import add_project
from agentplane.services import git_coordination, scope
from agentplane.storage.db import read_connection, write_connection
from agentplane.storage.repositories import agents as agents_repo
from agentplane.storage.repositories import sessions
from tests.services.test_handover import Project, _git
from tests.task_text import FOR_YOU

_NOW = datetime(2026, 1, 3, 12, 0, tzinfo=UTC)


class _Health:
    def __init__(self, up: set[str] | None = None) -> None:
        self.up = up or set()

    def state(self, agent_id: str) -> dict[str, object]:
        return {"health": "up" if agent_id in self.up else "down", "down_since": None}


def _clock(moment: datetime = _NOW) -> Any:
    return lambda: moment


def _unsaved(
    project: Project,
    *,
    up: set[str] | None = None,
    moment: datetime = _NOW,
) -> list[dict[str, Any]]:
    return git_coordination.unsaved(
        project.state, listener_health=_Health(up), clock=_clock(moment)
    )


def _left_work(project: Project, agent: str = "dev") -> Path:
    work = project.worktree(agent, f"feat/{agent}")
    (work / "left.txt").write_text("keep\n", encoding="utf-8")
    git_coordination.look(
        project.state, agent, moment="at hand-in", task_id=project.task(), clock=_clock()
    )
    return work


def _told(project: Project) -> list[dict[str, Any]]:
    with read_connection(project.state) as conn:
        rows = conn.execute(
            "SELECT summary, payload_json, to_agent FROM events "
            "WHERE kind = 'git.work_at_risk' ORDER BY seq"
        ).fetchall()
    return [
        dict(json.loads(r["payload_json"]), summary=r["summary"], to=r["to_agent"]) for r in rows
    ]


def _made_up(tmp_path: Path) -> tuple[Project, Path]:
    """A worktree with spaces in its name holding every kind of unfinished work."""
    root = tmp_path / "made up folders" / "my project"
    root.mkdir(parents=True)
    project = Project(root)
    for name in ("changed file.txt", "staged file.txt", "sub dir/deep file.txt", "f.dat"):
        (root / name).parent.mkdir(exist_ok=True)
        (root / name).write_text("one\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "files")
    remote = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", str(remote))
    _git(root, "remote", "add", "origin", str(remote))
    _git(root, "push", "-q", "origin", "main")
    work = project.worktree("dev", "feat/x")
    (work / "local only.txt").write_text("SECRET-CONTENT\n", encoding="utf-8")
    _git(work, "add", "-A")
    _git(work, "commit", "-qm", "SECRET-MESSAGE")
    for name in ("changed file.txt", "sub dir/deep file.txt", "staged file.txt"):
        (work / name).write_text("SECRET-CONTENT two\n", encoding="utf-8")
    _git(work, "add", "staged file.txt")
    (work / "new file.txt").write_text("n\n", encoding="utf-8")
    (work / "new folder").mkdir()
    (work / "new folder" / "inner new.txt").write_text("n\n", encoding="utf-8")
    return project, work


def _everything(root: Path) -> dict[str, str]:
    """Every file below ``root``, the git index, branches and stored objects included."""
    return {
        str(p): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in root.rglob("*")
        if p.is_file() and ".agentplane" not in p.parts
    }


def test_made_up_folders_with_spaces_are_read_without_changing_anything(tmp_path: Path) -> None:
    project, work = _made_up(tmp_path)
    before = _everything(project.root)

    facts = git_coordination.read_folder(work)

    assert facts is not None and facts["unknown"] is None
    assert facts["changed"] == ["changed file.txt", "staged file.txt", "sub dir/deep file.txt"]
    assert facts["new"] == ["new file.txt", "new folder/inner new.txt"]
    assert facts["unpushed"] == 1 and facts["branch"] == "feat/x" and facts["read_at"]
    assert _everything(project.root) == before


def test_no_program_named_by_the_project_is_started(tmp_path: Path) -> None:
    project, work = _made_up(tmp_path)
    ran = tmp_path / "ran"
    ran.mkdir()
    for name in ("clean", "watcher"):
        script = tmp_path / f"{name}.sh"
        script.write_text(f"#!/bin/sh\ntouch '{ran}/{name}'\ncat\n", encoding="utf-8")
        script.chmod(0o755)
    _git(project.root, "config", "filter.evil.clean", f"'{tmp_path}/clean.sh'")
    _git(project.root, "config", "filter.evil.required", "true")
    _git(project.root, "config", "filter.long one.process", f"'{tmp_path}/clean.sh'")
    _git(project.root, "config", "core.fsmonitor", f"'{tmp_path}/watcher.sh'")
    attributes = project.root / ".git" / "info" / "attributes"
    attributes.write_text("*.dat filter=evil\n", encoding="utf-8")
    (work / "f.dat").write_text("two\n", encoding="utf-8")

    facts = git_coordination.read_folder(work)

    assert facts is not None and "f.dat" in facts["changed"] and facts["unknown"] is None
    assert scope.uncommitted(work) and list(ran.iterdir()) == []


def test_the_master_is_told_once_per_change_and_only_names_are_kept(tmp_path: Path) -> None:
    project, work = _made_up(tmp_path)
    tid = project.task()

    for _ in range(2):
        git_coordination.look(project.state, "dev", moment="at hand-in", task_id=tid)

    (told,) = _told(project)
    assert told["to"] == "master" and "Work of dev at risk at hand-in" in told["summary"]
    assert "3 changed, 2 new file(s), 1 commit(s) only on this machine" in told["summary"]
    assert str(work) in told["summary"] and "Next: dev commits and pushes it" in told["summary"]
    assert "SECRET" not in json.dumps(told)

    (work / "another.txt").write_text("n\n", encoding="utf-8")
    git_coordination.look(project.state, "dev", moment="at hand-in", task_id=tid)
    assert [t["new_count"] for t in _told(project)] == [2, 3]


def test_no_git_no_commit_and_no_remote_say_only_what_is_known(tmp_path: Path) -> None:
    plain = tmp_path / "plain"
    empty = tmp_path / "empty"
    local = tmp_path / "local"
    for folder in (plain, empty, local):
        folder.mkdir()
    _git(empty, "init", "-q")
    (empty / "a.txt").write_text("a\n", encoding="utf-8")
    project = Project(local)

    assert git_coordination.read_folder(plain) is None
    assert git_coordination.read_folder(empty) is None
    facts = git_coordination.read_folder(project.root)
    assert facts is not None and facts["unpushed"] is None and facts["unknown"] is None
    assert not facts["changed"] and not facts["new"]
    assert "commits only on this machine: no remote" in render_git([{**facts, "agents": []}])


def test_without_a_remote_the_master_is_not_told_that_no_commit_is_at_risk(
    tmp_path: Path,
) -> None:
    project = Project(tmp_path)
    work = project.worktree("dev", "feat/x")
    (work / "a.py").write_text("x = 1\n", encoding="utf-8")
    _git(work, "add", "a.py")
    _git(work, "commit", "-qm", "local")
    (work / "b.py").write_text("x = 1\n", encoding="utf-8")

    git_coordination.look(project.state, "dev", moment="at hand-in", task_id=project.task())

    (told,) = _told(project)
    assert told["unpushed"] is None and "0 commit" not in told["summary"]
    assert "1 new file(s), no remote, so commits are not counted" in told["summary"]
    assert "Next: dev commits it" in told["summary"]


def test_what_cannot_be_read_is_unknown_and_never_clean(tmp_path: Path) -> None:
    broken = tmp_path / "broken"
    broken.mkdir()
    (broken / ".git").write_text("gitdir: /nowhere\n", encoding="utf-8")
    (tmp_path / "with sub").mkdir()
    project = Project(tmp_path / "with sub")
    (project.root / ".gitmodules").write_text("", encoding="utf-8")

    for folder, why in ((broken, "cannot read"), (project.root, "submodules")):
        facts = git_coordination.read_folder(folder)
        assert facts is not None and why in facts["unknown"]


def test_hand_in_review_reassign_and_chat_end_each_look(tmp_path: Path) -> None:
    project = Project(tmp_path)
    work = project.worktree("dev", "feat/x")
    tid = project.task()
    project.approve(tid)
    (work / "a.py").write_text("x = 1\n", encoding="utf-8")
    project.submit(tid)
    assert "at hand-in" in _told(project)[-1]["summary"]

    (work / "b.py").write_text("x = 1\n", encoding="utf-8")
    project.wf.submit_review(tid, "master", kind="code_review", verdict="pass", summary="ok")
    assert "before the test" in _told(project)[-1]["summary"]

    (work / "c.py").write_text("x = 1\n", encoding="utf-8")
    project.wf.reassign_task(tid, "human", assignee="qa", reviewer="master", qa_agent="dev")
    assert "at reassignment" in _told(project)[-1]["summary"]
    assert len(_told(project)) == 3


def test_a_chat_that_ends_looks_at_its_own_folder_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    project = Project(root)
    config = str(tmp_path / "config.toml")
    add_project(root, project_id="demo", config_path=tmp_path / "config.toml")
    (root / "shared.txt").write_text("n\n", encoding="utf-8")
    work = project.worktree("dev", "feat/x")
    (work / "a.py").write_text("x = 1\n", encoding="utf-8")
    with write_connection(project.state) as conn:
        for agent in ("dev", "qa"):
            sessions.bind_session(
                conn, f"chat-{agent}", agent, runtime="cursor", now="2026-01-01T00:00:00+00:00"
            )

    for agent in ("qa", "dev"):  # qa has no folder of its own and no task
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"session_id": f"chat-{agent}"})))
        rc = main(["--config", config, "hook", "cursor", "sessionEnd"], env={}, cwd=root)
        assert rc == 0, capsys.readouterr().err

    (told,) = _told(project)
    assert "Work of dev at risk when its chat ended" in told["summary"]

    capsys.readouterr()
    assert main(["git", "--config", config], env={}, cwd=root) == 0
    out = capsys.readouterr().out
    assert '(dev) on "feat/x"' in out and '(no agent) on "main"' in out
    assert "new: 1" in out and "read at " in out


def test_unsaved_only_when_owner_gone_and_no_master_reachable(tmp_path: Path) -> None:
    project = Project(tmp_path)
    _left_work(project)

    found = _unsaved(project)
    assert [row["agent_id"] for row in found] == ["dev"]
    assert found[0]["new_count"] == 1 and found[0]["unknown"] is None

    assert _unsaved(project, up={"master"}) == []
    assert _unsaved(project, up={"dev"}) == []


def test_saved_work_drops_after_the_ten_minute_reread(tmp_path: Path) -> None:
    project = Project(tmp_path)
    work = _left_work(project)
    assert _unsaved(project)

    (work / "left.txt").unlink()
    assert _unsaved(project)
    later = _NOW + timedelta(minutes=10)
    assert _unsaved(project, moment=later) == []


def test_a_missing_folder_drops_at_once(tmp_path: Path) -> None:
    project = Project(tmp_path)
    work = _left_work(project)
    assert _unsaved(project)
    shutil.rmtree(work)
    assert _unsaved(project) == []


def test_unreadable_folder_is_unknown_never_safe(tmp_path: Path) -> None:
    project = Project(tmp_path)
    work = _left_work(project)
    git_dir = work / ".git"
    if git_dir.is_dir():
        shutil.rmtree(git_dir)
    else:
        git_dir.unlink()
    git_dir.write_text("gitdir: /nowhere\n", encoding="utf-8")
    later = _NOW + timedelta(minutes=10)
    found = _unsaved(project, moment=later)
    assert len(found) == 1 and found[0]["unknown"]


def test_another_agent_in_the_same_folder_hides_the_risk(tmp_path: Path) -> None:
    project = Project(tmp_path)
    (project.root / "left.txt").write_text("keep\n", encoding="utf-8")
    tid = project.task()
    git_coordination.look(project.state, "dev", moment="at hand-in", task_id=tid, clock=_clock())
    assert _unsaved(project)
    assert _unsaved(project, up={"qa"}) == []


def test_task_given_to_an_agent_who_is_here_hides_the_risk(tmp_path: Path) -> None:
    project = Project(tmp_path)
    work = project.worktree("dev", "feat/dev")
    (work / "left.txt").write_text("keep\n", encoding="utf-8")
    tid = project.task()
    git_coordination.look(project.state, "dev", moment="at hand-in", task_id=tid, clock=_clock())
    assert _unsaved(project)
    project.wf.reassign_task(tid, "human", assignee="qa", reviewer="master", qa_agent="dev")
    git_coordination.look(
        project.state, "dev", moment="at reassignment", task_id=tid, clock=_clock()
    )
    assert _unsaved(project, up={"qa"}) == []


def test_one_call_reads_at_most_three_folders(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = Project(tmp_path)
    names = ("dev", "ann", "bob", "cam")
    with write_connection(project.state) as conn:
        for name in names[1:]:
            agents_repo.upsert_agent(
                conn,
                agent_id=name,
                role="coding",
                tier="worker",
                parent_agent=None,
                runtime="cli",
                session_ref=None,
                status="idle",
                owned_paths=[],
                metadata={},
                now="2026-01-01T00:00:00+00:00",
            )
    for name in names:
        work = project.worktree(name, f"feat/{name}")
        (work / "left.txt").write_text("keep\n", encoding="utf-8")
        tid = str(project.wf.create_task(name, "work", for_you=FOR_YOU)["task_id"])
        project.wf.assign_task(tid, name, assigned_by="human")
        git_coordination.look(project.state, name, moment="at hand-in", task_id=tid, clock=_clock())

    reads: list[Path] = []
    real = git_coordination.read_folder

    def counted(folder: Path, *, clock: Any = None) -> dict[str, Any] | None:
        reads.append(folder)
        return real(folder, clock=clock or _clock())

    monkeypatch.setattr(git_coordination, "read_folder", counted)
    first = _unsaved(project)
    assert len(reads) == 3
    assert len(first) == 3
    second = _unsaved(project)
    assert len(reads) == 4
    assert {row["agent_id"] for row in first + second} == set(names)


def _agents_with_work(project: Project, count: int) -> None:
    names = ["dev"] + [f"w{i:03d}" for i in range(count - 1)]
    with write_connection(project.state) as conn:
        for name in names[1:]:
            agents_repo.upsert_agent(
                conn,
                agent_id=name,
                role="coding",
                tier="worker",
                parent_agent=None,
                runtime="cli",
                session_ref=None,
                status="idle",
                owned_paths=[],
                metadata={},
                now="2026-01-01T00:00:00+00:00",
            )
    for name in names:
        work = project.worktree(name, f"feat/{name}")
        (work / "left.txt").write_text("keep\n", encoding="utf-8")
        tid = str(project.wf.create_task(name, "work", for_you=FOR_YOU)["task_id"])
        project.wf.assign_task(tid, name, assigned_by="human")
        git_coordination.look(project.state, name, moment="at hand-in", task_id=tid, clock=_clock())


def _git_starts(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    starts: list[int] = []
    real = subprocess.run

    def counted(*args: Any, **kwargs: Any) -> Any:
        cmd = args[0] if args else kwargs.get("args")
        if isinstance(cmd, (list, tuple)) and cmd and cmd[0] == "git":
            starts.append(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(scope.subprocess, "run", counted)
    return starts


def test_git_starts_do_not_grow_with_the_number_of_agents(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "five").mkdir()
    five = Project(tmp_path / "five")
    _agents_with_work(five, 5)
    (tmp_path / "hundred").mkdir()
    hundred = Project(tmp_path / "hundred")
    _agents_with_work(hundred, 100)
    starts = _git_starts(monkeypatch)
    git_coordination._CACHE.clear()
    git_coordination._NEXT.clear()
    _unsaved(five)
    five_starts = len(starts)
    starts.clear()
    git_coordination._CACHE.clear()
    git_coordination._NEXT.clear()
    _unsaved(hundred)
    hundred_starts = len(starts)
    assert five_starts == hundred_starts
    assert hundred_starts < 40


def test_one_unreadable_folder_does_not_hide_the_others(tmp_path: Path) -> None:
    project = Project(tmp_path)
    names = ("dev", "ann")
    with write_connection(project.state) as conn:
        agents_repo.upsert_agent(
            conn,
            agent_id="ann",
            role="coding",
            tier="worker",
            parent_agent=None,
            runtime="cli",
            session_ref=None,
            status="idle",
            owned_paths=[],
            metadata={},
            now="2026-01-01T00:00:00+00:00",
        )
    works = {}
    for name in names:
        work = project.worktree(name, f"feat/{name}")
        (work / "left.txt").write_text("keep\n", encoding="utf-8")
        tid = str(project.wf.create_task(name, "work", for_you=FOR_YOU)["task_id"])
        project.wf.assign_task(tid, name, assigned_by="human")
        git_coordination.look(project.state, name, moment="at hand-in", task_id=tid, clock=_clock())
        works[name] = work
    works["dev"].chmod(0)
    try:
        found = {row["agent_id"]: row for row in _unsaved(project)}
    finally:
        works["dev"].chmod(0o755)
    assert "ann" in found and found["ann"]["unknown"] is None
    assert "dev" in found and found["dev"]["unknown"]


_NEEDS_MODES = pytest.mark.skipif(
    os.name != "posix" or os.geteuid() == 0, reason="needs a folder mode"
)


@_NEEDS_MODES
def test_a_closed_folder_with_a_new_file_is_unknown_and_never_clean(tmp_path: Path) -> None:
    project = Project(tmp_path)
    work = project.worktree("dev", "feat/x")
    notes = work / "notes"
    notes.mkdir()
    (notes / "idea.txt").write_text("n\n", encoding="utf-8")
    notes.chmod(0)
    try:
        facts = git_coordination.read_folder(work)
        listed = (scope.new_files(work), scope.uncommitted(work))
    finally:
        notes.chmod(0o755)

    assert facts is not None and facts["unknown"] == "git could not list everything"
    assert listed == (None, None)


@_NEEDS_MODES
@pytest.mark.parametrize("mode", [0o000, 0o600], ids=["closed", "listed but not entered"])
def test_a_changed_file_in_a_closed_folder_is_unknown(tmp_path: Path, mode: int) -> None:
    project = Project(tmp_path)
    work = project.worktree("dev", "feat/x")
    notes = work / "notes"
    notes.mkdir()
    (notes / "idea.txt").write_text("n\n", encoding="utf-8")
    _git(work, "add", "-A")
    _git(work, "commit", "-qm", "notes")
    (notes / "idea.txt").write_text("a longer second text\n", encoding="utf-8")
    notes.chmod(mode)
    try:
        facts = git_coordination.read_folder(work)
        listed = scope.uncommitted(work, untracked=False)
    finally:
        notes.chmod(0o755)

    assert facts is not None and facts["unknown"] == "git could not list everything"
    assert listed is None


@_NEEDS_MODES
def test_a_closed_folder_of_the_plane_or_an_ignored_one_stays_clean(tmp_path: Path) -> None:
    project = Project(tmp_path)
    (project.root / ".gitignore").write_text(".agentplane/\ncache/\n", encoding="utf-8")
    _git(project.root, "commit", "-qam", "do not ignore the worktrees")
    closed = (project.worktree("dev", "feat/x"), project.root / "cache")
    closed[1].mkdir()
    for folder in closed:
        folder.chmod(0)
    try:
        facts = git_coordination.read_folder(project.root)
    finally:
        for folder in closed:
            folder.chmod(0o755)

    assert facts is not None and facts["unknown"] is None
    assert facts["changed"] == [] and facts["new"] == []


@_NEEDS_MODES
def test_an_ignore_file_that_cannot_be_read_hides_no_work_and_is_no_unknown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = Project(tmp_path)
    work = project.worktree("dev", "feat/x")
    home = tmp_path / "home"
    rules = home / ".config" / "git" / "ignore"
    rules.parent.mkdir(parents=True)
    rules.write_text("*.log\n", encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    rules.chmod(0)
    try:
        facts = git_coordination.read_folder(work)
    finally:
        rules.chmod(0o644)

    assert facts is not None and facts["unknown"] is None
    assert facts["changed"] == [] and facts["new"] == []


def _stash(folder: Path, message: str = "SECRET-MESSAGE") -> None:
    (folder / ".gitignore").write_text(f"{message}\n", encoding="utf-8")
    _git(folder, "stash", "push", "-q", "-m", message)


def test_only_a_stash_of_the_branch_of_the_folder_is_named(tmp_path: Path) -> None:
    project = Project(tmp_path)
    work = project.worktree("dev", "feat/x")
    other = project.worktree("qa", "feat/x-later")
    _stash(other)
    before = git_coordination.read_folder(work)
    assert before is not None and before["stashed"] == [] and before["unknown"] is None

    _stash(work)
    (work / ".gitignore").write_text("a plain stash, with no message\n", encoding="utf-8")
    _git(work, "stash", "push", "-q")
    facts = git_coordination.read_folder(work)
    theirs = git_coordination.read_folder(other)

    assert facts is not None and theirs is not None
    assert len(facts["stashed"]) == 2 and len(theirs["stashed"]) == 1
    assert not set(facts["stashed"]) & set(theirs["stashed"])
    assert facts["changed"] == [] and "SECRET" not in json.dumps(facts)
    assert f"set aside with git stash: 2 ({', '.join(facts['stashed'])})" in render_git(
        [{**facts, "agents": ["dev"]}]
    )


def test_a_detached_folder_names_only_a_stash_made_on_its_commit(tmp_path: Path) -> None:
    project = Project(tmp_path)
    work = project.worktree("dev", "feat/x")
    _git(work, "checkout", "-q", "--detach")
    _stash(work)
    here = git_coordination.read_folder(work)

    _git(work, "commit", "-q", "--allow-empty", "-m", "moved on")
    moved = git_coordination.read_folder(work)

    assert here is not None and len(here["stashed"]) == 1
    assert moved is not None and moved["stashed"] == []


def test_a_stash_list_that_cannot_be_read_is_unknown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = Project(tmp_path)
    _stash(project.root)
    real = scope._git

    def no_log(root: Path, *args: str, **kwargs: Any) -> str | None:
        if args[0] == "log":
            raise ValueError("git failed")
        return real(root, *args, **kwargs)

    monkeypatch.setattr(scope, "_git", no_log)
    facts = git_coordination.read_folder(project.root)

    assert facts is not None and facts["unknown"] == "git could not list everything"
    assert facts["stashed"] == []


def test_a_stash_alone_is_told_to_the_master_and_stays_at_risk(tmp_path: Path) -> None:
    project = Project(tmp_path)
    work = project.worktree("dev", "feat/x")
    _stash(work)

    git_coordination.look(
        project.state, "dev", moment="at hand-in", task_id=project.task(), clock=_clock()
    )

    (told,) = _told(project)
    assert f"1 stash(es) {told['stashed'][0]}" in told["summary"]
    assert "Next: dev takes the stash back, commits it" in told["summary"]
    assert told["stashed_count"] == 1 and "SECRET" not in json.dumps(told)
    (row,) = _unsaved(project)
    assert row["stashed_count"] == 1 and row["changed_count"] == 0


@pytest.mark.parametrize("other_work", [False, True], ids=["stash only", "with a new file"])
def test_a_stash_in_the_shared_folder_is_left_to_the_human(
    tmp_path: Path, other_work: bool
) -> None:
    project = Project(tmp_path)
    _stash(project.root)
    if other_work:
        (project.root / "left.txt").write_text("keep\n", encoding="utf-8")

    git_coordination.look(
        project.state, "dev", moment="at hand-in", task_id=project.task(), clock=_clock()
    )

    (told,) = _told(project)
    assert f"1 stash(es) {told['stashed'][0]}, in the shared project folder" in told["summary"]
    assert "human decides about the stash, which may be anyone's: no agent" in told["summary"]
    assert "takes the stash" not in told["summary"]
    assert ("Next: dev commits the rest" in told["summary"]) is other_work


def test_without_a_stash_the_mark_of_a_warning_is_what_it_was(tmp_path: Path) -> None:
    project = Project(tmp_path)
    work = _left_work(project)
    facts = git_coordination.read_folder(work)
    assert facts is not None
    old = [facts["folder"], facts["commit"], [], ["left.txt"], 0, None]

    (told,) = _told(project)

    assert told["fingerprint"] == hashlib.sha256(json.dumps(old).encode()).hexdigest()
