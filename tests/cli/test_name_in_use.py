"""A second chat that takes a listening chat's name is told, and so is the first."""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

import pytest

from agentplane.cli.listen import listener_pid_path, run_listener
from agentplane.cli.main import main


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "repo" / ".agentplane").mkdir(parents=True)
    return tmp_path / "repo"


def _register(repo: Path, capsys: pytest.CaptureFixture[str], session: str) -> tuple[str, str]:
    """The warning in the result, and what went to stderr."""
    argv = ["--json", "--config", str(repo.parent / "c.toml"), "--as", "w1"]
    argv += ["agent", "register", "--id", "w1", "--role", "coding"]
    env = {"CLAUDE_CODE_SESSION_ID": session} if session else {}
    assert main(argv, env=env, cwd=repo) == 0
    captured = capsys.readouterr()
    result = json.loads(captured.out.strip().splitlines()[-1])["result"]
    return str(result.get("warning", "")), captured.err


def _listening(repo: Path) -> None:
    pidfile = listener_pid_path(repo / ".agentplane", "w1")
    pidfile.parent.mkdir(parents=True, exist_ok=True)
    pidfile.write_text(f"{os.getpid()}\n", encoding="utf-8")


def test_a_second_chat_is_warned_and_still_registers(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _register(repo, capsys, "chat-a")
    _listening(repo)
    warning, err = _register(repo, capsys, "chat-b")
    assert "w1 is already used by a listening chat" in warning
    assert warning in err


def test_the_same_chat_and_a_stopped_name_are_not_warned(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _register(repo, capsys, "chat-a")
    assert _register(repo, capsys, "chat-b") == ("", "")
    _listening(repo)
    assert _register(repo, capsys, "chat-a") == ("", "")


@pytest.mark.parametrize(("second", "told"), [("chat-b", True), ("chat-a", False), ("", False)])
def test_a_superseded_listener_says_when_another_chat_took_the_name(
    repo: Path, second: str, told: bool
) -> None:
    state = repo / ".agentplane"
    pidfile = listener_pid_path(state, "w1")
    ended: list[tuple[int, str]] = []
    first = threading.Thread(
        target=lambda: ended.append(
            run_listener(state, "w1", timeout_s=30, poll_s=0.05, session_id="chat-a")
        )
    )
    first.start()
    # Overwrite only after the first listener wrote its own pid, or it takes the name back.
    mine = f"{os.getpid()}\nchat-a\n"
    deadline = time.monotonic() + 20
    while not (pidfile.is_file() and pidfile.read_text(encoding="utf-8") == mine):
        assert time.monotonic() < deadline, "the first listener never wrote its pid file"
        time.sleep(0.01)
    # What a second listener writes: its pid, then its chat.
    pidfile.write_text(f"{os.getppid()}\n{second}\n", encoding="utf-8")
    first.join(timeout=25)
    assert not first.is_alive(), "the first listener did not stop after another one took over"
    code, message = ended[0]
    assert code == 3
    assert ("another chat now listens as w1" in message) is told


def _wait_until_pidfile(pidfile: Path, expected: str) -> None:
    deadline = time.monotonic() + 20
    while not (pidfile.is_file() and pidfile.read_text(encoding="utf-8") == expected):
        assert time.monotonic() < deadline, "the first listener never wrote its pid file"
        time.sleep(0.01)


def test_an_empty_pid_file_does_not_stop_the_listener(repo: Path) -> None:
    state = repo / ".agentplane"
    pidfile = listener_pid_path(state, "w1")
    ended: list[tuple[int, str]] = []
    first = threading.Thread(
        target=lambda: ended.append(
            run_listener(state, "w1", timeout_s=30, poll_s=0.05, session_id="chat-a")
        )
    )
    first.start()
    mine = f"{os.getpid()}\nchat-a\n"
    _wait_until_pidfile(pidfile, mine)
    pidfile.write_text("", encoding="utf-8")
    time.sleep(0.2)
    assert first.is_alive(), "the listener stopped while its pid file was empty"
    pidfile.write_text(f"{os.getppid()}\nchat-b\n", encoding="utf-8")
    first.join(timeout=25)
    assert not first.is_alive(), "the first listener did not stop after another one took over"
    code, message = ended[0]
    assert code == 3
    assert "another chat now listens as w1" in message


def test_a_removed_pid_file_ends_the_listener(repo: Path) -> None:
    state = repo / ".agentplane"
    pidfile = listener_pid_path(state, "w1")
    ended: list[tuple[int, str]] = []
    first = threading.Thread(
        target=lambda: ended.append(
            run_listener(state, "w1", timeout_s=30, poll_s=0.05, session_id="chat-a")
        )
    )
    first.start()
    mine = f"{os.getpid()}\nchat-a\n"
    _wait_until_pidfile(pidfile, mine)
    pidfile.unlink()
    first.join(timeout=25)
    assert not first.is_alive(), "the listener did not stop after its pid file was removed"
    code, message = ended[0]
    assert code == 3
    assert "pidfile removed" in message
