"""`thread close --answered` closes the caller's own answered threads and no others."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from agentplane.cli.main import main


def _run(repo: Path, capsys: pytest.CaptureFixture[str], who: str, *argv: str) -> Any:
    assert main(["--json", "--as", who, *argv], env={}, cwd=repo) == 0
    return json.loads(capsys.readouterr().out.strip().splitlines()[-1])["result"]


def _project(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Path:
    repo = tmp_path / "demo"
    (repo / ".agentplane").mkdir(parents=True)
    for agent_id, role in (("boss", "master"), ("w1", "coding")):
        _run(repo, capsys, agent_id, "agent", "register", "--id", agent_id, "--role", role)
    return repo


def _ask(repo: Path, capsys: pytest.CaptureFixture[str], who: str, to: str, text: str) -> str:
    return str(_run(repo, capsys, who, "ask", "--to", to, "--question", text)["thread_id"])


def _answer(repo: Path, capsys: pytest.CaptureFixture[str], who: str, thread: str) -> None:
    _run(repo, capsys, who, "reply", "--thread", thread, "--status", "answered", "--body", "yes")


def test_only_the_callers_answered_threads_are_closed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _project(tmp_path, capsys)
    first = _ask(repo, capsys, "boss", "w1", "one?")
    second = _ask(repo, capsys, "boss", "w1", "two?")
    waiting = _ask(repo, capsys, "boss", "w1", "three?")
    theirs = _ask(repo, capsys, "w1", "boss", "four?")
    for thread in (first, second):
        _answer(repo, capsys, "w1", thread)
    _answer(repo, capsys, "boss", theirs)

    closed = _run(repo, capsys, "boss", "thread", "close", "--answered")["closed"]

    assert sorted(closed) == sorted([first, second])
    states = {t["thread_id"]: t["status"] for t in _run(repo, capsys, "boss", "thread", "list")}
    assert (states[first], states[second], states[theirs]) == ("closed", "closed", "answered")
    assert states[waiting] != "closed"
    assert _run(repo, capsys, "boss", "thread", "close", "--answered")["closed"] == []


@pytest.mark.parametrize("extra", [[], ["--id", "x", "--answered"]])
def test_exactly_one_of_id_and_answered(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], extra: list[str]
) -> None:
    repo = _project(tmp_path, capsys)
    assert main(["--as", "boss", "thread", "close", *extra], env={}, cwd=repo) != 0
