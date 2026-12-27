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

from agentplane.cli.main import _only_ours, main
from agentplane.cli.serve import read_daemon_pid
from agentplane.embeddings import get_provider


@pytest.fixture(autouse=True)
def _c_toml_is_the_users_own(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The tests' ``--config`` stands for the user's config, not for a trial's."""
    monkeypatch.setattr("agentplane.cli.main.default_config_path", lambda: tmp_path / "c.toml")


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
    tail = "\n".join(lines[-5:])
    assert "agentplane join --role master" in tail
    assert "agentplane join --role worker" in tail
    assert "Commit these files: .agentplane/.gitignore .claude/settings.json .mcp.json" in tail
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
    assert _init(tmp_path) == 1
    assert "(in a terminal, --autostart adds a login item)" in capsys.readouterr().err
    assert _init(tmp_path, "--yes", "--no-autostart") == 0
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


def _footer(tmp_path: Path, capsys: pytest.CaptureFixture[str], *flags: str) -> str:
    assert _init(tmp_path, *flags) == 0
    err = capsys.readouterr().err
    return (
        err[max(0, err.index("\nNext, in the chat") - 600) :]
        if "\nNext, in the chat" in err
        else err
    )


def _listed(footer: str, start: str) -> str:
    return next((line for line in footer.splitlines() if line.startswith(start)), "")


@pytest.mark.parametrize(
    ("name", "content"),
    [
        (".mcp.json", '{"mcpServers": {"other": {"headers": {"Authorization": "Bearer S"}}}}'),
        (".claude/settings.json", '{"env": {"KEY": "S"}}'),
        ("AGENTS.md", "# Rules\n\nkey: S\n"),
    ],
)
def test_a_file_with_more_than_init_wrote_is_not_offered_for_commit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    name: str,
    content: str,
) -> None:
    _fake_daemon(monkeypatch)
    path = tmp_path / "app" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")

    footer = _footer(tmp_path, capsys, "--yes")

    assert name not in _listed(footer, "Commit these files").split()
    assert name in _listed(footer, "Check these for secrets").split()


def test_ignored_files_and_files_init_did_not_write_are_left_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _fake_daemon(monkeypatch)
    monkeypatch.setattr(sys, "stdin", io.StringIO())
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / ".mcp.json").write_text('{"mcpServers": {}}', encoding="utf-8")

    # Claude Code is not detected: the client files are not written.
    with monkeypatch.context() as patch:
        patch.setattr("agentplane.cli.main._CLAUDE.detect", lambda _repo: False)
        footer = _footer(tmp_path, capsys, "--yes")
    assert ".mcp.json" not in _listed(footer, "Commit these files")
    assert ".mcp.json" not in _listed(footer, "Check these for secrets")

    repo = tmp_path / "app"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)  # noqa: S603, S607
    (repo / ".gitignore").write_text(".mcp.json\n", encoding="utf-8")
    footer = _footer(tmp_path, capsys, "--yes")
    assert ".mcp.json" not in _listed(footer, "Commit these files")
    assert ".mcp.json" not in _listed(footer, "Check these for secrets")
    assert "AGENTS.md" in _listed(footer, "Commit these files")


_ODD = {
    ".claude/settings.json": [
        '{"hooks": {"Stop": null}}',
        '{"hooks": {"Stop": [null]}}',
        '{"hooks": {"Stop": [{"hooks": null}]}}',
        "5",
    ],
    ".mcp.json": ["null", '{"mcpServers": {"agentplane": null}}'],
}


@pytest.mark.parametrize(
    ("name", "content"), [(name, text) for name, texts in _ODD.items() for text in texts]
)
def test_odd_user_json_is_not_ours_and_does_not_crash_init(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    name: str,
    content: str,
) -> None:
    _fake_daemon(monkeypatch)
    monkeypatch.setattr(sys, "stdin", io.StringIO())
    assert _init(tmp_path, "--yes") == 0
    repo = tmp_path / "app"
    (repo / name).write_text(content, encoding="utf-8")
    assert _only_ours(repo, name, content) is False
    capsys.readouterr()

    # Without --yes init writes nothing; what it cannot merge at all it refuses as before.
    code = _init(tmp_path)

    err = capsys.readouterr().err
    assert "Traceback" not in err
    if code == 0:
        assert name not in _listed(err, "Commit these files").split()


def test_a_note_in_the_header_of_the_module_map_is_not_ours(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _fake_daemon(monkeypatch)
    repo = tmp_path / "app"
    (repo / "src" / "pkg").mkdir(parents=True)
    (repo / "src" / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(repo)], check=True)  # noqa: S603, S607
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)  # noqa: S603, S607
    name = ".agentplane/modules.toml"
    assert name in _listed(_footer(tmp_path, capsys, "--yes"), "Commit these files").split()

    path = repo / name
    first, _, rest = path.read_text(encoding="utf-8").partition("\n")
    path.write_text(f"{first} token=S\n{rest}", encoding="utf-8")
    footer = _footer(tmp_path, capsys, "--yes")

    assert name not in _listed(footer, "Commit these files").split()
    assert name in _listed(footer, "Check these for secrets").split()


def test_a_paused_search_build_says_why_and_how_to_finish(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _fake_daemon(monkeypatch)
    monkeypatch.setattr(
        "agentplane.cli.init_offers.get_provider", lambda _name: get_provider("stub")
    )
    monkeypatch.setattr("agentplane.cli.init_offers.loads_local_model", lambda _name: True)
    monkeypatch.setattr("agentplane.cli.init_offers.memory_pressure", lambda: True)
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "run.py").write_text("def run() -> None: ...\n")
    for command in (["init", "-q"], ["add", "-A"]):
        subprocess.run(["git", "-C", str(tmp_path / "app"), *command], check=True)  # noqa: S603, S607

    assert _init(tmp_path, "--yes", "--no-autostart", "--index") == 0

    repo = (tmp_path / "app").resolve()
    config = (tmp_path / "c.toml").resolve()
    err = capsys.readouterr().err
    assert "the computer is low on memory: 1 passage was not embedded" in err
    assert f"run this: agentplane --config {config} index {repo} --provider stub\n" in err


def test_the_last_lines_carry_a_config_of_its_own_and_name_the_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _fake_daemon(monkeypatch)
    monkeypatch.setattr("agentplane.cli.main.default_config_path", lambda: tmp_path / "own.toml")

    assert _init(tmp_path, "--yes", "--no-autostart") == 0

    footer = capsys.readouterr().err
    config = (tmp_path / "c.toml").resolve()
    repo = (tmp_path / "app").resolve()
    note = _listed(footer, "This board is listed only in ")
    assert f"every agentplane command needs --config {config}" in note
    assert "also the ones a join prompt prints" in note
    assert "Hooks and MCP entries do not carry it and stop with exit 66." in note
    # That daemon holds the port, so the note says to stop it before the plain init.
    assert "first stop this board's daemon, which holds the port: kill 7. Then run:" in note
    assert note.endswith(f"run: agentplane init {repo}")
    for role in ("master", "worker", "qa"):
        assert f"agentplane --config {config} join --role {role}\n" in footer


def test_the_users_own_config_keeps_the_plain_join_lines(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _fake_daemon(monkeypatch)

    footer = _footer(tmp_path, capsys, "--yes", "--no-autostart")

    assert "Next, in the chat that leads the work: agentplane join --role master\n" in footer
    assert "--config" not in footer
