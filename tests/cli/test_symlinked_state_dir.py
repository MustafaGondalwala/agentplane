"""A ``.agentplane`` that is a symlink is refused, so its target is never written or purged."""

from __future__ import annotations

from pathlib import Path

import pytest

from agentplane.api.errors import ForbiddenError
from agentplane.cli.main import main
from agentplane.cli.project import add_project, resolve_project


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
