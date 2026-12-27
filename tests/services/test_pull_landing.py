"""Whether approved work is in main, read from a scratch repository and a bare remote."""

from __future__ import annotations

import json
import shlex
import subprocess
from pathlib import Path
from typing import Any

import pytest

from agentplane.cli import next_step
from agentplane.domain.pulls import IN_MAIN, NOT_IN_MAIN, UNKNOWN
from agentplane.services import bus
from agentplane.services.pulls import landing_of
from agentplane.services.workflow import WorkflowEngine
from agentplane.storage.db import read_connection, write_connection
from agentplane.storage.repositories import pulls as pulls_repo
from agentplane.storage.repositories import settings
from agentplane.storage.repositories import workflow as repo
from tests.task_text import FOR_YOU

NOW = "2026-12-06T10:00:00+00:00"


def _git(root: Path, *args: str) -> str:
    identity = ["-c", "user.name=t", "-c", "user.email=t@t.local", "-c", "commit.gpgsign=false"]
    command = ["git", "-C", str(root), *identity, *args]
    done = subprocess.run(command, check=True, capture_output=True, text=True)  # noqa: S603
    return done.stdout.strip()


def _commit(root: Path, name: str, text: str) -> str:
    (root / name).write_text(text, encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", f"change {name}")
    return _git(root, "rev-parse", "HEAD")


class _Project:
    """A checkout, its origin, and a second clone that stands for the host."""

    def __init__(self, base: Path) -> None:
        self.remote = base / "origin.git"
        self.root = base / "work"
        self.host = base / "host"
        _git(base, "init", "-q", "--bare", "-b", "main", str(self.remote))
        _git(base, "clone", "-q", str(self.remote), str(self.root))
        _git(self.root, "checkout", "-q", "-b", "main")
        (self.root / ".gitignore").write_text(".agentplane/\n", encoding="utf-8")
        self.start = _commit(self.root, "a.txt", "one\n")
        _git(self.root, "push", "-q", "-u", "origin", "main")
        _git(base, "clone", "-q", str(self.remote), str(self.host))
        self.state = self.root / ".agentplane"
        self.task = _task(self.state)

    def branch(self, name: str, file: str = "a.txt", text: str = "two\n") -> str:
        """Commit on a new branch of main and push it; the checkout returns to main."""
        _git(self.root, "checkout", "-q", "-B", name, self.start)
        head = _commit(self.root, file, text)
        _git(self.root, "push", "-q", "-f", "origin", name)
        _git(self.root, "checkout", "-q", "main")
        return head

    def merge_on_host(self, branch: str, *, squash: bool = False) -> None:
        _git(self.host, "fetch", "-q", "origin")
        _git(self.host, "pull", "-q", "origin", "main")
        if squash:
            _git(self.host, "merge", "-q", "--squash", f"origin/{branch}")
            _git(self.host, "commit", "-q", "-m", "squashed")
        else:
            _git(self.host, "merge", "-q", "--no-ff", "-m", "merged", f"origin/{branch}")
        self.publish()

    def publish(self) -> None:
        """Push what the host has and let the checkout fetch it, as a person would."""
        _git(self.host, "push", "-q", "origin", "main")
        _git(self.root, "fetch", "-q", "origin")


def _task(state: Path) -> str:
    created = WorkflowEngine(state).create_task("Greet", "greet", for_you=FOR_YOU)
    return str(created["task_id"])


def _link(state: Path, task: str, number: int, head: str, pr_state: str = "ready") -> None:
    with write_connection(state) as conn:
        pulls_repo.upsert_pull(
            conn,
            task_id=task,
            number=number,
            title="Greet",
            head_sha=head,
            state=pr_state,
            ci_status="pass",
            linked_by="worker",
            now=NOW,
        )


def _approved(state: Path, task: str, gate_type: str, payload: dict[str, Any]) -> None:
    with write_connection(state) as conn:
        repo.insert_gate(
            conn,
            gate_id=f"gate_{gate_type}",
            task_id=task,
            gate_type=gate_type,
            requested_by="worker",
            payload_json=json.dumps(payload),
            now=NOW,
        )
        conn.execute(
            "UPDATE gates SET status = 'approved' WHERE gate_id = ?", (f"gate_{gate_type}",)
        )


def _seen(state: Path, task: str) -> list[tuple[int | None, str, str]]:
    with read_connection(state) as conn:
        return [(item.number, item.state, item.why) for item in landing_of(conn, task)]


def _note(state: Path, task: str) -> str:
    with read_connection(state) as conn:
        return next_step._merge_note(conn, task)


def _done_line(state: Path, task: str) -> str:
    with write_connection(state) as conn:
        settings.set_setting(conn, "master.permission", "approve_and_merge", now=NOW)
        repo.set_task_state(conn, task, "done", now=NOW)
    with read_connection(state) as conn:
        [(_who, what)] = next_step._task_lines(conn, task, "boss")
    return what


def test_a_merge_nobody_recorded_is_seen(tmp_path: Path) -> None:
    project = _Project(tmp_path)
    head = project.branch("feat")
    _link(project.state, project.task, 7, head)
    _approved(project.state, project.task, "final_go_ahead", {"heads": {"7": head}})

    assert _seen(project.state, project.task) == [(7, NOT_IN_MAIN, "")]
    assert f"merge pull request #7 (commit {head})." in _note(project.state, project.task)
    assert "task merge --id" in _done_line(project.state, project.task)

    # Merged, and the run that would have recorded it never got there.
    project.merge_on_host("feat")

    assert _seen(project.state, project.task) == [(7, IN_MAIN, "origin/main as last fetched")]
    assert _note(project.state, project.task) == (
        "Its work is in origin/main as last fetched: there is nothing to merge."
    )
    assert "task merge" not in _done_line(project.state, project.task)
    with read_connection(project.state) as conn:
        assert [row["state"] for row in pulls_repo.list_for_task(conn, project.task)] == ["ready"]


def test_two_pull_requests_with_one_in_are_not_called_merged(tmp_path: Path) -> None:
    project = _Project(tmp_path)
    first, second = project.branch("one", "b.txt"), project.branch("two", "c.txt")
    _link(project.state, project.task, 7, first)
    _link(project.state, project.task, 8, second)
    project.merge_on_host("one")

    note = _note(project.state, project.task)

    assert f"merge pull request #8 (commit {second})." in note
    assert "#7" not in note
    assert "nothing to merge" not in note


def test_a_head_that_changed_after_approval_cannot_be_told(tmp_path: Path) -> None:
    project = _Project(tmp_path)
    approved = project.branch("feat", text="approved\n")
    later = project.branch("feat", text="rewritten\n")
    _link(project.state, project.task, 7, later, "merged")
    _approved(project.state, project.task, "final_go_ahead", {"heads": {"7": approved}})
    project.merge_on_host("feat")

    [(_number, state, why)] = _seen(project.state, project.task)

    assert state == UNKNOWN
    assert why == f"the main branch holds commit {later}, not the approved commit"
    note = _note(project.state, project.task)
    assert "recorded as merged, but the board cannot confirm" in note
    assert "merge pull request" not in note


def test_a_squash_is_seen_until_main_changes_the_same_lines(tmp_path: Path) -> None:
    project = _Project(tmp_path)
    head = project.branch("feat")
    _link(project.state, project.task, 7, head)
    project.merge_on_host("feat", squash=True)

    assert _seen(project.state, project.task) == [(7, IN_MAIN, "origin/main as last fetched")]

    _commit(project.host, "a.txt", "three\n")
    project.publish()

    [(_number, state, why)] = _seen(project.state, project.task)
    assert state == NOT_IN_MAIN
    assert why.startswith("merging it into origin/main now conflicts")
    assert "squash" in _note(project.state, project.task)

    _link(project.state, project.task, 7, head, "merged")
    assert _seen(project.state, project.task)[0][1] == UNKNOWN


@pytest.mark.parametrize(
    ("attributes", "settings_of_git", "branch_text"),
    [
        ("a.txt merge=mine\n", ["merge.mine.driver"], "two\n"),
        ("", ["merge.mine.driver", "merge.default"], "two\n"),
        # No program at all: a rule of git's own that drops what the branch removed.
        ("a.txt merge=union\n", [], ""),
    ],
    ids=["a program for one file", "a program for every file", "keep both sides"],
)
def test_merge_settings_of_the_project_are_not_followed(
    tmp_path: Path, attributes: str, settings_of_git: list[str], branch_text: str
) -> None:
    project = _Project(tmp_path)
    head = project.branch("feat", text=branch_text)
    _commit(project.host, "a.txt", "three\n")
    project.publish()
    _link(project.state, project.task, 7, head)
    ran = tmp_path / "ran"
    values = {"merge.mine.driver": f"touch {shlex.quote(ran.as_posix())}", "merge.default": "mine"}
    for name in settings_of_git:
        _git(project.root, "config", name, values[name])
    (project.root / ".gitattributes").write_text(attributes, encoding="utf-8")
    before = _git(project.root, "count-objects", "-v")

    assert _seen(project.state, project.task)[0][1] == NOT_IN_MAIN
    assert not ran.exists()
    # The trial merge leaves nothing in the project's git store either.
    assert _git(project.root, "count-objects", "-v") == before


def test_a_commit_this_computer_does_not_have(tmp_path: Path) -> None:
    project = _Project(tmp_path)
    _link(project.state, project.task, 7, "f" * 40)

    assert _seen(project.state, project.task) == [
        (7, UNKNOWN, f"this computer does not have commit {'f' * 40}")
    ]
    note = _note(project.state, project.task)
    assert "cannot tell whether pull request #7 is in main" in note
    assert "if it is not in." in note


def test_a_reported_merge_that_is_not_here_is_not_confirmed(tmp_path: Path) -> None:
    project = _Project(tmp_path)
    _link(project.state, project.task, 7, project.branch("feat"), "merged")

    assert _seen(project.state, project.task) == [
        (7, UNKNOWN, "no main branch here holds the approved commit")
    ]


def test_without_a_main_branch_it_cannot_be_told(tmp_path: Path) -> None:
    root = tmp_path / "alone"
    _git(tmp_path, "init", "-q", "-b", "trunk", str(root))
    head = _commit(root, "a.txt", "one\n")
    task = _task(root / ".agentplane")
    _link(root / ".agentplane", task, 7, head)

    assert _seen(root / ".agentplane", task) == [(7, UNKNOWN, "no main branch was found here")]


def test_without_git_it_cannot_be_told(tmp_path: Path) -> None:
    state = tmp_path / "plain" / ".agentplane"
    task = _task(state)
    _link(state, task, 7, "a" * 40)

    assert _seen(state, task) == [(7, UNKNOWN, "this folder has no git to look in")]


def test_part_of_the_history_is_not_enough_to_say_no(tmp_path: Path) -> None:
    project = _Project(tmp_path)
    _commit(project.host, "b.txt", "more\n")
    _git(project.host, "push", "-q", "origin", "main")
    head = project.branch("feat", "c.txt")
    shallow = tmp_path / "shallow"
    _git(tmp_path, "clone", "-q", "--depth", "1", "--no-single-branch",
         project.remote.as_uri(), str(shallow))  # fmt: skip
    task = _task(shallow / ".agentplane")
    _link(shallow / ".agentplane", task, 7, head)

    assert _seen(shallow / ".agentplane", task) == [
        (7, UNKNOWN, "this copy holds only part of the history")
    ]


def _handed_in(state: Path, task: str, commit: str, files: list[str]) -> None:
    with write_connection(state) as conn:
        bus.publish(
            conn,
            channel="review",
            from_agent="worker",
            to_agent="all",
            kind="task.ready_for_review",
            summary="done",
            now=NOW,
            task_id=task,
            payload={"branch": "feat", "commit": commit, "changed_files": files},
        )


def _started(project: _Project) -> None:
    """Gate 1 was approved while the checkout was at the first commit."""
    checkouts = {str(project.root): {"head": project.start, "files": {}}}
    _approved(project.state, project.task, "plan_approval", {"baseline": {"checkouts": checkouts}})


def test_work_without_a_pull_request_is_looked_for_too(tmp_path: Path) -> None:
    project = _Project(tmp_path)
    _started(project)
    head = project.branch("feat")
    _handed_in(project.state, project.task, head, ["a.txt"])

    note = _note(project.state, project.task)

    assert f"`git merge {head}`. The main branch on this computer does not hold it." in note

    project.merge_on_host("feat")

    assert _note(project.state, project.task) == (
        f"Its work, commit {head}, is in origin/main as last fetched: there is nothing to merge."
    )


def test_a_hand_in_with_nothing_committed_is_not_called_merged(tmp_path: Path) -> None:
    project = _Project(tmp_path)
    _started(project)
    _handed_in(project.state, project.task, project.start, ["a.txt"])

    assert _seen(project.state, project.task) == [
        (None, UNKNOWN, "the commit handed in was there before the work started")
    ]
    assert "cannot tell whether that is done already" in _note(project.state, project.task)


def test_a_newer_commit_without_the_files_is_not_the_work(tmp_path: Path) -> None:
    project = _Project(tmp_path)
    _started(project)
    other = _commit(project.host, "b.txt", "somebody else\n")
    project.publish()
    _handed_in(project.state, project.task, other, ["a.txt"])

    assert _seen(project.state, project.task) == [
        (None, UNKNOWN, "the commit handed in does not hold every file handed in")
    ]


def test_without_a_recorded_start_a_hand_in_cannot_be_confirmed(tmp_path: Path) -> None:
    project = _Project(tmp_path)
    _handed_in(project.state, project.task, project.start, ["a.txt"])

    assert _seen(project.state, project.task) == [
        (None, UNKNOWN, "the board did not record where the work started")
    ]
