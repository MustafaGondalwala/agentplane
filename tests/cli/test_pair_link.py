"""The dashboard pair link reaches a terminal and never a file (ADR-0002 §8)."""

from __future__ import annotations

import contextlib
import http.client
import io
import json
import os
import re
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

from agentplane.cli.main import main as cli_main
from agentplane.cli.project import load_user_config
from agentplane.cli.serve import dashboard_main, port_open, start_detached
from agentplane.cli.serve import main as serve_main


class _Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _stop(pid: int) -> None:
    os.kill(pid, signal.SIGTERM)
    deadline = time.monotonic() + 8.0
    while time.monotonic() < deadline:
        try:
            if os.waitpid(pid, os.WNOHANG)[0]:
                return
        except ChildProcessError:
            return
        time.sleep(0.05)
    os.kill(pid, signal.SIGKILL)


def _stop_if_running(pid: int) -> None:
    with contextlib.suppress(OSError):
        _stop(pid)


def _pair(port: int, code: str) -> int:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.request("POST", "/v1/auth/pair", body=json.dumps({"code": code}))
        return conn.getresponse().status
    finally:
        conn.close()


def test_a_detached_daemon_prints_the_link_to_the_terminal_only(tmp_path: Path) -> None:
    cfg = tmp_path / "config.toml"
    port = _free_port()
    terminal = _Terminal()

    started = start_detached(
        port=port, config_path=cfg, interval_s=60.0, wait_s=60.0, link_to=terminal
    )
    try:
        assert started["ok"] is True, started
        match = re.search(r"/pair#(\S+)", terminal.getvalue())
        assert match is not None, terminal.getvalue()
        code = match.group(1)
        assert code not in json.dumps(started)
        assert _pair(port, code) == 200
        written = [path for path in tmp_path.rglob("*") if path.is_file()]
        assert all(code.encode() not in path.read_bytes() for path in written)
        assert "/pair#" not in (tmp_path / "daemon.log").read_text(encoding="utf-8")
    finally:
        _stop(started["pid"])


def test_a_running_daemon_says_how_to_get_a_new_link(tmp_path: Path) -> None:
    cfg = tmp_path / "config.toml"
    port = _free_port()

    # No terminal, as under the login item.
    started = start_detached(port=port, config_path=cfg, interval_s=60.0, wait_s=60.0)
    try:
        assert started["ok"] is True, started
        steps = "run in a terminal: agentplane dashboard"
        # Asked on the default port, as init and a bare ``serve --detach`` may be.
        again = start_detached(port=8766, config_path=cfg, link_to=_Terminal())
        assert again["already"] is True
        assert f"{steps} --port {port} --config {cfg}" in again["detail"]
        assert steps in (tmp_path / "daemon.log").read_text(encoding="utf-8")
    finally:
        _stop(started["pid"])


def test_restart_replaces_the_daemon_and_prints_a_new_link(tmp_path: Path) -> None:
    cfg = tmp_path / "config.toml"
    port = _free_port()
    started = start_detached(port=port, config_path=cfg, interval_s=60.0, wait_s=60.0)
    pids = [started["pid"]]
    try:
        terminal = _Terminal()
        again = start_detached(
            port=port,
            config_path=cfg,
            interval_s=60.0,
            wait_s=60.0,
            link_to=terminal,
            restart=True,
        )
        assert again["ok"] is True, again
        assert again["already"] is False
        assert again["pid"] != started["pid"]
        pids.append(again["pid"])
        match = re.search(r"/pair#(\S+)", terminal.getvalue())
        assert match is not None, terminal.getvalue()
        assert _pair(port, match.group(1)) == 200
    finally:
        for pid in pids:
            _stop_if_running(pid)


def test_restart_without_a_terminal_leaves_the_daemon_running(tmp_path: Path) -> None:
    cfg = tmp_path / "config.toml"
    port = _free_port()
    started = start_detached(port=port, config_path=cfg, interval_s=60.0, wait_s=60.0)
    try:
        for link_to in (None, io.StringIO()):
            again = start_detached(port=port, config_path=cfg, link_to=link_to, restart=True)
            assert again["ok"] is False
            assert again["pid"] == started["pid"]
            assert "nothing was stopped" in again["detail"]
            assert port_open(port)
    finally:
        _stop(started["pid"])


def test_restart_with_no_daemon_starts_one(tmp_path: Path) -> None:
    cfg = tmp_path / "config.toml"
    started = start_detached(
        port=_free_port(),
        config_path=cfg,
        interval_s=60.0,
        wait_s=60.0,
        link_to=_Terminal(),
        restart=True,
    )
    try:
        assert started["ok"] is True, started
        assert started["already"] is False
    finally:
        _stop(started["pid"])


def test_restart_stops_nothing_when_the_recorded_pid_does_not_answer(tmp_path: Path) -> None:
    cfg = tmp_path / "config.toml"
    other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        (tmp_path / "daemon.pid").write_text(f"{other.pid}\n", encoding="utf-8")
        outcome = start_detached(
            port=_free_port(), config_path=cfg, link_to=_Terminal(), restart=True
        )
        assert outcome["ok"] is False
        assert "nothing was stopped" in outcome["detail"]
        assert other.poll() is None
    finally:
        other.kill()
        other.wait()


