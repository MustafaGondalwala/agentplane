"""The ``human`` identity is accepted by the CLI only at an interactive terminal."""

from __future__ import annotations

import io
import sys
from pathlib import Path

import pytest
from tests.task_text import FOR_YOU

from agentplane.cli.main import main

_ORDER = ["ask", "--to", "worker", "--question", "status?", "--order"]


class _Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


def _repo(tmp_path: Path) -> tuple[Path, list[str]]:
    repo = tmp_path / "repo"
    (repo / ".agentplane").mkdir(parents=True)
    base = ["--config", str(tmp_path / "config.toml")]
    assert main([*base, "agent", "register", "--id", "worker"], env={}, cwd=repo) == 0
    return repo, base


@pytest.mark.parametrize(
    ("flags", "env"),
    [(["--as", "human"], {}), ([], {"AGENT_PLANE_AGENT_ID": "human"})],
    ids=["flag", "environment"],
)
def test_human_identity_is_refused_without_a_terminal(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    flags: list[str],
    env: dict[str, str],
) -> None:
    repo, base = _repo(tmp_path)
    monkeypatch.setattr(sys, "stdin", io.StringIO())
    capsys.readouterr()

    assert main([*base, *flags, *_ORDER], env=env, cwd=repo) != 0
    assert "interactive terminal" in capsys.readouterr().err


def test_human_identity_is_accepted_at_a_terminal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, base = _repo(tmp_path)
    monkeypatch.setattr(sys, "stdin", _Terminal())

    assert main([*base, "--as", "human", *_ORDER], env={}, cwd=repo) == 0


def test_task_verbs_are_covered_by_the_same_rule(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, base = _repo(tmp_path)
    monkeypatch.setattr(sys, "stdin", io.StringIO())
    capsys.readouterr()

    command = [
        *base,
        "--as",
        "human",
        "task",
        "create",
        "--for-you",
        FOR_YOU,
        "--title",
        "t",
    ]
    assert main(command, env={}, cwd=repo) != 0
    assert "interactive terminal" in capsys.readouterr().err
