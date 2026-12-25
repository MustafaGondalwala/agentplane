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


def test_claude_is_told_about_a_new_message_after_a_tool_call(
    repo: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    for agent in ("qa-1", "dev-1"):
        _stdout(repo, capsys, monkeypatch, "--as", agent, "agent", "register", "--id", agent,
                "--role", "coding")  # fmt: skip
    _stdout(repo, capsys, monkeypatch, "bind", "--agent", "qa-1", "--session", "s1")
    _stdout(repo, capsys, monkeypatch, "--as", "dev-1", "ask", "--to", "qa-1", "--question", "hi")

    out = json.loads(_stdout(repo, capsys, monkeypatch, "hook", "claude", "PostToolUse"))

    assert out["hookSpecificOutput"]["hookEventName"] == "PostToolUse"
    assert "ask.new from dev-1" in out["hookSpecificOutput"]["additionalContext"]
    assert _stdout(repo, capsys, monkeypatch, "hook", "claude", "PostToolUse") == ""


def test_hook_input_that_is_not_json_is_left_alone(
    repo: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys, "stdin", io.StringIO("not json {"))
    cfg = str(repo.parent / "config.toml")

    assert main(["--config", cfg, "hook", "claude", "PostToolUse"], env={}, cwd=repo) == 0
    assert capsys.readouterr().out == ""
