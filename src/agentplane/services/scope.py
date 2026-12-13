"""Refuse submitted work that changed files outside the approved plan.

The checkout is found on the server, never taken from the caller. A project without git,
or a repository without a commit, is not checked.
"""

from __future__ import annotations

import hashlib
import logging
import os
import shlex
import subprocess
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

from agentplane.services.clock import parse_iso
from agentplane.services.roles import master_address
from agentplane.storage.db import DatabaseNotFoundError, read_connection
from agentplane.storage.repositories import workflow as repo

__all__ = ["approval_baseline", "changed_files", "check_submission"]

log = logging.getLogger(__name__)

_GIT_TIMEOUT_S = 30
_ACTIVE = ("in_progress", "plan_review")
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


def _base(root: Path, head: str) -> str | None:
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
    return min(found)[1] if found else None


def _behind(root: Path, since: str | None, head: str) -> bool:
    """True when ``since`` is a commit that ``head`` builds on."""
    if not since or _commit(root, since) is None:
        return False
    return _git(root, "merge-base", "--is-ancestor", since, head, allow=(1,)) is not None


def _on_main(root: Path) -> bool:
    branch = _git(root, "symbolic-ref", "--quiet", "--short", "HEAD", allow=(1,))
    return (branch or "").strip() in ("main", "master")


def changed_files(root: Path, *, since: str | None = None) -> set[str] | None:
    """Files under ``root`` that differ from where the branch left main.

    Committed, staged, unstaged and untracked files count; ignored ones do not. A rename
    counts as both paths. ``None`` means there is nothing to compare with. ``since`` is
    the commit to compare with for work committed directly on main, and where no main
    branch can be found.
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
    if _behind(root, since, head) and (base is None or (base == head and _on_main(root))):
        base = since
    if base is None:
        # Comparing with HEAD instead would pass every committed file without a word.
        raise ValueError(
            "cannot check the changed files: no origin/HEAD, main or master branch shares "
            "history with HEAD, so committed work cannot be found. Ask the master."
        )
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


def _digest(path: Path) -> str | None:
    """What ``path`` holds now; ``None`` when it cannot be told, so it never matches."""
    try:
        if path.is_symlink():
            return f"link:{os.readlink(path)}"
        if not path.exists():
            return "deleted"
        if not path.is_file():
            return None
        with path.open("rb") as handle:
            return hashlib.file_digest(handle, "sha256").hexdigest()
    except OSError:
        return None


def approval_baseline(state_dir: Path, gate_id: str) -> dict[str, Any] | None:
    """The checkout as it is when the first Gate 1 of a task is approved.

    ``None`` for any other gate, so a wider plan never accepts the worker's own changes
    as old ones. A checkout git cannot read records nothing and does not stop the human.
    """
    try:
        with read_connection(state_dir) as conn:
            gate = repo.get_gate(conn, gate_id)
            if gate is None or gate["gate_type"] != "plan_approval" or gate["status"] != "pending":
                return None
            task = repo.get_task(conn, gate["task_id"])
            plans = repo.plans_for_task(conn, gate["task_id"])
            if task is None or any(p["status"] == "approved" for p in plans):
                return None
            agent_id = str(task["assignee"] or gate["requested_by"])
    except DatabaseNotFoundError:
        return None
    try:
        root = _checkout(state_dir.absolute().parent, agent_id)
        # What is committed now is old: without a main branch, compare with HEAD.
        changed = changed_files(root, since="HEAD")
        if changed is None:
            return None
        head = _commit(root, "HEAD")
    except (OSError, ValueError) as exc:
        log.warning("no baseline for %s: %s", gate["task_id"], exc)
        return None
    return {"root": str(root), "head": head, "files": {p: _digest(root / p) for p in changed}}


def _overlapped(other: dict[str, Any], since: str | None) -> bool:
    """True when the other task was still being worked on after ``since``."""
    state = other["task_state"]
    if state in _ACTIVE:
        return True
    paused = state == "blocked" and other["task_prev_state"] in _ACTIVE
    ended = other["task_updated_at"] if paused else other["submitted_at"]
    start, end = parse_iso(since), parse_iso(ended)
    return start is not None and end is not None and end > start


def _refusal(
    task_id: str, outside: Sequence[str], unlisted: Sequence[str], author: str, master: str
) -> str:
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
        f"ask the master: {ask}"
    )
    if outside:
        lines.append(
            "To keep your own change outside the plan, send a wider plan for Gate 1, with "
            f"every option of a first plan: agentplane --as {shlex.quote(author)} task "
            f"submit-plan --id {shlex.quote(task_id)}"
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
            approved_at, baseline = repo.first_approval(conn, task_id)
            others = repo.approved_plans_of_other_tasks(conn, task_id)
    except DatabaseNotFoundError:
        return
    root = _checkout(state_dir.absolute().parent, agent_id)
    changed = changed_files(root, since=baseline.get("head"))
    if changed is None:
        return
    before = baseline.get("files", {}) if baseline.get("root") == str(root) else {}
    changed = {p for p in changed if before.get(p) is None or before[p] != _digest(root / p)}
    plan = [_normal(str(p), root) for p in approved[-1]["files_to_touch"] if str(p).strip()]
    elsewhere = [
        _normal(str(p), root)
        for o in others
        if _overlapped(o, approved_at)
        for p in o["files_to_touch"]
        if str(p).strip()
    ]
    changed = {p for p in changed if _planned(p, plan) or not _planned(p, elsewhere)}
    listed = {_normal(str(p), root) for p in reported if str(p).strip()}
    outside = sorted(p for p in changed if not _planned(p, plan))
    unlisted = sorted(p for p in changed if p not in listed and p not in outside)
    if outside or unlisted:
        raise ValueError(_refusal(task_id, outside, unlisted, author, master))