def test_restart_signals_nothing_when_another_program_holds_the_port(tmp_path: Path) -> None:
    # A stale pidfile whose pid now belongs to another program, and any listener on the port.
    cfg = tmp_path / "config.toml"
    other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        try:
            (tmp_path / "daemon.pid").write_text(f"{other.pid}\n", encoding="utf-8")
            outcome = start_detached(
                port=int(listener.getsockname()[1]),
                config_path=cfg,
                link_to=_Terminal(),
                restart=True,
            )
            assert outcome["ok"] is False
            assert "nothing was stopped" in outcome["detail"]
            assert other.poll() is None
        finally:
            other.kill()
            other.wait()


@pytest.mark.parametrize("extra", [[], ["--detach", "--rotate"]], ids=["foreground", "rotate"])
def test_restart_goes_only_with_detach(
    tmp_path: Path, extra: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    argv = ["--restart", "--config", str(tmp_path / "config.toml"), *extra]
    assert serve_main(argv) == 2
    assert "--restart goes with --detach" in capsys.readouterr().err


def test_start_detached_ignores_an_earlier_daemon_log_banner(tmp_path: Path) -> None:
    cfg = tmp_path / "config.toml"
    log = tmp_path / "daemon.log"
    log.write_text("Dashboard link not written: stdout is not a terminal.\n", encoding="utf-8")
    port = _free_port()

    started = start_detached(port=port, config_path=cfg, interval_s=60.0, wait_s=60.0)
    try:
        assert started["ok"] is True, started
        steps = "run in a terminal: agentplane dashboard"
        again = start_detached(port=8766, config_path=cfg, link_to=_Terminal())
        assert again["already"] is True
        assert f"{steps} --port {port} --config {cfg}" in again["detail"]
        assert steps in log.read_text(encoding="utf-8")
    finally:
        _stop(started["pid"])


def test_a_redirected_foreground_daemon_writes_no_link(tmp_path: Path) -> None:
    cfg = tmp_path / "config.toml"
    port = _free_port()
    log = tmp_path / "serve.log"
    argv = [sys.executable, "-m", "agentplane.cli.serve", "--port", str(port), "--config", str(cfg)]
    with log.open("wb") as out:
        proc = subprocess.Popen(argv, stdout=out, stderr=out)  # noqa: S603
    try:
        deadline = time.monotonic() + 30.0
        while "Dashboard link" not in log.read_text(encoding="utf-8"):
            assert time.monotonic() < deadline and proc.poll() is None
            time.sleep(0.05)
        assert port_open(port) and load_user_config(cfg)["daemon"]["port"] == port
        assert "/pair#" not in log.read_text(encoding="utf-8")
    finally:
        proc.terminate()
        proc.wait(timeout=8.0)


def test_a_fake_browser_gets_the_link_once_in_a_terminal(tmp_path: Path) -> None:
    cfg = tmp_path / "config.toml"
    port = _free_port()
    opened: list[str] = []

    def opener(url: str) -> bool:
        opened.append(url)
        return True

    terminal = _Terminal()
    started = start_detached(
        port=port,
        config_path=cfg,
        interval_s=60.0,
        wait_s=60.0,
        link_to=terminal,
        restart=True,
        opener=opener,
    )
    try:
        assert started["ok"] is True, started
        assert started["opened"] is True
        assert len(opened) == 1
        assert opened[0] in terminal.getvalue()
        match = re.search(r"/pair#(\S+)", opened[0])
        assert match is not None
        assert _pair(port, match.group(1)) == 200
    finally:
        _stop(started["pid"])


def test_dashboard_without_a_terminal_stops_nothing_and_opens_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg = tmp_path / "config.toml"
    port = _free_port()
    opened: list[str] = []
    started = start_detached(port=port, config_path=cfg, interval_s=60.0, wait_s=60.0)
    try:
        monkeypatch.setattr(
            "agentplane.cli.serve.open_dashboard_link",
            lambda url: opened.append(url) or True,
        )
        rc = dashboard_main(["--port", str(port), "--config", str(cfg)])
        err = capsys.readouterr().err
        assert rc == 1
        assert "nothing was stopped" in err
        assert "run in a terminal: agentplane dashboard" in err
        assert opened == []
        assert port_open(port)
        assert started["pid"] == int((tmp_path / "daemon.pid").read_text(encoding="utf-8").strip())
    finally:
        _stop(started["pid"])


def test_dashboard_says_so_when_the_browser_does_not_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg = tmp_path / "config.toml"
    port = _free_port()
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    monkeypatch.setattr("agentplane.cli.serve.open_dashboard_link", lambda url: False)
    rc = dashboard_main(["--port", str(port), "--config", str(cfg)])
    out = capsys.readouterr().out
    pid = int((tmp_path / "daemon.pid").read_text(encoding="utf-8").strip())
    try:
        assert rc == 0
        assert "Open dashboard: http://127.0.0.1:" in out
        assert "/pair#" in out
        assert "The browser did not open. Open the link above." in out
    finally:
        _stop_if_running(pid)


def test_cli_dashboard_opens_the_browser_with_the_printed_link(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg = tmp_path / "config.toml"
    port = _free_port()
    opened: list[str] = []
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    monkeypatch.setattr(
        "agentplane.cli.serve.open_dashboard_link",
        lambda url: opened.append(url) or True,
    )
    rc = cli_main(["--config", str(cfg), "dashboard", "--port", str(port)])
    out = capsys.readouterr().out
    pid_path = tmp_path / "daemon.pid"
    pid = int(pid_path.read_text(encoding="utf-8").strip()) if pid_path.is_file() else 0
    try:
        assert rc == 0, out
        assert len(opened) == 1
        assert opened[0] in out
        match = re.search(r"/pair#(\S+)", opened[0])
        assert match is not None
        assert _pair(port, match.group(1)) == 200
    finally:
        if pid:
            _stop_if_running(pid)
