"""Tests for login/user daemon autostart helpers."""

from __future__ import annotations

import io
import shlex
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
from agentplane.cli.project import default_config_path, load_user_config, set_daemon_autostart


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

    assert outcome["skipped"] is True and "init --autostart" in outcome["detail"]
    assert installed == []
    assert load_user_config(config)["daemon"]["autostart"] is True


@pytest.mark.parametrize("system", ["Darwin", "Linux"])
def test_another_existing_config_is_refused_without_replace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, system: str
) -> None:
    plist, called = _launchd(monkeypatch, tmp_path, real_home=tmp_path)
    unit = plist if system == "Darwin" else tmp_path / ".config" / "systemd" / "user" / "a.service"
    real_cfg = tmp_path / "real.toml"
    scratch_cfg = tmp_path / "scratch.toml"
    real_cfg.write_text("", encoding="utf-8")
    scratch_cfg.write_text("", encoding="utf-8")

    first = install_autostart(config_path=real_cfg, system=system, bin_path="/bin/ap")
    assert first["ok"] is True
    before = unit.read_text(encoding="utf-8")
    called.clear()

    refused = install_autostart(config_path=scratch_cfg, system=system, bin_path="/bin/ap")
    assert refused["ok"] is False
    assert refused["detail"] == (
        f"the login item starts agentplane with {real_cfg.resolve()}; "
        "it stays; to change it: agentplane init --autostart"
    )
    assert unit.read_text(encoding="utf-8") == before
    assert called == []

    same = install_autostart(config_path=real_cfg, system=system, bin_path="/bin/ap")
    assert same["ok"] is True

    replaced = install_autostart(
        config_path=scratch_cfg, system=system, bin_path="/bin/ap", replace=True
    )
    assert replaced["ok"] is True
    assert autostart_config(unit) == scratch_cfg.resolve()


@pytest.mark.parametrize("system", ["Darwin", "Linux"])
def test_dead_config_is_replaced_and_default_config_is_protected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, system: str
) -> None:
    plist, _called = _launchd(monkeypatch, tmp_path, real_home=tmp_path)
    unit = plist if system == "Darwin" else tmp_path / ".config" / "systemd" / "user" / "a.service"
    default_cfg = tmp_path / "default.toml"
    default_cfg.write_text("", encoding="utf-8")
    monkeypatch.setattr(autostart_mod, "default_config_path", lambda: default_cfg)
    scratch_cfg = tmp_path / "scratch.toml"
    scratch_cfg.write_text("", encoding="utf-8")

    # Unit written for default config (None) protects against scratch config.
    assert install_autostart(config_path=None, system=system, bin_path="/bin/ap")["ok"] is True
    refused = install_autostart(config_path=scratch_cfg, system=system, bin_path="/bin/ap")
    assert refused["ok"] is False
    assert str(default_cfg.resolve()) in refused["detail"]

    # When the config named by the unit no longer exists, the dead item is replaced.
    dead_cfg = tmp_path / "dead.toml"
    dead_cfg.write_text("", encoding="utf-8")
    assert (
        install_autostart(config_path=dead_cfg, system=system, bin_path="/bin/ap", replace=True)[
            "ok"
        ]
        is True
    )
    dead_cfg.unlink()
    replaced = install_autostart(config_path=scratch_cfg, system=system, bin_path="/bin/ap")
    assert replaced["ok"] is True
    assert autostart_config(unit) == scratch_cfg.resolve()


def test_a_trial_config_installs_no_login_item_unless_autostart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    installed: list[object] = []
    monkeypatch.setattr(
        "agentplane.cli.main.install_autostart",
        lambda **kwargs: installed.append(kwargs) or {"ok": True, "skipped": False},
    )
    scratch = tmp_path / "scratch config.toml"
    quoted = shlex.quote(str(scratch.resolve()))
    outcome = _init_autostart(config_path=scratch, yes=True, force=False, skip=False)
    assert outcome["skipped"] is True
    assert installed == []
    assert outcome["next"] == f"agentplane --config {quoted} init --autostart"
    forced = _init_autostart(config_path=scratch, yes=False, force=True, skip=False)
    assert forced["ok"] is True
    assert installed


def test_the_default_config_still_installs_the_login_item_with_yes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    installed: list[object] = []
    monkeypatch.setattr(
        "agentplane.cli.main.install_autostart",
        lambda **kwargs: installed.append(kwargs) or {"ok": True, "skipped": False},
    )
    outcome = _init_autostart(config_path=default_config_path(), yes=True, force=False, skip=False)
    assert outcome["ok"] is True
    assert installed
