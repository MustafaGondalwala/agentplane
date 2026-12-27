"""Refuse submitted work that changed files outside the approved plan.

This catches the honest mistakes of small models; it does not try to stop an attacker.
A project without git is not checked. A repository without a commit is compared with the
file hashes recorded at approval.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import shlex
import subprocess
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

from agentplane.domain.scan import is_excluded_path
from agentplane.domain.work_size import Change
from agentplane.services.clock import parse_iso
from agentplane.services.roles import is_moderator, master_address
from agentplane.storage.db import DatabaseNotFoundError, read_connection
from agentplane.storage.repositories import agents as agents_repo
from agentplane.storage.repositories import pulls as pulls_repo
from agentplane.storage.repositories import workflow as repo

__all__ = [
    "approval_baseline",
    "changed_files",
    "check_submission",
    "commit_changes",
    "is_on_main",
    "line_changes",
    "remote_pull_head",
]

log = logging.getLogger(__name__)

_GIT_TIMEOUT_S = 30
_SHA = re.compile(r"[0-9a-fA-F]{7,64}")
_ACTIVE = ("in_progress", "plan_review")
_BASES = ("origin/HEAD", "origin/main", "origin/master", "main", "master")
# How the reflog names a commit that was made in this checkout, not fetched into it.
_MADE_HERE = ("commit", "cherry-pick", "revert", "am:")
_REBASE_STEPS = ("(pick)", "(reword)", "(edit)", "(squash)", "(fixup)", "(continue)")
# The plane's state, the agents' worktrees and the file the client writes whenever the
# human allows a command are not part of anyone's work.
_SKIP_UNTRACKED = (".agentplane/", ".worktrees/", ".claude/settings.local.json")
# What git only warns about, exiting 0, when it is not let into something: what is in
# there is then missing from the list.
_DENIED = (b"could not open directory", b"Permission denied", b"Operation not permitted")
# The plane's own folders hold no work of this one. A file of settings or ignore rules that
# git cannot read hides nothing: at most more files are listed.
_HARMLESS = (b"'.agentplane/", b"'.worktrees/", b"warning: unable to access ")


def _denied(stderr: bytes) -> bool:
    """True when git was not let into something that can hold work."""
    return any(
        any(word in line for word in _DENIED) and not any(part in line for part in _HARMLESS)
        for line in stderr.splitlines()
    )


def _git(root: Path, *args: str, allow: tuple[int, ...] = (), whole: bool = False) -> str | None:
    """Output of one git command, or ``None`` when it exits with a code in ``allow``.

    With ``whole`` a list that git could not complete is an error, not a short list.
    """
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    if whole:
        env["LC_ALL"] = "C"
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
    if whole and _denied(proc.stderr):
        raise ValueError(f"cannot check the changed files: git could not read all of {root}")
    return os.fsdecode(proc.stdout)


def _commit(root: Path, ref: str) -> str | None:
    out = _git(root, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}", allow=(1,))
    return out.strip() if out else None


def _base(root: Path, head: str, more: Sequence[str] = ()) -> str | None:
    """Where the branch left the main branch: the candidate merge base nearest to HEAD.

    ``more`` names further branches it may have left.
    """
    found: list[tuple[int, str]] = []
    for ref in (*_BASES, *more):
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


def _arrived(root: Path, since: str, head: str) -> set[str]:
    """Commits of ``since..head`` that a pull or merge brought in from origin.

    Such a commit is on an origin branch and the reflog does not show it being made
    here. Without a reflog none is, so every commit counts. Neither has arrived when it
    was committed with this checkout's identity and put straight on the origin branch,
    not merged into it: it may be the agent's own, pushed from another clone.
    """
    origin = [ref for ref in _BASES if ref.startswith("origin/") and _commit(root, ref)]
    reflog = _git(root, "log", "-g", "--format=%H%x09%gs", "HEAD", "--", allow=(128,))
    if not origin or not reflog:
        return set()
    made = {
        commit
        for commit, _, what in (line.partition("\t") for line in reflog.splitlines())
        if what.startswith(_MADE_HERE) or any(step in what for step in _REBASE_STEPS)
    }
    me = (_git(root, "config", "--get", "user.email", allow=(1,)) or "").strip().lower()
    straight = _git(
        root,
        *("log", "--first-parent", "--no-merges", "--format=%H%x09%ce"),
        *origin,
        *("--not", since, "--"),
    )
    own = {
        commit
        for commit, _, email in (line.partition("\t") for line in (straight or "").splitlines())
        if not me or email.lower() == me
    }
    span = f"{since}..{head}"
    every = (_git(root, "rev-list", span, "--") or "").split()
    local = (_git(root, "rev-list", span, "--not", *origin, "--") or "").split()
    return set(every) - set(local) - made - own


def _files_of(root: Path, commits: Sequence[str]) -> set[str]:
    """Files these commits changed; a merge counts only what differs from all parents."""
    if not commits:
        return set()
    out = _git(
        root,
        *("log", "--no-walk", "--cc", "--name-only", "--no-renames", "--relative", "-z"),
        "--format=",
        *commits,
        "--",
    )
    return {name.removeprefix("\n") for name in (out or "").split("\0")}


def _merged_from(root: Path, head: str, since: str | None) -> str | None:
    """The commit that a merged pull request head is compared with; ``None`` if unknown."""
    on = next((ref for ref in _BASES if _commit(root, ref) and _behind(root, head, ref)), None)
    if on is None:
        # Squashed or rebased: the head still forks from the main branch.
        return _base(root, head)
    span = f"{head}..{on}"
    after = set((_git(root, "rev-list", "--ancestry-path", span, "--") or "").split())
    chain = (_git(root, "rev-list", "--first-parent", span, "--") or "").split()
    merges = [commit for commit in chain if commit in after]
    before = _commit(root, f"{merges[-1]}^1") if merges else None
    if before is None or before == head:
        # Fast-forwarded: nothing marks where it started, so take all since Gate 1.
        before = since
    fork = _git(root, "merge-base", before, head, allow=(1,)) if before else None
    return fork.strip() if fork else None


def _merged_pulls(
    root: Path, pulls: Sequence[dict[str, Any]], since: str | None
) -> dict[int, set[str]]:
    """The files of each linked pull request that is already merged.

    Merged means reported as merged, or a head that the main branch holds.
    """
    if (_read(root, "rev-parse", "--is-inside-work-tree") or "").strip() != "true":
        return {}
    found: dict[int, set[str]] = {}
    for pull in pulls:
        if pull["state"] == "closed":
            continue
        number, sha = int(pull["number"]), str(pull["head_sha"] or "").strip()
        head = _commit(root, sha) if _SHA.fullmatch(sha) else None
        reported = pull["state"] == "merged"
        if head is None:
            if reported:
                raise ValueError(
                    f"cannot check the changed files: the head of merged PR #{number} is not "
                    f"in this repository. next: git fetch origin pull/{number}/head, or link "
                    "the pull request with its full head sha, then run submit-work again"
                )
            continue
        if not reported and not any(
            _commit(root, ref) and _behind(root, head, ref) for ref in _BASES
        ):
            continue
        base = _merged_from(root, head, since)
        if base is None:
            continue
        diff = ("diff", "--name-only", "--no-renames", "--relative", "-z")
        files = (_git(root, *diff, base, head, "--") or "").split("\0")
        found[number] = {p for p in files if p and not _written_by_the_plane(p)}
    return found


def _written_by_the_plane(path: str) -> bool:
    """The knowledge logs, which the plane appends to itself, tracked or not."""
    return path.startswith(".agentplane/knowledge/") and path.endswith(".jsonl")


def _generated(path: str) -> bool:
    """True for build and cache output, which a check creates by itself."""
    folder, _, name = path.rpartition("/")
    if folder and is_excluded_path(folder):
        return True
    return name in (".DS_Store", ".coverage") or name.endswith(".pyc")


def _untracked(root: Path, *, whole: bool = False) -> set[str]:
    """Files git neither tracks nor ignores, without the plane's own and generated ones."""
    listed = _git(root, "ls-files", "--others", "--exclude-standard", "-z", whole=whole) or ""
    return {
        p for p in listed.split("\0") if not p.startswith(_SKIP_UNTRACKED) and not _generated(p)
    }


