"""What the board and git know about one task, for whoever takes it over.

Read only: the database is opened for reading and git is asked without locks. Whatever is
not recorded stays ``None``; nothing is guessed from where an agent happens to be. Agent
checkpoints are returned apart, as claims.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from agentplane.services import scope
from agentplane.services.checkpoints import CheckpointError, list_checkpoints
from agentplane.storage.db import read_connection
from agentplane.storage.repositories import agents as agents_repo
from agentplane.storage.repositories import events as events_repo
from agentplane.storage.repositories import pulls as pulls_repo
from agentplane.storage.repositories import talk as talk_repo
from agentplane.storage.repositories import workflow as repo

__all__ = ["gather"]

_OPEN_THREADS = ("open", "answered", "escalated")


def _submitted(conn: sqlite3.Connection, task_id: str) -> dict[str, Any]:
    row = repo.latest_ready_for_review(conn, task_id)
    if row is None:
        return {}
    try:
        payload = json.loads(row["payload_json"] or "{}")
    except ValueError:
        payload = {}
    return {"summary": row["summary"], **(payload if isinstance(payload, dict) else {})}


def _threads(conn: sqlite3.Connection, task_id: str) -> list[dict[str, Any]]:
    out = []
    for thread in talk_repo.list_threads(conn, agent_id=None, status=None, kind=None, limit=1000):
        if thread["status"] not in _OPEN_THREADS:
            continue
        tid = str(thread["thread_id"])
        messages = talk_repo.messages_after(conn, tid)
        texts = [str(thread["subject"]), *(str(m["body"]) for m in messages)]
        if any(task_id in text for text in texts):
            out.append(thread)
    return out


def _latest_reviews(conn: sqlite3.Connection, task_id: str) -> list[dict[str, Any]]:
    latest = {r["kind"]: r for r in repo.reviews_for_task(conn, task_id)}
    return list(latest.values())


def _git_facts(
    repo_root: Path,
    assignee: str | None,
    agent: dict[str, Any] | None,
    recorded: dict[str, Any],
) -> dict[str, Any]:
    """Branch and commit come from the record only; folders are reported as folders."""
    branch = recorded.get("branch") or None
    trees = scope.worktrees(repo_root)
    own = scope.agent_folder(repo_root, assignee, agent) if assignee else None
    # The repository root shared by everyone never counts as the folder of one task.
    shared = repo_root.resolve()
    holding = [p for p, name in trees.items() if branch and name == branch and p != shared]
    folder = holding[0] if holding else None
    where = folder or (None if branch else own)
    on_branch = trees.get(own.resolve()) if own else None
    ref = branch or "HEAD"
    asked_in = folder or repo_root if branch else own
    return {
        "has_git": bool(trees),
        "branch": branch,
        "submitted_commit": recorded.get("commit") or None,
        "folder": str(folder) if folder else None,
        "assignee_folder": str(own) if own else None,
        "assignee_folder_branch": on_branch,
        "last_commit": scope.commit_line(asked_in, ref) if asked_in else None,
        "uncommitted": scope.uncommitted(where) if where else None,
        "unpushed": scope.unpushed(asked_in, ref) if asked_in else None,
    }


def gather(state_dir: Path, task_id: str) -> dict[str, Any]:
    """Everything recorded about ``task_id``. Raises ``KeyError`` for an unknown task."""
    with read_connection(state_dir) as conn:
        task = repo.get_task(conn, task_id)
        if task is None:
            raise KeyError(f"unknown task: {task_id}")
        assignee = task["assignee"]
        agent = agents_repo.get_agent(conn, assignee) if assignee else None
        plans = repo.plans_for_task(conn, task_id)
        gates = repo.gates_for_task(conn, task_id)
        reviews = _latest_reviews(conn, task_id)
        threads = _threads(conn, task_id)
        pulls = pulls_repo.list_for_task(conn, task_id)
        recorded = _submitted(conn, task_id)
        reassigned = events_repo.latest_reassignment(conn, task_id)
    reassigned_from = (
        reassigned.get("old_work")
        if isinstance(reassigned, dict) and isinstance(reassigned.get("old_work"), dict)
        else None
    )
    repo_root = state_dir.absolute().parent
    checkpoint = None
    if assignee:
        try:
            found = list_checkpoints(repo_root, agent=assignee, limit=1)
        except CheckpointError:
            found = []
        if found:
            row = found[0]
            checkpoint = {
                "at": row.at,
                "summary": row.summary,
                "next": list(row.next),
                "failed": list(row.failed),
            }
    approved = [p for p in plans if p["status"] == "approved"]
    plan = (approved or plans)[-1] if plans else None
    return {
        "task": task,
        "assignee": {
            "id": assignee,
            "registered": agent is not None,
            "status": agent["status"] if agent else None,
            "last_seen": agent.get("last_seen") if agent else None,
        },
        "plan": plan,
        "gates": gates,
        "reviews": reviews,
        "threads": threads,
        "pulls": pulls,
        "submitted": recorded,
        "reassigned_from": reassigned_from,
        "git": _git_facts(repo_root, assignee, agent, recorded),
        "claims": checkpoint,
    }
