"""Agent registry rows: register, heartbeat, lookup and list.

Repositories take an open connection. The caller owns the transaction and the
clock (``now``). Validation of inputs is a service concern.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence
from typing import Any

from agentplane.domain.agents import FINISHED
from agentplane.storage.repositories.settings import get_setting

__all__ = [
    "addresses",
    "clear_finished",
    "delete_agent",
    "finished_ids",
    "get_agent",
    "last_given_by_master",
    "list_agents",
    "open_work",
    "set_finished",
    "set_shown_marks",
    "set_status_and_metadata",
    "set_tier",
    "shown_marks",
    "touch_agent",
    "upsert_agent",
]

# Metadata key for verify and decide items that listen has already named.
SHOWN_WAKE = "shown_wake"


def _loads(raw: str | None, default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return default


def _row_to_agent(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "agent_id": row["agent_id"],
        "role": row["role"],
        "tier": row["tier"],
        "parent_agent": row["parent_agent"],
        "runtime": row["runtime"],
        "session_ref": row["session_ref"],
        "status": row["status"],
        "owned_paths": _loads(row["owned_paths_json"], []),
        "metadata": _loads(row["metadata_json"], {}),
        "registered_at": row["registered_at"],
        "last_seen": row["last_seen"],
    }


def get_agent(conn: sqlite3.Connection, agent_id: str) -> dict[str, Any] | None:
    """Return one agent row as a dict, or None when the agent is not registered."""
    row = conn.execute("SELECT * FROM agents WHERE agent_id = ?", (agent_id,)).fetchone()
    return _row_to_agent(row) if row else None


def upsert_agent(
    conn: sqlite3.Connection,
    *,
    agent_id: str,
    role: str,
    tier: str,
    parent_agent: str | None,
    runtime: str,
    session_ref: str | None,
    status: str,
    owned_paths: Sequence[str],
    metadata: dict[str, Any],
    now: str,
) -> dict[str, Any]:
    """Insert or update an agent. ``registered_at`` is kept from the first registration.

    A quarantined agent stays quarantined: only a release lifts it.
    """
    existing = conn.execute(
        "SELECT registered_at FROM agents WHERE agent_id = ?", (agent_id,)
    ).fetchone()
    registered_at = existing["registered_at"] if existing else now
    conn.execute(
        """
        INSERT INTO agents (
            agent_id, role, tier, parent_agent, runtime, session_ref, status,
            owned_paths_json, metadata_json, registered_at, last_seen
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(agent_id) DO UPDATE SET
            role = excluded.role,
            tier = excluded.tier,
            parent_agent = COALESCE(excluded.parent_agent, agents.parent_agent),
            runtime = excluded.runtime,
            session_ref = COALESCE(excluded.session_ref, agents.session_ref),
            status = CASE agents.status
                WHEN 'quarantined' THEN agents.status ELSE excluded.status END,
            owned_paths_json = excluded.owned_paths_json,
            metadata_json = excluded.metadata_json,
            last_seen = excluded.last_seen
        """,
        (
            agent_id,
            role,
            tier,
            parent_agent,
            runtime,
            session_ref,
            status,
            json.dumps(list(owned_paths)),
            json.dumps(metadata),
            registered_at,
            now,
        ),
    )
    row = conn.execute("SELECT * FROM agents WHERE agent_id = ?", (agent_id,)).fetchone()
    return _row_to_agent(row)


def touch_agent(
    conn: sqlite3.Connection,
    agent_id: str,
    *,
    status: str | None,
    session_ref: str | None,
    now: str,
) -> dict[str, Any] | None:
    """Record a heartbeat. Return the updated row, or None when the agent is unknown."""
    row = conn.execute("SELECT * FROM agents WHERE agent_id = ?", (agent_id,)).fetchone()
    if not row:
        return None
    held = row["status"] == "quarantined"
    new_status = row["status"] if held else status or row["status"]
    new_ref = session_ref if session_ref is not None else row["session_ref"]
    conn.execute(
        "UPDATE agents SET status = ?, session_ref = ?, last_seen = ? WHERE agent_id = ?",
        (new_status, new_ref, now, agent_id),
    )
    updated = conn.execute("SELECT * FROM agents WHERE agent_id = ?", (agent_id,)).fetchone()
    return _row_to_agent(updated)


_LIST_ALL = "SELECT * FROM agents ORDER BY registered_at ASC"
_LIST_BY_ROLE = "SELECT * FROM agents WHERE role = ? ORDER BY registered_at ASC"
_LIST_BY_STATUS = "SELECT * FROM agents WHERE status = ? ORDER BY registered_at ASC"
_LIST_BY_ROLE_AND_STATUS = (
    "SELECT * FROM agents WHERE role = ? AND status = ? ORDER BY registered_at ASC"
)


def list_agents(
    conn: sqlite3.Connection,
    *,
    role: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Return agents, optionally filtered by role and status, oldest registration first."""
    # Fixed statements with bound parameters only: no SQL is built from strings at runtime.
    if role and status:
        rows = conn.execute(_LIST_BY_ROLE_AND_STATUS, (role, status)).fetchall()
    elif role:
        rows = conn.execute(_LIST_BY_ROLE, (role,)).fetchall()
    elif status:
        rows = conn.execute(_LIST_BY_STATUS, (status,)).fetchall()
    else:
        rows = conn.execute(_LIST_ALL).fetchall()
    return [_row_to_agent(row) for row in rows]


def addresses(conn: sqlite3.Connection, agent_id: str) -> list[str]:
    """Bus addresses an agent receives on: its own id, plus the master alias for masters."""
    result = [agent_id]
    try:
        row = conn.execute("SELECT tier FROM agents WHERE agent_id = ?", (agent_id,)).fetchone()
    except sqlite3.OperationalError:
        row = None
    if row and row["tier"] == "master":
        alias = get_setting(conn, "master_address")
        if alias and alias not in result:
            result.append(alias)
    return result


def set_status_and_metadata(
    conn: sqlite3.Connection, agent_id: str, *, status: str, metadata_json: str, now: str
) -> None:
    """Record a heartbeat status with its metadata and last-seen time.

    A quarantined agent stays quarantined: only a release lifts it.
    """
    conn.execute(
        "UPDATE agents SET status = CASE status WHEN 'quarantined' THEN status ELSE ? END, "
        "metadata_json = ?, last_seen = ? WHERE agent_id = ?",
        (status, metadata_json, now, agent_id),
    )


def set_tier(conn: sqlite3.Connection, agent_id: str, tier: str) -> None:
    """Store a registered agent's tier. Who may do so is decided in ``services.roles``."""
    conn.execute("UPDATE agents SET tier = ? WHERE agent_id = ?", (tier, agent_id))


_OPEN_WORK = (
    "SELECT assignee AS a, task_id AS item FROM tasks WHERE state NOT IN ('done', 'cancelled') "
    "UNION SELECT reviewer, task_id FROM tasks WHERE state NOT IN ('done', 'cancelled') "
    "UNION SELECT qa_agent, task_id FROM tasks WHERE state NOT IN ('done', 'cancelled') "
    "UNION SELECT owner, ticket_id FROM tickets WHERE state NOT IN ('closed', 'rejected') "
    "UNION SELECT to_agent, thread_id FROM threads WHERE status IN ('open', 'escalated') "
    "ORDER BY 1, 2"
)


def open_work(conn: sqlite3.Connection) -> dict[str, list[str]]:
    """The unfinished tasks, tickets and threads that wait on each agent."""
    held: dict[str, list[str]] = {}
    for row in conn.execute(_OPEN_WORK).fetchall():
        if row["a"]:
            held.setdefault(str(row["a"]), []).append(str(row["item"]))
    return held


def shown_marks(conn: sqlite3.Connection, agent_id: str) -> dict[str, str]:
    """The verify and decide items listen has already named, keyed by id to updated time."""
    agent = get_agent(conn, agent_id)
    metadata = agent.get("metadata") if agent else None
    raw = metadata.get(SHOWN_WAKE) if isinstance(metadata, dict) else None
    if not isinstance(raw, dict):
        return {}
    return {str(item_id): str(stamp) for item_id, stamp in raw.items()}


def set_shown_marks(conn: sqlite3.Connection, agent_id: str, marks: dict[str, str]) -> None:
    """Store shown marks on the agent. Other metadata keys, including finished, stay."""
    row = conn.execute(
        "SELECT metadata_json FROM agents WHERE agent_id = ?", (agent_id,)
    ).fetchone()
    if not row:
        return
    metadata = {**_loads(row["metadata_json"], {})}
    if marks:
        metadata[SHOWN_WAKE] = dict(marks)
    else:
        metadata.pop(SHOWN_WAKE, None)
    conn.execute(
        "UPDATE agents SET metadata_json = ? WHERE agent_id = ?",
        (json.dumps(metadata), agent_id),
    )


def set_finished(conn: sqlite3.Connection, agent_id: str, record: dict[str, Any]) -> None:
    """Mark a registered agent finished: the status, and ``record`` under that key."""
    row = conn.execute(
        "SELECT metadata_json FROM agents WHERE agent_id = ?", (agent_id,)
    ).fetchone()
    metadata = {**_loads(row["metadata_json"], {}), FINISHED: record}
    conn.execute(
        "UPDATE agents SET status = ?, metadata_json = ? WHERE agent_id = ?",
        (FINISHED, json.dumps(metadata), agent_id),
    )


def clear_finished(conn: sqlite3.Connection, agent_id: str) -> bool:
    """Drop the finished mark; False when there was none. Another status is left alone."""
    row = conn.execute(
        "SELECT metadata_json FROM agents WHERE agent_id = ?", (agent_id,)
    ).fetchone()
    metadata = _loads(row["metadata_json"], {}) if row else {}
    if FINISHED not in metadata:
        return False
    del metadata[FINISHED]
    conn.execute(
        "UPDATE agents SET metadata_json = ?, "
        "status = CASE status WHEN ? THEN 'idle' ELSE status END WHERE agent_id = ?",
        (json.dumps(metadata), FINISHED, agent_id),
    )
    return True


def finished_ids(conn: sqlite3.Connection) -> set[str]:
    """The finished agents that no unfinished task, ticket or thread waits on.

    One given work again is not among them, so every warning about it applies again.
    """
    rows = conn.execute("SELECT agent_id FROM agents WHERE status = ?", (FINISHED,)).fetchall()
    if not rows:
        return set()
    held = open_work(conn)
    return {str(row["agent_id"]) for row in rows} - set(held)


def last_given_by_master(conn: sqlite3.Connection, agent_id: str) -> str | None:
    """When an agent that is a master now last gave it a task or an order, or None."""
    row = conn.execute(
        "SELECT MAX(ts) AS at FROM events WHERE to_agent = ? "
        "AND kind IN ('task.assigned', 'task.reassigned', 'order.new') "
        "AND from_agent IN (SELECT agent_id FROM agents WHERE tier = 'master')",
        (agent_id,),
    ).fetchone()
    return str(row["at"]) if row["at"] else None


_DELETE_AGENT = (
    "DELETE FROM agents WHERE agent_id = ?",
    "DELETE FROM presence WHERE agent_id = ?",
    "DELETE FROM cursors WHERE agent_id = ?",
    "DELETE FROM sessions WHERE agent_id = ?",
)


def delete_agent(conn: sqlite3.Connection, agent_id: str, *, now: str) -> None:
    """Forget an agent and clear its alerts. Tasks, threads, events and usage keep its id."""
    for statement in _DELETE_AGENT:
        conn.execute(statement, (agent_id,))
    conn.execute(
        "UPDATE monitor_alerts SET cleared_at = ? WHERE agent_id = ? AND cleared_at IS NULL",
        (now, agent_id),
    )
