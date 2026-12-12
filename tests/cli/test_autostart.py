"""Tests for login/user daemon autostart helpers."""

from __future__ import annotations

from pathlib import Path

import pytest

from agentplane.cli import autostart as autostart_mod
from agentplane.cli.autostart import (
    autostart_config,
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


@pytest.mark.parametrize("system", ["Darwin", "Linux"])
@pytest.mark.parametrize("name", [None, "my config.toml"])
def test_a_written_unit_names_its_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, system: str, name: str | None
) -> None:
    monkeypatch.setattr(
        autostart_mod,
        "autostart_paths",
        lambda: {"launchd": tmp_path / "a.plist", "systemd": tmp_path / "a.service"},
    )
    cfg = tmp_path / name if name else None

    outcome = install_autostart(config_path=cfg, system=system, bin_path="/bin/ap", run=False)

    assert autostart_config(Path(outcome["path"])) == (cfg.resolve() if cfg else None)


def test_a_unit_without_a_command_is_refused(tmp_path: Path) -> None:
    unit = tmp_path / "a.service"
    unit.write_text("[Unit]\n", encoding="utf-8")

    with pytest.raises(ValueError, match="cannot read"):
        autostart_config(unit)
