"""init in a linked work folder writes nothing and names the main checkout."""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from agentplane.cli.main import main
from agentplane.cli.project import list_projects


def _git(cwd: Path, *args: str) -> None:
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    git = shutil.which("git")
    assert git is not None
    command = [git, *identity, *args]
    subprocess.run(command, cwd=cwd, env=env, check=True, capture_output=True)  # noqa: S603


def _repo(path: Path) -> Path:
    path.mkdir(parents=True)
    _git(path, "init", "-q")
    _git(path, "commit", "-q", "--allow-empty", "-m", "init")
    return path


@pytest.fixture
def started(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    seen: list[str] = []

    def daemon(**_kwargs: object) -> dict[str, Any]:
        seen.append("daemon")
        return {"ok": True, "already": False, "pid": None, "detail": "", "next": None}

    monkeypatch.setattr("agentplane.cli.main.start_detached", daemon)
    monkeypatch.setattr("agentplane.cli.main.port_blocked", lambda _port, _config: None)
    monkeypatch.setattr(
        "agentplane.cli.main.install_autostart", lambda **_k: {"ok": True, "skipped": True}
    )
    return seen


def _init(config: Path, path: Path, cwd: Path) -> int:
    return main(
        ["--config", str(config), "init", str(path), "--yes", "--no-autostart", "--no-scan"],
        env={},
        cwd=cwd,
    )


def test_a_new_repository_still_sets_up(
    tmp_path: Path, started: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _repo(tmp_path / "fresh")
    config = tmp_path / "config.toml"
    monkeypatch.setattr("agentplane.cli.main._CLAUDE.detect", lambda _repo: False)
    assert _init(config, repo, tmp_path) == 0
    assert (repo / ".agentplane" / "plane.db").is_file()
    assert len(list_projects(config)) == 1
    assert started == ["daemon"]


def test_a_work_folder_with_a_board_writes_nothing(
    tmp_path: Path,
    started: list[str],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = _repo(tmp_path / "main repo")
    config = tmp_path / "config.toml"
    monkeypatch.setattr("agentplane.cli.main._CLAUDE.detect", lambda _repo: False)
    assert _init(config, repo, tmp_path) == 0
    tree = tmp_path / "work folder"
    _git(repo, "worktree", "add", "-q", "--detach", str(tree))
    before = {path.relative_to(tree).as_posix() for path in tree.rglob("*")}
    rc = main(["--config", str(config), "init", str(tree)], env={}, cwd=tree)
    err = capsys.readouterr().err
    assert rc == 1
    assert {path.relative_to(tree).as_posix() for path in tree.rglob("*")} == before
    assert not (tree / ".agentplane" / "plane.db").exists()
    assert "set up already" in err
    assert shlex.quote(str(repo.resolve())) in err
    assert "work from this folder as they are" in err
    assert len(list_projects(config)) == 1
    assert started == ["daemon"]


def test_a_work_folder_without_a_board_prints_the_quoted_init(
    tmp_path: Path,
    started: list[str],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = _repo(tmp_path / "main repo")
    tree = tmp_path / "work folder"
    _git(repo, "worktree", "add", "-q", "--detach", str(tree))
    config = tmp_path / "config.toml"
    monkeypatch.setattr("agentplane.cli.main._CLAUDE.detect", lambda _repo: False)
    rc = main(["--config", str(config), "init", str(tree)], env={}, cwd=tree)
    err = capsys.readouterr().err
    quoted = shlex.quote(str(repo.resolve()))
    command = f"agentplane init {quoted}"
    assert rc == 1
    assert not (tree / ".agentplane").exists()
    assert not (repo / ".agentplane" / "plane.db").exists()
    assert command in err
    typed = shlex.split(command)
    assert typed[:2] == ["agentplane", "init"]
    assert _init(config, Path(typed[2]), tmp_path) == 0
    assert (repo / ".agentplane" / "plane.db").is_file()
    assert not (tree / ".agentplane" / "plane.db").exists()
    assert started == ["daemon"]


def test_init_in_a_subfolder_of_a_work_folder_writes_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _repo(tmp_path / "repo")
    tree = tmp_path / "tree"
    _git(repo, "worktree", "add", "-q", "--detach", str(tree))
    sub = tree / "src"
    sub.mkdir()
    config = tmp_path / "config.toml"
    rc = main(["--config", str(config), "init", str(sub)], env={}, cwd=sub)
    err = capsys.readouterr().err
    quoted = shlex.quote(str(repo.resolve()))
    assert rc == 1
    assert f"agentplane init {quoted}" in err
    assert not (sub / ".agentplane").exists()
    assert not (tree / ".agentplane").exists()


def test_init_given_a_work_folder_path_writes_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _repo(tmp_path / "repo")
    tree = tmp_path / "tree"
    _git(repo, "worktree", "add", "-q", "--detach", str(tree))
    config = tmp_path / "config.toml"
    rc = main(["--config", str(config), "init", str(tree)], env={}, cwd=tmp_path)
    err = capsys.readouterr().err
    quoted = shlex.quote(str(repo.resolve()))
    assert rc == 1
    assert f"agentplane init {quoted}" in err
    assert not (tree / ".agentplane").exists()


def test_a_new_repository_inside_a_work_folder_still_sets_up(
    tmp_path: Path, started: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _repo(tmp_path / "repo")
    tree = tmp_path / "tree"
    _git(repo, "worktree", "add", "-q", "--detach", str(tree))
    nested = _repo(tree / "nested")
    config = tmp_path / "config.toml"
    monkeypatch.setattr("agentplane.cli.main._CLAUDE.detect", lambda _repo: False)
    assert _init(config, nested, nested) == 0
    assert (nested / ".agentplane" / "plane.db").is_file()
    assert not (tree / ".agentplane" / "plane.db").exists()
    assert not (repo / ".agentplane" / "plane.db").exists()
    assert len(list_projects(config)) == 1
    assert started == ["daemon"]


def test_init_uses_the_folder_main_was_given_not_the_process_folder(
    tmp_path: Path, started: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _repo(tmp_path / "fresh")
    other = _repo(tmp_path / "other")
    tree = tmp_path / "tree"
    _git(other, "worktree", "add", "-q", "--detach", str(tree))
    config = tmp_path / "config.toml"
    monkeypatch.chdir(tree)
    monkeypatch.setattr("agentplane.cli.main._CLAUDE.detect", lambda _repo: False)
    rc = main(
        ["--config", str(config), "init", "--yes", "--no-autostart", "--no-scan"],
        env={},
        cwd=repo,
    )
    assert rc == 0
    assert (repo / ".agentplane" / "plane.db").is_file()
    assert not (tree / ".agentplane" / "plane.db").exists()
    assert not (other / ".agentplane" / "plane.db").exists()
    assert len(list_projects(config)) == 1
    assert started == ["daemon"]


def test_a_submodule_is_not_treated_as_a_work_folder(
    tmp_path: Path, started: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    parent = _repo(tmp_path / "parent")
    child = _repo(tmp_path / "child")
    _git(parent, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(child), "sub")
    submodule = parent / "sub"
    config = tmp_path / "config.toml"
    monkeypatch.setattr("agentplane.cli.main._CLAUDE.detect", lambda _repo: False)
    assert _init(config, submodule, submodule) == 0
    assert (submodule / ".agentplane" / "plane.db").is_file()
    assert not (parent / ".agentplane" / "plane.db").exists()
    assert len(list_projects(config)) == 1
    assert started == ["daemon"]
