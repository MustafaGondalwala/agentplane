"""The dashboard pair link reaches a terminal and never a file (ADR-0002 §8)."""

from __future__ import annotations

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

from agentplane.cli.project import load_user_config
from agentplane.cli.serve import port_open, start_detached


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
        steps = f"kill {started['pid']}, then run in a terminal: agentplane serve --detach"
        # Asked on the default port, as init and a bare ``serve --detach`` may be.
        again = start_detached(port=8766, config_path=cfg, link_to=_Terminal())
        assert again["already"] is True
        assert f"{steps} --port {port} --config {cfg}" in again["detail"]
        assert steps in (tmp_path / "daemon.log").read_text(encoding="utf-8")
    finally:
        _stop(started["pid"])


def test_start_detached_ignores_an_earlier_daemon_log_banner(tmp_path: Path) -> None:
    cfg = tmp_path / "config.toml"
    log = tmp_path / "daemon.log"
    log.write_text("Dashboard link not written: stdout is not a terminal.\n", encoding="utf-8")
    port = _free_port()

    started = start_detached(port=port, config_path=cfg, interval_s=60.0, wait_s=60.0)
    try:
        assert started["ok"] is True, started
        steps = f"kill {started['pid']}, then run in a terminal: agentplane serve --detach"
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
