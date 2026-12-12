"""Tests for login/user daemon autostart helpers."""

from __future__ import annotations

from pathlib import Path

from agentplane.cli import autostart as autostart_mod
from agentplane.cli.autostart import (
    autostart_label,
    install_autostart,
    uninstall_autostart,
)


def test_install_launchd_writes_plist(tmp_path: Path, monkeypatch: object) -> None:
    launchd = tmp_path / "LaunchAgents" / f"{autostart_label()}.plist"
    monkeypatch.setattr(
        autostart_mod,
        "autostart_paths",
        lambda: {"launchd": launchd, "systemd": tmp_path / "unit.service"},
    )
    cfg = tmp_path / "config.toml"
    outcome = install_autostart(
        config_path=cfg,
        system="Darwin",
        bin_path="/usr/local/bin/agentplane",
        run=False,
    )
    assert outcome["ok"] is True
    assert outcome["kind"] == "launchd"
    path = Path(outcome["path"])
    assert path == launchd
    assert path.is_file()
    text = path.read_text(encoding="utf-8")
    assert autostart_label() in text
    assert "/usr/local/bin/agentplane" in text
    assert "serve" in text
    assert "--detach" in text
    assert str(cfg) in text

    removed = uninstall_autostart(system="Darwin", run=False)
    assert removed["removed"] == [str(path)]
    assert not path.exists()


def test_install_systemd_writes_unit(tmp_path: Path, monkeypatch: object) -> None:
    unit = tmp_path / "systemd" / f"{autostart_label()}.service"
    monkeypatch.setattr(
        autostart_mod,
        "autostart_paths",
        lambda: {"launchd": tmp_path / "x.plist", "systemd": unit},
    )
    outcome = install_autostart(
        system="Linux",
        bin_path="/opt/agentplane/bin/agentplane",
        run=False,
    )
    assert outcome["ok"] is True
    assert outcome["kind"] == "systemd"
    path = Path(outcome["path"])
    text = path.read_text(encoding="utf-8")
    assert "ExecStart=/opt/agentplane/bin/agentplane serve --detach" in text
    assert "WantedBy=default.target" in text
