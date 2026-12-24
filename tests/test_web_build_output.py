"""Built dashboard files stay out of pull requests; a rebuild must be fresh (task_121a13062c)."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_CI = (_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
_PR_GUARD = "Built dashboard files stay out of pull requests"
_REBUILD = "Rebuild branch is a fresh build of ui/"
_ENV = {
    **os.environ,
    "GIT_AUTHOR_NAME": "test",
    "GIT_AUTHOR_EMAIL": "test@example.invalid",
    "GIT_COMMITTER_NAME": "test",
    "GIT_COMMITTER_EMAIL": "test@example.invalid",
}


def _step_script(name: str) -> str:
    """The run script of one CI step, with its indentation removed."""
    lines = _CI.splitlines()
    start = next(i for i, line in enumerate(lines) if line.strip() == f"- name: {name}")
    run = next(i for i in range(start, len(lines)) if lines[i].strip() == "run: |")
    indent = len(lines[run]) - len(lines[run].lstrip()) + 2
    body: list[str] = []
    for line in lines[run + 1 :]:
        if line.strip() and len(line) - len(line.lstrip()) < indent:
            break
        body.append(line[indent:] if line.strip() else "")
    return "\n".join(body) + "\n"


def _run(argv: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    """Run a command in ``cwd`` with the test identity; the arguments are fixed in this file."""
    return subprocess.run(  # noqa: S603
        argv, cwd=cwd, env=_ENV, capture_output=True, text=True, check=False
    )


def _git(repo: Path, *args: str) -> str:
    done = _run(["git", *args], repo)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def _repo(tmp_path: Path) -> tuple[Path, str]:
    """A repository with one commit on main that holds built dashboard files."""
    repo = tmp_path / "repo"
    (repo / "src" / "agentplane" / "web").mkdir(parents=True)
    (repo / "src" / "agentplane" / "web" / "index.html").write_text("built", encoding="utf-8")
    (repo / "README.md").write_text("readme", encoding="utf-8")
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "base")
    return repo, _git(repo, "rev-parse", "HEAD")


def _pr_guard(repo: Path, base: str) -> subprocess.CompletedProcess[str]:
    head = _git(repo, "rev-parse", "HEAD")
    script = _step_script(_PR_GUARD)
    script = script.replace("${{ github.event.pull_request.base.sha }}", base)
    script = script.replace("${{ github.event.pull_request.head.sha }}", head)
    return _run(["bash", "-c", script], repo)


def test_a_pull_request_that_changes_built_files_is_refused(tmp_path: Path) -> None:
    repo, base = _repo(tmp_path)
    _git(repo, "checkout", "-q", "-b", "feature")
    (repo / "src" / "agentplane" / "web" / "index.html").write_text("changed", encoding="utf-8")
    _git(repo, "commit", "-q", "-am", "change the dashboard")

    done = _pr_guard(repo, base)

    assert done.returncode != 0
    assert "src/agentplane/web/index.html" in done.stdout


def test_a_pull_request_without_built_files_passes(tmp_path: Path) -> None:
    repo, base = _repo(tmp_path)
    _git(repo, "checkout", "-q", "-b", "feature")
    (repo / "README.md").write_text("changed", encoding="utf-8")
    _git(repo, "commit", "-q", "-am", "edit the readme")

    assert _pr_guard(repo, base).returncode == 0


def test_a_rebuild_on_main_does_not_refuse_an_older_branch(tmp_path: Path) -> None:
    repo, fork = _repo(tmp_path)
    _git(repo, "checkout", "-q", "-b", "feature")
    (repo / "README.md").write_text("changed", encoding="utf-8")
    _git(repo, "commit", "-q", "-am", "edit the readme")
    _git(repo, "checkout", "-q", "main")
    (repo / "src" / "agentplane" / "web" / "index.html").write_text("rebuilt", encoding="utf-8")
    _git(repo, "commit", "-q", "-am", "rebuild the dashboard on main")
    main_tip = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "-q", "feature")

    assert fork != main_tip
    assert _pr_guard(repo, main_tip).returncode == 0


def test_a_rebuild_must_match_a_fresh_build(tmp_path: Path) -> None:
    repo, _ = _repo(tmp_path)
    script = _step_script(_REBUILD)

    clean = _run(["bash", "-c", script], repo)
    assert clean.returncode == 0

    (repo / "src" / "agentplane" / "web" / "index.html").write_text("stale", encoding="utf-8")
    stale = _run(["bash", "-c", script], repo)
    assert stale.returncode != 0


def test_the_ci_steps_are_wired_for_pull_requests_and_rebuilds() -> None:
    assert "Committed dashboard matches ui/" not in _CI
    assert "!startsWith(github.head_ref, 'chore/rebuild-dashboard-')" in _CI
    assert "if: startsWith(github.head_ref, 'chore/rebuild-dashboard-')" in _CI


def test_the_wheel_still_has_the_dashboard() -> None:
    assert "python3 -m zipfile -l dist/*.whl | grep -q 'agentplane/web/index.html'" in _CI
    assert "python3 -m zipfile -l dist/*.whl | grep -q 'agentplane/web/assets/'" in _CI
