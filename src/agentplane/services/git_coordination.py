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
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from agentplane.domain.monitor import LISTENING_WINDOW_MINUTES
from agentplane.services import bus, monitor, scope
from agentplane.services.clock import Clock, utc_now
from agentplane.services.ports import ListenerHealth
from agentplane.services.roles import is_moderator, master_address
from agentplane.storage.db import database_file, read_connection, write_connection
from agentplane.storage.repositories import agents as agents_repo
from agentplane.storage.repositories import events as events_repo
from agentplane.storage.repositories import workflow as workflow_repo

__all__ = ["look", "overview", "read_folder", "unsaved"]

_log = logging.getLogger(__name__)
_KIND = "git.work_at_risk"
_OWN_STATE = ".agentplane/"
_NAMES = 50
_OVER = ("done", "cancelled")
_READ_LIMIT = 3
_HERE = frozenset({"working", "waiting"})
_CACHE: dict[tuple[str, str], tuple[datetime, dict[str, Any] | None]] = {}
_NEXT: dict[str, int] = {}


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
        "stashed": [],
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
    stashed = scope.stashes(folder, branch, commit)
    if None in (changed, new, stashed) or (remote and facts["unpushed"] is None):
        facts["unknown"] = "git could not list everything"
    elif (folder / ".gitmodules").is_file():
        facts["unknown"] = "changes inside submodules are not read"
    facts["changed"] = sorted(p for p in changed or [] if not p.startswith(_OWN_STATE))
    facts["new"] = new or []
    facts["stashed"] = stashed or []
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
    stashed = facts["stashed"]
    if not (changed or new or unpushed or stashed or facts["unknown"]):
        return
    seen = [facts["folder"], facts["commit"], changed, new, unpushed, facts["unknown"]]
    # Added only when there is one, so what was told before is not told again.
    seen += [stashed] if stashed else []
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
    risk += f", {len(stashed)} stash(es) {' '.join(stashed[:5])}" if stashed else ""
    save = f"commits{' and pushes' if remote else ''}"
    if stashed and shared:
        # Everyone works in the shared folder, so a stash of its branch may be anyone's.
        rest = changed or new or unpushed or facts["unknown"]
        step = f"{agent_id} {save} the rest, or you name who saves it. The " if rest else "the "
        step += "human decides about the stash, which may be anyone's: no agent takes it"
    else:
        save = f"takes the stash back, {save}" if stashed else save
        step = f"{agent_id} {save} it, or you name who saves it"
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
                f"Next: {step}"
            ),
            now=clock().isoformat(),
            task_id=task_id,
            payload={
                **facts,
                "changed": changed[:_NAMES],
                "new": new[:_NAMES],
                "stashed": stashed[:_NAMES],
                "stashed_count": len(stashed),
                "changed_count": len(changed),
                "new_count": len(new),
                "fingerprint": fingerprint,
                "task_id": task_id,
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


def unsaved(
    state_dir: Path,
    *,
    listener_health: ListenerHealth | None = None,
    clock: Clock = utc_now,
) -> list[dict[str, Any]]:
    """Latest unfinished work that nobody can save, one row per gone owner.

    Never raises: a failed reading is left out, and the caller goes on.
    """
    try:
        return _unsaved(state_dir, listener_health=listener_health, clock=clock)
    except (OSError, ValueError, sqlite3.Error) as exc:
        _log.warning("unsaved work was not read: %s", exc)
        return []


def _unsaved(
    state_dir: Path,
    *,
    listener_health: ListenerHealth | None,
    clock: Clock,
) -> list[dict[str, Any]]:
    if not database_file(state_dir).exists():
        return []
    now = clock()
    repo_root = state_dir.absolute().parent
    with read_connection(state_dir) as conn:
        agents = {str(a["agent_id"]): a for a in agents_repo.list_agents(conn)}
        payloads: dict[str, dict[str, Any] | None] = {}
        reported: dict[str, str] = {}
        for agent_id in agents:
            row = conn.execute(
                "SELECT ts FROM events WHERE kind = ? AND from_agent = ? ORDER BY seq DESC LIMIT 1",
                (_KIND, agent_id),
            ).fetchone()
            payloads[agent_id] = events_repo.latest_payload(conn, kind=_KIND, from_agent=agent_id)
            if row:
                reported[agent_id] = str(row["ts"])
        if not any(payloads.values()):
            return []
        tasks = workflow_repo.list_tasks(
            conn, state=None, assignee=None, goal_id=None, limit=10_000
        )
        owners = {
            str(task["task_id"]): str(task.get("assignee") or "")
            for task in tasks
            if task.get("state") not in _OVER
        }
    seen = monitor.status(
        state_dir=state_dir,
        clock=clock,
        listener_health=listener_health,
    )
    rows = list(seen.get("agents") or [])
    status = {str(row["agent_id"]): str(row.get("agent_status") or "") for row in rows}
    masters_here = any(
        row.get("tier") == "master" and status.get(str(row["agent_id"])) in _HERE for row in rows
    )
    if masters_here:
        return []
    # Folder names come from the record and the disk. Git is not started per agent.
    folders = {
        agent_id: _known_folder(repo_root, agent_id, agents.get(agent_id)) for agent_id in agents
    }
    candidates: list[tuple[str, Path, dict[str, Any], str]] = []
    for agent_id, payload in payloads.items():
        if not payload or status.get(agent_id) != "gone":
            continue
        folder = _payload_folder(payload, folders[agent_id])
        try:
            if _missing(folder):
                _CACHE.pop((str(state_dir), agent_id), None)
                continue
            if _someone_can_save(agent_id, folder, payload, status, folders, owners):
                continue
        except OSError as exc:
            _log.warning("unsaved work of %s could not be checked: %s", agent_id, exc)
        candidates.append((agent_id, folder, payload, reported.get(agent_id, now.isoformat())))
    candidates.sort(key=lambda item: item[0])
    return _read_candidates(state_dir, candidates, now=now, clock=clock)


def _read_candidates(
    state_dir: Path,
    candidates: list[tuple[str, Path, dict[str, Any], str]],
    *,
    now: datetime,
    clock: Clock,
) -> list[dict[str, Any]]:
    fresh: list[tuple[str, Path]] = []
    held: dict[str, dict[str, Any] | None] = {}
    window = timedelta(minutes=LISTENING_WINDOW_MINUTES)
    key_root = str(state_dir)
    for agent_id, folder, _payload, _reported in candidates:
        cached = _CACHE.get((key_root, agent_id))
        if cached and now - cached[0] < window:
            held[agent_id] = cached[1]
        else:
            fresh.append((agent_id, folder))
            if cached:
                held[agent_id] = cached[1]
    if fresh:
        start = _NEXT.get(key_root, 0) % len(fresh)
        ordered = fresh[start:] + fresh[:start]
        chosen = ordered[:_READ_LIMIT]
        _NEXT[key_root] = (start + len(chosen)) % len(fresh)
        for agent_id, folder in chosen:
            facts = _read_one(folder, clock=clock)
            _CACHE[(key_root, agent_id)] = (now, facts)
            held[agent_id] = facts
    found: list[dict[str, Any]] = []
    shared = state_dir.absolute().parent.resolve()
    for agent_id, folder, _payload, reported_at in candidates:
        facts = held.get(agent_id)
        if facts is None or not _still_at_risk(facts):
            continue
        found.append(
            {
                "agent_id": agent_id,
                "shared": folder.resolve() == shared,
                "changed_count": int(facts.get("changed_count") or len(facts.get("changed") or [])),
                "new_count": int(facts.get("new_count") or len(facts.get("new") or [])),
                "unpushed": facts.get("unpushed"),
                "stashed_count": len(facts.get("stashed") or []),
                "unknown": facts.get("unknown"),
                "read_at": str(facts.get("read_at") or now.isoformat()),
                "reported_at": reported_at,
            }
        )
    return found


def _read_one(folder: Path, *, clock: Clock) -> dict[str, Any] | None:
    """Read one folder. A folder that may not be opened is unknown, never a blank Home."""
    try:
        return read_folder(folder, clock=clock)
    except OSError:
        return {
            "folder": str(folder),
            "changed": [],
            "new": [],
            "unpushed": None,
            "stashed": [],
            "unknown": "this folder could not be read",
            "read_at": clock().isoformat(),
        }


def _someone_can_save(
    agent_id: str,
    folder: Path,
    payload: dict[str, Any],
    status: dict[str, str],
    folders: dict[str, Path],
    owners: dict[str, str],
) -> bool:
    try:
        here = folder.resolve()
    except OSError:
        here = folder
    for other, other_folder in folders.items():
        if other == agent_id or status.get(other) == "gone":
            continue
        try:
            same = other_folder.resolve() == here
        except OSError:
            same = other_folder == folder
        if same:
            return True
    task_id = payload.get("task_id")
    if not task_id:
        return False
    owner = owners.get(str(task_id), "")
    return bool(owner) and owner != agent_id and status.get(owner) != "gone"


def _known_folder(repo_root: Path, agent_id: str, agent: dict[str, Any] | None) -> Path:
    """The agent's folder from its record or the usual place, without starting git."""
    registered = agent["metadata"].get("worktree") if agent else None
    candidates: list[Path] = []
    if isinstance(registered, str) and registered.strip():
        candidates.append(repo_root / registered.strip())
    if Path(agent_id).name == agent_id:
        candidates.append(repo_root / ".worktrees" / agent_id)
    for path in candidates:
        try:
            if path.is_dir():
                return path
        except OSError:
            return path
    return repo_root


def _payload_folder(payload: dict[str, Any], fallback: Path) -> Path:
    raw = payload.get("folder")
    return Path(str(raw)) if raw else fallback


def _missing(folder: Path) -> bool:
    try:
        return not folder.is_dir()
    except OSError:
        return False


def _still_at_risk(facts: dict[str, Any] | None) -> bool:
    if facts is None:
        return False
    if facts.get("unknown"):
        return True
    unpushed = facts.get("unpushed") or 0
    return bool(facts.get("changed") or facts.get("new") or facts.get("stashed") or unpushed)