def _listing(root: Path) -> set[str]:
    """Every file of a repository that counts, committed or not."""
    tracked = _git(root, "ls-files", "--cached", "-z") or ""
    return {p for p in {*tracked.split("\0"), *_untracked(root)} if p}


def _without_commit(root: Path) -> bool:
    """True inside a git repository that has no commit yet."""
    try:
        inside = _git(root, "rev-parse", "--is-inside-work-tree", allow=(128,))
    except FileNotFoundError:
        return False
    return (inside or "").strip() == "true" and _commit(root, "HEAD") is None


def _start(
    root: Path, head: str, since: str | None, more: Sequence[str]
) -> tuple[str | None, set[str]]:
    """The commit to compare with, and the commits since it that arrived from elsewhere."""
    base = _base(root, head, more)
    if since and _behind(root, since, head) and (base is None or (base == head and _on_main(root))):
        return since, _arrived(root, since, head)
    return base, set()


def changed_files(
    root: Path, *, since: str | None = None, more: Sequence[str] = ()
) -> tuple[set[str], bool] | None:
    """Files under ``root`` that differ from where the branch left main, or one of ``more``.

    Committed, staged, unstaged and untracked files count; ignored ones do not. A rename
    counts as both paths. ``None`` means there is nothing to compare with. ``since`` is
    the commit to compare with for work committed directly on main, and where no main
    branch can be found. The flag is False when neither gave a base, so that only
    uncommitted files were looked at.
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
    base, arrived = _start(root, head, since, more)
    changed: set[str] = set()
    if arrived:
        # A diff from ``since`` would hold the files of the arrived commits too.
        every = (_git(root, "rev-list", f"{since}..{head}", "--") or "").split()
        changed = _files_of(root, [c for c in every if c not in arrived])
        base = head
    commits_checked = base is not None
    base = base or head
    diff = ("diff", "--name-only", "--no-renames", "--relative", "-z")
    for staged in ((), ("--cached",)):
        changed.update((_git(root, *diff, *staged, base, "--") or "").split("\0"))
    changed.update(_untracked(root))
    changed.discard("")
    return {p for p in changed if not _written_by_the_plane(p)}, commits_checked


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


def _refuse_unreadable(repo_root: Path, folder: Path) -> None:
    """Refuse when the agent's folder holds files that git can no longer compare.

    Skipping it would check another checkout and accept what lies in this one.
    """
    if not folder.is_dir() or (folder / ".git").exists():
        return
    left_behind = folder.parent == repo_root / ".worktrees" and any(folder.iterdir())
    if left_behind or folder.resolve() in worktrees(repo_root):
        raise ValueError(
            f"cannot check the changed files: {folder} has no .git file, so git cannot read "
            f"it. Nothing was submitted. next: run 'git worktree repair {folder}', or ask "
            "the master before moving the folder."
        )


def _checkout(repo_root: Path, agent_id: str, registered: object) -> Path:
    """The agent's worktree of this repository, else the repository.

    The registered path, then ``.worktrees/<agent>``, counts only when it is the top of
    a git worktree of this repository.
    """
    candidates: list[Path] = []
    if isinstance(registered, str) and registered.strip():
        candidates.append(repo_root / registered.strip())
    if Path(agent_id).name == agent_id:
        candidates.append(repo_root / ".worktrees" / agent_id)
    for path in candidates:
        _refuse_unreadable(repo_root, path)
    candidates = [path for path in candidates if (path / ".git").exists()]
    if not candidates:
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
    tree = next((path for path in candidates if path.resolve() in tops), None)
    if tree is None:
        return repo_root
    # A project below the top of its repository is that far down in a worktree too.
    below = _prefix(repo_root)
    return tree / below if below and (tree / below).is_dir() else tree


def _registered_worktree(agent: dict[str, Any] | None) -> object:
    return agent["metadata"].get("worktree") if agent else None


def _read(folder: Path, *args: str, whole: bool = False) -> str | None:
    """One git command that only reads; ``None`` when git cannot answer."""
    try:
        return _git(folder, "--no-optional-locks", *args, allow=(1, 128), whole=whole)
    except (ValueError, OSError):
        return None


def worktrees(repo_root: Path) -> dict[Path, str | None]:
    """Every work tree of the repository with its branch (``None`` when detached)."""
    found: dict[Path, str | None] = {}
    tree: Path | None = None
    for line in (_read(repo_root, "worktree", "list", "--porcelain") or "").splitlines():
        if line.startswith("worktree "):
            tree = Path(line.removeprefix("worktree ")).resolve()
            found[tree] = None
        elif tree is not None and line.startswith("branch "):
            found[tree] = line.removeprefix("branch ").removeprefix("refs/heads/")
    return found


def agent_folder(repo_root: Path, agent_id: str, agent: dict[str, Any] | None) -> Path | None:
    """The agent's own work tree; ``None`` when it has none besides the repository."""
    try:
        tree = _checkout(repo_root, agent_id, _registered_worktree(agent))
    except (ValueError, OSError):
        return None
    return None if tree == repo_root else tree


