"""The worktree report names what can be removed and what must be kept; it deletes nothing."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[1] / ".github" / "scripts" / "worktree_report.py"
_ENV = {
    **os.environ,
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.invalid",
}


def _git(cwd: Path, *args: str) -> str:
    command = ["git", *args]
    done = subprocess.run(  # noqa: S603
        command, cwd=cwd, env=_ENV, capture_output=True, text=True, check=True
    )
    return done.stdout


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A clone whose origin/main holds one commit; worktrees are added per test."""
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    work = tmp_path / "main"
    _git(tmp_path, "clone", "-q", str(origin), str(work))
    (work / "a.txt").write_text("one\n", encoding="utf-8")
    _git(work, "add", "a.txt")
    _git(work, "commit", "-q", "-m", "first")
    _git(work, "push", "-q", "origin", "main")
    _git(work, "fetch", "-q", "origin")
    return work


def _report(repo: Path) -> dict[str, object]:
    done = subprocess.run(  # noqa: S603
        [sys.executable, str(_SCRIPT), "--repo", str(repo), "--base", "origin/main", "--json"],
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(done.stdout)


def _named(rows: list[dict[str, object]], branch: str) -> dict[str, object]:
    [row] = [row for row in rows if row["branch"] == branch]
    return row


def test_merged_clean_worktrees_are_removable_and_unsaved_work_is_kept(repo: Path) -> None:
    tmp = repo.parent
    _git(repo, "worktree", "add", "-q", "-b", "done", str(tmp / "done"), "origin/main")
    _git(repo, "worktree", "add", "-q", "-b", "dirty", str(tmp / "dirty"), "origin/main")
    (tmp / "dirty" / "a.txt").write_text("changed\n", encoding="utf-8")
    _git(repo, "worktree", "add", "-q", "-b", "unpushed", str(tmp / "unpushed"), "origin/main")
    (tmp / "unpushed" / "b.txt").write_text("x\n", encoding="utf-8")
    _git(tmp / "unpushed", "add", "b.txt")
    _git(tmp / "unpushed", "commit", "-q", "-m", "local only")
    _git(repo, "worktree", "add", "-q", "-b", "open", str(tmp / "open"), "origin/main")
    (tmp / "open" / "c.txt").write_text("y\n", encoding="utf-8")
    _git(tmp / "open", "add", "c.txt")
    _git(tmp / "open", "commit", "-q", "-m", "pushed, not merged")
    _git(tmp / "open", "push", "-q", "origin", "open")

    result = _report(repo)
    removable = {row["branch"] for row in result["removable"]}  # type: ignore[index, union-attr]
    keep = {row["branch"]: row["keep_reasons"] for row in result["keep"]}  # type: ignore[index, union-attr]

    assert "done" in removable
    assert keep["dirty"] == ["uncommitted changes"]
    assert keep["unpushed"] == ["unpushed commits", "not merged into origin/main"]
    assert keep["open"] == ["not merged into origin/main"]


def test_the_report_changes_nothing(repo: Path) -> None:
    tmp = repo.parent
    _git(repo, "worktree", "add", "-q", "-b", "done", str(tmp / "done"), "origin/main")
    before = _git(repo, "worktree", "list", "--porcelain") + _git(repo, "branch", "--list")
    _report(repo)
    after = _git(repo, "worktree", "list", "--porcelain") + _git(repo, "branch", "--list")
    assert before == after
    assert (tmp / "done").is_dir()


def test_a_branch_with_no_worktree_is_reported(repo: Path) -> None:
    _git(repo, "branch", "spare", "origin/main")
    result = _report(repo)
    assert _named(result["removable"], "spare")["kind"] == "branch"  # type: ignore[arg-type]


def test_an_ignored_file_keeps_its_worktree(repo: Path) -> None:
    tmp = repo.parent
    _git(repo, "worktree", "add", "-q", "-b", "ignored", str(tmp / "ignored"), "origin/main")
    (tmp / "ignored" / ".gitignore").write_text(".env\n", encoding="utf-8")
    _git(tmp / "ignored", "add", ".gitignore")
    _git(tmp / "ignored", "commit", "-q", "-m", "ignore env")
    _git(tmp / "ignored", "push", "-q", "origin", "ignored")
    (tmp / "ignored" / ".env").write_text("SECRET=1\n", encoding="utf-8")

    keep = {row["branch"]: row["keep_reasons"] for row in _report(repo)["keep"]}  # type: ignore[index, union-attr]
    assert "ignored files present" in keep["ignored"]


def test_a_locked_worktree_is_kept(repo: Path) -> None:
    tmp = repo.parent
    _git(repo, "worktree", "add", "-q", "-b", "locked", str(tmp / "locked"), "origin/main")
    _git(repo, "worktree", "lock", str(tmp / "locked"))

    keep = {row["branch"]: row["keep_reasons"] for row in _report(repo)["keep"]}  # type: ignore[index, union-attr]
    assert keep["locked"] == ["locked worktree"]


def test_untracked_files_count_even_when_git_hides_them_by_config(repo: Path) -> None:
    tmp = repo.parent
    _git(repo, "config", "status.showUntrackedFiles", "no")
    _git(repo, "worktree", "add", "-q", "-b", "untracked", str(tmp / "untracked"), "origin/main")
    (tmp / "untracked" / "new.txt").write_text("draft\n", encoding="utf-8")

    keep = {row["branch"]: row["keep_reasons"] for row in _report(repo)["keep"]}  # type: ignore[index, union-attr]
    assert keep["untracked"] == ["uncommitted changes"]


def test_an_assume_unchanged_file_with_an_edit_keeps_its_worktree(repo: Path) -> None:
    tmp = repo.parent
    _git(repo, "worktree", "add", "-q", "-b", "hidden", str(tmp / "hidden"), "origin/main")
    _git(tmp / "hidden", "update-index", "--assume-unchanged", "a.txt")
    (tmp / "hidden" / "a.txt").write_text("edited but hidden\n", encoding="utf-8")

    keep = {row["branch"]: row["keep_reasons"] for row in _report(repo)["keep"]}  # type: ignore[index, union-attr]
    assert "assume-unchanged or skip-worktree files present" in keep["hidden"]
