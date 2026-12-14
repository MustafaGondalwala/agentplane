"""End of input at an init question is a no; Ctrl-C stops init. Neither prints a traceback."""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

from agentplane.cli.main import _answer, main

START = datetime(2026, 12, 6, 10, 0, tzinfo=UTC)


def _eof(_prompt: str) -> str:
    raise EOFError


@pytest.fixture(autouse=True)
def _stub_machine(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Same stubs as test_cli_main: no daemon start, no port 8766, no login item on this machine."""
    monkeypatch.setattr(
        "agentplane.cli.main.start_detached",
        lambda **_kwargs: {
            "ok": True,
            "already": False,
            "pid": None,
            "detail": "daemon start skipped in unit tests",
            "next": None,
        },
    )
    monkeypatch.setattr("agentplane.cli.main.port_blocked", lambda _port, _config: None)
    monkeypatch.setattr(
        "agentplane.cli.main.install_autostart",
        lambda **_kwargs: {"ok": True, "kind": "test", "path": str(tmp_path / "unit")},
    )
    monkeypatch.setattr(
        "agentplane.cli.main.uninstall_autostart",
        lambda **_kwargs: {"ok": True, "kind": "test", "removed": []},
    )
    monkeypatch.setattr(
        "agentplane.cli.main.autostart_paths",
        lambda: {"launchd": tmp_path / "unit", "systemd": tmp_path / "unit.service"},
    )
    monkeypatch.setattr("agentplane.cli.main.platform.system", lambda: "Darwin")


def test_ctrl_d_at_the_client_question_is_a_no_with_no_traceback(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", _eof)
    cfg = tmp_path / "config.toml"
    repo = tmp_path / "demo"
    (repo / ".claude").mkdir(parents=True)

    rc = main(
        ["--json", "--config", str(cfg), "init", str(repo), "--id", "demo"],
        env={},
        cwd=tmp_path,
        clock=lambda: START,
    )
    captured = capsys.readouterr()

    assert rc == 0
    assert "Traceback" not in captured.err
    assert "EOFError" not in captured.err
    body = json.loads(captured.out.strip().splitlines()[-1])
    assert body["result"]["client"]["skipped"] is True
    assert body["result"]["client"]["next"] == "agentplane init --yes"
    assert not (repo / ".mcp.json").exists()


@pytest.mark.parametrize(
    "question",
    [
        "Apply these client changes? [y/N] ",
        "Write modules.toml from this map? [y/N] ",
        "Install a login item so the daemon starts after reboot? [y/N] ",
    ],
)
def test_end_of_input_at_each_yes_no_question_is_an_empty_answer(
    question: str, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("builtins.input", _eof)

    assert _answer(question) == ""
    assert "Traceback" not in capsys.readouterr().err


def test_an_answer_is_stripped_and_lower_cased(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("builtins.input", lambda _prompt: "  Y ")

    assert _answer("Apply? [y/N] ") == "y"


@pytest.mark.parametrize(
    ("asked", "written"),
    [
        ("Apply these client changes", []),
        ("Write modules.toml", []),
        ("Install a login item", [".mcp.json"]),
    ],
)
def test_ctrl_c_at_an_init_question_stops_with_a_short_message(
    asked: str,
    written: list[str],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    prompts: list[str] = []

    def answer(prompt: str) -> str:
        prompts.append(prompt)
        if prompt.startswith(asked):
            raise KeyboardInterrupt
        return "y"

    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", answer)
    installed: list[bool] = []
    monkeypatch.setattr(
        "agentplane.cli.main.install_autostart", lambda **_kwargs: installed.append(True)
    )
    repo = tmp_path / "demo"
    (repo / "src" / "demo").mkdir(parents=True)
    (repo / "pyproject.toml").write_text('[project]\nname = "demo"\n', encoding="utf-8")
    (repo / "src" / "demo" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "src" / "demo" / "app.py").write_text(
        "def run() -> None:\n    pass\n", encoding="utf-8"
    )
    for cmd in (["init", "-q"], ["add", "-A"]):
        subprocess.run(["git", "-C", str(repo), *cmd], check=True)  # noqa: S603, S607
    # The module map question is asked on its own only when Claude Code is absent.
    if asked == "Write modules.toml":
        monkeypatch.setattr("agentplane.cli.main._CLAUDE.detect", lambda _repo: False)
    else:
        (repo / ".claude").mkdir()

    rc = main(
        ["--config", str(tmp_path / "config.toml"), "init", str(repo), "--id", "demo"],
        env={},
        cwd=tmp_path,
        clock=lambda: START,
    )
    captured = capsys.readouterr()

    assert prompts[-1].startswith(asked)
    assert rc == 130
    assert captured.err.endswith(
        "\ninit stopped. Nothing more was written. next: run agentplane init again\n"
    )
    assert "Traceback" not in captured.err
    assert [name for name in (".mcp.json",) if (repo / name).exists()] == written
    assert not (repo / ".agentplane" / "modules.toml").exists() or asked == "Install a login item"
    assert installed == []


def test_ctrl_c_outside_init_is_not_swallowed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def interrupt(*_args: object, **_kwargs: object) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr("agentplane.cli.main._run_command", interrupt)

    with pytest.raises(KeyboardInterrupt):
        main(["self-test"], env={}, cwd=tmp_path, clock=lambda: START)
