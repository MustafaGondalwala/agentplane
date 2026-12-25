"""Goals, tasks, plans, reviews and gates: the storage side of the SDLC workflow.

Repositories take an open connection. The caller owns the transaction and the clock.
State transitions and who may move a task are service rules. These functions only
read and write rows.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

__all__ = [
    "approved_files",
    "assign_task",
    "clear_lease",
    "decide_gate_row",
    "gates_for_agent_sync",
    "gates_for_task",
    "get_gate",
    "get_goal",
    "get_plan",
    "get_review",
    "get_task",
    "goal_progress",
    "insert_gate",
    "insert_goal",
    "insert_plan",
    "insert_review",
    "insert_task",
    "latest_ready_for_review",
    "list_goals",
    "list_tasks",
    "max_plan_version",
    "pending_gates",
    "plans_for_task",
    "ready_for_review_seq",
    "reassign_task",
    "review_payloads_after",
    "reviews_for_task",
    "row_to_gate",
    "row_to_goal",
    "row_to_plan",
    "row_to_review",
    "row_to_task",
    "set_goal_status",
    "set_lease",
    "set_owned_paths",
    "set_plan_review",
    "set_plan_status",
    "set_task_state",
    "set_task_state_and_lease",
    "tasks_for_agent_sync",
    "unblock_task",
]


def _loads(raw: str | None, default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return default


def row_to_goal(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "goal_id": row["goal_id"],
        "title": row["title"],
        "description": row["description"],
        "parent_id": row["parent_id"],
        "status": row["status"],
        "owner": row["owner"],
        "priority": int(row["priority"]),
        "acceptance": _loads(row["acceptance_json"], []),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def row_to_task(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "task_id": row["task_id"],
        "goal_id": row["goal_id"],
        "title": row["title"],
        "for_you": row["for_you"],
        "description": row["description"],
        "role": row["role"],
        "module": row["module"],
        "assignee": row["assignee"],
        "reviewer": row["reviewer"],
        "qa_agent": row["qa_agent"],
        "state": row["state"],
        "prev_state": row["prev_state"],
        "priority": int(row["priority"]),
        "owned_paths": _loads(row["owned_paths_json"], []),
        "lease_owner": row["lease_owner"],
        "lease_expires_at": row["lease_expires_at"],
        "artifacts_dir": row["artifacts_dir"],
        "created_by": row["created_by"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def row_to_plan(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "plan_id": row["plan_id"],
        "task_id": row["task_id"],
        "version": int(row["version"]),
        "author": row["author"],
        "summary": row["summary"],
        "steps": _loads(row["steps_json"], []),
        "inputs": _loads(row["inputs_json"], []),
        "outputs": _loads(row["outputs_json"], []),
        "test_plan": _loads(row["test_plan_json"], []),
        "files_to_touch": _loads(row["files_to_touch_json"], []),
        "risks": _loads(row["risks_json"], []),
        "parts": _loads(row["parts_json"], {}),
        "validation": _loads(row["validation_json"], {}),
        "require_spec": bool(row["require_spec"]),
        "status": row["status"],
        "created_at": row["created_at"],
    }


def row_to_review(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "review_id": row["review_id"],
        "task_id": row["task_id"],
        "reviewer": row["reviewer"],
        "kind": row["kind"],
        "verdict": row["verdict"],
        "summary": row["summary"],
        "findings": _loads(row["findings_json"], []),
        "test_results": _loads(row["test_results_json"], []),
        "created_at": row["created_at"],
    }


def _public_payload(raw: str) -> Any:
    """A gate payload without the baseline, which only the submit check reads."""
    payload = _loads(raw, {})
    if isinstance(payload, dict):
        payload.pop("baseline", None)
    return payload


def row_to_gate(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "gate_id": row["gate_id"],
        "task_id": row["task_id"],
        "gate_type": row["gate_type"],
        "status": row["status"],
        "requested_by": row["requested_by"],
        "decided_by": row["decided_by"],
        "decision_note": row["decision_note"],
        "payload": _public_payload(row["payload_json"]),
        "created_at": row["created_at"],
        "decided_at": row["decided_at"],
    }


# ---- goals -----------------------------------------------------------------------------------


def insert_goal(
    conn: sqlite3.Connection,
    *,
    goal_id: str,
    title: str,
    description: str,
    parent_id: str | None,
    owner: str | None,
    priority: int,
    acceptance_json: str,
    now: str,
) -> None:
    conn.execute(
        """
        INSERT INTO goals (goal_id, title, description, parent_id, status, owner, priority,
                           acceptance_json, created_at, updated_at)
        VALUES (?, ?, ?, ?, 'todo', ?, ?, ?, ?, ?)
        """,
        (goal_id, title, description, parent_id, owner, priority, acceptance_json, now, now),
    )


def get_goal(conn: sqlite3.Connection, goal_id: str) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM goals WHERE goal_id = ?", (goal_id,)).fetchone()
    return row_to_goal(row) if row else None


def goal_progress(conn: sqlite3.Connection, goal_id: str) -> tuple[int, int, int]:
    """Return (total tasks, done tasks, cancelled tasks) for a goal."""
    row = conn.execute(
        """
        SELECT COUNT(*) AS total,
               SUM(CASE WHEN state = 'done' THEN 1 ELSE 0 END) AS done_count,
               SUM(CASE WHEN state = 'cancelled' THEN 1 ELSE 0 END) AS cancelled_count
        FROM tasks WHERE goal_id = ?
        """,
        (goal_id,),
    ).fetchone()
    return int(row["total"] or 0), int(row["done_count"] or 0), int(row["cancelled_count"] or 0)


def list_goals(conn: sqlite3.Connection, *, status: str | None) -> list[dict[str, Any]]:
    if status is None:
        rows = conn.execute("SELECT * FROM goals ORDER BY priority ASC, created_at ASC").fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM goals WHERE status = ? ORDER BY priority ASC, created_at ASC", (status,)
        ).fetchall()
    return [row_to_goal(row) for row in rows]


def set_goal_status(conn: sqlite3.Connection, goal_id: str, status: str, *, now: str) -> None:
    conn.execute(
        "UPDATE goals SET status = ?, updated_at = ? WHERE goal_id = ?", (status, now, goal_id)
    )


# ---- tasks -----------------------------------------------------------------------------------


def insert_task(
    conn: sqlite3.Connection,
    *,
    task_id: str,
    goal_id: str | None,
    title: str,
    description: str,
    role: str,
    module: str | None,
    priority: int,
    owned_paths_json: str,
    artifacts_dir: str,
    created_by: str,
    now: str,
    for_you: str = "",
) -> None:
    conn.execute(
        """
        INSERT INTO tasks (
            task_id, goal_id, title, description, role, module, assignee, reviewer, qa_agent,
            state, prev_state, priority, owned_paths_json, lease_owner, lease_expires_at,
            artifacts_dir, created_by, created_at, updated_at, for_you
        ) VALUES (?, ?, ?, ?, ?, ?, NULL, NULL, NULL, 'intake', NULL, ?, ?, NULL, NULL,
                  ?, ?, ?, ?, ?)
        """,
        (
            task_id,
            goal_id,
            title,
            description,
            role,
            module,
            priority,
            owned_paths_json,
            artifacts_dir,
            created_by,
            now,
            now,
            for_you,
        ),
    )


def get_task(conn: sqlite3.Connection, task_id: str) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
    return row_to_task(row) if row else None


def assign_task(
    conn: sqlite3.Connection,
    task_id: str,
    *,
    assignee: str,
    reviewer: str | None,
    qa_agent: str | None,
    state: str,
    now: str,
) -> None:
    conn.execute(
        """
        UPDATE tasks
        SET assignee = ?,
            reviewer = COALESCE(?, reviewer),
            qa_agent = COALESCE(?, qa_agent),
            prev_state = state,
            state = ?,
            updated_at = ?
        WHERE task_id = ?
        """,
        (assignee, reviewer, qa_agent, state, now, task_id),
    )


def reassign_task(
    conn: sqlite3.Connection,
    task_id: str,
    *,
    assignee: str,
    reviewer: str | None,
    qa_agent: str | None,
    lease_owner: str | None,
    now: str,
) -> None:
    conn.execute(
        """
        UPDATE tasks
        SET assignee = ?, reviewer = COALESCE(?, reviewer), qa_agent = COALESCE(?, qa_agent),
            lease_owner = CASE WHEN ? IS NOT NULL THEN ? ELSE lease_owner END, updated_at = ?
        WHERE task_id = ?
        """,
        (assignee, reviewer, qa_agent, lease_owner, lease_owner, now, task_id),
    )


def set_lease(
    conn: sqlite3.Connection, task_id: str, *, lease_owner: str, lease_expires_at: str, now: str
) -> None:
    conn.execute(
        "UPDATE tasks SET lease_owner = ?, lease_expires_at = ?, updated_at = ? WHERE task_id = ?",
        (lease_owner, lease_expires_at, now, task_id),
    )


def clear_lease(conn: sqlite3.Connection, task_id: str, *, now: str) -> None:
    conn.execute(
        "UPDATE tasks SET lease_owner = NULL, lease_expires_at = NULL, updated_at = ? "
        "WHERE task_id = ?",
        (now, task_id),
    )


def set_task_state(conn: sqlite3.Connection, task_id: str, state: str, *, now: str) -> None:
    """Move a task to ``state`` and remember the previous one."""
    conn.execute(
        "UPDATE tasks SET prev_state = state, state = ?, updated_at = ? WHERE task_id = ?",
        (state, now, task_id),
    )


def set_task_state_and_lease(
    conn: sqlite3.Connection,
    task_id: str,
    state: str,
    *,
    lease_owner: str | None,
    lease_expires_at: str | None,
    now: str,
) -> None:
    """Move a task to ``state`` and set (or clear, with None) its lease in one statement."""
    conn.execute(
        """
        UPDATE tasks
        SET prev_state = state,
            state = ?,
            lease_owner = ?,
            lease_expires_at = ?,
            updated_at = ?
        WHERE task_id = ?
        """,
        (state, lease_owner, lease_expires_at, now, task_id),
    )


def unblock_task(conn: sqlite3.Connection, task_id: str, state: str, *, now: str) -> None:
    conn.execute(
        "UPDATE tasks SET prev_state = 'blocked', state = ?, updated_at = ? WHERE task_id = ?",
        (state, now, task_id),
    )


def set_plan_review(conn: sqlite3.Connection, task_id: str, *, now: str) -> None:
    conn.execute(
        """
        UPDATE tasks
        SET prev_state = state,
            state = 'plan_review',
            updated_at = ?
        WHERE task_id = ?
        """,
        (now, task_id),
    )


def set_owned_paths(
    conn: sqlite3.Connection, task_id: str, *, owned_paths_json: str, now: str
) -> None:
    conn.execute(
        "UPDATE tasks SET owned_paths_json = ?, updated_at = ? WHERE task_id = ?",
        (owned_paths_json, now, task_id),
    )


def list_tasks(
    conn: sqlite3.Connection,
    *,
    state: str | None,
    assignee: str | None,
    goal_id: str | None,
    limit: int,
) -> list[dict[str, Any]]:
    """List tasks with optional filters, highest priority and most recently updated first."""
    rows = conn.execute(
        """
        SELECT * FROM tasks
        WHERE (? IS NULL OR state = ?)
          AND (? IS NULL OR assignee = ?)
          AND (? IS NULL OR goal_id = ?)
        ORDER BY priority ASC, updated_at DESC LIMIT ?
        """,
        (state, state, assignee, assignee, goal_id, goal_id, max(1, int(limit))),
    ).fetchall()
    return [row_to_task(row) for row in rows]


def tasks_for_agent_sync(conn: sqlite3.Connection, agent_id: str) -> list[dict[str, Any]]:
    """Tasks an agent must act on now: its own work, or review it owes."""
    rows = conn.execute(
        """
        SELECT * FROM tasks
        WHERE (assignee = ? AND state IN ('assigned', 'planning', 'in_progress'))
           OR ((reviewer = ? OR qa_agent = ?) AND state = 'in_review')
        ORDER BY priority ASC, updated_at DESC
        """,
        (agent_id, agent_id, agent_id),
    ).fetchall()
    return [row_to_task(row) for row in rows]


# ---- plans -----------------------------------------------------------------------------------


def max_plan_version(conn: sqlite3.Connection, task_id: str) -> int:
    row = conn.execute(
        "SELECT COALESCE(MAX(version), 0) AS v FROM plans WHERE task_id = ?", (task_id,)
    ).fetchone()
    return int(row["v"]) if row else 0


def insert_plan(
    conn: sqlite3.Connection,
    *,
    plan_id: str,
    task_id: str,
    version: int,
    author: str,
    summary: str,
    steps_json: str,
    inputs_json: str,
    outputs_json: str,
    test_plan_json: str,
    files_to_touch_json: str,
    risks_json: str,
    validation_json: str,
    status: str,
    now: str,
    require_spec: bool = False,
    parts_json: str = "{}",
) -> None:
    conn.execute(
        """
        INSERT INTO plans (
            plan_id, task_id, version, author, summary, steps_json, inputs_json, outputs_json,
            test_plan_json, files_to_touch_json, risks_json, validation_json, status, created_at,
            require_spec, parts_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            plan_id,
            task_id,
            version,
            author,
            summary,
            steps_json,
            inputs_json,
            outputs_json,
            test_plan_json,
            files_to_touch_json,
            risks_json,
            validation_json,
            status,
            now,
            1 if require_spec else 0,
            parts_json,
        ),
    )


