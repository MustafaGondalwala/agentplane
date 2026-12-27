"""Home says when unfinished work could be lost and nobody can save it."""

from __future__ import annotations

import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from agentplane.services import git_coordination
from agentplane.services.home import home_overview
from agentplane.storage.db import write_connection
from agentplane.storage.repositories import workflow as workflow_repo
from tests.services.test_git_coordination import _NOW, _clock, _Health, _left_work
from tests.services.test_handover import Project, _git
from tests.task_text import FOR_YOU

_GIT_WORDS = ("branch", "commit", "push", "git", "worktree", ".py", "/")


def _home(
    project: Project,
    *,
    up: set[str] | None = None,
    moment: datetime = _NOW,
) -> dict[str, Any]:
    return home_overview(
        [("demo", "Demo", project.state)],
        listener_health_for=lambda _state: _Health(up),
        background_jobs=None,
        clock=_clock(moment),
    )


def _risks(home: dict[str, Any]) -> list[dict[str, Any]]:
    return [item for item in home["attention"] if str(item["id"]).startswith("risk:")]


def test_owner_gone_with_a_master_there_gives_nothing(tmp_path: Path) -> None:
    project = Project(tmp_path)
    _left_work(project)
    assert _risks(_home(project, up={"master"})) == []


def test_owner_gone_and_no_master_gives_one_sentence(tmp_path: Path) -> None:
    project = Project(tmp_path)
    _left_work(project)
    items = _risks(_home(project))
    assert len(items) == 1
    title = str(items[0]["title"])
    assert title.startswith("dev left ")
    assert "You: save that work, or name who should" in title
    lowered = title.lower()
    assert not any(word in lowered for word in _GIT_WORDS)


def test_owner_active_gives_nothing(tmp_path: Path) -> None:
    project = Project(tmp_path)
    _left_work(project)
    assert _risks(_home(project, up={"dev"})) == []


def test_saved_since_gives_nothing(tmp_path: Path) -> None:
    project = Project(tmp_path)
    work = _left_work(project)
    assert _risks(_home(project))
    (work / "left.txt").unlink()
    later = _NOW + timedelta(minutes=10)
    assert _risks(_home(project, moment=later)) == []


def test_unreadable_folder_is_said_as_unknown(tmp_path: Path) -> None:
    project = Project(tmp_path)
    work = _left_work(project)
    git_dir = work / ".git"
    if git_dir.is_dir():
        shutil.rmtree(git_dir)
    elif git_dir.exists():
        git_dir.unlink()
    git_dir.write_text("gitdir: /nowhere\n", encoding="utf-8")
    later = _NOW + timedelta(minutes=10)
    items = _risks(_home(project, moment=later))
    assert len(items) == 1
    assert "could not be checked" in str(items[0]["title"])


def test_work_set_aside_is_named_on_home(tmp_path: Path) -> None:
    project = Project(tmp_path)
    work = project.worktree("dev", "feat/dev")
    (work / ".gitignore").write_text("other\n", encoding="utf-8")
    _git(work, "stash", "push", "-q")
    git_coordination.look(
        project.state, "dev", moment="at hand-in", task_id=project.task(), clock=_clock()
    )

    (item,) = _risks(_home(project))

    assert str(item["title"]).startswith("dev left 1 set-aside change (git stash). You: save")


@pytest.mark.parametrize(
    ("other_work", "said"),
    [
        (False, "The shared project folder holds 1 set-aside change (git stash), perhaps not"),
        (True, "dev left 1 new file, 1 set-aside change (git stash) that may be anyone's. You:"),
    ],
    ids=["stash only", "with a new file"],
)
def test_a_stash_in_the_shared_folder_is_not_called_the_agents(
    tmp_path: Path, other_work: bool, said: str
) -> None:
    project = Project(tmp_path)
    (project.root / ".gitignore").write_text(".agentplane/\n.worktrees/\nx\n", encoding="utf-8")
    _git(project.root, "stash", "push", "-q")
    if other_work:
        (project.root / "left.txt").write_text("keep\n", encoding="utf-8")
    git_coordination.look(
        project.state, "dev", moment="at hand-in", task_id=project.task(), clock=_clock()
    )

    (item,) = _risks(_home(project))

    assert str(item["title"]).startswith(said)


def test_no_git_and_no_remote_give_no_error_and_no_nagging(tmp_path: Path) -> None:
    (tmp_path / "plain").mkdir()
    plain = Project(tmp_path / "plain", git=False)
    home = home_overview(
        [("plain", "Plain", plain.state)],
        listener_health_for=lambda _state: _Health(),
        background_jobs=None,
        clock=_clock(),
    )
    assert home["projects"][0]["readable"] is True
    assert _risks(home) == []

    (tmp_path / "local").mkdir()
    local = Project(tmp_path / "local")
    work = local.worktree("dev", "feat/dev")
    (work / "left.txt").write_text("keep\n", encoding="utf-8")
    git_coordination.look(
        local.state, "dev", moment="at hand-in", task_id=local.task(), clock=_clock()
    )
    items = _risks(_home(local))
    assert len(items) == 1
    assert "commit" not in str(items[0]["title"]).lower()


def test_gone_for_more_than_seven_days_still_shows_on_home(tmp_path: Path) -> None:
    project = Project(tmp_path)
    tid = project.task()
    work = project.worktree("dev", "feat/dev")
    (work / "left.txt").write_text("keep\n", encoding="utf-8")
    git_coordination.look(project.state, "dev", moment="at hand-in", task_id=tid, clock=_clock())
    with write_connection(project.state) as conn:
        workflow_repo.set_task_state(conn, tid, "cancelled", now=_NOW.isoformat())
    later = datetime(2026, 1, 10, 12, 0, tzinfo=UTC)
    items = _risks(_home(project, moment=later))
    assert len(items) == 1
    assert str(items[0]["title"]).startswith("dev left ")


def test_home_does_not_fail_when_a_reading_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = Project(tmp_path)
    _left_work(project)

    def boom(*_args: object, **_kwargs: object) -> list[dict[str, Any]]:
        raise OSError("disk failed")

    monkeypatch.setattr(git_coordination, "unsaved", boom)
    home = _home(project)
    assert home["projects"][0]["readable"] is True
    assert _risks(home) == []


def test_one_folder_without_rights_still_shows_the_other_sentence(tmp_path: Path) -> None:
    project = Project(tmp_path)
    work = _left_work(project)
    other = project.worktree("qa", "feat/qa")
    (other / "left.txt").write_text("keep\n", encoding="utf-8")
    tid = str(project.wf.create_task("qa work", "Keep qa work", for_you=FOR_YOU)["task_id"])
    project.wf.assign_task(tid, "qa", assigned_by="human")
    git_coordination.look(project.state, "qa", moment="at hand-in", task_id=tid, clock=_clock())
    work.chmod(0)
    try:
        items = _risks(_home(project))
    finally:
        work.chmod(0o755)
    titles = [str(item["title"]) for item in items]
    assert any(title.startswith("qa left ") for title in titles)
    assert any("dev left work that could not be checked" in title for title in titles)


def test_waiting_time_counts_from_when_the_work_was_first_reported(tmp_path: Path) -> None:
    project = Project(tmp_path)
    _left_work(project)
    first = _risks(_home(project))
    assert len(first) == 1
    since = str(first[0]["since"])
    later = _NOW + timedelta(minutes=10)
    again = _risks(_home(project, moment=later))
    assert len(again) == 1
    assert str(again[0]["since"]) == since
