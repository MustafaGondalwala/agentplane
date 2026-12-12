"""What ``agentplane hook`` writes to stdout, which a client may add to the model context."""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pytest

from agentplane.cli.main import main


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "repo" / ".agentplane").mkdir(parents=True)
    (tmp_path / "repo" / "AGENTS.md").write_text("RULE-MARKER\n", encoding="utf-8")
    return tmp_path / "repo"


def _stdout(
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    *argv: str,
    session: str = "s1",
) -> str:
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"session_id": session})))
    cfg = str(repo.parent / "config.toml")
    assert main(["--config", cfg, *argv], env={}, cwd=repo) == 0
    return capsys.readouterr().out


def test_claude_hooks_print_the_pack_once_and_nothing_else(
    repo: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _stdout(repo, capsys, monkeypatch, "bind", "--agent", "qa-1", "--session", "s1")

    start = _stdout(repo, capsys, monkeypatch, "hook", "claude", "SessionStart")
    assert start.startswith("## ")
    assert start.count("RULE-MARKER") == 1
    assert "project:" not in start
    assert "additional_context" not in start

    for event in ("UserPromptSubmit", "PreToolUse", "PostToolUse", "Stop", "SessionEnd"):
        assert _stdout(repo, capsys, monkeypatch, "hook", "claude", event) == "", event
    unbound = _stdout(repo, capsys, monkeypatch, "hook", "claude", "SessionStart", session="s2")
    assert unbound == ""


@pytest.mark.parametrize(
    ("runtime", "start_event", "prompt_event"),
    [
        ("cursor", "sessionStart", "beforeSubmitPrompt"),
        ("antigravity", "SessionStart", "PreInvocation"),
    ],
)
def test_other_runtimes_get_one_json_object(
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    runtime: str,
    start_event: str,
    prompt_event: str,
) -> None:
    _stdout(repo, capsys, monkeypatch, "bind", "--agent", "qa-1", "--session", "s1")

    start = json.loads(_stdout(repo, capsys, monkeypatch, "hook", runtime, start_event))
    assert list(start) == ["additional_context"]
    assert "RULE-MARKER" in start["additional_context"]
    assert json.loads(_stdout(repo, capsys, monkeypatch, "hook", runtime, prompt_event)) == {}
