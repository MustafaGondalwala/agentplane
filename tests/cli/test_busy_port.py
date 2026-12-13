"""A busy daemon port has a way out on first run (ticket tkt_c52de65861)."""

from __future__ import annotations

import socket
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from agentplane.cli.main import main
from agentplane.cli.project import configured_port, ensure_bearer_token
from agentplane.cli.serve import main as serve_main


@pytest.fixture
def busy_port() -> Iterator[int]:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as held:
        held.bind(("127.0.0.1", 0))
        held.listen(8)
        yield int(held.getsockname()[1])


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _fake_start(calls: list[dict[str, Any]]) -> Any:
    def start(**kwargs: Any) -> dict[str, Any]:
        calls.append(kwargs)
        return {"ok": True, "already": False, "pid": None, "detail": "skipped", "next": None}

    return start


def test_init_on_a_busy_port_writes_nothing_and_names_both_ways_out(
    tmp_path: Path, busy_port: int, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg = tmp_path / "config.toml"
    repo = tmp_path / "repo"
    repo.mkdir()
    argv = ["--config", str(cfg), "init", str(repo), "--yes", "--port", str(busy_port)]

    assert main(argv, env={}, cwd=repo) == 1

    message = capsys.readouterr().err
    assert "agentplane init --port" in message
    assert str(cfg) in message
    assert list(repo.iterdir()) == []
    assert not cfg.exists()


def test_init_port_is_saved_and_used(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr("agentplane.cli.main.start_detached", _fake_start(calls))
    monkeypatch.setattr(
        "agentplane.runtimes.client_config.ClaudeCodeWriter.detect",
        lambda _self, _repo, **_kwargs: True,
    )
    cfg = tmp_path / "config.toml"
    ensure_bearer_token(cfg, port=1)
    repo = tmp_path / "repo"
    repo.mkdir()
    port = _free_port()
    argv = ["--config", str(cfg), "init", str(repo), "--yes", "--no-autostart"]

    assert main([*argv, "--port", str(port)], env={}, cwd=repo) == 0, capsys.readouterr().err

    assert configured_port(cfg) == port
    assert calls[0]["port"] == port
    assert f"127.0.0.1:{port}/mcp/" in (repo / ".mcp.json").read_text(encoding="utf-8")


def test_init_refuses_another_port_while_the_daemon_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("agentplane.cli.main.read_daemon_pid", lambda _config: 4242)
    cfg = tmp_path / "config.toml"
    ensure_bearer_token(cfg, port=18001)

    rc = main(["--config", str(cfg), "init", str(tmp_path), "--port", "18002"], env={})

    assert rc != 0
    assert "kill 4242" in capsys.readouterr().err
    assert configured_port(cfg) == 18001


@pytest.mark.parametrize("extra", [["--detach"], []], ids=["detach", "foreground"])
def test_serve_uses_the_configured_port(
    tmp_path: Path, busy_port: int, extra: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    cfg = tmp_path / "config.toml"
    ensure_bearer_token(cfg, port=busy_port)

    assert serve_main(["--config", str(cfg), *extra]) == 1
    assert main(["--config", str(cfg), "serve", *extra], env={}, cwd=tmp_path) == 1

    message = capsys.readouterr().err
    assert f"port {busy_port} is in use" in message
    assert "agentplane init --port" in message


def test_init_rejects_a_port_out_of_range(tmp_path: Path) -> None:
    assert main(["init", str(tmp_path), "--port", "70000"], env={}) == 64
