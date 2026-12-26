"""Home says why a project could not be read, and the one step that fits the cause."""

from __future__ import annotations

import contextlib
import os
import shlex
import sqlite3
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from agentplane.cli import main as cli_main
from agentplane.cli.project import add_project
from agentplane.services import monitor
from agentplane.services.home import home_overview
from agentplane.storage.db import database_file, write_connection

_NOT_ROOT = pytest.mark.skipif(
    not hasattr(os, "geteuid") or os.geteuid() == 0, reason="needs file permissions to apply"
)


def _state(folder: Path) -> Path:
    state = folder / ".agentplane"
    state.mkdir(parents=True)
    with write_connection(state):
        pass
    return state


def _set_version(state: Path, version: int) -> None:
    conn = sqlite3.connect(str(database_file(state)))
    try:
        if version < 99:  # an older database also lacks what came later
            conn.execute("ALTER TABLE tasks DROP COLUMN for_you")
        conn.execute(f"PRAGMA user_version = {version}")
        conn.commit()
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        conn.close()


def _rows(*projects: tuple[str, Path]) -> dict[str, dict[str, Any]]:
    home = home_overview(
        [(name, name, state) for name, state in projects],
        listener_health_for=lambda _state: None,
        background_jobs=None,
    )
    return {row["id"]: row for row in home["projects"]}


@contextlib.contextmanager
def _no_access(path: Path) -> Iterator[None]:
    mode = path.stat().st_mode
    path.chmod(0)
    try:
        yield
    finally:
        path.chmod(mode)


def _assert_unreadable(row: dict[str, Any], step: str) -> None:
    assert row["readable"] is False
    assert row["unreadable_step"] == step
    assert row["open_tasks"] is None and row["master_permission"] is None


def test_an_older_database_names_the_upgrade_command(tmp_path: Path) -> None:
    state = _state(tmp_path / "demo")
    _set_version(state, 9)

    _assert_unreadable(
        _rows(("demo", state))["demo"],
        "Run agentplane upgrade --project demo in a terminal and type yes, then reload.",
    )


def test_a_newer_database_asks_for_a_newer_agentplane(tmp_path: Path) -> None:
    state = _state(tmp_path / "demo")
    _set_version(state, 99)

    _assert_unreadable(
        _rows(("demo", state))["demo"],
        "A newer agentplane made its database. Upgrade agentplane, then restart the daemon.",
    )


def test_a_damaged_database_says_restore_it(tmp_path: Path) -> None:
    state = _state(tmp_path / "demo")
    for extra in state.glob("plane.db-*"):
        extra.unlink()
    database_file(state).write_bytes(b"this is not a database" * 100)

    _assert_unreadable(
        _rows(("demo", state))["demo"],
        "Its database file is damaged. Restore .agentplane/plane.db from a copy.",
    )


@_NOT_ROOT
@pytest.mark.parametrize("target", ["folder", "file"])
def test_a_database_that_may_not_be_read_asks_for_access(tmp_path: Path, target: str) -> None:
    state = _state(tmp_path / "shut")
    other = _state(tmp_path / "demo")

    with _no_access(state if target == "folder" else database_file(state)):
        rows = _rows(("shut", state), ("demo", other))

    _assert_unreadable(
        rows["shut"],
        "agentplane may not read its database. Give it access to the .agentplane folder, "
        "then reload.",
    )
    assert rows["demo"]["readable"] is True  # one project never blanks the page


def test_a_cause_not_known_names_no_step(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state = _state(tmp_path / "demo")

    def locked(**_: Any) -> Any:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(monitor, "status", locked)

    _assert_unreadable(_rows(("demo", state))["demo"], "")


def test_a_new_and_a_healthy_project_are_readable_and_say_no_step(tmp_path: Path) -> None:
    rows = _rows(("new", tmp_path / "new" / ".agentplane"), ("demo", _state(tmp_path / "demo")))

    for row in rows.values():
        assert row["readable"] is True
        assert row["unreadable_step"] == ""


def test_the_printed_upgrade_command_makes_the_project_readable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = tmp_path / "config.toml"
    state = _state(tmp_path / "demo")
    _set_version(state, 9)
    add_project(tmp_path / "demo", project_id="demo", name="demo", config_path=config)
    step = _rows(("demo", state))["demo"]["unreadable_step"]
    command = shlex.split(step.removeprefix("Run ").partition(" in a terminal")[0])
    # A person at a terminal who types yes.
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _prompt: "yes")

    assert command[0] == "agentplane"
    assert cli_main.main(["--config", str(config), *command[1:]], env={}, cwd=tmp_path) == 0

    assert _rows(("demo", state))["demo"]["readable"] is True
