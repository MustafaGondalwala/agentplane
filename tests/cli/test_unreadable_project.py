"""One project whose folder cannot be read is named, and the others still work."""

from __future__ import annotations

import json
import logging
import os
import platform
import shutil
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from agentplane.api.errors import ForbiddenError
from agentplane.api.routes import ApiRouter
from agentplane.cli import autostart as autostart_mod
from agentplane.cli.main import main
from agentplane.cli.project import (
    ProjectIdInUseError,
    add_project,
    list_projects,
    resolve_project,
    unreadable_reason,
)
from agentplane.scheduler.loop import DaemonScheduler
from agentplane.storage.db import write_connection

_DENIED = ["repo", "parent", "state", "database"]
_BROKEN = ["looping-state", "looping-repo", *_DENIED]
# The checks of doctor that open files of the project itself.
_OPENS_THE_PROJECT = {"client", "hooks", "listeners", "schema", "roles"}


@pytest.fixture(autouse=True)
def _temporary_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))


class _Board:
    """Two registered projects with a database each: ``good``, and ``bad`` to break."""

    def __init__(self, root: Path) -> None:
        self.cfg = root / "config.toml"
        self.good = root / "good"
        self.bad = root / "work" / "bad"
        self._locked: list[tuple[Path, int]] = []
        for repo in (self.good, self.bad):
            repo.mkdir(parents=True)
            with write_connection(add_project(repo, config_path=self.cfg).state_dir):
                pass

    def lock(self, path: Path) -> None:
        if os.geteuid() == 0:
            pytest.skip("root reads a folder whatever its mode")
        self._locked.append((path, path.stat().st_mode))
        path.chmod(0)

    def unlock(self) -> None:
        while self._locked:
            path, mode = self._locked.pop()
            path.chmod(mode)

    def break_bad(self, how: str) -> None:
        state = self.bad / ".agentplane"
        if how == "looping-state":
            shutil.rmtree(state)
            state.symlink_to(".agentplane")
        elif how == "looping-repo":
            shutil.rmtree(self.bad)
            self.bad.symlink_to("bad")
        else:
            targets = {
                "repo": self.bad,
                "parent": self.bad.parent,
                "state": state,
                "database": state / "plane.db",
            }
            self.lock(targets[how])

    def cli(
        self, capsys: pytest.CaptureFixture[str], *argv: str, cwd: Path | None = None
    ) -> dict[str, Any]:
        capsys.readouterr()
        rc = main(["--config", str(self.cfg), "--json", *argv], env={}, cwd=cwd or self.good)
        captured = capsys.readouterr()
        stream = captured.out if rc == 0 else captured.err
        body: dict[str, Any] = json.loads(stream.strip().splitlines()[-1])
        return body


@pytest.fixture
def board(tmp_path: Path) -> Iterator[_Board]:
    made = _Board(tmp_path)
    try:
        yield made
    finally:
        made.unlock()


def _get(router: ApiRouter, path: str) -> dict[str, Any]:
    return router.handle("GET", path, auth="session").body


@pytest.mark.parametrize("how", _BROKEN)
def test_list_health_and_home_name_the_bad_project(
    board: _Board, tmp_path: Path, capsys: pytest.CaptureFixture[str], how: str
) -> None:
    board.break_bad(how)

    listed = board.cli(capsys, "project", "list")["result"]
    assert {row["id"]: row["readable"] for row in listed} == {"bad": False, "good": True}

    router = ApiRouter(config_path=board.cfg)
    health = {row["id"]: row for row in _get(router, "/v1/health")["projects"]}
    assert (health["bad"]["unreadable"], health["bad"]["db_exists"]) == (True, False)
    assert (health["good"]["unreadable"], health["good"]["db_exists"]) == (False, True)
    home = _get(router, "/v1/projects")["projects"]
    assert {row["id"]: row["readable"] for row in home} == {"bad": False, "good": True}

    third = tmp_path / "third"
    third.mkdir()
    assert add_project(third, config_path=board.cfg).id == "third"
    assert board.cli(capsys, "task", "list")["ok"] is True  # found from the current folder


@pytest.mark.parametrize("how", _BROKEN)
def test_doctor_on_a_good_project_names_the_bad_one(
    board: _Board, capsys: pytest.CaptureFixture[str], how: str
) -> None:
    board.break_bad(how)

    body = board.cli(capsys, "--project", "good", "doctor")

    checks = {item["name"]: item for item in body["error"]["details"]["checks"]}
    assert checks["projects"]["ok"] is False
    assert checks["projects"]["detail"].startswith("cannot read project bad (")
    assert str(board.good) not in checks["projects"]["detail"]
    assert set(checks) >= _OPENS_THE_PROJECT


