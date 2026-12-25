"""Unfinished work: what an agent's folder holds that may exist nowhere else.

Read only: nothing is committed, stashed, moved or deleted, and no program of the project is
started. Branch names, commit ids, file names, counts and times are kept, never contents or
commit messages.
"""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
from pathlib import Path
from typing import Any

from agentplane.services import bus, scope
from agentplane.services.clock import Clock, utc_now
from agentplane.services.roles import is_moderator, master_address
from agentplane.storage.db import database_file, read_connection, write_connection
from agentplane.storage.repositories import agents as agents_repo
from agentplane.storage.repositories import events as events_repo
from agentplane.storage.repositories import workflow as workflow_repo

__all__ = ["look", "overview", "read_folder"]

_log = logging.getLogger(__name__)
_KIND = "git.work_at_risk"
_OWN_STATE = ".agentplane/"
_NAMES = 50
_OVER = ("done", "cancelled")


def read_folder(folder: Path, *, clock: Clock = utc_now) -> dict[str, Any] | None:
    """What is unfinished in ``folder``; ``None`` without git or without a first commit.

    ``unknown`` says why a fact could not be read. ``unpushed`` is ``None`` without a
    remote, and otherwise as of the last fetch or push.
    """
    branch, commit = scope.head_of(folder)
    facts: dict[str, Any] = {
        "folder": str(folder),
        "branch": branch,
        "commit": commit,
        "changed": [],
        "new": [],
        "unpushed": None,
        "unknown": None,
        "read_at": clock().isoformat(),
    }
    if commit is None:
        in_git = any((p / ".git").exists() for p in (folder, *folder.parents))
        if folder.is_dir() and (scope.worktrees(folder) or not in_git):
            return None
        return {**facts, "unknown": "git cannot read this folder"}
    changed = scope.uncommitted(folder, untracked=False)
    new = scope.new_files(folder)
    remote = scope.has_remote(folder)
    facts["unpushed"] = scope.unpushed(folder, "HEAD") if remote else None
    if changed is None or new is None or (remote and facts["unpushed"] is None):
        facts["unknown"] = "git could not list everything"
    elif (folder / ".gitmodules").is_file():
        facts["unknown"] = "changes inside submodules are not read"
    facts["changed"] = sorted(p for p in changed or [] if not p.startswith(_OWN_STATE))
    facts["new"] = new or []
    return facts


def look(
    state_dir: Path,
    agent_id: str,
    *,
    moment: str,
    task_id: str | None = None,
    folder: Path | None = None,
    clock: Clock = utc_now,
) -> None:
    """Tell the master, once per change, that ``agent_id`` has work that could be lost.

    Never raises for a failed reading: whatever called it goes on.
    """
    try:
        _look(state_dir, agent_id, moment=moment, task_id=task_id, folder=folder, clock=clock)
    except (OSError, ValueError, sqlite3.Error) as exc:
        _log.warning("unfinished work of %s was not read: %s", agent_id, exc)


def _look(
    state_dir: Path,
    agent_id: str,
    *,
    moment: str,
    task_id: str | None,
    folder: Path | None,
    clock: Clock,
) -> None:
    if not database_file(state_dir).exists():
        return
    repo_root = state_dir.absolute().parent
    with read_connection(state_dir) as conn:
        agent = agents_repo.get_agent(conn, agent_id)
        tasks = workflow_repo.list_tasks(
            conn, state=None, assignee=agent_id, goal_id=None, limit=1000
        )
        moderator = is_moderator(conn, agent_id)
    own = folder or scope.agent_folder(repo_root, agent_id, agent)
    open_tasks = [str(t["task_id"]) for t in tasks if t["state"] not in _OVER]
    # The shared project folder is read for an agent only when a task makes it theirs.
    if own is None and task_id is None and (moderator or not open_tasks):
        return
    facts = read_folder(own or repo_root, clock=clock)
    if facts is None:
        return
    changed, new, unpushed = facts["changed"], facts["new"], facts["unpushed"] or 0
    if not (changed or new or unpushed or facts["unknown"]):
        return
    seen = [facts["folder"], facts["commit"], changed, new, unpushed, facts["unknown"]]
    fingerprint = hashlib.sha256(json.dumps(seen).encode()).hexdigest()
    shared = Path(facts["folder"]).resolve() == repo_root.resolve()
    remote = facts["unpushed"] is not None
    if facts["unknown"]:
        risk = f"unknown, {facts['unknown']}"
    else:
        commits = (
            f"{unpushed} commit(s) only on this machine"
            if remote
            else "no remote, so commits are not counted"
        )
        risk = f"{len(changed)} changed, {len(new)} new file(s), {commits}"
    task_id = task_id or (open_tasks[0] if len(open_tasks) == 1 else None)
    with write_connection(state_dir) as conn:
        told = events_repo.latest_payload(conn, kind=_KIND, from_agent=agent_id)
        if told and told.get("fingerprint") == fingerprint:
            return
        bus.publish(
            conn,
            channel="task",
            from_agent=agent_id,
            to_agent=master_address(conn),
            kind=_KIND,
            summary=(
                f"Work of {agent_id} at risk {moment}: {risk}, in "
                f"{'the shared project folder' if shared else facts['folder']}. "
                f"Next: {agent_id} commits{' and pushes' if remote else ''} it, "
                "or you name who saves it"
            ),
            now=clock().isoformat(),
            task_id=task_id,
            payload={
                **facts,
                "changed": changed[:_NAMES],
                "new": new[:_NAMES],
                "changed_count": len(changed),
                "new_count": len(new),
                "fingerprint": fingerprint,
            },
        )


def overview(state_dir: Path, *, clock: Clock = utc_now) -> list[dict[str, Any]]:
    """Every work tree of the project with its owner and unfinished work. Empty without git."""
    repo_root = state_dir.absolute().parent
    agents: list[dict[str, Any]] = []
    if database_file(state_dir).exists():
        with read_connection(state_dir) as conn:
            agents = agents_repo.list_agents(conn)
    owners: dict[Path, list[str]] = {}
    for agent in agents:
        own = scope.agent_folder(repo_root, str(agent["agent_id"]), agent)
        if own:
            owners.setdefault(own.resolve(), []).append(str(agent["agent_id"]))
    found = []
    for tree in scope.worktrees(repo_root):
        facts = read_folder(tree, clock=clock)
        if facts:
            found.append({**facts, "agents": sorted(owners.get(tree, []))})
    return found