def get_plan(conn: sqlite3.Connection, plan_id: str) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM plans WHERE plan_id = ?", (plan_id,)).fetchone()
    return row_to_plan(row) if row else None


def plans_for_task(conn: sqlite3.Connection, task_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM plans WHERE task_id = ? ORDER BY version ASC", (task_id,)
    ).fetchall()
    return [row_to_plan(row) for row in rows]


def approved_files(conn: sqlite3.Connection, task_id: str) -> list[str]:
    """The files of every approved plan of ``task_id``, each once: a later plan adds to
    the earlier ones and takes nothing away.
    """
    rows = conn.execute(
        "SELECT files_to_touch_json FROM plans "
        "WHERE task_id = ? AND status = 'approved' ORDER BY version",
        (task_id,),
    ).fetchall()
    found = (str(path) for row in rows for path in _loads(row["files_to_touch_json"], []))
    return list(dict.fromkeys(found))


def approved_plans_of_other_tasks(conn: sqlite3.Connection, task_id: str) -> list[dict[str, Any]]:
    """The latest approved plan of every other task not cancelled, with how far its work got.

    ``files_to_touch`` holds the files of all its approved plans.
    """
    rows = conn.execute(
        """
        SELECT p.*, t.state AS task_state, t.prev_state AS task_prev_state,
               t.updated_at AS task_updated_at,
               (SELECT e.ts FROM events e
                 WHERE e.task_id = p.task_id AND e.kind = 'task.ready_for_review'
                 ORDER BY e.seq DESC LIMIT 1) AS submitted_at
        FROM plans p
        JOIN tasks t ON t.task_id = p.task_id
        WHERE p.status = 'approved'
          AND p.task_id != ?
          AND t.state != 'cancelled'
          AND p.version = (
              SELECT MAX(version) FROM plans WHERE task_id = p.task_id AND status = 'approved'
          )
        """,
        (task_id,),
    ).fetchall()
    extra = ("task_state", "task_prev_state", "task_updated_at", "submitted_at")
    return [
        {
            **row_to_plan(row),
            **{key: row[key] for key in extra},
            "files_to_touch": approved_files(conn, row["task_id"]),
        }
        for row in rows
    ]


