"""The master's approval of small work: measure, ask ``domain/master_gate.py``, record.

Git runs before the write lock. Inside it every fact of the database is read again, so a
permission switched off or a head moved in between still stops the decision.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from agentplane.domain import master_gate, work_size
from agentplane.domain.pulls import ci_is_required
from agentplane.domain.talk import HUMAN
from agentplane.services import work_size as sizes
from agentplane.services.merge import MergeService
from agentplane.services.scope import is_on_main, remote_pull_head
from agentplane.services.workflow import WorkflowEngine, review_records
from agentplane.storage.db import read_connection
from agentplane.storage.repositories import agents as agents_repo
from agentplane.storage.repositories import pulls as pulls_repo
from agentplane.storage.repositories import settings
from agentplane.storage.repositories import workflow as repo

__all__ = ["MASTER_DID_DAYS", "approve", "master_did", "refusals_for", "send_back"]

log = logging.getLogger(__name__)

MASTER_DID_DAYS = 7


@dataclass(frozen=True)
class _Git:
    """What git said before the lock: the head it was asked about and what it measured."""

    head: str | None = None
    size: dict[str, str] | None = None
    remote_head: str | None = None
    asked_remote: bool = True


def _open_pull(conn: sqlite3.Connection, task_id: str) -> dict[str, Any] | None:
    found = [p for p in pulls_repo.list_for_task(conn, task_id) if p["state"] != "closed"]
    return found[0] if len(found) == 1 else None


def _measure(state_dir: Path, gate: dict[str, Any], *, ask_remote: bool) -> _Git:
    if gate["gate_type"] != "final_go_ahead":
        return _Git(asked_remote=ask_remote)
    with read_connection(state_dir) as conn:
        record = _open_pull(conn, gate["task_id"])
    head = str(record["head_sha"] or "") if record else ""
    if record is None or not head:
        return _Git(asked_remote=ask_remote)
    remote = (
        remote_pull_head(state_dir.absolute().parent, int(record["number"])) if ask_remote else None
    )
    return _Git(head, sizes.of_commit(state_dir, gate["task_id"], head), remote, ask_remote)


def _facts(
    state_dir: Path, conn: sqlite3.Connection, gate: dict[str, Any], approver: str, git: _Git
) -> master_gate.Facts:
    task_id = str(gate["task_id"])
    task = repo.get_task(conn, task_id) or {}
    plans = repo.plans_for_task(conn, task_id)
    waiting = [p for p in plans if p["status"] == "pending_approval"]
    agent = agents_repo.get_agent(conn, approver)
    common: dict[str, Any] = {
        "gate_type": str(gate["gate_type"]),
        "approver": approver,
        "approver_is_master": bool(agent and agent["tier"] == "master"),
        "permission": settings.get_setting(conn, "master.permission"),
        "assignee": task.get("assignee"),
        "plan_authors": [str(p["author"]) for p in plans],
    }
    if gate["gate_type"] == "plan_approval":
        plan_id = (gate["payload"] or {}).get("plan_id")
        plan = next((p for p in waiting if p["plan_id"] == plan_id), None)
        if plan is None:
            return master_gate.Facts(**common, size=None)
        standing = [p for p in plans if p["status"] == "approved"]
        both = [{**p, "status": "approved"} for p in [*standing, plan]]
        checked = plan.get("validation") or {}
        return master_gate.Facts(
            **common,
            size=sizes.of_plan(state_dir, conn, both, built_outputs=False),
            plan_checks=(
                int(checked.get("checks_passed") or 0),
                int(checked.get("checks_total") or 0),
            ),
            shared=master_gate.shared_files(
                [str(f) for p in both for f in p["files_to_touch"]],
                repo.open_plans_of_other_tasks(conn, task_id),
            ),
        )
    pulls = pulls_repo.list_for_task(conn, task_id)
    record = _open_pull(conn, task_id)
    size = git.size
    if record is not None and str(record["head_sha"] or "") != (git.head or ""):
        size = work_size.big("The pull request changed while it was checked.")
    verdicts = review_records(conn, task_id)
    return master_gate.Facts(
        **common,
        size=size,
        plan_waiting=bool(waiting),
        review=_verdict(verdicts.get("code_review")),
        test=_verdict(verdicts.get("qa_test")),
        pulls=pulls,
        ci_required=ci_is_required(settings.get_setting(conn, "ci.enabled")),
        remote_head=git.remote_head,
        ask_remote=git.asked_remote,
    )


def _verdict(record: dict[str, Any] | None) -> master_gate.Verdict | None:
    if record is None:
        return None
    return master_gate.Verdict(
        by=str(record.get("reviewer") or ""),
        passed=record.get("verdict") == "pass",
        head=str(record.get("head_sha") or ""),
    )


def refusals_for(
    state_dir: Path, gate: dict[str, Any], approver: str, *, ask_remote: bool = False
) -> list[str]:
    """Why ``approver`` may not decide ``gate``. Without ``ask_remote`` nothing goes online."""
    git = _measure(state_dir, gate, ask_remote=ask_remote)
    with read_connection(state_dir) as conn:
        return master_gate.refusals(_facts(state_dir, conn, gate, approver, git))


def approve(service: WorkflowEngine, task_id: str, approver: str) -> dict[str, Any]:
    """Approve the waiting gate of ``task_id`` as the master, or say why the human decides."""
    state_dir = service.state_dir
    with read_connection(state_dir) as conn:
        gates = [g for g in repo.gates_for_task(conn, task_id) if g["status"] == "pending"]
    if not gates:
        raise ValueError(f"no gate waits for {task_id}")
    gate = gates[-1]
    git = _measure(state_dir, gate, ask_remote=True)

    def guard(conn: sqlite3.Connection) -> None:
        found = master_gate.refusals(_facts(state_dir, conn, gate, approver, git))
        if found:
            raise ValueError(f"not approved, the human decides: {' '.join(found)}")

    return service.decide_gate(
        gate["gate_id"],
        decision="approved",
        decided_by=approver,
        note="Approved by the master: every check passed.",
        expected_head_sha=git.head,
        guard=guard,
        record={"by_master": True, **({"head_sha": git.head} if git.head else {})},
    )


def send_back(service: WorkflowEngine, gate_id: str, note: str) -> dict[str, Any]:
    """The human takes back a master approval. Merged work opens a revert pull request."""
    state_dir = service.state_dir
    with read_connection(state_dir) as conn:
        gate = repo.get_gate(conn, gate_id)
    if gate is None:
        raise KeyError(f"unknown gate: {gate_id}")
    payload = gate["payload"] or {}
    head = payload.get("head_sha")
    root = state_dir.absolute().parent
    merged = False
    revert = None
    revert_note = None
    if gate["gate_type"] != "plan_approval":
        merger = MergeService(state_dir)
        status = merger.merge_status(str(gate["task_id"]), folder=root)
        merged = status == "merged" or (bool(head) and is_on_main(root, str(head)))
        if status == "unknown" and not merged:
            revert_note = (
                "Main could not be checked: the remote or GitHub could not be read. "
                "If this work was merged, revert it by hand."
            )
    if merged:
        if payload.get("sent_back"):
            raise ValueError("only a master approval that still stands can be sent back")
        if payload.get("revert_ordered"):
            raise ValueError("A revert pull request is already ordered.")
        if gate["gate_type"] != "final_go_ahead":
            raise ValueError("this work is already merged: it needs a revert pull request")
        try:
            revert = MergeService(state_dir).open_revert(
                str(gate["task_id"]), "human", folder=state_dir.absolute().parent
            )
        except ValueError as exc:
            log.warning("revert pull request for %s could not be opened: %s", gate["task_id"], exc)
            if "could not be found with certainty" in str(exc):
                revert_note = "No revert pull request was opened."
            else:
                raise ValueError(
                    "This work is in main, but the revert pull request could not be opened: "
                    f"{exc}. Nothing was recorded; fix that and press Send back again."
                ) from exc
    result = service.send_back(gate_id, note=note, merged=merged, revert_note=revert_note)
    if revert is not None:
        result["revert"] = revert
    if revert_note:
        result["revert_note"] = revert_note
    return result


def master_did(
    conn: sqlite3.Connection, tasks: list[dict[str, Any]], *, now: datetime
) -> list[dict[str, Any]]:
    """The master's approvals and merges of the last week, newest first."""
    since = (now - timedelta(days=MASTER_DID_DAYS)).isoformat()
    found = []
    for task in tasks:
        task_id = str(task["task_id"])
        pulls = [row for row in pulls_repo.list_for_task(conn, task_id) if row["state"] == "merged"]
        recent_task = str(task.get("updated_at") or "") >= since
        for gate in repo.gates_for_task(conn, task_id):
            payload = gate.get("payload") or {}
            decided = str(gate.get("decided_at") or "")
            if payload.get("by_master") and decided >= since and recent_task:
                found.append(
                    {
                        "gate_id": gate["gate_id"],
                        "task_id": task["task_id"],
                        "title": task.get("title") or task["task_id"],
                        "what": "plan" if gate["gate_type"] == "plan_approval" else "result",
                        "by": gate.get("decided_by"),
                        "at": gate.get("decided_at"),
                        "sent_back": bool(payload.get("sent_back")),
                        "can_send_back": not payload.get("sent_back")
                        and not pulls
                        and task.get("state") != "cancelled"
                        and (gate["gate_type"] == "final_go_ahead" or task.get("state") != "done"),
                        **(
                            {"revert_note": str(payload["revert_note"])}
                            if payload.get("revert_note")
                            else {}
                        ),
                    }
                )
            merged = payload.get("merged") if isinstance(payload.get("merged"), dict) else None
            merger = str((merged or {}).get("by") or "")
            master_merge = bool(merged) and merger not in ("", HUMAN)
            if (
                gate["gate_type"] == "final_go_ahead"
                and pulls
                and (master_merge or (payload.get("by_master") and not merged))
            ):
                at = str((merged or {}).get("at") or decided)
                if at < since:
                    continue
                files = _file_count(conn, task_id)
                found.append(
                    {
                        "gate_id": gate["gate_id"],
                        "task_id": task["task_id"],
                        "title": task.get("title") or task["task_id"],
                        "what": "merge",
                        "files": files,
                        "reviewed_by": str(task.get("reviewer") or ""),
                        "tested_by": str(pulls[0].get("qa_by") or task.get("qa_agent") or ""),
                        "by": str((merged or {}).get("by") or gate.get("decided_by") or ""),
                        "at": at,
                        "sent_back": bool(payload.get("sent_back")),
                        "can_send_back": not payload.get("sent_back")
                        and not payload.get("revert_ordered")
                        and task.get("state") != "cancelled",
                        **(
                            {"revert_note": str(payload["revert_note"])}
                            if payload.get("revert_note")
                            else {}
                        ),
                    }
                )
    return sorted(found, key=lambda item: str(item["at"]), reverse=True)


def _file_count(conn: sqlite3.Connection, task_id: str) -> int:
    work = repo.latest_ready_for_review(conn, task_id)
    if not work:
        return 0
    try:
        payload = json.loads(str(work.get("payload_json") or "{}"))
    except json.JSONDecodeError:
        return 0
    files = payload.get("changed_files") or [] if isinstance(payload, dict) else []
    return len(files) if isinstance(files, list) else 0
