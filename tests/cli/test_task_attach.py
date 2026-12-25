"""``task attach`` adds a file or a link."""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.task_text import FOR_YOU

from agentplane.cli.main import main
from agentplane.services import attachments
from agentplane.services.workflow import WorkflowEngine
from agentplane.storage.db import write_connection


def test_attach_a_file_then_a_link(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    state = tmp_path / ".agentplane"
    state.mkdir()
    with write_connection(state):
        pass
    tid = str(WorkflowEngine(state).create_task("Ship", "One", for_you=FOR_YOU)["task_id"])
    (tmp_path / "notes.md").write_text("hello")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))

    assert main(["--as", "dev-1", "task", "attach", "--id", tid, "--file", "notes.md"]) == 0
    link = ["--link", "https://example.com/d", "--title", "Design"]
    assert main(["--as", "dev-1", "task", "attach", "--id", tid, *link]) == 0
    assert main(["--as", "dev-1", "task", "attach", "--id", tid, "--file", "gone.md"]) != 0
    capsys.readouterr()

    listed = attachments.list_files(state, tid)
    assert [f["name"] for f in listed["files"]] == ["notes.md"]
    assert [entry["by"] for entry in listed["links"]] == ["dev-1"]
