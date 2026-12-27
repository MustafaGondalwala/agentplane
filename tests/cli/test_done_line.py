"""A done task says where its work is and how the human merges it (tkt 1.0.1 item 1)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.task_text import FOR_YOU

from agentplane.cli import next_step
from agentplane.services import bus
from agentplane.services.workflow import WorkflowEngine
from agentplane.storage.db import read_connection, write_connection
from agentplane.storage.repositories import pulls as pulls_repo
from agentplane.storage.repositories import workflow as workflow_repo

_TASK = "task_abc123"
_SHA = "0123456789abcdef0123456789abcdef01234567"
_NOW = "2026-12-14T10:00:00+00:00"


def _handed_in(state: Path, **payload: Any) -> None:
    with write_connection(state) as conn:
        bus.publish(
            conn,
            channel="review",
            from_agent="worker-1",
            to_agent="all",
            kind="task.ready_for_review",
            summary="done",
            now=_NOW,
            task_id=_TASK,
            payload=payload,
        )


def _link(state: Path, number: int, pr_state: str) -> None:
    with write_connection(state) as conn:
        pulls_repo.upsert_pull(
            conn,
            task_id=_TASK,
            number=number,
            title="Greet",
            head_sha=_SHA,
            state=pr_state,
            ci_status="pass",
            linked_by="worker-1",
            now=_NOW,
        )


def _note(state: Path) -> str:
    with read_connection(state) as conn:
        return next_step._merge_note(conn, _TASK)


def test_the_branch_commit_and_merge_command_are_named(tmp_path: Path) -> None:
    _handed_in(tmp_path, branch="feat/greet", commit=_SHA)

    note = _note(tmp_path)

    assert f'branch "feat/greet", commit {_SHA}' in note
    assert f"`git merge {_SHA}`" in note
    assert "agentplane merges nothing" in note


def test_the_last_hand_in_counts_and_an_odd_branch_stays_quoted(tmp_path: Path) -> None:
    _handed_in(tmp_path, branch="old", commit="a" * 40)
    _handed_in(tmp_path, branch="x`rm -rf y`", commit=_SHA)

    note = _note(tmp_path)

    assert 'branch "xrm -rf y"' in note
    assert note.count("`") == 2


def test_a_commit_without_a_branch(tmp_path: Path) -> None:
    _handed_in(tmp_path, branch=None, commit=_SHA)

    assert f"on no branch, commit {_SHA}" in _note(tmp_path)


@pytest.mark.parametrize("commit", [None, "", "HEAD; rm -rf y"])
def test_without_a_recorded_commit_no_command_is_made(tmp_path: Path, commit: str | None) -> None:
    _handed_in(tmp_path, branch="feat/greet", commit=commit)

    note = _note(tmp_path)

    assert "No commit was recorded" in note
    assert "git merge" not in note


def test_a_linked_pull_request_is_named_instead(tmp_path: Path) -> None:
    _handed_in(tmp_path, branch="feat/greet", commit="a" * 40)
    _link(tmp_path, 7, "ready")
    _link(tmp_path, 8, "closed")

    note = _note(tmp_path)

    assert f"merge pull request #7 (commit {_SHA}) if it is not in." in note
    assert "#8" not in note
    assert "git merge" not in note


def test_a_reported_merge_alone_is_not_confirmed(tmp_path: Path) -> None:
    _link(tmp_path, 7, "merged")

    assert _note(tmp_path) == (
        "Pull request #7 is recorded as merged, but the board cannot confirm that its "
        "approved work is in main: this folder has no git to look in."
    )


def test_the_next_line_of_a_done_task_carries_the_note(tmp_path: Path) -> None:
    task_id = str(
        WorkflowEngine(tmp_path).create_task("Add a greeting", "greet", for_you=FOR_YOU)["task_id"]
    )
    with write_connection(tmp_path) as conn:
        workflow_repo.set_task_state(conn, task_id, "done", now=_NOW)

    with read_connection(tmp_path) as conn:
        [(who, what)] = next_step._task_lines(conn, task_id, "master-1")

    assert who == "master-1"
    assert what.startswith(f"{task_id} is done. Tell the human what changed. No commit was")