def open_plans_of_other_tasks(conn: sqlite3.Connection, task_id: str) -> list[dict[str, Any]]:
    """``{task_id, title, files}`` of every other unfinished task with a plan in force or
    waiting at Gate 1: its approved plans and its latest waiting one together.
    """
    rows = conn.execute(
        """
        SELECT p.task_id, t.title, p.files_to_touch_json
        FROM plans p
        JOIN tasks t ON t.task_id = p.task_id
        WHERE p.status IN ('approved', 'pending_approval')
          AND p.task_id != ?
          AND t.state NOT IN ('done', 'cancelled')
          AND (p.status = 'approved' OR p.version = (
              SELECT MAX(version) FROM plans WHERE task_id = p.task_id AND status = p.status
          ))
        ORDER BY t.created_at, p.task_id, p.version
        """,
        (task_id,),
    ).fetchall()
    found: dict[str, dict[str, Any]] = {}
    for row in rows:
        plan = found.setdefault(
            row["task_id"], {"task_id": row["task_id"], "title": row["title"], "files": []}
        )
        files = [*plan["files"], *_loads(row["files_to_touch_json"], [])]
        plan["files"] = list(dict.fromkeys(files))
    return list(found.values())


def first_approval(conn: sqlite3.Connection, task_id: str) -> tuple[str | None, dict[str, Any]]:
    """When Gate 1 was first approved for ``task_id``, and the baseline recorded then."""
    row = conn.execute(
        "SELECT decided_at, payload_json FROM gates "
        "WHERE task_id = ? AND gate_type = 'plan_approval' AND status = 'approved' "
        "ORDER BY decided_at ASC LIMIT 1",
        (task_id,),
    ).fetchone()
    if row is None:
        return None, {}
    return row["decided_at"], _loads(row["payload_json"], {}).get("baseline") or {}


