"""Controller repository: SQLite reads and writes for plan, lease, nudges, and quarantine."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence
from typing import Any

__all__ = [
    "acquire_lease",
    "active_eta_agents",
    "current_lease",
    "get_nudge",
    "list_plan",
    "mark_candidate_emitted",
    "open_gates_for_reconcile",
    "open_tasks_for_reconcile",
    "open_threads_for_reconcile",
    "open_tickets_for_reconcile",
    "quarantine_agent_rows",
    "ready_pulls_of_open_tasks",
    "record_nudge",
    "release_agent_row",
    "replace_plan",
]


def current_lease(conn: sqlite3.Connection) -> dict[str, Any] | None:
    """Return the singleton controller lease row, or None."""
    row = conn.execute("SELECT * FROM controller_lease WHERE id = 1").fetchone()
    return dict(row) if row else None


def acquire_lease(
    conn: sqlite3.Connection,
    *,
    owner: str,
    now_iso: str,
    expires_at: str,
) -> dict[str, Any]:
    """Upsert the singleton controller lease row."""
    conn.execute(
        """
        INSERT INTO controller_lease (id, owner, acquired_at, expires_at)
        VALUES (1, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            owner = excluded.owner,
            acquired_at = excluded.acquired_at,
            expires_at = excluded.expires_at
        """,
        (owner, now_iso, expires_at),
    )
    row = current_lease(conn)
    if row is None:
        raise KeyError("controller lease missing after upsert")
    return row


def replace_plan(
    conn: sqlite3.Connection,
    items: Sequence[dict[str, Any]],
    *,
    now_iso: str,
) -> None:
    """Replace all ``controller_plan`` rows with ``items`` inside the current transaction."""
    conn.execute("DELETE FROM controller_plan")
    for it in items:
        conn.execute(
            """
            INSERT INTO controller_plan (
                item_id, kind, owner, status, health, eta_at, priority,
                blocked_by, next_step, next_actor, auto_action, details_json, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(it["item_id"]),
                str(it["kind"]),
                it.get("owner"),
                str(it["status"]),
                str(it["health"]),
                it.get("eta_at"),
                int(it.get("priority", 2)),
                it.get("blocked_by"),
                str(it["next_step"]),
                str(it["next_actor"]),
                it.get("auto_action"),
                json.dumps(it.get("details") or {}, ensure_ascii=False),
                now_iso,
            ),
        )


