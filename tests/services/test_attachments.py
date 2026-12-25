"""Files and links in a task's own folder."""

from __future__ import annotations

from pathlib import Path

import pytest

from agentplane.services import attachments
from agentplane.services.workflow import WorkflowEngine
from tests.services.test_workflow_service import Clock, _setup
from tests.task_text import FOR_YOU


@pytest.fixture
def task(tmp_path: Path) -> tuple[Path, str]:
    _setup(tmp_path)
    wf = WorkflowEngine(tmp_path, clock=Clock())
    return tmp_path, str(wf.create_task("Task", "Desc", for_you=FOR_YOU)["task_id"])


def test_a_file_and_a_link_are_listed_and_read(task: tuple[Path, str]) -> None:
    state, tid = task
    attachments.attach_file(state, tid, "notes.md", b"hello")
    link = attachments.attach_link(
        state, tid, "https://example.com/d", "Design", by="dev-1", snapshot=("d.txt", b"then")
    )

    listed = attachments.list_files(state, tid)

    assert [f["name"] for f in listed["files"]] == sorted([link["snapshot"], "notes.md"])
    assert listed["links"] == [link]
    assert attachments.read_file(state, tid, "notes.md")["text"] == "hello"


def test_nothing_is_overwritten_and_nothing_outside_is_read(task: tuple[Path, str]) -> None:
    state, tid = task
    attachments.attach_file(state, tid, "notes.md", b"first")
    with pytest.raises(ValueError, match="already there"):
        attachments.attach_file(state, tid, "notes.md", b"second")

    secret = state / "outside.txt"
    secret.write_text("private")
    (state / "artifacts" / tid / "way-out.txt").symlink_to(secret)

    assert [f["name"] for f in attachments.list_files(state, tid)["files"]] == ["notes.md"]
    for name in ("way-out.txt", "../outside.txt", "links.jsonl"):
        with pytest.raises(KeyError):
            attachments.read_file(state, tid, name)


def test_an_unknown_task_has_no_folder(task: tuple[Path, str]) -> None:
    state, _tid = task
    with pytest.raises(KeyError):
        attachments.list_files(state, "../..")


def test_task_show_names_the_folder_inside_the_project(task: tuple[Path, str]) -> None:
    state, tid = task
    shown = WorkflowEngine(state, clock=Clock()).get_task(tid)["artifacts_dir"]
    assert shown == f"{state.name}/artifacts/{tid}"