def set_gate_payload(conn: sqlite3.Connection, gate_id: str, payload_json: str) -> None:
    conn.execute("UPDATE gates SET payload_json = ? WHERE gate_id = ?", (payload_json, gate_id))


def set_plan_status(conn: sqlite3.Connection, plan_id: str, status: str) -> None:
    conn.execute("UPDATE plans SET status = ? WHERE plan_id = ?", (status, plan_id))


# ---- gates -----------------------------------------------------------------------------------


def insert_gate(
    conn: sqlite3.Connection,
    *,
    gate_id: str,
    task_id: str,
    gate_type: str,
    requested_by: str,
    payload_json: str,
    now: str,
) -> None:
    conn.execute(
        """
        INSERT INTO gates (
            gate_id, task_id, gate_type, status, requested_by, decided_by, decision_note,
            payload_json, created_at, decided_at
        ) VALUES (?, ?, ?, 'pending', ?, NULL, NULL, ?, ?, NULL)
        """,
        (gate_id, task_id, gate_type, requested_by, payload_json, now),
    )


def get_gate(conn: sqlite3.Connection, gate_id: str) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM gates WHERE gate_id = ?", (gate_id,)).fetchone()
    return row_to_gate(row) if row else None


def gates_for_task(conn: sqlite3.Connection, task_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM gates WHERE task_id = ? ORDER BY created_at ASC", (task_id,)
    ).fetchall()
    return [row_to_gate(row) for row in rows]