def list_plan(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Return all ``controller_plan`` rows ordered by priority and update time."""
    rows = conn.execute(
        "SELECT * FROM controller_plan ORDER BY priority ASC, updated_at ASC"
    ).fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        try:
            d["details"] = json.loads(d.pop("details_json") or "{}")
        except ValueError:
            d["details"] = {}
        out.append(d)
    return out


def get_nudge(conn: sqlite3.Connection, nudge_key: str) -> dict[str, Any] | None:
    """Return the nudge record for ``nudge_key``, or None."""
    row = conn.execute(
        "SELECT * FROM controller_nudges WHERE nudge_key = ?", (nudge_key,)
    ).fetchone()
    return dict(row) if row else None


def record_nudge(
    conn: sqlite3.Connection,
    *,
    nudge_key: str,
    item_id: str,
    target_agent: str,
    now_iso: str,
) -> dict[str, Any]:
    """Insert or increment a deduplicated nudge record."""
    conn.execute(
        """
        INSERT INTO controller_nudges (
            nudge_key, item_id, target_agent, last_nudged_at, count, candidate_emitted
        )
        VALUES (?, ?, ?, ?, 1, 0)
        ON CONFLICT(nudge_key) DO UPDATE SET
            last_nudged_at = excluded.last_nudged_at,
            count = controller_nudges.count + 1
        """,
        (nudge_key, item_id, target_agent, now_iso),
    )
    row = get_nudge(conn, nudge_key)
    if row is None:
        raise KeyError(f"controller nudge missing after upsert: {nudge_key}")
    return row


def mark_candidate_emitted(conn: sqlite3.Connection, nudge_key: str) -> None:
    """Mark a repeated-nudge escalation candidate as emitted."""
    conn.execute(
        "UPDATE controller_nudges SET candidate_emitted = 1 WHERE nudge_key = ?",
        (nudge_key,),
    )


def active_eta_agents(conn: sqlite3.Connection, *, now_iso: str) -> set[str]:
    """Return agents currently working under an unexpired ETA on threads or tickets."""
    out: set[str] = set()
    for r in conn.execute(
        "SELECT eta_by FROM threads WHERE status = 'open' AND eta_by IS NOT NULL "
        "AND eta_at IS NOT NULL AND eta_at > ?",
        (now_iso,),
    ).fetchall():
        out.add(str(r["eta_by"]))
    for r in conn.execute(
        "SELECT owner FROM tickets WHERE state IN ('assigned', 'fixing') "
        "AND owner IS NOT NULL AND eta_at IS NOT NULL AND eta_at > ?",
        (now_iso,),
    ).fetchall():
        out.add(str(r["owner"]))
    return out


def open_tasks_for_reconcile(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Return non-terminal tasks for controller inspection."""
    rows = conn.execute(
        "SELECT * FROM tasks WHERE state NOT IN ('done', 'cancelled') "
        "ORDER BY priority ASC, updated_at ASC"
    ).fetchall()
    return [dict(r) for r in rows]


def review_wait_since(conn: sqlite3.Connection, task_id: str) -> tuple[str, int] | None:
    """When the task last waited on a reviewer, as ``(ts, seq)`` of the latest wait event.

    The latest submit-work or review event starts a new wait; its seq names the cycle.
    """
    row = conn.execute(
        "SELECT ts, seq FROM events "
        "WHERE task_id = ? AND kind IN ('task.ready_for_review', 'review.recorded') "
        "ORDER BY seq DESC LIMIT 1",
        (task_id,),
    ).fetchone()
    return (str(row["ts"]), int(row["seq"])) if row else None


def clear_nudge(conn: sqlite3.Connection, nudge_key: str) -> None:
    """Forget a nudge record so the next nudge for that key starts counting again."""
    conn.execute("DELETE FROM controller_nudges WHERE nudge_key = ?", (nudge_key,))


def open_tickets_for_reconcile(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Return non-terminal tickets for controller inspection."""
    rows = conn.execute(
        "SELECT * FROM tickets WHERE state NOT IN ('closed', 'rejected') ORDER BY updated_at ASC"
    ).fetchall()
    return [dict(r) for r in rows]


def open_threads_for_reconcile(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Return open/answered/escalated threads for controller inspection."""
    rows = conn.execute(
        "SELECT * FROM threads WHERE status != 'closed' ORDER BY updated_at ASC"
    ).fetchall()
    return [dict(r) for r in rows]


def open_gates_for_reconcile(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Return pending HITL gates for controller inspection."""
    rows = conn.execute(
        "SELECT * FROM gates WHERE status = 'pending' ORDER BY created_at ASC"
    ).fetchall()
    return [dict(r) for r in rows]


def ready_pulls_of_open_tasks(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Return the pull requests marked ready on unfinished tasks, with each assignee (K15)."""
    rows = conn.execute(
        "SELECT p.task_id, p.number, p.head_sha, p.qa_verdict, p.qa_head_sha, t.assignee "
        "FROM task_pulls p JOIN tasks t ON t.task_id = p.task_id "
        "WHERE p.state = 'ready' AND t.state NOT IN ('done', 'cancelled') "
        "ORDER BY p.task_id, p.number"
    ).fetchall()
    return [dict(row) for row in rows]


def submissions_of_open_tasks(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Return each author's latest submitted files per unfinished task.

    Every row has ``agent_id``, ``task_id``, ``changed_files`` and that task's
    ``owned_paths_json``.
    """
    rows = conn.execute(
        "SELECT e.from_agent, e.task_id, e.payload_json, t.owned_paths_json "
        "FROM events e JOIN tasks t ON t.task_id = e.task_id "
        "WHERE e.kind = 'task.ready_for_review' AND t.state NOT IN ('done', 'cancelled') "
        "ORDER BY e.seq ASC"
    ).fetchall()
    latest: dict[tuple[str, str], dict[str, Any]] = {}
    for row in rows:
        try:
            payload = json.loads(row["payload_json"] or "{}")
        except ValueError:
            payload = {}
        files = payload.get("changed_files") if isinstance(payload, dict) else None
        if isinstance(files, list):
            latest[(str(row["from_agent"]), str(row["task_id"]))] = {
                "agent_id": str(row["from_agent"]),
                "task_id": str(row["task_id"]),
                "changed_files": [str(path) for path in files],
                "owned_paths_json": row["owned_paths_json"],
            }
    return list(latest.values())


def quarantine_agent_rows(
    conn: sqlite3.Connection, agent_id: str, *, now_iso: str
) -> tuple[list[str], list[str]]:
    """Mark ``agent_id`` quarantined, clear task leases, and return affected ids."""
    conn.execute(
        "UPDATE agents SET status = 'quarantined', last_seen = ? WHERE agent_id = ?",
        (now_iso, agent_id),
    )
    task_rows = conn.execute(
        "SELECT task_id FROM tasks WHERE assignee = ? AND state NOT IN ('done', 'cancelled')",
        (agent_id,),
    ).fetchall()
    task_ids = [str(r["task_id"]) for r in task_rows]
    conn.execute(
        "UPDATE tasks SET lease_owner = NULL, lease_expires_at = NULL, updated_at = ? "
        "WHERE lease_owner = ?",
        (now_iso, agent_id),
    )
    ticket_rows = conn.execute(
        "SELECT ticket_id FROM tickets WHERE owner = ? AND state IN ('assigned', 'fixing')",
        (agent_id,),
    ).fetchall()
    ticket_ids = [str(r["ticket_id"]) for r in ticket_rows]
    conn.execute(
        "UPDATE tickets SET owner = NULL, state = 'triaged', eta_at = NULL, updated_at = ? "
        "WHERE owner = ? AND state IN ('assigned', 'fixing')",
        (now_iso, agent_id),
    )
    return task_ids, ticket_ids


def release_agent_row(conn: sqlite3.Connection, agent_id: str, *, now_iso: str) -> bool:
    """Return a quarantined agent to ``idle``. False when it was not quarantined."""
    cursor = conn.execute(
        "UPDATE agents SET status = 'idle', last_seen = ? "
        "WHERE agent_id = ? AND status = 'quarantined'",
        (now_iso, agent_id),
    )
    return cursor.rowcount == 1
