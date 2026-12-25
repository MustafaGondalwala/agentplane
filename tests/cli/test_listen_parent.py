"""``listen`` waits two hours and stops when the chat that started it is gone."""

from __future__ import annotations

import contextlib
import os
import signal
import sqlite3
import subprocess
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pytest

from agentplane.cli import listen
from agentplane.cli.main import build_parser
from agentplane.storage.db import database_file, write_connection

_LISTENER = (
    "import sys; from pathlib import Path; from agentplane.cli.listen import run_listener; "
    "rc, msg = run_listener(Path(sys.argv[1]), 'worker-1', timeout_s=60, poll_s=0.05); "
    "Path(sys.argv[2]).write_text(f'{rc} {msg}')"
)


def _until(check: Callable[[], bool], seconds: float = 20.0) -> None:
    deadline = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.02)


def test_listen_on_an_old_database_ends_with_the_upgrade_line(tmp_path: Path) -> None:
    state = tmp_path / "state"
    state.mkdir()
    with write_connection(state):
        pass
    conn = sqlite3.connect(str(database_file(state)))
    try:
        conn.execute("ALTER TABLE tasks DROP COLUMN for_you")
        conn.execute("PRAGMA user_version = 9")
        conn.commit()
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        conn.close()
    pidfile = tmp_path / "listener.pid"
    pidfile.write_text(f"{os.getpid()}\n", encoding="utf-8")

    rc, message = listen._wait_for_wake(
        state,
        "worker-1",
        pidfile,
        timeout_s=0.1,
        poll_s=0.01,
        clk=lambda: datetime(2026, 12, 6, 10, 0, tzinfo=UTC),
    )

    assert rc == 1
    assert "agentplane upgrade" in message
    assert "Traceback" not in message


def test_the_default_timeout_is_two_hours() -> None:
    assert listen.DEFAULT_TIMEOUT_S == 7200
    assert build_parser().parse_args(["listen"]).timeout == 7200


def test_the_starters_begin_at_the_parent_and_stop_before_pid_1() -> None:
    chain, adopted = listen._starters()

    assert not adopted
    assert chain[0] == os.getppid()
    assert all(pid > 1 for pid in chain)
    assert len(set(chain)) == len(chain)


def test_without_ps_only_the_parent_is_watched(monkeypatch: pytest.MonkeyPatch) -> None:
    def no_ps(*_args: object, **_kwargs: object) -> None:
        raise OSError("no ps")

    monkeypatch.setattr(listen.subprocess, "run", no_ps)

    assert listen._starters() == ([os.getppid()], False)


def test_a_listener_exits_when_the_process_above_its_shell_is_killed(tmp_path: Path) -> None:
    """The chat dies, the shell it used stays: the listener still has to stop."""
    state, result = tmp_path / "state", tmp_path / "result"
    state.mkdir()
    # "; true" keeps the shell alive as a process of its own.
    shell = '"$1" -c "$2" "$3" "$4"; true'
    chat = (
        "import subprocess, sys; subprocess.run(['/bin/sh', '-c', sys.argv[1], 'sh', "
        "sys.executable, *sys.argv[2:]])"
    )
    process = subprocess.Popen(  # noqa: S603
        [sys.executable, "-c", chat, shell, _LISTENER, str(state), str(result)]
    )
    pidfile = listen.listener_pid_path(state, "worker-1")
    try:
        _until(lambda: pidfile.is_file() and pidfile.read_text().strip().isdigit())
        time.sleep(1.0)
        assert not result.exists(), "it stopped while its chat was still there"

        process.kill()
        process.wait()

        _until(result.exists)
        _until(lambda: bool(result.read_text()))
    finally:
        process.kill()
        process.wait()
        if pidfile.is_file() and not result.exists():
            with contextlib.suppress(ProcessLookupError, ValueError):
                os.kill(int(pidfile.read_text()), signal.SIGKILL)
    assert result.read_text().startswith(
        "2 [LISTEN agent=worker-1] the chat that started it is gone"
    )
    assert f"process {process.pid} ended" in result.read_text()


@pytest.mark.parametrize(
    ("rows", "expected"),
    [
        ("{me} 1 python\n1 0 /sbin/launchd", ([], True)),
        ("{me} 900 python\n900 1 /usr/lib/systemd/systemd\n1 0 systemd", ([900], True)),
        # In a container the chat's own shell can be pid 1.
        ("{me} 1 python\n1 0 /bin/sh", ([], False)),
        ("{me} 900 python\n900 1 zsh\n1 0 launchd", ([900], False)),
    ],
)
def test_a_parent_that_adopts_orphans_means_the_starter_is_gone(
    monkeypatch: pytest.MonkeyPatch, rows: str, expected: tuple[list[int], bool]
) -> None:
    out = rows.format(me=os.getpid())
    monkeypatch.setattr(
        listen.subprocess, "run", lambda *_a, **_k: subprocess.CompletedProcess([], 0, out)
    )

    assert listen._starters() == expected


def test_a_listener_whose_shell_exited_at_once_stops(tmp_path: Path) -> None:
    """``bash -c "agentplane listen &"``: the shell is gone before the listener looks."""
    state, result, own = tmp_path / "state", tmp_path / "result", tmp_path / "parent"
    state.mkdir()
    late = (
        "import os, sys, time; time.sleep(0.5); from pathlib import Path; "
        "Path(sys.argv[3]).write_text(str(os.getppid())); "
    )
    shell = '"$1" -c "$2" "$3" "$4" "$5" >/dev/null 2>&1 &'
    subprocess.run(  # noqa: S603
        ["/bin/sh", "-c", shell, "sh", sys.executable, late + _LISTENER, state, result, own],
        check=True,
    )
    _until(lambda: own.is_file() and bool(own.read_text()))
    adopter = subprocess.run(  # noqa: S603
        ["ps", "-o", "comm=", "-p", own.read_text()],  # noqa: S607
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    if adopter.rsplit("/", 1)[-1] not in listen._ADOPTERS:
        pidfile = listen.listener_pid_path(state, "worker-1")
        _until(pidfile.is_file)
        os.kill(int(pidfile.read_text()), signal.SIGKILL)
        pytest.skip(f"this system hands orphans to {adopter}")

    _until(lambda: result.is_file() and bool(result.read_text()), 30)

    assert result.read_text().startswith("2 [LISTEN agent=worker-1] whatever started it")
