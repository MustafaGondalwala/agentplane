"""Home says what the master may do in each project; off until the human says otherwise."""

from __future__ import annotations

from pathlib import Path

from agentplane.services.home import home_overview
from agentplane.services.roles import change_setting
from agentplane.storage.db import write_connection


def _permission(state: Path) -> object:
    home = home_overview(
        [("p", "demo", state)], listener_health_for=lambda _state: None, background_jobs=None
    )
    return home["projects"][0]["master_permission"]


def test_a_new_project_is_off(tmp_path: Path) -> None:
    assert _permission(tmp_path) == "off"
    with write_connection(tmp_path):
        pass
    assert _permission(tmp_path) == "off"


def test_home_carries_the_level_the_human_set(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        change_setting(conn, "master.permission", "approve", human_via="dashboard", now="t")
    assert _permission(tmp_path) == "approve"


def test_an_unreadable_project_is_unknown(tmp_path: Path) -> None:
    with write_connection(tmp_path):
        pass
    next(tmp_path.glob("*.db")).write_bytes(b"not a database")
    assert _permission(tmp_path) is None
