"""``listen --hook claude``: exit 2 only with a notice, every other ending silent and exit 0."""

from __future__ import annotations

import io
import json
import sqlite3
import subprocess
import sys
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import NamedTuple

import pytest

from agentplane.cli import listen
from agentplane.cli.main import main
from agentplane.services import bus
from agentplane.services.clock import iso, utc_now
from agentplane.storage.db import database_file, read_connection, write_connection
from agentplane.storage.repositories import events as events_repo

ME = "dev"
CHAT = "chat-1"


class _StillWaiting(BaseException):
    """The wait did not end. Not an ``Exception``, so nothing on the way swallows it."""


class _Time:
    """Stands in for ``time`` in the listener: each sleep moves the clock and runs one step."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.sleeps = 0
        self.steps: list[Callable[[], object]] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds
        self.sleeps += 1
        if self.steps:
            self.steps.pop(0)()
        elif self.sleeps > 30:
            raise _StillWaiting

    def wall(self) -> datetime:
        return datetime(2026, 12, 6, tzinfo=UTC) + timedelta(seconds=self.now)


class _Ended(NamedTuple):
    code: int
    out: str
    err: str


class _Board:
    def __init__(
        self,
        root: Path,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
        time: _Time,
    ) -> None:
        self.time = time
        self.repo = root / "repo"
        self.state = self.repo / ".agentplane"
        self.state.mkdir(parents=True)
        self.pidfile = listen.listener_pid_path(self.state, ME)
        self._config = str(root / "config.toml")
        self._capsys = capsys
        self._monkeypatch = monkeypatch
        self.run("peer", "agent", "register", "--id", "peer", "--role", "coding")
        self.run(
            ME,
            "agent",
            "register",
            "--id",
            ME,
            "--role",
            "coding",
            env={"CLAUDE_CODE_SESSION_ID": CHAT},
        )
        for agent in ("peer", ME):
            self.run(agent, "sync", "--advance")

    def run(self, actor: str, *argv: str, env: dict[str, str] | None = None) -> None:
        args = ["--config", self._config, "--as", actor, *argv]
        rc = main(args, env=env or {}, cwd=self.repo)
        assert rc == 0, self._capsys.readouterr().err
        self._capsys.readouterr()

    def ask(self, question: str = "ready?") -> None:
        self.run("peer", "ask", "--to", ME, "--question", question)

    def assign(self) -> None:
        with write_connection(self.state) as conn:
            bus.publish(
                conn,
                channel="task",
                from_agent="peer",
                to_agent=ME,
                kind="task.assigned",
                summary="text",
                now=iso(utc_now()),
            )

    def cursor(self) -> int:
        with read_connection(self.state) as conn:
            return events_repo.get_cursor(conn, ME)

    def hook(
        self,
        event: str = "Stop",
        *,
        options: tuple[str, ...] = (),
        stdin: str | None = None,
        cwd: Path | None = None,
        **payload: str,
    ) -> _Ended:
        sent = stdin
        if sent is None:
            sent = json.dumps({"hook_event_name": event, "session_id": CHAT, **payload})
        self._monkeypatch.setattr(sys, "stdin", io.StringIO(sent))
        self._capsys.readouterr()
        argv = ["--config", self._config, "listen", "--hook", "claude", *options]
        code = main(argv, env={}, cwd=cwd or self.repo, clock=self.time.wall)
        printed = self._capsys.readouterr()
        return _Ended(code, printed.out, printed.err)


@pytest.fixture
def board(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> _Board:
    time = _Time()
    made = _Board(tmp_path, capsys, monkeypatch, time)
    monkeypatch.setattr(listen, "time", time)
    return made


SILENT = _Ended(0, "", "")


def test_a_message_wakes_the_chat_with_kinds_and_sender_and_no_text(board: _Board) -> None:
    before = board.cursor()
    board.time.steps = [lambda: board.ask("the private plan")]

    ended = board.hook()

    assert (ended.code, ended.out) == (2, "")
    assert ended.err == (
        "agentplane: 1 new (ask.new from peer), 1 to do (ask reply). "
        "Run: agentplane --as dev sync --advance\n"
    )
    assert board.cursor() == before
    assert board.pidfile.read_text(encoding="utf-8").splitlines()[1:] == [CHAT, "hook"]


def _write_pidfile(board: _Board, _monkeypatch: pytest.MonkeyPatch) -> None:
    board.pidfile.write_text("999999\nchat-2\n", encoding="utf-8")


def _remove_pidfile(board: _Board, _monkeypatch: pytest.MonkeyPatch) -> None:
    board.pidfile.unlink()


def _finish(_board: _Board, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(listen, "finished_record", lambda _row: {"at": iso(utc_now())})


def _remove_board(board: _Board, _monkeypatch: pytest.MonkeyPatch) -> None:
    database_file(board.state).rename(board.state / "moved-away")


def _spoil_board(board: _Board, _monkeypatch: pytest.MonkeyPatch) -> None:
    path = database_file(board.state)
    for extra in ("-wal", "-shm"):
        path.with_name(path.name + extra).unlink(missing_ok=True)
    path.write_bytes(b"not a database, " * 64)


def _set_version(version: int) -> Callable[[_Board, pytest.MonkeyPatch], None]:
    def change(board: _Board, _monkeypatch: pytest.MonkeyPatch) -> None:
        conn = sqlite3.connect(str(database_file(board.state)))
        try:
            conn.execute(f"PRAGMA user_version = {version}")
            conn.commit()
        finally:
            conn.close()

    return change


@pytest.mark.parametrize(
    "change",
    [
        _write_pidfile,
        _remove_pidfile,
        _finish,
        _remove_board,
        _spoil_board,
        _set_version(999),
        _set_version(1),
    ],
    ids=["replaced", "pidfile removed", "finished", "board gone", "unreadable", "newer", "older"],
)
def test_what_ends_the_wait_without_a_message_says_nothing(
    board: _Board,
    monkeypatch: pytest.MonkeyPatch,
    change: Callable[[_Board, pytest.MonkeyPatch], None],
) -> None:
    board.time.steps = [lambda: change(board, monkeypatch)]

    assert board.hook() == SILENT
    assert board.time.sleeps == 1


def test_a_typed_time_limit_ends_the_wait_silently(board: _Board) -> None:
    assert board.hook(options=("--timeout", "5")) == SILENT
    assert board.time.sleeps == 5


def test_the_wait_ends_when_the_chat_is_gone(
    board: _Board, monkeypatch: pytest.MonkeyPatch
) -> None:
    chat = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    monkeypatch.setattr(listen, "_starters", lambda: ([chat.pid], False))

    def close_the_chat() -> None:
        chat.kill()
        chat.wait()
        board.assign()

    board.time.steps = [close_the_chat]
    try:
        assert board.hook() == SILENT
    finally:
        chat.kill()
        chat.wait()


def test_a_wait_whose_chat_had_already_exited_does_not_start(
    board: _Board, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(listen, "_starters", lambda: ([], True))
    board.assign()

    assert board.hook() == SILENT


def test_it_has_no_time_limit_of_its_own(board: _Board) -> None:
    def ten_days_later() -> None:
        board.time.now += 10 * 24 * 3600

    board.time.steps = [ten_days_later, lambda: None, board.assign]

    ended = board.hook()

    assert ended.code == 2
    assert "task.assigned from peer" in ended.err


def test_a_chat_of_no_agent_and_cursor_leave_at_once(board: _Board, tmp_path: Path) -> None:
    board.assign()

    assert board.hook(session_id="someone-else") == SILENT
    assert board.hook(cursor_version="1.0") == SILENT
    assert board.hook(stdin="") == SILENT
    assert board.hook(stdin="[]") == SILENT
    assert board.hook(cwd=tmp_path) == SILENT
    assert board.time.sleeps == 0
    assert not board.pidfile.exists()


def test_messages_a_second_apart_make_one_notice(board: _Board) -> None:
    board.time.steps = [board.assign, board.assign]

    ended = board.hook()

    assert ended.code == 2
    assert "2 new (task.assigned from peer; task.assigned from peer)" in ended.err


def test_more_than_three_are_counted_and_three_are_named(board: _Board) -> None:
    for _ in range(5):
        board.assign()

    ended = board.hook()

    assert "5 new (" in ended.err
    assert ended.err.count("task.assigned from peer") == 3


def test_an_open_question_is_named_once_and_reminded_once(board: _Board) -> None:
    before = board.cursor()
    board.ask()

    first, reminder = board.hook(), board.hook()
    with pytest.raises(_StillWaiting):
        board.hook()

    assert "1 new (ask.new from peer), 1 to do (ask reply)" in first.err
    assert reminder.code == 2
    assert reminder.err.startswith("agentplane: 1 to do (ask reply). Run:")
    assert board.cursor() == before


def test_a_reopened_chat_hears_everything_unread_again(board: _Board) -> None:
    board.ask()
    first = board.hook()
    board.hook()

    reopened = board.hook("SessionStart")

    assert reopened.err == first.err


def test_there_is_no_reminder_before_a_turn_has_ended(board: _Board) -> None:
    board.ask()
    board.hook("SessionStart")

    with pytest.raises(_StillWaiting):
        board.hook("SubagentStop")


def test_an_item_that_closed_and_came_back_is_named_again(
    board: _Board, monkeypatch: pytest.MonkeyPatch
) -> None:
    item = {"kind": "ticket", "id": "tkt_1", "action": "fix"}
    owed = [item]
    monkeypatch.setattr(listen, "wake_set", lambda *_a, **_k: listen.WakeSet([], list(owed), 0))
    board.hook()
    board.hook()
    board.time.steps = [owed.clear, board.pidfile.unlink]
    assert board.hook() == SILENT

    owed.append(item)
    again = board.hook()

    assert again.code == 2
    assert "1 to do (ticket fix)" in again.err


def test_a_notice_that_cannot_be_recorded_is_not_sent(
    board: _Board, monkeypatch: pytest.MonkeyPatch
) -> None:
    def full(*_args: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(listen, "write_told", full)
    board.assign()

    assert board.hook() == SILENT
