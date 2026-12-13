"""init --yes says it installed a login item, and how to remove it (tkt_868bc02c1d)."""

from __future__ import annotations

from pathlib import Path

from agentplane.cli.main import _init_next_steps

_DAEMON = {"already": False, "detail": "daemon started (pid 1)"}


def test_an_installed_login_item_is_named_with_the_command_that_removes_it(tmp_path: Path) -> None:
    text = _init_next_steps(
        tmp_path,
        _DAEMON,
        "",
        autostart={"ok": True, "detail": "autostart unit at /x/unit"},
    )
    assert "A login item now starts the daemon at every login." in text
    # Uninstall removes this project's config, and the login item only when nothing else needs it.
    assert "agentplane uninstall removes this project's hook and MCP config" in text
    assert "no other registered project needs it" in text
    assert "To remove it" not in text


def test_no_login_item_line_when_autostart_is_skipped(tmp_path: Path) -> None:
    text = _init_next_steps(
        tmp_path,
        _DAEMON,
        "",
        autostart={"ok": True, "skipped": True, "detail": "autostart skipped (--no-autostart)"},
    )
    assert "login item" not in text


def test_no_login_item_line_when_autostart_failed(tmp_path: Path) -> None:
    text = _init_next_steps(
        tmp_path,
        _DAEMON,
        "",
        autostart={"ok": False, "detail": "autostart not supported on linux"},
    )
    assert "login item" not in text
