"""``init`` ends with what to do next, and a foreground daemon is recognised."""

from __future__ import annotations

import io
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from agentplane.cli.main import main
from agentplane.cli.serve import read_daemon_pid


class _Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


def _fake_daemon(monkeypatch: pytest.MonkeyPatch, *, already: bool = False) -> None:
    def start(**kwargs: Any) -> dict[str, Any]:
        link = kwargs["link_to"]
        if not already and link.isatty():
            link.write("Open dashboard: http://127.0.0.1:1/pair#code\n")
        detail = "daemon already running (pid 7); kill 7, then serve" if already else "started"
        return {"ok": True, "already": already, "pid": 7, "detail": detail, "next": None}

    monkeypatch.setattr("agentplane.cli.main.start_detached", start)
    monkeypatch.setattr("agentplane.cli.main.port_blocked", lambda _port, _config: None)
    monkeypatch.setattr(
        "agentplane.cli.main.install_autostart", lambda **_k: {"ok": True, "skipped": True}
    )


def _init(tmp_path: Path, *flags: str) -> int:
    repo = tmp_path / "app"
    repo.mkdir(exist_ok=True)
    (repo / ".claude").mkdir(exist_ok=True)
    argv = ["--config", str(tmp_path / "c.toml"), "init", *flags, "--id", "app", str(repo)]
    return main(argv, env={}, cwd=repo)


@pytest.mark.parametrize("terminal", [True, False])
def test_the_last_lines_say_what_to_do_next(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, terminal: bool
) -> None:
    _fake_daemon(monkeypatch)
    out, err = (_Terminal(), _Terminal()) if terminal else (io.StringIO(), io.StringIO())
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stderr", err)

    assert _init(tmp_path, "--yes") == 0

    lines = err.getvalue().rstrip().splitlines()
    assert "_footer" not in out.getvalue()
    tail = "\n".join(lines[-4:])
    assert "agentplane join --role master" in tail
    assert "agentplane join --role worker" in tail
    assert "Commit these files: AGENTS.md .mcp.json .claude/settings.json" in tail
    assert lines[-1].startswith("Open dashboard:") is terminal
    assert ("pair#" in out.getvalue() + err.getvalue()) is terminal


def test_a_running_daemon_gives_the_restart_steps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _fake_daemon(monkeypatch, already=True)
    assert _init(tmp_path, "--yes") == 0
    last = capsys.readouterr().err.rstrip().splitlines()[-1]
    assert last == "Dashboard: daemon already running (pid 7); kill 7, then serve"


def test_help_and_the_next_hint_name_the_login_item(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _fake_daemon(monkeypatch)
    monkeypatch.setattr(sys, "stdin", io.StringIO())
    assert main(["init", "--help"]) == 0
    assert "login item" in " ".join(capsys.readouterr().out.split())
    assert _init(tmp_path) == 0
    assert "--yes also installs a login item" in capsys.readouterr().err
    assert "modules.proposed.toml" in (tmp_path / "app/.agentplane/.gitignore").read_text()


def test_a_foreground_daemon_is_recorded_while_it_runs(tmp_path: Path) -> None:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    config = tmp_path / "config.toml"
    config.write_text(f"[daemon]\nport = {port}\n", encoding="utf-8")
    command = [sys.executable, "-m", "agentplane.cli.serve", "--config", str(config)]
    daemon = subprocess.Popen(  # noqa: S603
        command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=dict(os.environ)
    )
    try:
        deadline = time.monotonic() + 30
        while read_daemon_pid(config) != daemon.pid and time.monotonic() < deadline:
            time.sleep(0.05)
        assert read_daemon_pid(config) == daemon.pid
    finally:
        daemon.send_signal(signal.SIGTERM)
        daemon.wait(timeout=30)
    assert not (tmp_path / "daemon.pid").exists()
