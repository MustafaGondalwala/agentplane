"""Refuse submitted work that changed files outside the approved plan.

The checkout is found on the server, never taken from the caller. A project without git,
or a repository without a commit, is not checked.
"""

from __future__ import annotations

import os
import shlex
import subprocess
from collections.abc import Iterable, Sequence
from pathlib import Path

from agentplane.services.roles import master_address
from agentplane.storage.db import DatabaseNotFoundError, read_connection
from agentplane.storage.repositories import workflow as repo

__all__ = ["changed_files", "check_submission"]

_GIT_TIMEOUT_S = 30
_BASES = ("origin/HEAD", "origin/main", "origin/master", "main", "master")
# The plane's own state and the agents' worktrees are not part of anyone's work.
_SKIP_UNTRACKED = (".agentplane/", ".worktrees/")


def _git(root: Path, *args: str, allow: tuple[int, ...] = ()) -> str | None:
    """Output of one git command, or ``None`` when it exits with a code in ``allow``."""
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    try:
        # Fixed argv, no shell.
        proc = subprocess.run(  # noqa: S603
            ["git", "-C", str(root), "-c", "core.fsmonitor=false", *args],  # noqa: S607
            check=False,
            capture_output=True,
            timeout=_GIT_TIMEOUT_S,
            env=env,
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError(f"cannot check the changed files: git timed out in {root}") from exc
    if proc.returncode in allow:
        return None
    if proc.returncode != 0:
        detail = proc.stderr.decode("utf-8", errors="replace").strip()
        raise ValueError(f"cannot check the changed files: git failed in {root}: {detail}")
    return os.fsdecode(proc.stdout)


def _commit(root: Path, ref: str) -> str | None:
    out = _git(root, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}", allow=(1,))
    return out.strip() if out else None


def _base(root: Path, head: str) -> str:
    """Where the branch left the main branch: the candidate merge base nearest to HEAD."""
    found: list[tuple[int, str]] = []
    for ref in _BASES:
        tip = _commit(root, ref)
        if tip is None:
            continue
        merge = _git(root, "merge-base", head, tip, allow=(1,))
        if merge:
            count = _git(root, "rev-list", "--count", f"{merge.strip()}..{head}")
            found.append((int(count or 0), merge.strip()))
    if not found:
        # Comparing with HEAD instead would pass every committed file without a word.
        raise ValueError(
            "cannot check the changed files: no origin/HEAD, main or master branch shares "
            "history with HEAD, so committed work cannot be found. Ask the master."
        )
    return min(found)[1]


def changed_files(root: Path) -> set[str] | None:
    """Files under ``root`` that differ from where the branch left main.

    Committed, staged, unstaged and untracked files count; ignored ones do not. A rename
    counts as both paths. ``None`` means there is nothing to compare with.
    """
    try:
        inside = _git(root, "rev-parse", "--is-inside-work-tree", allow=(128,))
    except FileNotFoundError:
        return None  # no git on this machine
    if inside is None and any((p / ".git").exists() for p in (root, *root.parents)):
        raise ValueError(f"cannot check the changed files: git failed in {root}")
    if (inside or "").strip() != "true":
        return None
    head = _commit(root, "HEAD")
    if head is None:
        return None
    base = _base(root, head)
    diff = ("diff", "--name-only", "--no-renames", "--relative", "-z")
    changed: set[str] = set()
    for staged in ((), ("--cached",)):
        changed.update((_git(root, *diff, *staged, base, "--") or "").split("\0"))
    untracked = _git(root, "ls-files", "--others", "--exclude-standard", "-z") or ""
    changed.update(p for p in untracked.split("\0") if not p.startswith(_SKIP_UNTRACKED))
    changed.discard("")
    return changed


def _normal(path: str, root: Path) -> str:
    text = path.strip().replace("\\", "/").removesuffix("/**")
    if os.path.isabs(text):
        text = os.path.relpath(os.path.realpath(text), os.path.realpath(root))
    return os.path.normpath(text).replace("\\", "/")


def _planned(path: str, entries: Iterable[str]) -> bool:
    """True when a plan entry is ``path`` or a directory above it."""
    return any(e == "." or path == e or path.startswith(f"{e}/") for e in entries)


def _prefix(folder: Path) -> str:
    """Where ``folder`` sits below the top of its work tree; empty at the top or without git."""
    try:
        return (_git(folder, "rev-parse", "--show-prefix", allow=(128,)) or "").strip()
    except FileNotFoundError:
        return ""


def _checkout(repo_root: Path, agent_id: str) -> Path:
    """``.worktrees/<agent>`` when it is a worktree of this repository, else the repository.

    Nothing the agent registers about itself is used.
    """
    tree = repo_root / ".worktrees" / agent_id
    if Path(agent_id).name != agent_id or not (tree / ".git").is_file():
        return repo_root
    try:
        listed = _git(repo_root, "worktree", "list", "--porcelain", allow=(128,)) or ""
    except FileNotFoundError:
        return repo_root
    tops = {
        Path(line.removeprefix("worktree ")).resolve()
        for line in listed.splitlines()
        if line.startswith("worktree ")
    }
    if tree.resolve() not in tops:
        return repo_root
    # A project below the top of its repository is that far down in a worktree too.
    below = _prefix(repo_root)
    return tree / below if below and (tree / below).is_dir() else tree


def _refusal(outside: Sequence[str], unlisted: Sequence[str], author: str, master: str) -> str:
    lines = ["work refused: the files changed do not match what was planned and listed."]
    if outside:
        lines.append(f"Changed but not in the approved plan: {', '.join(outside)}")
    if unlisted:
        lines.append(f"Changed but missing from --files: {', '.join(unlisted)}")
        lines.append("If you made these changes for this task, add them to --files.")
    ask = (
        f"agentplane --as {shlex.quote(author)} ask --to {shlex.quote(master)} "
        '--question "<the files and why they changed>"'
    )
    lines.append(
        "Undo only changes you made yourself. If you did not make one, do not touch it: "
        f"ask the master. To keep a change outside the plan, ask the master: {ask}"
    )
    return "\n".join(lines)


def check_submission(state_dir: Path, task_id: str, author: str, reported: Sequence[str]) -> None:
    """Raise ``ValueError`` when the checkout changed more than was planned or listed.

    A task that is not in progress, or has no approved plan, is left to the caller.
    """
    try:
        with read_connection(state_dir) as conn:
            task = repo.get_task(conn, task_id)
            if task is None or task["state"] != "in_progress":
                return
            approved = [p for p in repo.plans_for_task(conn, task_id) if p["status"] == "approved"]
            if not approved:
                return
            agent_id = str(task["assignee"] or author)
            master = master_address(conn)
    except DatabaseNotFoundError:
        return
    root = _checkout(state_dir.absolute().parent, agent_id)
    changed = changed_files(root)
    if changed is None:
        return
    plan = [_normal(str(p), root) for p in approved[-1]["files_to_touch"] if str(p).strip()]
    listed = {_normal(str(p), root) for p in reported if str(p).strip()}
    outside = sorted(p for p in changed if not _planned(p, plan))
    unlisted = sorted(p for p in changed if p not in listed and p not in outside)
    if outside or unlisted:
        raise ValueError(_refusal(outside, unlisted, author, master))
