"""A ``.agentplane`` that is a symlink is refused, so its target is never written or purged."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from agentplane.api.errors import ForbiddenError
from agentplane.cli.main import main
from agentplane.cli.project import add_project, resolve_project
from agentplane.scheduler.loop import DaemonScheduler
from agentplane.storage.db import write_connection


@pytest.fixture(autouse=True)
def _temporary_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """``uninstall`` removes the login item under HOME; never let it see the real one."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))


def _outside(tmp_path: Path) -> Path:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep", encoding="utf-8")
    return outside


def test_symlinked_state_dir_is_refused_on_init_add_and_resolve(tmp_path: Path) -> None:
    cfg = tmp_path / "config.toml"
    repo = tmp_path / "repo"
    repo.mkdir()
    outside = _outside(tmp_path)
    (repo / ".agentplane").symlink_to(outside, target_is_directory=True)

    for path in (repo, repo / ".agentplane"):
        with pytest.raises(ForbiddenError, match="is a symlink"):
            add_project(path, config_path=cfg)
        with pytest.raises(ForbiddenError, match="is a symlink"):
            resolve_project(project_arg=str(path), env={}, config_path=cfg)
    with pytest.raises(ForbiddenError, match="is a symlink"):
        resolve_project(env={}, cwd=repo, config_path=cfg)

    assert main(["--config", str(cfg), "init", str(repo)], env={}, cwd=repo) != 0
    assert sorted(item.name for item in outside.iterdir()) == ["keep.txt"]


def test_purge_keeps_the_target_when_a_registered_state_dir_becomes_a_symlink(
    tmp_path: Path,
) -> None:
    cfg = tmp_path / "config.toml"
    repo = tmp_path / "repo"
    repo.mkdir()
    add_project(repo, project_id="demo", config_path=cfg)
    outside = _outside(tmp_path)
    (repo / ".agentplane").symlink_to(outside, target_is_directory=True)

    argv = ["--config", str(cfg), "--project", "demo", "uninstall", "--purge"]
    assert main(argv, env={}, cwd=tmp_path) != 0
    assert (outside / "keep.txt").read_text(encoding="utf-8") == "keep"


@pytest.mark.parametrize("verb", [["scan"], ["index"], ["search", "x"]], ids=lambda v: v[0])
def test_path_verbs_refuse_a_symlinked_state_dir(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], verb: list[str]
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    outside = _outside(tmp_path)
    (repo / ".agentplane").symlink_to(outside, target_is_directory=True)
    argv = ["--config", str(tmp_path / "config.toml"), *verb, str(repo)]

    assert main(argv, env={}, cwd=tmp_path) != 0
    assert "is a symlink" in capsys.readouterr().err
    assert sorted(item.name for item in outside.iterdir()) == ["keep.txt"]


def test_search_eval_refuses_a_symlinked_state_dir(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "notes.md").write_text("# Notes\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(repo)], check=True)  # noqa: S603, S607
    outside = _outside(tmp_path)
    (repo / ".agentplane").symlink_to(outside, target_is_directory=True)
    queries = tmp_path / "queries.jsonl"
    queries.write_text('{"q": "notes", "expect": ["notes.md"]}\n', encoding="utf-8")
    argv = ["--config", str(tmp_path / "config.toml"), "search-eval", str(queries), str(repo)]

    assert main([*argv, "--provider", "none"], env={}, cwd=tmp_path) != 0
    assert "is a symlink" in capsys.readouterr().err
    assert sorted(item.name for item in outside.iterdir()) == ["keep.txt"]


def test_registered_id_is_refused_once_its_state_dir_is_a_symlink(tmp_path: Path) -> None:
    cfg = tmp_path / "config.toml"
    repo = tmp_path / "repo"
    repo.mkdir()
    add_project(repo, project_id="demo", config_path=cfg)
    outside = _outside(tmp_path)
    with write_connection(outside):
        pass
    (repo / ".agentplane").symlink_to(outside, target_is_directory=True)

    with pytest.raises(ForbiddenError, match="is a symlink"):
        resolve_project(project_arg="demo", env={}, config_path=cfg)
    assert DaemonScheduler(config_path=cfg).tick_once()["projects"] == {}


def test_purge_refuses_a_state_dir_outside_the_repository(tmp_path: Path) -> None:
    cfg = tmp_path / "config.toml"
    repo = tmp_path / "repo"
    repo.mkdir()
    outside = _outside(tmp_path)
    cfg.write_text(
        f'[projects.demo]\nrepo_path = "{repo}"\nstate_dir = "{outside}"\n', encoding="utf-8"
    )

    argv = ["--config", str(cfg), "--project", "demo", "uninstall", "--purge"]
    assert main(argv, env={}, cwd=tmp_path) != 0
    assert (outside / "keep.txt").is_file()


def test_purge_removes_only_generated_state(tmp_path: Path) -> None:
    cfg = tmp_path / "config.toml"
    repo = tmp_path / "repo"
    state = repo / ".agentplane"
    (state / "knowledge").mkdir(parents=True)
    (state / "knowledge" / "entries.jsonl").write_text("{}\n", encoding="utf-8")
    (state / "modules.toml").write_text("", encoding="utf-8")
    (state / "backups" / "one").mkdir(parents=True)
    (state / "scan.json").write_text("{}", encoding="utf-8")
    add_project(repo, project_id="demo", config_path=cfg)
    with write_connection(state):
        pass

    argv = ["--config", str(cfg), "--project", "demo", "uninstall", "--purge"]
    assert main(argv, env={}, cwd=tmp_path) == 0
    assert sorted(item.name for item in state.iterdir()) == ["knowledge", "modules.toml"]
