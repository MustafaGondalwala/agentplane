"""Every command a new chat is told to run works exactly as printed."""

from __future__ import annotations

import json
import re
import shlex
from pathlib import Path

import pytest

from agentplane.cli.join import build_join_prompt
from agentplane.cli.main import main
from agentplane.cli.project import add_project
from agentplane.runtimes.client_config import AGENTS_BLOCK
from agentplane.storage.db import write_connection

_SPAN = re.compile(r"`(agentplane [^`]+)`")
# `listen` blocks until something arrives; a timeout (exit 2) means it is waiting.
_OK = {0, 2}


class _Project:
    """A fresh project that runs a printed command, placeholders filled in."""

    def __init__(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        self._repo = tmp_path / "repo"
        (self._repo / ".agentplane").mkdir(parents=True)
        with write_connection(self._repo / ".agentplane"):
            pass
        self._config = str(tmp_path / "config.toml")
        add_project(self._repo, project_id="demo", name="Demo", config_path=Path(self._config))
        self._capsys = capsys

    def run(self, command: str, **values: str) -> str:
        for name, value in values.items():
            command = command.replace(f"<{name}>", value)
        assert not re.search(r"<\w+>", command), f"unfilled placeholder: {command}"
        argv = shlex.split(command)[1:]
        if "listen" in argv:
            argv += ["--timeout", "0.1"]
        rc = main(["--json", "--config", self._config, *argv], env={}, cwd=self._repo)
        captured = self._capsys.readouterr()
        assert rc in _OK, f"{command}: exit {rc}: {captured.err or captured.out}"
        return captured.out


def test_every_command_in_the_join_prompt_runs_as_printed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = _Project(tmp_path, capsys)
    prompt = build_join_prompt(project_id="demo", role="coding", agent_id="alice", module="cli")
    # The task commands need a task and two gates: tests/cli/test_playbook.py runs them.
    printed = {c for c in _SPAN.findall(prompt) if " task " not in c}
    ran: set[str] = set()

    def run(start: str, **values: str) -> str:
        [command] = [c for c in printed if c.startswith(f"agentplane --as alice {start}")]
        ran.add(command)
        return project.run(command, **values)

    project.run("agentplane --as bob agent register --id bob --role review")
    run("agent register")
    run("listen")
    asked = run("ask", agent="bob", question="Which command runs the tests?")
    out = json.loads(asked.strip().splitlines()[-1])["result"]["thread_id"]
    # An ask back from bob, for the two reply commands.
    back = project.run("agentplane --as bob ask --to alice --question ready?")
    theirs = json.loads(back.strip().splitlines()[-1])["result"]["thread_id"]
    run("sync --advance")
    run("reply --thread <id> --status working", id=theirs, minutes="2", plan="look")
    run("reply --thread <id> --status answered", id=theirs, answer="yes")
    project.run(f"agentplane --as bob reply --thread {out} --status answered --body pytest")
    run("thread close", id=out)
    [bare_sync] = [c for c in printed if c.endswith(" sync")]
    ran.add(bare_sync)
    project.run(bare_sync)

    assert ran == printed


def test_every_command_in_the_agents_md_block_runs_as_printed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = _Project(tmp_path, capsys)
    commands = _SPAN.findall(AGENTS_BLOCK)

    assert [c.split()[3] for c in commands] == ["agent", "listen", "sync"]
    for command in commands:
        project.run(command, id="alice", role="coding")
