"""``task merge`` prints merged, or every refusal."""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.services.test_merge import NOW, Project, install_gh

from agentplane.cli import next_step
from agentplane.cli.main import main
from agentplane.storage.db import read_connection, write_connection
from agentplane.storage.repositories import settings


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Project:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    install_gh(tmp_path, monkeypatch)
    return Project(tmp_path)


def _merge(project: Project, task_id: str, who: str) -> int:
    config = str(project.root.parent / "config.toml")
    argv = ["--config", config, "--as", who, "task", "merge", "--id", task_id]
    return main(argv, env={}, cwd=project.root)


def test_the_command_prints_merged_or_every_refusal(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    task_id, _head = project.finish()
    assert _merge(project, task_id, "worker") != 0
    assert "only the human or the master" in capsys.readouterr().err
    assert _merge(project, task_id, "boss") == 0
    assert "merged" in capsys.readouterr().out


def test_the_next_line_tells_the_master_to_merge_when_allowed(project: Project) -> None:
    task_id, _head = project.finish()
    with read_connection(project.state) as conn:
        [(who, what)] = next_step._task_lines(conn, task_id, "boss")
    assert who == "boss"
    assert f"task merge --id {task_id}" in what

    with write_connection(project.state) as conn:
        settings.set_setting(conn, "master.permission", "approve", now=NOW)
    with read_connection(project.state) as conn:
        [(_who, again)] = next_step._task_lines(conn, task_id, "boss")
    assert "task merge" not in again
    assert "merge pull request" in again
