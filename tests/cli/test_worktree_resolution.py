"""A git worktree resolves to the main checkout's project (ADR-0003, K14)."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from agentplane.api.errors import ProjectRequiredError
from agentplane.cli.project import add_project, resolve_project


def _git(cwd: Path, *args: str) -> None:
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    git = shutil.which("git")
    assert git is not None
    command = [git, *identity, *args]
    subprocess.run(command, cwd=cwd, env=env, check=True, capture_output=True)  # noqa: S603


def _repo(tmp_path: Path, *, tracked_state: bool) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    if tracked_state:
        (repo / ".agentplane").mkdir()
        (repo / ".agentplane" / "modules.toml").write_text("", encoding="utf-8")
        _git(repo, "add", ".agentplane")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "init")
    return repo


@pytest.mark.parametrize("location", ["repo/.worktrees/one", "outside"])
def test_a_worktree_resolves_to_the_registered_main_checkout(tmp_path: Path, location: str) -> None:
    repo = _repo(tmp_path, tracked_state=True)
    cfg = tmp_path / "config.toml"
    add_project(repo, project_id="demo", config_path=cfg)
    tree = tmp_path / location
    _git(repo, "worktree", "add", "-q", "--detach", str(tree))
    (tree / "src").mkdir()

    for cwd in (tree, tree / "src"):
        resolved = resolve_project(env={}, cwd=cwd, config_path=cfg)
        assert (resolved.id, resolved.state_dir) == ("demo", (repo / ".agentplane").resolve())


def test_a_registered_worktree_keeps_its_own_project(tmp_path: Path) -> None:
    repo = _repo(tmp_path, tracked_state=True)
    cfg = tmp_path / "config.toml"
    add_project(repo, project_id="demo", config_path=cfg)
    tree = tmp_path / "tree"
    _git(repo, "worktree", "add", "-q", "--detach", str(tree))
    add_project(tree, project_id="tree", config_path=cfg)

    assert resolve_project(env={}, cwd=tree, config_path=cfg).id == "tree"


def test_a_main_checkout_without_state_leaves_the_worktrees_own(tmp_path: Path) -> None:
    repo = _repo(tmp_path, tracked_state=False)
    tree = tmp_path / "tree"
    _git(repo, "worktree", "add", "-q", "--detach", str(tree))
    (tree / ".agentplane").mkdir()
    cfg = tmp_path / "config.toml"

    resolved = resolve_project(env={}, cwd=tree, config_path=cfg)
    assert resolved.state_dir == (tree / ".agentplane").resolve()


def test_a_copied_git_file_does_not_reach_another_checkouts_board(tmp_path: Path) -> None:
    repo = _repo(tmp_path, tracked_state=True)
    tree = tmp_path / "tree"
    _git(repo, "worktree", "add", "-q", "--detach", str(tree))
    copy = tmp_path / "copy"
    copy.mkdir()
    shutil.copy(tree / ".git", copy / ".git")

    with pytest.raises(ProjectRequiredError):
        resolve_project(env={}, cwd=copy, config_path=tmp_path / "config.toml")
