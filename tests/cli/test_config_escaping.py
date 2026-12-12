"""A project name with control characters does not break the user config."""

from __future__ import annotations

from pathlib import Path

from agentplane.cli.project import add_project, get_project


def test_control_characters_in_a_project_name_round_trip(tmp_path: Path) -> None:
    cfg = tmp_path / "config.toml"
    repo = tmp_path / "repo"
    repo.mkdir()
    name = 'two\nlines\t"quoted" \\ \x01\x7f'

    add_project(repo, project_id="demo", name=name, config_path=cfg)

    assert get_project("demo", cfg).name == name
