"""A user config that may not be read gives one clear message and is never replaced."""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from agentplane.cli.main import main
from agentplane.cli.project import add_project
from agentplane.cli.serve import daemon_pid_path
from agentplane.cli.serve import main as serve_main

pytestmark = pytest.mark.skipif(
    not hasattr(os, "geteuid") or os.geteuid() == 0, reason="needs file permissions"
)


@pytest.fixture
def blocked(tmp_path: Path) -> Iterator[tuple[Path, Path, bytes]]:
    """A project whose user config exists and cannot be read."""
    repo = tmp_path / "repo"
    (repo / ".agentplane").mkdir(parents=True)
    config = tmp_path / "home" / "config.toml"
    add_project(repo, project_id="demo", config_path=config)
    content = config.read_bytes()
    config.chmod(0)
    yield repo, config, content
    config.chmod(0o600)


@pytest.mark.parametrize(
    "argv",
    [
        ["--as", "w1", "join", "--role", "coding"],
        ["task", "show", "--id", "t"],
        ["--as", "w1", "ask", "--to", "lead", "--question", "q"],
        ["project", "add", "."],
        ["init", "--yes"],
    ],
    ids=["join", "task show", "ask", "project add", "init"],
)
def test_commands_say_what_to_allow_and_leave_the_config(
    blocked: tuple[Path, Path, bytes], capsys: pytest.CaptureFixture[str], argv: list[str]
) -> None:
    repo, config, content = blocked

    assert main(["--config", str(config), *argv], env={}, cwd=repo) == 1

    err = capsys.readouterr().err
    assert "config_unreadable" in err and f"read {config.parent}" in err and "next:" in err
    assert "Errno" not in err and "Traceback" not in err
    config.chmod(0o600)
    assert config.read_bytes() == content


def test_doctor_reports_the_blocked_config(
    blocked: tuple[Path, Path, bytes], capsys: pytest.CaptureFixture[str]
) -> None:
    repo, config, _ = blocked
    assert main(["--config", str(config), "doctor"], env={}, cwd=repo) == 1
    assert "error [doctor]" in capsys.readouterr().err


def test_mcp_headers_says_it_too(
    blocked: tuple[Path, Path, bytes], capsys: pytest.CaptureFixture[str]
) -> None:
    repo, config, _ = blocked
    env = {"CLAUDE_CODE_MCP_SERVER_URL": "http://127.0.0.1:8765/mcp/demo"}
    assert main(["--config", str(config), "mcp-headers"], env=env, cwd=repo) == 1
    out = capsys.readouterr()
    assert out.out == "" and "access is blocked" in out.err


def test_an_unreadable_pidfile_starts_no_second_daemon(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = tmp_path / "config.toml"
    pidfile = daemon_pid_path(config)
    pidfile.write_text(f"{os.getpid()}\n", encoding="utf-8")
    pidfile.chmod(0)
    try:
        assert serve_main(["--detach", "--config", str(config)]) == 1
    finally:
        pidfile.chmod(0o600)
    assert "config_unreadable" in capsys.readouterr().err
    assert pidfile.read_text(encoding="utf-8") == f"{os.getpid()}\n"


def test_a_folder_that_may_not_be_written_starts_no_daemon(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def refuse(*_args: object) -> None:
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr("agentplane.cli.serve.os.chmod", refuse)
    monkeypatch.setattr("agentplane.cli.serve._spawn_detached", refuse)
    config = tmp_path / "config.toml"
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    assert serve_main(["--detach", "--port", str(port), "--config", str(config)]) == 1
    err = capsys.readouterr().err
    assert "config_unreadable" in err and f"write {tmp_path}" in err and "Errno" not in err
    assert not daemon_pid_path(config).exists()


@pytest.mark.skipif(shutil.which("sandbox-exec") is None, reason="macOS only")
def test_under_a_real_sandbox(tmp_path: Path) -> None:
    repo = tmp_path.resolve() / "repo"
    (repo / ".agentplane").mkdir(parents=True)
    home = tmp_path.resolve() / "home"
    add_project(repo, project_id="demo", config_path=home / "config.toml")
    profile = (
        "(version 1)(allow default)(deny network-outbound)"
        f'(deny file-read* file-write* (subpath "{home}"))'
    )
    run = "import sys; from agentplane.cli.main import main; sys.exit(main())"
    command = [sys.executable, "-c", run, "--config", str(home / "config.toml")]
    done = subprocess.run(  # noqa: S603
        ["sandbox-exec", "-p", profile, *command, "task", "list"],  # noqa: S607
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    if "sandbox-exec: " in done.stderr:
        pytest.skip("sandbox-exec cannot run here")
    assert done.returncode == 1
    assert "config_unreadable" in done.stderr and "Traceback" not in done.stderr


@pytest.mark.skipif(shutil.which("sandbox-exec") is None, reason="macOS only")
def test_serve_detach_under_a_sandbox_that_forbids_writing(tmp_path: Path) -> None:
    home = tmp_path.resolve() / "home"
    home.mkdir()
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    profile = f'(version 1)(allow default)(deny file-write* (subpath "{home}"))'
    run = "import sys; from agentplane.cli.serve import main; sys.exit(main())"
    command = [sys.executable, "-c", run, "--detach", "--port", str(port)]
    done = subprocess.run(  # noqa: S603
        ["sandbox-exec", "-p", profile, *command, "--config", str(home / "config.toml")],  # noqa: S607
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    if "sandbox-exec: " in done.stderr:
        pytest.skip("sandbox-exec cannot run here")
    assert done.returncode == 1
    assert "config_unreadable" in done.stderr and "Errno" not in done.stderr