def head_of(folder: Path) -> tuple[str | None, str | None]:
    """``(branch, commit)`` of a checkout; each is ``None`` when git cannot say."""
    branch = _read(folder, "symbolic-ref", "--quiet", "--short", "HEAD")
    commit = _read(folder, "rev-parse", "--verify", "--quiet", "HEAD")
    return (branch or "").strip() or None, (commit or "").strip() or None


def submitted_head(state_dir: Path, agent_id: str) -> tuple[str | None, str | None]:
    """``head_of`` the checkout that ``check_submission`` looks at for this agent."""
    repo_root = state_dir.absolute().parent
    try:
        with read_connection(state_dir) as conn:
            agent = agents_repo.get_agent(conn, agent_id)
    except DatabaseNotFoundError:
        return None, None
    return head_of(agent_folder(repo_root, agent_id, agent) or repo_root)


def commit_line(folder: Path, ref: str) -> str | None:
    """``<short id> <subject>`` of the last commit on ``ref``."""
    out = _read(folder, "log", "-1", "--format=%h %s", ref, "--")
    return (out or "").strip() or None


def _no_filters(folder: Path) -> list[str] | None:
    """Settings that stop git from starting a filter named in any config; ``None`` when unsure."""
    try:
        out = _git(
            folder, "config", "--null", "--name-only", "--get-regexp", r"^filter\.", allow=(1,)
        )
    except (ValueError, OSError):
        return None
    names = {key.rpartition(".")[0] for key in (out or "").split("\0") if key}
    if any("=" in name for name in names):
        return None  # ``-c`` cannot name it, so it cannot be switched off
    off = ("clean=", "smudge=", "process=", "required=false")
    return [arg for name in sorted(names) for key in off for arg in ("-c", f"{name}.{key}")]


