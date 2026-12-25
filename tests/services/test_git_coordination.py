"""Unfinished work is found and told to the master (services/git_coordination)."""

from __future__ import annotations

import hashlib
import io
import json
import sys
from pathlib import Path
from typing import Any

import pytest

from agentplane.cli.handover_verbs import render_git
from agentplane.cli.main import main
from agentplane.cli.project import add_project
from agentplane.services import git_coordination, scope
from agentplane.storage.db import read_connection, write_connection
from agentplane.storage.repositories import sessions
from tests.services.test_handover import Project, _git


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
