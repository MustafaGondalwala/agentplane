"""``agent register`` binds the Claude Code chat that runs it."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from agentplane.cli.listen import listener_pid_path
from agentplane.cli.main import main
from agentplane.storage.db import read_connection
from agentplane.storage.repositories import sessions

_SESSION = {"CLAUDE_CODE_SESSION_ID": "chat-1"}


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "repo" / ".agentplane").mkdir(parents=True)
    return tmp_path / "repo"


def _register(
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    agent: str,
    *,
    actor: str | None,
    env: dict[str, str] = _SESSION,
) -> str:
    argv = ["--json", "--config", str(repo.parent / "c.toml")]
    argv += ["--as", actor] if actor else []
    argv += ["agent", "register", "--id", agent, "--role", "coding"]
    assert main(argv, env=env, cwd=repo) == 0
    out = capsys.readouterr().out.strip().splitlines()
    return str(json.loads(out[-1])["result"]["session"])


def _owner(repo: Path) -> str | None:
    with read_connection(repo / ".agentplane") as conn:
        return sessions.resolve_session(conn, "chat-1")


@pytest.mark.parametrize("actor", ["w1", None])
def test_register_binds_the_chat_that_runs_it(
    repo: Path, capsys: pytest.CaptureFixture[str], actor: str | None
) -> None:
    assert _register(repo, capsys, "w1", actor=actor) == "this chat is bound to the agent"
    assert _owner(repo) == "w1"


def test_without_a_session_id_the_bind_command_is_shown(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    said = _register(repo, capsys, "w1", actor="w1", env={})
    assert "agentplane bind --agent w1 --session" in said
    assert _owner(repo) is None


def test_the_chat_of_a_listening_agent_is_kept(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _register(repo, capsys, "w1", actor="w1")
    pidfile = listener_pid_path(repo / ".agentplane", "w1")
    pidfile.parent.mkdir(parents=True, exist_ok=True)
    pidfile.write_text(f"{os.getpid()}\n", encoding="utf-8")

    assert _register(repo, capsys, "w2", actor="w2") == "not bound: this chat belongs to w1"
    assert _owner(repo) == "w1"
    pidfile.unlink()
    _register(repo, capsys, "w2", actor="w2")
    assert _owner(repo) == "w2"


@pytest.mark.parametrize("actor", ["lead", None])
def test_registering_another_agent_keeps_the_callers_chat(
    repo: Path, capsys: pytest.CaptureFixture[str], actor: str | None
) -> None:
    _register(repo, capsys, "lead", actor="lead")
    said = _register(repo, capsys, "w1", actor=actor)
    if actor:
        assert said == "this chat is unchanged: lead registered w1"
    else:
        assert said == "not bound: this chat belongs to lead"
    assert _owner(repo) == "lead"


def test_the_master_registering_a_child_gets_a_plain_line(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _register(repo, capsys, "ap-master", actor="ap-master")
    said = _register(repo, capsys, "debate-user", actor="ap-master")
    assert said == "this chat is unchanged: ap-master registered debate-user"
    assert "not bound" not in said
    assert _owner(repo) == "ap-master"


def test_a_child_registered_from_a_fresh_chat_claims_no_binding(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fresh = {"CLAUDE_CODE_SESSION_ID": "chat-2"}
    said = _register(repo, capsys, "w2", actor="ap-master", env=fresh)
    assert said == "this chat is unchanged: ap-master registered w2"
    assert "stays" not in said
    with read_connection(repo / ".agentplane") as conn:
        assert sessions.resolve_session(conn, "chat-2") is None