def uncommitted(folder: Path, *, untracked: bool = True) -> list[str] | None:
    """Changed and untracked files of a work tree; ``None`` when git cannot say.

    No filter or file watcher of the project is started, and submodules are not entered.
    """
    off = _no_filters(folder)
    if off is None:
        return None
    out = _read(
        folder,
        *off,
        "status",
        "--porcelain",
        "-z",
        "--no-renames",
        "--ignore-submodules=dirty",
        f"--untracked-files={'all' if untracked else 'no'}",
        whole=True,
    )
    if out is None:
        return None
    return [entry[3:] for entry in out.split("\0") if entry]


def new_files(folder: Path) -> list[str] | None:
    """Files git does not know yet and does not ignore; ``None`` when git cannot say."""
    try:
        return sorted(p for p in _untracked(folder, whole=True) if p)
    except (ValueError, OSError):
        return None


def stashes(folder: Path, branch: str | None, commit: str) -> list[str] | None:
    """Short ids of the stashes that belong to ``folder``; ``None`` when git cannot say.

    A repository has one stash list, and only the text of an entry names its branch. A
    detached folder has no branch name, so only an entry made on its commit counts. No
    message is returned.
    """
    try:
        if _commit(folder, "refs/stash") is None:
            return []
        # No signature display: it would start a program named by the project.
        listed = _git(
            folder,
            *("log", "-g", "--no-show-signature", "--format=%H%x09%P%x09%gs", "refs/stash", "--"),
        )
    except (ValueError, OSError):
        return None
    marks = tuple(f"{how} {branch or '(no branch)'}: " for how in ("WIP on", "On"))
    found = []
    for line in (listed or "").split("\n"):
        entry, _, rest = line.partition("\t")
        parents, _, subject = rest.partition("\t")
        if subject.startswith(marks) and (branch or parents.split()[:1] == [commit]):
            found.append(entry[:12])
    return found


