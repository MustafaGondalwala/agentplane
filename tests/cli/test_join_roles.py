"""``agentplane join`` gives each role its own text."""

from __future__ import annotations

import re
import shlex
import subprocess
from pathlib import Path

import pytest

from agentplane.cli.join import build_join_prompt
from agentplane.cli.main import build_parser

_ROLES = ("master", "worker", "qa", "research")
_SPAN = re.compile(r"`(agentplane [^`]+)`")


def _prompt(role: str) -> str:
    return build_join_prompt(project_id="demo", role=role, agent_id="alice")


@pytest.mark.parametrize("role", _ROLES)
def test_every_printed_command_is_one_the_cli_accepts(role: str) -> None:
    prompt = _prompt(role)
    assert not re.search(r"\{(plane|agent|folder|submit_plan|submit_work)\}", prompt)
    for command in _SPAN.findall(prompt):
        filled = re.sub(r"<minutes>", "5", command).replace("<knowledge>", "{}")
        filled = re.sub(r"<\w+>", "x", filled.replace("<pass|fail>", "pass"))
        build_parser().parse_args(shlex.split(filled)[1:])


@pytest.mark.parametrize("role", _ROLES)
def test_a_prompt_is_short_and_names_nothing_of_this_repository(role: str) -> None:
    prompt = _prompt(role)
    assert len(prompt) < 5100
    for word in ("uv run", "8766", "ap-master"):
        assert word not in prompt
    for shared in ("ready", "never guess", "fails twice", "WHEN <what you meet>"):
        assert shared in prompt


def test_each_role_holds_its_own_rules_only() -> None:
    worker, qa, research = _prompt("worker"), _prompt("qa"), _prompt("research")
    for text in ("git worktree", "temporary HOME", "planned files", "draft", "submit-plan"):
        assert text in worker
    for text in ("own checkout", "git log -1", "names the commit", "Never pass", "submit-qa"):
        assert text in qa
    for text in ("no coding task", "sources first", "apart from opinion", "one page"):
        assert text in research
    assert "submit-work" not in qa and "submit-plan" not in research
    assert "submit-work" not in research
    assert "never create or edit a project file" in _prompt("master")


def test_an_unknown_role_gets_the_worker_text() -> None:
    assert "You are a WORKER" in _prompt("coding")
    assert "Team skills" in _prompt("coding")
    assert "Team skills" in _prompt("qa")


def test_the_git_commands_work_in_a_repository_without_a_remote(tmp_path: Path) -> None:
    def git(*argv: str) -> str:
        done = subprocess.run(  # noqa: S603 - fixed program, arguments from the role texts
            ["git", *argv],  # noqa: S607
            cwd=tmp_path,
            check=True,
            capture_output=True,
            text=True,
        )
        return done.stdout.strip()

    git("init", "-q", "-b", "trunk")
    author = ("-c", "user.name=a", "-c", "user.email=a@example.invalid")
    git(*author, "commit", "-qm", "x", "--allow-empty")
    head = git("rev-parse", "HEAD")
    fills = {"branch": "task", "worker": "alice", "main-branch": "trunk", "commit": head}

    def commands(role: str) -> list[str]:
        found = re.findall(r"`(git [^`]+)`", _prompt(role))
        for name, value in fills.items():
            found = [command.replace(f"<{name}>", value) for command in found]
        assert found, role
        return found

    for role, agent in (("worker", "alice"), ("master", "alice"), ("qa", "bob")):
        for command in commands(role):
            # The second task takes a new branch name in the same folder.
            command = command.replace("switch -c task", "switch -c second-task")
            if role == "qa":
                command = command.replace("alice", agent)
            git(*shlex.split(command)[1:])


def test_an_agent_id_with_a_space_or_semicolon_is_refused() -> None:
    with pytest.raises(ValueError, match="invalid agent id"):
        build_join_prompt(project_id="demo", role="worker", agent_id="a b;c")


@pytest.mark.parametrize("role", _ROLES)
def test_no_role_text_holds_a_ready_verdict(role: str) -> None:
    prompt = _prompt(role)
    assert "--verdict pass" not in prompt and "--verdict fail" not in prompt


@pytest.mark.parametrize("agent", [".", "..", "..."])
def test_an_agent_id_of_only_dots_is_refused(agent: str) -> None:
    with pytest.raises(ValueError, match="invalid agent id"):
        build_join_prompt(project_id="demo", role="worker", agent_id=agent)


@pytest.mark.parametrize("role", ["master", "worker", "qa", "research", "docs"])
def test_every_role_is_asked_to_hand_over_before_signing_off(role: str) -> None:
    text = build_join_prompt(project_id="demo", role=role, agent_id="alice")

    asked = [line for line in text.splitlines() if line.startswith("Before you sign off")]
    assert len(asked) == 1
    assert "hand-over-knowledge" in asked[0] or "agentplane --as alice checkpoint" in asked[0]


def test_the_master_prompt_writes_for_you_and_leaves_shared_rules_out() -> None:
    prompt = _prompt("master")
    assert '--for-you "<for you>"' in prompt
    command = next(line for line in prompt.splitlines() if "task create" in line)
    for rule in ("worktree", "push", "port", "secret"):
        assert rule not in command


def test_the_master_may_decide_small_work_only() -> None:
    prompt = _prompt("master")
    assert "you may decide both gates of small work that passes every check in code" in prompt
    assert "merge it if set to" in prompt
    assert "never big work or your own" in prompt
    assert len(prompt) <= 5100
    long_ids = build_join_prompt(
        project_id="abcdefghijklmnopqrst",
        role="master",
        agent_id="abcdefghijklmnopqrst",
    )
    assert len(long_ids) < 5300


@pytest.mark.parametrize(
    "duty",
    [
        "Brainstorm it with the human",
        "one recommendation",
        "plan in five parts",
        "what they get, what they will notice, risk and undo, proof, not included",
        "with its size and wait for their yes",
        "try the change yourself",
        "`agentplane --as alice knowledge queue`",
        "Never your own",
        "one list of what the human must click",
        '"I suggest next: <step>"',
    ],
)
def test_the_master_prompt_holds_each_duty(duty: str) -> None:
    assert duty in _prompt("master")