@pytest.mark.parametrize("how", ["looping-repo", *_DENIED])
def test_doctor_on_the_unreadable_project_finishes(
    board: _Board, capsys: pytest.CaptureFixture[str], how: str
) -> None:
    board.break_bad(how)

    body = board.cli(capsys, "--project", "bad", "doctor")

    assert body["error"]["code"] == "doctor"
    checks = {item["name"]: item for item in body["error"]["details"]["checks"]}
    assert checks["projects"]["ok"] is False
    assert "cannot read project bad (" in checks["projects"]["detail"]
    assert not _OPENS_THE_PROJECT & set(checks)


def test_doctor_finishes_from_inside_a_repository_with_a_locked_state_folder(
    board: _Board, capsys: pytest.CaptureFixture[str]
) -> None:
    board.break_bad("state")

    for argv, cwd in (
        (["doctor"], board.bad),
        (["--project", str(board.bad), "doctor"], board.good),
    ):
        body = board.cli(capsys, *argv, cwd=cwd)

        assert body["error"]["code"] == "doctor"
        assert "cannot read project bad (" in body["error"]["message"]


def test_doctor_with_every_project_readable_passes_the_projects_check(
    board: _Board, capsys: pytest.CaptureFixture[str]
) -> None:
    shutil.rmtree(board.bad)  # a project whose folder is gone is not one that cannot be read

    body = board.cli(capsys, "--project", "good", "doctor")

    checks = {item["name"]: item for item in body["error"]["details"]["checks"]}
    assert checks["projects"]["ok"] is True
    assert unreadable_reason(board.bad / ".agentplane") == ""


@pytest.mark.parametrize("how", _BROKEN)
def test_the_sweep_skips_the_bad_project_and_logs_it_once(
    board: _Board, caplog: pytest.LogCaptureFixture, how: str
) -> None:
    board.break_bad(how)
    scheduler = DaemonScheduler(config_path=board.cfg)

    with caplog.at_level(logging.WARNING):
        first = scheduler.tick_once()["projects"]
        second = scheduler.tick_once()["projects"]

    assert first["bad"] == second["bad"] == {"skipped": "unreadable"}
    assert "monitor" in second["good"]
    said = [r for r in caplog.records if "cannot be read" in r.getMessage()]
    assert len([r for r in said if r.name == "agentplane.scheduler.loop"]) == 1


def test_the_sweep_says_so_again_when_a_project_breaks_a_second_time(
    board: _Board, caplog: pytest.LogCaptureFixture
) -> None:
    scheduler = DaemonScheduler(config_path=board.cfg)

    with caplog.at_level(logging.WARNING):
        board.break_bad("state")
        scheduler.tick_once()
        board.unlock()
        assert "monitor" in scheduler.tick_once()["projects"]["bad"]
        board.break_bad("state")
        scheduler.tick_once()

    said = [r for r in caplog.records if r.name == "agentplane.scheduler.loop"]
    assert len([r for r in said if "cannot be read" in r.getMessage()]) == 2


def test_a_looping_state_link_is_still_refused_as_a_symlink(board: _Board) -> None:
    board.break_bad("looping-state")

    with pytest.raises(ForbiddenError, match="is a symlink"):
        resolve_project(project_arg="bad", env={}, config_path=board.cfg)


@pytest.mark.parametrize("how", ["repo", "parent"])
def test_a_folder_that_may_not_be_looked_into_is_not_registered(
    board: _Board, tmp_path: Path, how: str
) -> None:
    other = tmp_path / "shut" / "other"
    other.mkdir(parents=True)
    board.lock(other if how == "repo" else other.parent)

    with pytest.raises(PermissionError):
        add_project(other, config_path=board.cfg)

    assert [record.id for record in list_projects(board.cfg)] == ["bad", "good"]


def test_the_id_of_a_locked_project_is_not_given_to_another(board: _Board, tmp_path: Path) -> None:
    board.break_bad("parent")
    other = tmp_path / "other"
    other.mkdir()

    with pytest.raises(ProjectIdInUseError, match="belongs to"):
        add_project(other, project_id="bad", config_path=board.cfg)


@pytest.mark.parametrize("how", ["parent", "looping-repo"])
def test_uninstall_keeps_the_login_item_while_another_project_is_unreadable(
    board: _Board,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    how: str,
) -> None:
    units = {"launchd": tmp_path / "unit.plist", "systemd": tmp_path / "unit.service"}
    paths: Callable[[], dict[str, Path]] = lambda: units  # noqa: E731
    monkeypatch.setattr(autostart_mod, "autostart_paths", paths)
    monkeypatch.setattr("agentplane.cli.main.autostart_paths", paths)
    removed: list[bool] = []
    monkeypatch.setattr(
        "agentplane.cli.main.uninstall_autostart",
        lambda: removed.append(True) or {"ok": True, "removed": []},
    )
    autostart_mod.install_autostart(
        config_path=board.cfg, system=platform.system(), bin_path="/bin/ap", run=False
    )
    board.break_bad(how)

    body = board.cli(capsys, "--project", "good", "uninstall")

    assert body["ok"] is True
    assert removed == []  # it may still be there, so it may still need the daemon
