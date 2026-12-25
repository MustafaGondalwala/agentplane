"""The dashboard address and the human's steps for a new link, never a login link (ADR-0002 §8)."""

from __future__ import annotations

from pathlib import Path

import pytest

from agentplane.cli import main as cli_main


def test_doctor_gives_the_dashboard_address_and_the_human_steps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli_main, "read_daemon_pid", lambda config_path: 4242)
    monkeypatch.setattr(cli_main, "configured_port", lambda config_path: 18794)

    check = cli_main._doctor_dashboard(tmp_path / "config.toml")

    assert check["name"] == "dashboard"
    assert check["ok"] is True
    assert "http://127.0.0.1:18794/" in check["detail"]
    assert "run in a terminal: agentplane serve --detach --restart" in check["detail"]
    assert "kill" not in check["detail"]
    assert "pair#" not in check["detail"]


def test_doctor_says_there_is_no_dashboard_without_a_daemon(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli_main, "read_daemon_pid", lambda config_path: None)

    check = cli_main._doctor_dashboard(tmp_path / "config.toml")

    assert check["ok"] is True
    assert "no daemon running" in check["detail"]
