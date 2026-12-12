"""Fixtures for isolated e2e runs (temp repo + config; no shared board)."""

from __future__ import annotations

import socket
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest

from agentplane.cli.compose import DaemonRuntime, build_daemon
from agentplane.cli.project import ensure_bearer_token

PROJECT_ID = "five-min"
PROJECT_NAME = "Five Minute Demo"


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


@pytest.fixture
def e2e_daemon(e2e_workspace: dict[str, object]) -> Iterator[DaemonRuntime]:
    """Start the real daemon on the workspace port; stop it after the test.

    Stand-in for ``agentplane serve --detach`` until A3 lands (same composition
    root as ``serve``).
    """
    cfg = e2e_workspace["cfg"]
    port = e2e_workspace["port"]
    assert isinstance(cfg, Path)
    assert isinstance(port, int)
    ensure_bearer_token(cfg, port=port)
    runtime = build_daemon(port=port, config_path=cfg, interval_s=60.0)
    runtime.start_background()
    try:
        yield runtime
    finally:
        runtime.stop()
