"""``task master-approve`` and the lines that point the master to it."""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.services.test_master_gate import NOW, Project

from agentplane.cli import next_step
from agentplane.cli.main import main
from agentplane.storage.db import read_connection, write_connection
from agentplane.storage.repositories import settings


@pytest.fixture
def project(tmp_path: Path) -> Project:
    return Project(tmp_path)


def _approve(project: Project, task_id: str, who: str) -> int:
    config = str(project.root.parent / "config.toml")
    argv = ["--config", config, "--as", who, "task", "master-approve", "--id", task_id]
    return main(argv, env={}, cwd=project.root)


def test_the_command_approves_or_names_every_refusal(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    big = project.plan(["pyproject.toml"])
    assert _approve(project, big, "boss") != 0
    assert "pyproject.toml is a dependency" in capsys.readouterr().err

    small = project.plan(["src/app/new.py"])
    assert _approve(project, small, "worker") != 0
    assert "worker is not the master" in capsys.readouterr().err
    assert _approve(project, small, "boss") == 0
    assert project.gates(small)[0]["decided_by"] == "boss"


def test_the_next_lines_offer_it_only_with_the_permission_on(project: Project) -> None:
    task_id = project.plan(["src/app/new.py"])
    with read_connection(project.state) as conn:
        offered = next_step._gate_step(conn, task_id, "boss", 1)
    assert f"task master-approve --id {task_id}" in offered

    with write_connection(project.state) as conn:
        settings.set_setting(conn, "master.permission", "off", now=NOW)
    with read_connection(project.state) as conn:
        assert next_step._gate_step(conn, task_id, "boss", 1).endswith("You cannot approve it.")
