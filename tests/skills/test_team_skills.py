"""The seven team skills: files, headings, length, and every command they teach."""

from __future__ import annotations

import json
import re
import shlex
from importlib import resources

import pytest

from agentplane.cli.main import build_parser
from agentplane.cli.skill_verbs import SKILL_NAMES, skill_lines, skill_text
from agentplane.domain.knowledge import validate_report

HEADINGS = ["## When to use", "## Steps", "## Never do", "## Proof it is done", "## If stuck"]
MAX_LINES = 70  # one short page
PLACEHOLDER = re.compile(r"<[^>]+>")


def _steps_commands(text: str) -> list[str]:
    """Every line inside a fenced block under ``## Steps``."""
    section = text.split("## Steps", 1)[1].split("## Never do", 1)[0]
    commands: list[str] = []
    fenced = False
    for line in section.splitlines():
        if line.startswith("```"):
            fenced = not fenced
        elif fenced and line.strip():
            commands.append(line.strip())
    return commands


@pytest.mark.parametrize("name", SKILL_NAMES)
def test_skill_file_is_in_the_package(name: str) -> None:
    path = resources.files("agentplane.skills") / name / "SKILL.md"

    assert path.is_file()


@pytest.mark.parametrize("name", SKILL_NAMES)
def test_skill_has_header_and_five_headings_in_order(name: str) -> None:
    text = skill_text(name)
    lines = text.splitlines()

    assert lines[0] == "---"
    assert f"name: {name}" in lines[1:4]
    assert any(line.startswith("description: ") and len(line) > 14 for line in lines[1:4])
    found = [line for line in lines if line in HEADINGS]
    assert found == HEADINGS


@pytest.mark.parametrize("name", SKILL_NAMES)
def test_skill_fits_one_page(name: str) -> None:
    assert len(skill_text(name).splitlines()) <= MAX_LINES


@pytest.mark.parametrize("name", SKILL_NAMES)
def test_every_command_in_steps_parses_with_the_real_parser(name: str) -> None:
    commands = _steps_commands(skill_text(name))
    assert commands, f"{name} teaches no command"
    parser = build_parser()
    for command in commands:
        # Placeholders stand in for values: "1" fits any text, id or number flag.
        filled = PLACEHOLDER.sub("1", command)
        # A pipe feeds the output to another program; only the agentplane part is parsed here.
        argv = shlex.split(filled.split(" | ", 1)[0])
        assert argv[0] == "agentplane", command
        parser.parse_args(argv[1:])  # an unknown command or flag exits with an error


# Sensible values for the placeholders a knowledge report uses.
_KNOWLEDGE_VALUES = {
    "module or general": "cli",
    "module": "cli",
    "file": "src/agentplane/cli/join.py",
    "file2": "tests/cli/test_join_commands.py",
    "first line": "1",
    "last line": "2",
    "short title": "Check the report with the validator",
    "one line": "A short title",
    "what to do and why": "Run the validator before you hand in",
    "what the next agent should know": "Run the validator before you hand in",
    "tests": "pytest passed",
    "summary": "Review fixes",
    "reason": "Nothing new to add",
}


def _fill(command: str) -> str:
    def value(match: re.Match[str]) -> str:
        return _KNOWLEDGE_VALUES.get(match.group(1), "text")

    return re.sub(r"<([^>]+)>", value, command)


def test_every_knowledge_report_in_a_skill_passes_the_real_validator() -> None:
    reports = []
    for name in SKILL_NAMES:
        for command in _steps_commands(skill_text(name)):
            if "--knowledge-json" not in command:
                continue
            argv = shlex.split(_fill(command))
            reports.append(argv[argv.index("--knowledge-json") + 1])
    assert len(reports) == 2  # test-and-submit and hand-over-knowledge
    for raw in reports:
        result = validate_report(json.loads(raw))
        assert result.errors == (), raw


def test_no_skill_names_a_real_agent_or_runs_repo_tools() -> None:
    # Skills ship to every project: they say <master>, never a real agent id.
    for name in SKILL_NAMES:
        text = skill_text(name)
        assert re.search(r"\bap-\w+", text) is None, name
        assert "uv run" not in text, name


def test_every_agentplane_command_names_the_agent_except_skill_commands() -> None:
    for name in SKILL_NAMES:
        for command in _steps_commands(skill_text(name)):
            if command.startswith("agentplane skill "):
                continue
            assert command.startswith("agentplane --as <your-id> "), command


def test_skill_lines_come_from_the_headers() -> None:
    lines = skill_lines()

    assert [name for name, _ in lines] == list(SKILL_NAMES)
    assert all(when.startswith("Use ") for _, when in lines)


def test_test_and_submit_labels_the_empty_form_and_refuses_it_unchanged() -> None:
    text = skill_text("test-and-submit")

    assert "Empty form, for a task with no lesson only:" in text
    assert "The lesson report refuses `<reason>` left as it is." in text
    assert "submit-work does not check them." in text
    raw = '{"candidates": [], "none_reason": "<reason>", "used": []}'
    assert validate_report(json.loads(raw)).errors != ()


def test_the_steps_that_start_and_hand_in_work_point_to_try_it() -> None:
    for name in ("start-task", "test-and-submit"):
        assert "`agentplane skill show try-it`" in skill_text(name), name


def test_try_it_is_advice_and_keeps_trials_outside_the_repository() -> None:
    text = skill_text("try-it")

    assert "nothing is refused because of it" in text
    assert "1 to 5 checks" in text
    assert "fails without your change" in text
    assert "outside the repository" in text
