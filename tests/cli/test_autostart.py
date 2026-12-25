"""Tests for login/user daemon autostart helpers."""

from __future__ import annotations

import io
import subprocess
import sys
from pathlib import Path

import pytest

from agentplane.cli import autostart as autostart_mod
from agentplane.cli.autostart import (
    autostart_config,
    autostart_label,
    install_autostart,
    uninstall_autostart,
)
from agentplane.cli.main import _init_autostart
from agentplane.cli.project import load_user_config, set_daemon_autostart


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


def _launchd(
    monkeypatch: pytest.MonkeyPatch, home: Path, *, real_home: Path
) -> tuple[Path, list[str]]:
    """Units under ``home``, the password database naming ``real_home``; no real call."""
    plist = home / "Library" / "LaunchAgents" / f"{autostart_label()}.plist"
    called: list[str] = []

    def run(argv: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        called.append(argv[1])
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(
        autostart_mod,
        "autostart_paths",
        lambda: {"launchd": plist, "systemd": home / ".config" / "systemd" / "user" / "a.service"},
    )
    monkeypatch.setattr(autostart_mod, "_real_home", lambda: real_home)
    monkeypatch.setattr(autostart_mod.subprocess, "run", run)
    return plist, called


@pytest.mark.parametrize("system", ["Darwin", "Linux"])
def test_another_home_gets_no_unit_and_no_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, system: str
) -> None:
    plist, called = _launchd(monkeypatch, tmp_path / "scratch", real_home=tmp_path / "me")

    outcome = install_autostart(system=system, bin_path="/bin/ap")

    assert outcome["skipped"] is True
    assert not (tmp_path / "scratch").exists()
    assert called == [] and not plist.exists()


def test_uninstall_under_another_home_calls_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plist, called = _launchd(monkeypatch, tmp_path / "scratch", real_home=tmp_path / "me")
    install_autostart(system="Darwin", bin_path="/bin/ap", run=False)

    removed = uninstall_autostart(system="Darwin")

    assert removed["removed"] == [str(plist)]
    assert called == []


def test_a_first_install_unloads_nothing_and_a_second_replaces_its_own(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, called = _launchd(monkeypatch, tmp_path, real_home=tmp_path)

    install_autostart(system="Darwin", bin_path="/bin/ap")
    assert called == ["load"]

    install_autostart(system="Darwin", bin_path="/bin/ap")
    assert called == ["load", "unload", "load"]


def test_an_entry_agentplane_did_not_write_is_left_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plist, called = _launchd(monkeypatch, tmp_path, real_home=tmp_path)
    plist.parent.mkdir(parents=True)
    plist.write_text("mine", encoding="utf-8")

    assert install_autostart(system="Darwin", bin_path="/bin/ap")["ok"] is False
    assert uninstall_autostart(system="Darwin")["removed"] == []

    assert plist.read_text(encoding="utf-8") == "mine"
    assert called == []


@pytest.mark.parametrize("flag", ["--yes", "--autostart"])
def test_without_a_terminal_init_installs_nothing_and_keeps_the_setting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, flag: str
) -> None:
    config = tmp_path / "config.toml"
    set_daemon_autostart(True, config)
    installed: list[bool] = []
    monkeypatch.setattr(
        "agentplane.cli.main.install_autostart", lambda **_kwargs: installed.append(True)
    )
    monkeypatch.setattr(sys, "stdin", io.StringIO())

    outcome = _init_autostart(
        config_path=config, yes=flag == "--yes", force=flag == "--autostart", skip=False
    )

    assert outcome["skipped"] is True and "agentplane init --autostart" in outcome["detail"]
    assert installed == []
    assert load_user_config(config)["daemon"]["autostart"] is True