def origin_address(folder: Path) -> str:
    """Where ``origin`` points; empty without one. Nothing is asked of the remote."""
    return (_read(folder, "remote", "get-url", "origin") or "").strip()


def has_remote(folder: Path) -> bool:
    return bool((_read(folder, "remote") or "").strip())


def unpushed(folder: Path, ref: str) -> int | None:
    """Commits of ``ref`` on no remote; ``None`` without a remote, where nothing can be said."""
    if not (_read(folder, "remote") or "").strip():
        return None
    out = _read(folder, "rev-list", "--count", ref, "--not", "--remotes", "--")
    return int(out) if out and out.strip().isdigit() else None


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
    """The checkouts as they are when the first Gate 1 of a task is approved.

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
            agent = agents_repo.get_agent(conn, agent_id)
    except DatabaseNotFoundError:
        return None
    repo_root = state_dir.absolute().parent
    checkouts: dict[str, Any] = {}
    try:
        # A project may work on a long-lived branch of its own, such as develop.
        branch = head_of(repo_root)[0]
        tree = _checkout(repo_root, agent_id, _registered_worktree(agent))
        # The repository too: the work may turn out to be done there.
        for root in dict.fromkeys((repo_root, tree)):
            # What is committed now is old: without a main branch, compare with HEAD.
            found = changed_files(root, since="HEAD")
            if found is not None:
                files = {p: _digest(root / p) for p in found[0]}
                checkouts[str(root)] = {"head": _commit(root, "HEAD"), "files": files}
            elif _without_commit(root):
                # Nothing to compare with later, so every file is recorded.
                files = {p: _digest(root / p) for p in _listing(root)}
                checkouts[str(root)] = {"head": None, "files": files, "all": True}
    except (OSError, ValueError) as exc:
        log.warning("no baseline for %s: %s", gate["task_id"], exc)
        return None
    return {"checkouts": checkouts, "branch": branch} if checkouts else None


def _since(root: Path, baseline: dict[str, Any]) -> tuple[str | None, tuple[str, ...]]:
    """Where the work of a task started, as its first approval recorded it."""
    checkouts: dict[str, Any] = baseline.get("checkouts", {})
    # A worktree made after approval still has the commit recorded for the repository.
    since = checkouts.get(str(root), {}).get("head") or next(
        (c["head"] for c in checkouts.values()), None
    )
    # For a checkout on that branch itself it would hide the work committed there.
    branch = baseline.get("branch")
    more = (branch, f"origin/{branch}") if branch and head_of(root)[0] != branch else ()
    return since, more


def _text_lines(path: Path) -> int | None:
    """Lines of a new file, or ``None`` when it is not readable text."""
    try:
        data = path.read_bytes()
    except OSError:
        return None
    return None if b"\0" in data else len(data.splitlines())


def line_changes(root: Path, baseline: dict[str, Any]) -> list[Change] | None:
    """Each file the task changed under ``root``, with its changed lines.

    ``None`` when the lines cannot be measured from one starting commit.
    """
    found = _new_changes(root, baseline)
    head = _commit(root, "HEAD") if found is not None else None
    if found is None or head is None or not found[1]:
        return None
    base, arrived = _start(root, head, *_since(root, baseline))
    if base is None or arrived:
        return None
    # What the branch committed before Gate 1 is in the baseline and is still in the change.
    names = ("diff", "--name-only", "--no-renames", "--relative", "-z", base, head, "--")
    committed = (_git(root, *names) or "").split("\0")
    changed = found[0] | {p for p in committed if p and not _written_by_the_plane(p)}
    args = ("diff", "--numstat", "--no-renames", "--relative", "-z", base, "--")
    counted: dict[str, int | None] = {}
    for entry in (_git(root, *args) or "").split("\0"):
        if entry:
            added, removed, path = entry.split("\t", 2)
            counted[path] = None if added == "-" else int(added) + int(removed)
    untracked = _untracked(root)
    return [
        Change(
            path,
            _text_lines(root / path) if path in untracked else counted.get(path),
            not os.path.lexists(root / path),
        )
        for path in sorted(changed)
    ]


def _new_changes(root: Path, baseline: dict[str, Any]) -> tuple[set[str], bool] | None:
    """``changed_files`` without what was already there, unchanged, at approval."""
    checkouts: dict[str, Any] = baseline.get("checkouts", {})
    record = checkouts.get(str(root), {})
    if record.get("all"):
        # Recorded without a commit: compare file by file, also after a first commit.
        recorded = record["files"]
        new = {
            p
            for p in _listing(root) | set(recorded)
            if not _written_by_the_plane(p)
            and (recorded.get(p) is None or recorded[p] != _digest(root / p))
        }
        return new, True
    since, more = _since(root, baseline)
    found = changed_files(root, since=since, more=more)
    if found is None:
        return None
    before = record.get("files", {})
    new = {p for p in found[0] if before.get(p) is None or before[p] != _digest(root / p)}
    return new, found[1]


def _overlapped(other: dict[str, Any], since: str | None) -> bool:
    """True when the other task was still being worked on after ``since``."""
    state = other["task_state"]
    if state in _ACTIVE:
        return True
    paused = state == "blocked" and other["task_prev_state"] in _ACTIVE
    ended = other["task_updated_at"] if paused else other["submitted_at"]
    start, end = parse_iso(since), parse_iso(ended)
    return start is not None and end is not None and end > start


def _run_tree(repo_root: Path, folder: Path | None) -> Path | None:
    """The top of the worktree of this repository that ``folder`` lies in, if it does."""
    if folder is None or not folder.is_dir():
        return None
    top = _read(folder, "rev-parse", "--show-toplevel")
    if not top or not top.strip():
        return None
    tree = Path(top.strip()).resolve()
    if tree not in worktrees(repo_root):
        return None
    below = _prefix(repo_root)
    return tree / below if below and (tree / below).is_dir() else tree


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


def _countable(root: Path, name: str) -> bool:
    """True for a listed file that would show as changed if it had been changed."""
    path = _normal(name, root)
    if path.startswith(".worktrees/"):
        return True
    if path.startswith(_SKIP_UNTRACKED) or _generated(path) or _written_by_the_plane(path):
        return False
    return _read(root, "check-ignore", "-q", "--", path) is None


def _unseen_refusal(task_id: str, names: Sequence[str], checked: Sequence[str]) -> str:
    return (
        f"work refused: none of the listed files shows as changed: {', '.join(names)}\n"
        f"Checked: {', '.join(checked)}. next: run submit-work inside the worktree that holds "
        f"the work. If it is already merged, link its pull request: agentplane task link-pr "
        f"--id {shlex.quote(task_id)} --number <number> --head <sha> --state merged. If the "
        "task changed no file, leave --files out."
    )


def check_submission(
    state_dir: Path,
    task_id: str,
    author: str,
    reported: Sequence[str],
    *,
    folder: Path | None = None,
) -> tuple[str | None, Path | None]:
    """Raise ``ValueError`` when a checkout changed more than was planned or listed.

    The agent's own checkout is always checked. ``folder`` is where the command was run:
    its worktree is checked as well when it is one of this repository and holds work of
    the task, so no folder to stand in leaves the agent's own unchecked. Returns a warning
    when something could not be checked, and the folder of the work. A linked pull request
    that is already merged is checked by the files it changed. Listed files of which not
    one shows as changed are refused: the work is somewhere that was not looked at. A task
    that is not
    in progress, or has no approved plan, is left to the caller.
    """
    try:
        with read_connection(state_dir) as conn:
            task = repo.get_task(conn, task_id)
            if task is None or task["state"] != "in_progress":
                return None, None
            approved = [p for p in repo.plans_for_task(conn, task_id) if p["status"] == "approved"]
            if not approved:
                return None, None
            agent_id = str(task["assignee"] or author)
            agent = agents_repo.get_agent(conn, agent_id)
            master = master_address(conn)
            may_see = author == agent_id or is_moderator(conn, author)
            approved_at, baseline = repo.first_approval(conn, task_id)
            others = repo.approved_plans_of_other_tasks(conn, task_id)
            planned = repo.approved_files(conn, task_id)
            pulls = pulls_repo.list_for_task(conn, task_id)
    except DatabaseNotFoundError:
        return None, None
    entries = [p for p in planned if p.strip()]
    names = [str(p) for p in reported if str(p).strip()]
    repo_root = state_dir.absolute().parent

    def holds_work(tree: Path, changes: tuple[set[str], bool] | None) -> bool:
        mine = [_normal(p, tree) for p in (*entries, *names)]
        return changes is not None and any(_planned(p, mine) for p in changes[0])

    own = _checkout(repo_root, agent_id, _registered_worktree(agent))
    own_found = _new_changes(own, baseline)
    if own != repo_root and not (own_found and own_found[0]):
        # An unused worktree beside work done in the repository: check the repository.
        there = _new_changes(repo_root, baseline)
        if holds_work(repo_root, there):
            own, own_found = repo_root, there
    checked = {own: own_found}
    root = own
    run = _run_tree(repo_root, folder)
    if run and run != own:
        found = _new_changes(run, baseline)
        if holds_work(run, found):
            root = run
            # The repository is everyone's: without work of this task it is not the agent's.
            if own == repo_root and not holds_work(own, own_found):
                checked = {}
            checked[run] = found
    seen = {tree: found for tree, found in checked.items() if found is not None}
    since = next((c["head"] for c in baseline.get("checkouts", {}).values()), None)
    merged = _merged_pulls(repo_root, pulls, since)
    if not seen and not merged:
        if not _without_commit(root):
            return None, root
        return (
            "nothing was checked: the repository has no commit, and no file list was recorded "
            "at approval."
        ), root
    outside: set[str] = set()
    unlisted: set[str] = set()
    refused: list[str] = []
    found_names: set[str] = set()

    def note_found(tree: Path, changed: set[str]) -> None:
        found_names.update(
            n for n in names if any(_planned(p, [_normal(n, tree)]) for p in changed)
        )

    def compare(tree: Path, mine: set[str], where: str) -> None:
        plan = [_normal(p, tree) for p in entries]
        listed = {_normal(p, tree) for p in names}
        here_outside = {p for p in mine if not _planned(p, plan)}
        here_unlisted = {p for p in mine if p not in listed and p not in here_outside}
        if here_outside or here_unlisted:
            refused.append(where)
        outside.update(here_outside)
        unlisted.update(here_unlisted)

    for number, changed in merged.items():
        # The pull request is the task's own, so another task's plan excuses nothing.
        note_found(repo_root, changed)
        compare(repo_root, changed, f"merged PR #{number}")
    for tree, (changed, _) in seen.items():
        note_found(tree, changed)
        plan = [_normal(p, tree) for p in entries]
        elsewhere = [
            _normal(str(p), tree)
            for o in others
            if _overlapped(o, approved_at)
            for p in o["files_to_touch"]
            if str(p).strip()
        ]
        mine = {p for p in changed if _planned(p, plan) or not _planned(p, elsewhere)}
        compare(tree, mine, f"{tree} ({head_of(tree)[0] or 'no branch'})")
    if refused:
        if not may_see:
            raise PermissionError("only the assignee, a master or the human may submit this work")
        refusal = _refusal(task_id, sorted(outside), sorted(unlisted), author, master)
        raise ValueError(
            f"{refusal}\nChecked: {', '.join(refused)}. To check another folder of this "
            "repository, run submit-work inside it."
        )
    missing = sorted(set(names) - found_names)
    if not found_names and any(_countable(repo_root, name) for name in missing):
        if not may_see:
            raise PermissionError("only the assignee, a master or the human may submit this work")
        looked = [f"{tree} ({head_of(tree)[0] or 'no branch'})" for tree in seen]
        looked += [f"merged PR #{number}" for number in merged]
        raise ValueError(_unseen_refusal(task_id, missing, looked))
    warnings: list[str] = []
    if not all(checked_commits for _, checked_commits in seen.values()):
        warnings.append(
            "commits were not checked: no origin/HEAD, main or master branch, and no commit "
            "recorded at approval, to compare with. Only uncommitted files were checked."
        )
    if missing:
        warnings.append(
            f"no change was found for these listed files, so they were not checked: "
            f"{', '.join(missing)}. Merged work is checked through its linked pull request."
        )
    return " ".join(warnings) or None, root


def commit_changes(root: Path, head: str) -> list[Change] | None:
    """Each file commit ``head`` changes since it left the main branch of ``origin``.

    Committed work only, so it is the same whatever any checkout holds. ``None`` when
    there is no such branch, the commit is not here, or git cannot say.
    """
    try:
        bases = [ref for ref in _BASES if ref.startswith("origin/") and _commit(root, ref)]
        if not bases or not _commit(root, head):
            return None
        base = (_git(root, "merge-base", bases[0], head, allow=(1,)) or "").strip()
        if not base:
            return None
        span = ("--no-renames", "--relative", "-z", base, head, "--")
        states = (_git(root, "diff", "--name-status", *span) or "").split("\0")
        deleted = {
            path for code, path in zip(states[::2], states[1::2], strict=False) if code == "D"
        }
        changes = []
        for entry in (_git(root, "diff", "--numstat", *span) or "").split("\0"):
            if entry:
                added, removed, path = entry.split("\t", 2)
                lines = None if added == "-" else int(added) + int(removed)
                changes.append(Change(path, lines, path in deleted))
        return changes
    except (OSError, ValueError):
        return None


def remote_pull_head(root: Path, number: int) -> str | None:
    """The head commit ``origin`` itself reports for pull request ``number``, if it can."""
    try:
        out = _git(root, "ls-remote", "origin", f"refs/pull/{int(number)}/head", allow=(1, 2, 128))
    except (OSError, ValueError):
        return None
    words = (out or "").split()
    return words[0] if words else None


def is_on_main(root: Path, head: str) -> bool:
    """True when ``head`` is already in a main branch this checkout knows."""
    try:
        return any(_commit(root, ref) and _behind(root, head, ref) for ref in _BASES)
    except (OSError, ValueError):
        return False
