"""``agentplane skill list|show`` and the skill block in ``agentplane join``."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agentplane.cli.join import build_join_prompt
from agentplane.cli.main import main
from agentplane.cli.project import add_project
from agentplane.cli.skill_verbs import SKILL_NAMES
from agentplane.storage.db import write_connection


def test_skill_list_prints_one_line_per_skill(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    assert main(["skill", "list"], env={}, cwd=tmp_path) == 0

    lines = capsys.readouterr().out.splitlines()
    assert [line.split(":", 1)[0] for line in lines] == list(SKILL_NAMES)
    assert all(line.split(": ", 1)[1].startswith("Use") for line in lines)


def test_skill_show_prints_the_whole_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    assert main(["skill", "show", "start-task"], env={}, cwd=tmp_path) == 0

    out = capsys.readouterr().out
    assert out.startswith("---\nname: start-task\n")
    assert "## Steps" in out


def test_skill_json_is_machine_readable(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    assert main(["--json", "skill", "show", "ask-master"], env={}, cwd=tmp_path) == 0

    payload = json.loads(capsys.readouterr().out)
    assert payload["result"]["name"] == "ask-master"
    assert "## If stuck" in payload["result"]["text"]


def test_unknown_skill_fails_and_lists_the_valid_names(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    assert main(["skill", "show", "nope"], env={}, cwd=tmp_path) != 0

    err = capsys.readouterr().err
    for name in SKILL_NAMES:
        assert name in err


def test_join_names_all_six_skills_for_a_worker() -> None:
    prompt = build_join_prompt(project_id="demo", role="coding", agent_id="alice")

    assert "agentplane skill show NAME" in prompt
    for name in SKILL_NAMES:
        assert f"- {name}: Use " in prompt


@pytest.mark.parametrize("role", ["master", "qa", "research", "coding", "worker"])
def test_join_names_all_six_skills_for_every_role(role: str) -> None:
    prompt = build_join_prompt(project_id="demo", role=role, agent_id="alice")

    assert "Team skills" in prompt
    assert "agentplane skill show NAME" in prompt
    for name in SKILL_NAMES:
        assert f"- {name}: Use " in prompt


def _project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    repo = tmp_path / "repo"
    (repo / ".agentplane").mkdir(parents=True)
    with write_connection(repo / ".agentplane"):
        pass
    config = tmp_path / "config.toml"
    add_project(repo, project_id="demo", name="Demo", config_path=config)
    monkeypatch.chdir(repo)
    monkeypatch.delenv("AGENT_PLANE_DIR", raising=False)
    return config


def test_skill_show_in_a_project_is_counted(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _project(tmp_path, monkeypatch)
    repo = tmp_path / "repo"

    assert main(["--config", str(config), "skill", "show", "start-task"], env={}, cwd=repo) == 0
    capsys.readouterr()
    assert main(["--config", str(config), "skill", "list"], env={}, cwd=repo) == 0

    lines = {line.split(":", 1)[0]: line for line in capsys.readouterr().out.splitlines()}
    assert lines["start-task"].endswith("(1)")
    assert lines["ask-master"].endswith("(0)")


def test_unknown_skill_in_a_project_is_not_counted(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _project(tmp_path, monkeypatch)
    repo = tmp_path / "repo"

    assert main(["--config", str(config), "skill", "show", "nope"], env={}, cwd=repo) != 0
    capsys.readouterr()
    assert main(["--config", str(config), "skill", "list"], env={}, cwd=repo) == 0

    assert all(line.endswith("(0)") for line in capsys.readouterr().out.splitlines())


def test_a_failed_count_write_still_prints_the_skill(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = _project(tmp_path, monkeypatch)
    repo = tmp_path / "repo"

    def boom(*_args: object, **_kwargs: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr("agentplane.cli.skill_verbs.skill_counts.record_show", boom)

    assert main(["--config", str(config), "skill", "show", "start-task"], env={}, cwd=repo) == 0
    out = capsys.readouterr().out
    assert out.startswith("---\nname: start-task\n")


def test_skill_files_are_not_git_ignored() -> None:
    # hatchling reads .gitignore: an ignored SKILL.md would be left out of the wheel.
    root = Path(__file__).resolve().parents[2]
    ignored = (root / ".gitignore").read_text(encoding="utf-8").splitlines()

    for line in ignored:
        pattern = line.strip()
        assert "SKILL" not in pattern and "skills" not in pattern, pattern


def test_skill_show_prints_the_try_it_guide(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    assert main(["skill", "show", "try-it"], env={}, cwd=tmp_path) == 0

    assert capsys.readouterr().out.startswith("---\nname: try-it\n")


def test_the_join_text_of_a_master_with_long_names_still_fits() -> None:
    longest = "abcdefghijklmnopqrst"
    prompt = build_join_prompt(project_id=longest, role="master", agent_id=longest)

    assert "- try-it: Use " in prompt
    assert len(prompt) < 5300
