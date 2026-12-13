"""``agentplane skill list|show`` and the skill block in ``agentplane join``."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agentplane.cli.join import build_join_prompt
from agentplane.cli.main import main
from agentplane.cli.skill_verbs import SKILL_NAMES


def test_skill_list_prints_one_line_per_skill(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["skill", "list"], env={}, cwd=tmp_path) == 0

    lines = capsys.readouterr().out.splitlines()
    assert [line.split(":", 1)[0] for line in lines] == list(SKILL_NAMES)
    assert all(line.split(": ", 1)[1].startswith("Use") for line in lines)


def test_skill_show_prints_the_whole_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["skill", "show", "start-task"], env={}, cwd=tmp_path) == 0

    out = capsys.readouterr().out
    assert out.startswith("---\nname: start-task\n")
    assert "## Steps" in out


def test_skill_json_is_machine_readable(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--json", "skill", "show", "ask-master"], env={}, cwd=tmp_path) == 0

    payload = json.loads(capsys.readouterr().out)
    assert payload["result"]["name"] == "ask-master"
    assert "## If stuck" in payload["result"]["text"]


def test_unknown_skill_fails_and_lists_the_valid_names(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["skill", "show", "nope"], env={}, cwd=tmp_path) != 0

    err = capsys.readouterr().err
    for name in SKILL_NAMES:
        assert name in err


def test_join_names_all_six_skills_for_a_worker() -> None:
    prompt = build_join_prompt(project_id="demo", role="coding", agent_id="alice")

    assert "agentplane skill show NAME" in prompt
    for name in SKILL_NAMES:
        assert f"- {name}: Use " in prompt


def test_join_shows_no_skill_block_to_the_master() -> None:
    prompt = build_join_prompt(project_id="demo", role="master", agent_id="boss")

    assert "Team skills" not in prompt
    assert "skill show" not in prompt


def test_skill_files_are_not_git_ignored() -> None:
    # hatchling reads .gitignore: an ignored SKILL.md would be left out of the wheel.
    root = Path(__file__).resolve().parents[2]
    ignored = (root / ".gitignore").read_text(encoding="utf-8").splitlines()

    for line in ignored:
        pattern = line.strip()
        assert "SKILL" not in pattern and "skills" not in pattern, pattern
