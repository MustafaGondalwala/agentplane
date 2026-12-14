"""Fixtures for isolated e2e runs (temp repo + config; no shared board)."""

from __future__ import annotations

import os
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

from agentplane.cli.compose import build_daemon
from agentplane.cli.project import ensure_bearer_token
from agentplane.cli.serve import read_daemon_pid

from .harness import FakeClock, Plane

PROJECT_ID = "five-min"
PROJECT_NAME = "Five Minute Demo"


def _stop_daemon(pid: int | None) -> None:
    """SIGTERM the detached daemon and wait until the pid is gone."""
    if pid is None:
        return
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    for _ in range(50):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.05)
    try:
        os.kill(pid, signal.SIGKILL)
    except ProcessLookupError:
        return


@pytest.fixture
def free_port() -> int:
    """Bind port 0 and return the OS-chosen free localhost port."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.fixture
def e2e_workspace(tmp_path: Path, free_port: int) -> Iterator[dict[str, object]]:
    """Fresh git repo and isolated user config for one e2e run."""
    # Folder name matches project id so cwd-based resolve (K14) finds the registry row.
    repo = tmp_path / PROJECT_ID
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    (repo / "README.md").write_text(f"# {PROJECT_NAME}\n", encoding="utf-8")
    cfg = tmp_path / "config.toml"
    yield {
        "repo": repo,
        "cfg": cfg,
        "port": free_port,
        "project_id": PROJECT_ID,
        "project_name": PROJECT_NAME,
        "env": {},
    }


@dataclass(frozen=True)
class StartedDaemon:
    """Port ``init`` binds with ``serve --detach``. The fixture stops that pid."""

    port: int


@pytest.fixture
def e2e_daemon(e2e_workspace: dict[str, object]) -> Iterator[StartedDaemon]:
    """Reserve a free port in the user config. ``init`` starts the detached daemon."""
    cfg = e2e_workspace["cfg"]
    port = e2e_workspace["port"]
    assert isinstance(cfg, Path)
    assert isinstance(port, int)
    ensure_bearer_token(cfg, port=port)
    try:
        yield StartedDaemon(port=port)
    finally:
        _stop_daemon(read_daemon_pid(cfg))


@pytest.fixture
def plane(
    tmp_path: Path,
    free_port: int,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[Plane]:
    """A daemon over an empty registry. ``HOME`` and the config are temporary."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv("AGENT_PLANE_DIR", raising=False)
    monkeypatch.delenv("AGENT_PLANE_AGENT_ID", raising=False)
    config = tmp_path / "config.toml"
    clock = FakeClock()
    # The port is written first, so no client in the test can fall back to the default one.
    ensure_bearer_token(config, port=free_port)
    runtime = build_daemon(port=free_port, config_path=config, clock=clock)
    runtime.server.start_background()
    try:
        yield Plane(tmp_path, config, clock, runtime, capsys)
    finally:
        runtime.stop()


@pytest.fixture
def dead_pid() -> int:
    """The pid of a process that has already exited."""
    proc = subprocess.Popen([sys.executable, "-c", ""])
    proc.wait(timeout=30.0)
    return proc.pid
