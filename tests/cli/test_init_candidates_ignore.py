"""Init ignores knowledge/candidates.jsonl, and says when git already tracks it (ADR-0005)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from agentplane.cli.project import candidates_git_notice, ensure_state_gitignore

_LINE = "knowledge/candidates.jsonl"


def test_a_new_state_dir_ignores_candidates(tmp_path: Path) -> None:
    state = tmp_path / ".agentplane"
    state.mkdir()

    lines = ensure_state_gitignore(state).read_text(encoding="utf-8").splitlines()

    assert _LINE in lines


def test_an_older_project_gets_the_line_on_rerun(tmp_path: Path) -> None:
    state = tmp_path / ".agentplane"
    state.mkdir()
    (state / ".gitignore").write_text("plane.db*\nlocal/\n", encoding="utf-8")

    ensure_state_gitignore(state)
    text = ensure_state_gitignore(state).read_text(encoding="utf-8")

    lines = text.splitlines()
    assert _LINE in lines
    assert "local/" in lines  # earlier lines are kept
    assert lines.count(_LINE) == 1  # a second run adds nothing


def test_tracked_candidates_get_one_command_and_git_is_only_asked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[list[str]] = []

    def tracked(args: list[str], **_: object) -> subprocess.CompletedProcess[bytes]:
        calls.append(list(args))
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr("agentplane.cli.project.subprocess.run", tracked)

    notice = candidates_git_notice(tmp_path)

    assert notice == "git rm --cached .agentplane/knowledge/candidates.jsonl"
    [args] = calls
    assert "ls-files" in args
    assert "rm" not in args and "add" not in args  # read-only: git is never changed


def test_untracked_candidates_print_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def untracked(args: list[str], **_: object) -> subprocess.CompletedProcess[bytes]:
        return subprocess.CompletedProcess(args, 1)

    monkeypatch.setattr("agentplane.cli.project.subprocess.run", untracked)

    assert candidates_git_notice(tmp_path) is None


def test_without_git_there_is_no_notice(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def missing(args: list[str], **_: object) -> subprocess.CompletedProcess[bytes]:
        raise FileNotFoundError("git")

    monkeypatch.setattr("agentplane.cli.project.subprocess.run", missing)

    assert candidates_git_notice(tmp_path) is None
