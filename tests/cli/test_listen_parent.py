"""``listen`` waits two hours and stops when the chat that started it is gone."""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from agentplane.cli import listen
from agentplane.cli.main import build_parser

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


def test_the_default_timeout_is_two_hours() -> None:
    assert listen.DEFAULT_TIMEOUT_S == 7200
    assert build_parser().parse_args(["listen"]).timeout == 7200


def test_the_ancestors_start_at_the_parent_and_stop_before_pid_1() -> None:
    chain = listen._ancestors()

    assert chain[0] == os.getppid()
    assert all(pid > 1 for pid in chain)
    assert len(set(chain)) == len(chain)


def test_without_ps_only_the_parent_is_watched(monkeypatch: pytest.MonkeyPatch) -> None:
    def no_ps(*_args: object, **_kwargs: object) -> None:
        raise OSError("no ps")

    monkeypatch.setattr(listen.subprocess, "run", no_ps)

    assert listen._ancestors() == [os.getppid()]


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