def pending_gates(conn: sqlite3.Connection, *, gate_type: str | None) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM gates WHERE status = 'pending' AND (? IS NULL OR gate_type = ?) "
        "ORDER BY created_at ASC",
        (gate_type, gate_type),
    ).fetchall()
    return [row_to_gate(row) for row in rows]


def gates_for_agent_sync(conn: sqlite3.Connection, agent_id: str) -> list[dict[str, Any]]:
    """Pending gates an agent asked for, or that touch a task it is assigned to."""
    rows = conn.execute(
        """
        SELECT g.* FROM gates g
        JOIN tasks t ON g.task_id = t.task_id
        WHERE g.status = 'pending'
          AND (t.assignee = ? OR g.requested_by = ?)
        ORDER BY g.created_at ASC
        """,
        (agent_id, agent_id),
    ).fetchall()
    return [row_to_gate(row) for row in rows]


def decide_gate_row(
    conn: sqlite3.Connection,
    gate_id: str,
    *,
    status: str,
    decided_by: str,
    decision_note: str | None,
    decided_at: str,
) -> None:
    conn.execute(
        "UPDATE gates SET status = ?, decided_by = ?, decision_note = ?, decided_at = ? "
        "WHERE gate_id = ?",
        (status, decided_by, decision_note, decided_at, gate_id),
    )


