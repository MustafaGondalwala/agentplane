"""Who may wait by hook for a name: the chat that joined it last, unless it runs ``listen``."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from collections.abc import Iterator
from datetime import timedelta

import pytest
from tests.cli.test_listen_hook import CHAT, ME, SILENT, _Board, _Ended, board

from agentplane.cli import listen
from agentplane.services import controller, monitor
from agentplane.services.clock import utc_now
from agentplane.services.session_binding import recent_name_clash
from agentplane.storage.db import read_connection

__all__ = ["board"]

# ``board`` has joined ``ME`` from CHAT; this chat joins the same name after it.
NEWER = "chat-2"

_HOOK_WAIT = (
    "import sys; from pathlib import Path; from agentplane.cli.listen import hook_wait; "
    "hook_wait(Path(sys.argv[1]), {'session_id': sys.argv[2], 'hook_event_name': 'Stop'}, "
    "timeout_s=60, poll_s=0.05)"
)


def _join(board: _Board, chat: str) -> None:
    env = {"CLAUDE_CODE_SESSION_ID": chat}
    board.run(ME, "agent", "register", "--id", ME, "--role", "coding", env=env)


def _alerts(board: _Board) -> list[str]:
    """What the human was told about shared names, after one more sweep."""
    controller.reconcile(board.state, apply=True)
    with read_connection(board.state) as conn:
        rows = conn.execute(
            "SELECT summary FROM events WHERE kind = 'alert.raised' AND to_agent = 'human'"
        ).fetchall()
    return [str(row["summary"]) for row in rows if "two chats" in str(row["summary"])]


def _lines(board: _Board) -> list[str]:
    return board.pidfile.read_text(encoding="utf-8").splitlines()


def _hold(board: _Board, *lines: object) -> None:
    board.pidfile.parent.mkdir(parents=True, exist_ok=True)
    board.pidfile.write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")


@pytest.fixture
def other_pid() -> Iterator[int]:
    process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    yield process.pid
    process.kill()
    process.wait()


def test_an_older_chat_never_waits_and_the_human_is_told_once(board: _Board) -> None:
    _join(board, NEWER)
    turns: list[_Ended] = []

    def a_turn_of_the_older_chat_ends() -> None:
        held = board.pidfile.read_bytes()
        turns.append(board.hook())
        assert board.pidfile.read_bytes() == held

    board.time.steps = [a_turn_of_the_older_chat_ends] * 5 + [board.assign]

    ended = board.hook(session_id=NEWER)

    assert turns == [SILENT] * 5
    assert ended.code == 2
    told = _alerts(board)
    assert told == [
        "two chats use the name dev, only the last to join is woken: "
        "close one of them, or have it join with another name"
    ]
    assert _alerts(board) == told
    with read_connection(board.state) as conn:
        assert recent_name_clash(conn, ME, now=board.time.wall())


def test_a_chat_that_joins_again_takes_the_name_from_a_running_wait(board: _Board) -> None:
    _join(board, NEWER)
    board.time.steps = [lambda: _join(board, CHAT)]

    assert board.hook(session_id=NEWER) == SILENT
    # It looks every second, so it has left well inside two.
    assert board.time.sleeps == 1
    board.assign()
    assert board.hook().code == 2
    assert board.hook(session_id=NEWER) == SILENT
    assert len(_alerts(board)) == 1


def test_the_old_wait_reports_the_pair_when_the_new_one_already_waits(
    board: _Board, other_pid: int
) -> None:
    _join(board, NEWER)

    def the_first_chat_joins_and_waits() -> None:
        _join(board, CHAT)
        _hold(board, other_pid, CHAT, "hook")

    board.time.steps = [the_first_chat_joins_and_waits]

    assert board.hook(session_id=NEWER) == SILENT
    assert _lines(board) == [str(other_pid), CHAT, "hook"]
    assert len(_alerts(board)) == 1


def test_a_chat_that_took_another_name_is_no_second_chat(board: _Board) -> None:
    _join(board, NEWER)
    board.time.steps = [lambda: board.run(ME, "bind", "--agent", "peer", "--session", NEWER)]

    assert board.hook(session_id=NEWER) == SILENT
    assert board.time.sleeps == 1
    assert _alerts(board) == []


def test_a_chats_own_listen_stays_in_charge(board: _Board) -> None:
    turns: list[_Ended] = []
    board.time.steps = [lambda: turns.append(board.hook()), board.assign]

    code, _message = listen.run_listener(board.state, ME, session_id=CHAT)

    assert turns == [SILENT]
    # Woken by the task, not ended with 3 for being replaced.
    assert code == 0
    assert _lines(board) == [str(os.getpid()), CHAT]


def test_listen_started_during_a_hook_wait_takes_the_pidfile(
    board: _Board, monkeypatch: pytest.MonkeyPatch, other_pid: int
) -> None:
    def listen_starts() -> None:
        with monkeypatch.context() as patch:
            patch.setattr(listen.os, "getpid", lambda: other_pid)
            listen.run_listener(board.state, ME, session_id=CHAT, timeout_s=0.05)

    board.time.steps = [listen_starts]

    assert board.hook() == SILENT
    assert _lines(board) == [str(other_pid), CHAT]


@pytest.mark.parametrize(
    ("alive", "chat"),
    [(True, "someone-else"), (False, CHAT), (True, "")],
    ids=["another chat listens", "own listen has ended", "a listen of no known chat"],
)
def test_no_other_listener_keeps_the_owner_out(
    board: _Board, other_pid: int, alive: bool, chat: str
) -> None:
    _hold(board, other_pid if alive else 999999, chat)
    board.assign()

    assert board.hook().code == 2
    assert _lines(board)[1:] == [CHAT, "hook"]


def test_a_running_wait_shows_as_listening_and_without_it_the_agent_is_deaf(
    board: _Board,
) -> None:
    health = listen.FileListenerHealth(board.state)
    wait = subprocess.Popen([sys.executable, "-c", _HOOK_WAIT, str(board.state), CHAT])  # noqa: S603
    try:
        deadline = time.monotonic() + 30
        while health.state(ME)["health"] != "up":
            assert wait.poll() is None and time.monotonic() < deadline, "the wait never began"
            time.sleep(0.05)
        assert wait.poll() is None
    finally:
        wait.kill()
        wait.wait()

    assert health.state(ME)["health"] == "down"
    board.ask()
    with read_connection(board.state) as conn:
        later = utc_now() + timedelta(hours=2)
        assert ME in monitor.deaf_agents(conn, listener_health=health, now=later)
