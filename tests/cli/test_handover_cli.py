"""``agentplane handover`` from the command line."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agentplane.cli.main import main
from agentplane.cli.project import add_project
from agentplane.services.workflow import WorkflowEngine
from agentplane.storage.db import write_connection


def test_the_command_prints_text_and_json(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "repo"
    (repo / ".agentplane").mkdir(parents=True)
    with write_connection(repo / ".agentplane"):
        pass
    config = tmp_path / "config.toml"
    add_project(repo, project_id="demo", config_path=config)
    tid = WorkflowEngine(repo / ".agentplane").create_task("Add export", "Rows")["task_id"]

    def run(*argv: str) -> tuple[int, str]:
        rc = main([*argv, "--config", str(config)], env={}, cwd=repo)
        out = capsys.readouterr()
        return rc, out.out + out.err

    rc, text = run("handover", "--task", tid)
    assert rc == 0 and f"Handover of {tid}" in text and "Assignee: nobody" in text
    rc, text = run("--json", "handover", "--task", tid)
    assert rc == 0 and json.loads(text[text.index("{") :])["result"]["task"]["task_id"] == tid
    rc, text = run("handover", "--task", "task_missing")
    assert rc != 0 and "unknown task" in text and "Traceback" not in text