def close_pending_gates(
    conn: sqlite3.Connection,
    task_id: str,
    *,
    status: str,
    decided_by: str,
    decision_note: str | None,
    decided_at: str,
) -> int:
    """Close any pending gates for ``task_id`` and return the number updated."""
    cur = conn.execute(
        "UPDATE gates SET status = ?, decided_by = ?, decision_note = ?, decided_at = ? "
        "WHERE task_id = ? AND status = 'pending'",
        (status, decided_by, decision_note, decided_at, task_id),
    )
    return int(cur.rowcount)


# ---- reviews and review events ---------------------------------------------------------------


def insert_review(
    conn: sqlite3.Connection,
    *,
    review_id: str,
    task_id: str,
    reviewer: str,
    kind: str,
    verdict: str,
    summary: str,
    findings_json: str,
    test_results_json: str,
    now: str,
) -> None:
    conn.execute(
        """
        INSERT INTO reviews (review_id, task_id, reviewer, kind, verdict, summary, findings_json,
                             test_results_json, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            review_id,
            task_id,
            reviewer,
            kind,
            verdict,
            summary,
            findings_json,
            test_results_json,
            now,
        ),
    )


def get_review(conn: sqlite3.Connection, review_id: str) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM reviews WHERE review_id = ?", (review_id,)).fetchone()
    return row_to_review(row) if row else None


def reviews_for_task(conn: sqlite3.Connection, task_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM reviews WHERE task_id = ? ORDER BY created_at ASC", (task_id,)
    ).fetchall()
    return [row_to_review(row) for row in rows]


def ready_for_review_seq(conn: sqlite3.Connection, task_id: str) -> int:
    row = conn.execute(
        "SELECT COALESCE(MAX(seq), 0) AS s FROM events "
        "WHERE task_id = ? AND kind = 'task.ready_for_review'",
        (task_id,),
    ).fetchone()
    return int(row["s"]) if row else 0


def latest_ready_for_review(conn: sqlite3.Connection, task_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT ts, from_agent, summary, payload_json FROM events "
        "WHERE task_id = ? AND kind = 'task.ready_for_review' ORDER BY seq DESC LIMIT 1",
        (task_id,),
    ).fetchone()
    return dict(row) if row else None


def review_payloads_after(conn: sqlite3.Connection, task_id: str, after_seq: int) -> list[str]:
    rows = conn.execute(
        "SELECT payload_json FROM events "
        "WHERE task_id = ? AND kind = 'review.recorded' AND seq > ? ORDER BY seq ASC",
        (task_id, after_seq),
    ).fetchall()
    return [str(row["payload_json"]) for row in rows]
