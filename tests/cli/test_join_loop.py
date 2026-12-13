"""Following the join prompt leaves no listener looping (ticket tkt_3c155f3a99)."""

from __future__ import annotations

import json
import re
import shlex
from pathlib import Path

import pytest

from agentplane.cli.join import build_join_prompt
from agentplane.cli.main import main
from agentplane.cli.project import add_project
from agentplane.storage.db import write_connection

_WOKE, _IDLE = 0, 2


class _Chat:
    """A chat that runs only the commands its join prompt spells out."""

    def __init__(self, agent_id: str, repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
        prompt = build_join_prompt(project_id="demo", role="coding", agent_id=agent_id)
        self._commands = re.findall(r"`(agentplane --as [^`]+)`", prompt)
        self._repo = repo
        self._capsys = capsys

    def run(self, verb: str, *extra: str, **values: str) -> tuple[int, str]:
        [command] = [c for c in self._commands if f" {verb}" in c]
        for name, value in values.items():
            command = command.replace(f"<{name}>", value)
        argv = shlex.split(command)[1:]
        config = str(self._repo.parent / "config.toml")
        rc = main(["--json", "--config", config, *argv, *extra], env={}, cwd=self._repo)
        return rc, self._capsys.readouterr().out

    def listen(self) -> int:
        return self.run("listen", "--timeout", "0.1")[0]


def test_an_ask_answered_by_the_prompt_leaves_both_listeners_waiting(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "repo"
    (repo / ".agentplane").mkdir(parents=True)
    with write_connection(repo / ".agentplane"):
        pass
    add_project(repo, project_id="demo", name="Demo", config_path=tmp_path / "config.toml")
    alice, bob = (_Chat(name, repo, capsys) for name in ("alice", "bob"))
    for chat in (alice, bob):
        assert chat.run("agent register")[0] == 0

    rc, out = alice.run("ask", agent="bob", question="Which command runs the tests?")
    assert rc == 0, out
    thread = json.loads(out.strip().splitlines()[-1])["result"]["thread_id"]

    assert bob.listen() == _WOKE
    assert bob.run("sync --advance")[0] == 0
    assert (
        bob.run("reply --thread <id> --status working", id=thread, minutes="2", plan="look")[0] == 0
    )
    assert bob.listen() == _IDLE

    assert alice.listen() == _WOKE
    assert alice.run("sync --advance")[0] == 0
    assert alice.listen() == _IDLE

    assert bob.run("reply --thread <id> --status answered", id=thread, answer="pytest")[0] == 0
    assert bob.listen() == _IDLE

    assert alice.listen() == _WOKE
    assert alice.run("sync --advance")[0] == 0
    assert alice.run("thread close", id=thread)[0] == 0
    assert alice.listen() == _IDLE

    assert bob.listen() == _IDLE  # close notice does not wake
    rc, out = bob.run("sync --advance")
    assert rc == 0
    assert "ask.closed" in out
    assert bob.listen() == _IDLE


@pytest.mark.parametrize("bad_id", ["bad\nid", "bad[id]", "bad id"])
def test_join_refuses_invalid_agent_id(bad_id: str) -> None:
    with pytest.raises(ValueError, match="invalid agent id"):
        build_join_prompt(project_id="demo", role="worker", agent_id=bad_id)
