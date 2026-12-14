"""End of input at an init question is a no, with no traceback (cli/main.py ``_answer``)."""

from __future__ import annotations

import json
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
