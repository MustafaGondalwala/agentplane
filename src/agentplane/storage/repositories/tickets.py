"""Tickets, concerns and the ticket event log: the storage side of the ticket desk.

Repositories take an open connection. The caller owns the transaction and the clock.
State machine rules and who may do what stay in services.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping
from typing import Any

__all__ = [
    "TICKET_COLUMNS",
    "assigned_without_ack",
    "concerns_by_status",
    "fixed_tickets",
    "get_concern",
    "get_ticket",
    "inbox_tickets",
    "insert_concern",
    "insert_ticket",
    "insert_ticket_event",
    "latest_fixed_note",
    "list_tickets",
    "open_concerns",
    "row_to_concern",
    "row_to_ticket",
    "set_concern_accepted",
    "set_concern_declined",
    "set_nudged_ack",
    "set_nudged_eta",
    "ticket_counts",
    "ticket_events",
    "tickets_eta_pending",
    "unassigned_reports",
    "update_eta",
    "update_ticket_fields",
    "waiting_tickets",
]

# Columns that ``update_ticket_fields`` may set. Anything else is refused before SQL is built.
TICKET_COLUMNS: frozenset[str] = frozenset(
    {
        "state",
        "owner",
        "updated_at",
        "assigned_at",
        "eta_at",
        "task_id",
        "root_cause",
        "acceptance_json",
        "severity",
        "module",
        "duplicate_of",
        "nudged_ack",
        "nudged_eta",
        "title",
        "body",
        "evidence_json",
        "reporter",
    }
)
_TERMINAL_STATES: tuple[str, ...] = ("closed", "rejected", "duplicate")
_ORDER_BY_SEVERITY = (
    "CASE severity WHEN 'blocker' THEN 0 WHEN 'major' THEN 1 WHEN 'minor' THEN 2 ELSE 3 END, "
    "updated_at DESC"
)


def _loads(raw: str | None, default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return default


def row_to_ticket(row: sqlite3.Row) -> dict[str, Any]:
    data = dict(row)
    data["evidence"] = _loads(data.pop("evidence_json", None), [])
    data["acceptance"] = _loads(data.pop("acceptance_json", None), [])
    short_n = data.get("short_n")
    if isinstance(short_n, int) and short_n > 0:
        data["short_id"] = f"T-{short_n}"
    return data


def row_to_concern(row: sqlite3.Row) -> dict[str, Any]:
    data = dict(row)
    data["evidence"] = _loads(data.pop("evidence_json", None), [])
    return data


def get_ticket(conn: sqlite3.Connection, ticket_id: str) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM tickets WHERE ticket_id = ?", (ticket_id,)).fetchone()
    return row_to_ticket(row) if row else None


def get_ticket_by_short_n(conn: sqlite3.Connection, short_n: int) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM tickets WHERE short_n = ?", (short_n,)).fetchone()
    return row_to_ticket(row) if row else None


def get_concern(conn: sqlite3.Connection, concern_id: str) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM concerns WHERE concern_id = ?", (concern_id,)).fetchone()
    return row_to_concern(row) if row else None


def insert_ticket(
    conn: sqlite3.Connection,
    *,
    ticket_id: str,
    title: str,
    body: str,
    severity: str,
    module: str | None,
    evidence_json: str,
    reporter: str,
    origin_concern_id: str | None,
    now: str,
) -> None:
    short_row = conn.execute("SELECT COALESCE(MAX(short_n), 0) + 1 FROM tickets").fetchone()
    short_n = int(short_row[0]) if short_row is not None else 1
    conn.execute(
        """
        INSERT INTO tickets (ticket_id, title, body, severity, module, evidence_json, reporter,
                             owner, state, root_cause, acceptance_json, origin_concern_id,
                             duplicate_of, task_id, created_at, updated_at, short_n)
        VALUES (?, ?, ?, ?, ?, ?, ?, NULL, 'reported', NULL, '[]', ?, NULL, NULL, ?, ?, ?)
        """,
        (
            ticket_id,
            title,
            body,
            severity,
            module,
            evidence_json,
            reporter,
            origin_concern_id,
            now,
            now,
            short_n,
        ),
    )


def insert_ticket_event(
    conn: sqlite3.Connection,
    *,
    ticket_id: str,
    actor: str,
    from_state: str | None,
    to_state: str,
    note: str,
    created_at: str,
) -> None:
    conn.execute(
        "INSERT INTO ticket_events (ticket_id, actor, from_state, to_state, note, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (ticket_id, actor, from_state, to_state, note, created_at),
    )


def update_ticket_fields(
    conn: sqlite3.Connection, ticket_id: str, fields: Mapping[str, Any]
) -> None:
    """Set the given columns on one ticket. Column names are checked against TICKET_COLUMNS."""
    unknown = set(fields) - TICKET_COLUMNS
    if unknown:
        raise ValueError(f"not a ticket column: {sorted(unknown)}")
    if not fields:
        return
    # Column names come from the TICKET_COLUMNS allowlist above; every value is bound.
    assignments = ", ".join(f"{name} = ?" for name in fields)
    conn.execute(
        f"UPDATE tickets SET {assignments} WHERE ticket_id = ?",  # noqa: S608
        [*fields.values(), ticket_id],
    )


def update_eta(conn: sqlite3.Connection, ticket_id: str, *, eta_at: str, now: str) -> None:
    conn.execute(
        "UPDATE tickets SET eta_at = ?, nudged_eta = 0, nudged_ack = 1, updated_at = ? "
        "WHERE ticket_id = ?",
        (eta_at, now, ticket_id),
    )


def set_nudged_ack(conn: sqlite3.Connection, ticket_id: str) -> None:
    conn.execute("UPDATE tickets SET nudged_ack = 1 WHERE ticket_id = ?", (ticket_id,))


def set_nudged_eta(conn: sqlite3.Connection, ticket_id: str) -> None:
    conn.execute("UPDATE tickets SET nudged_eta = 1 WHERE ticket_id = ?", (ticket_id,))


def insert_concern(
    conn: sqlite3.Connection,
    *,
    concern_id: str,
    raised_by: str,
    title: str,
    body: str,
    module: str | None,
    severity_hint: str | None,
    evidence_json: str,
    now: str,
) -> None:
    conn.execute(
        """
        INSERT INTO concerns (concern_id, raised_by, title, body, module, severity_hint,
                              evidence_json,
                              status, decided_by, decision_note, ticket_id, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, 'open', NULL, NULL, NULL, ?, ?)
        """,
        (concern_id, raised_by, title, body, module, severity_hint, evidence_json, now, now),
    )


def set_concern_accepted(
    conn: sqlite3.Connection,
    concern_id: str,
    *,
    decided_by: str,
    decision_note: str | None,
    ticket_id: str,
    now: str,
) -> None:
    conn.execute(
        "UPDATE concerns SET status = 'accepted', decided_by = ?, decision_note = ?,"
        " ticket_id = ?, "
        "updated_at = ? WHERE concern_id = ?",
        (decided_by, decision_note, ticket_id, now, concern_id),
    )


def set_concern_declined(
    conn: sqlite3.Connection,
    concern_id: str,
    *,
    decided_by: str,
    decision_note: str | None,
    now: str,
) -> None:
    conn.execute(
        "UPDATE concerns SET status = 'declined', decided_by = ?, decision_note = ?,"
        " updated_at = ? "
        "WHERE concern_id = ?",
        (decided_by, decision_note, now, concern_id),
    )


def concerns_by_status(
    conn: sqlite3.Connection, *, status: str | None, limit: int
) -> list[dict[str, Any]]:
    if status is None:
        rows = conn.execute(
            "SELECT * FROM concerns ORDER BY created_at DESC LIMIT ?", (max(1, int(limit)),)
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM concerns WHERE status = ? ORDER BY created_at DESC LIMIT ?",
            (status, max(1, int(limit))),
        ).fetchall()
    return [row_to_concern(row) for row in rows]


def open_concerns(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM concerns WHERE status = 'open' ORDER BY created_at DESC LIMIT 10"
    ).fetchall()
    return [row_to_concern(row) for row in rows]


def latest_fixed_note(conn: sqlite3.Connection, ticket_id: str) -> str | None:
    row = conn.execute(
        "SELECT note FROM ticket_events WHERE ticket_id = ? AND to_state = 'fixed' "
        "ORDER BY id DESC LIMIT 1",
        (ticket_id,),
    ).fetchone()
    return str(row["note"]) if row else None


def ticket_events(conn: sqlite3.Connection, ticket_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT actor, from_state, to_state, note, created_at FROM ticket_events "
        "WHERE ticket_id = ? ORDER BY id",
        (ticket_id,),
    ).fetchall()
    return [dict(row) for row in rows]


def list_tickets(
    conn: sqlite3.Connection,
    *,
    state: str | None,
    owner: str | None,
    module: str | None,
    include_closed: bool,
    limit: int,
) -> list[dict[str, Any]]:
    """List tickets with optional filters, most severe and most recent first."""
    clauses: list[str] = []
    params: list[Any] = []
    if state:
        clauses.append("state = ?")
        params.append(state)
    elif not include_closed:
        placeholders = ",".join("?" for _ in _TERMINAL_STATES)
        clauses.append(f"state NOT IN ({placeholders})")
        params.extend(_TERMINAL_STATES)
    if owner:
        clauses.append("owner = ?")
        params.append(owner)
    if module:
        clauses.append("module = ?")
        params.append(module)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT * FROM tickets {where} ORDER BY {_ORDER_BY_SEVERITY} LIMIT ?",  # noqa: S608
        [*params, max(1, int(limit))],
    ).fetchall()
    return [row_to_ticket(row) for row in rows]


def ticket_counts(conn: sqlite3.Connection) -> tuple[dict[str, int], int]:
    """Return (tickets per state, number of open concerns)."""
    rows = conn.execute("SELECT state, COUNT(*) AS c FROM tickets GROUP BY state").fetchall()
    open_row = conn.execute("SELECT COUNT(*) AS c FROM concerns WHERE status = 'open'").fetchone()
    return {str(r["state"]): int(r["c"]) for r in rows}, int(open_row["c"]) if open_row else 0


# A ticket whose task is still open is driven by the task: no nudge and no inbox item of its own.
# The text is a constant; nothing from a caller goes into it.
_NO_OPEN_TASK = (
    " AND (task_id IS NULL OR task_id NOT IN "
    "(SELECT task_id FROM tasks WHERE state NOT IN ('done', 'cancelled')))"
)


def following(conn: sqlite3.Connection, task_id: str | None = None) -> list[dict[str, Any]]:
    """Tickets that still mirror a task: linked, and not yet handed to QA or ended."""
    sql = (
        "SELECT * FROM tickets WHERE task_id IS NOT NULL "
        "AND state IN ('reported', 'triaged', 'assigned', 'fixing', 'deferred')"
    )
    if task_id is None:
        rows = conn.execute(sql).fetchall()
    else:
        rows = conn.execute(sql + " AND task_id = ?", (task_id,)).fetchall()
    return [row_to_ticket(row) for row in rows]


def assigned_without_ack(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM tickets "  # noqa: S608 - constants only
        "WHERE state = 'assigned' AND nudged_ack = 0 AND assigned_at IS NOT NULL" + _NO_OPEN_TASK
    ).fetchall()
    return [row_to_ticket(row) for row in rows]


def tickets_eta_pending(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM tickets WHERE state IN ('assigned', 'fixing') AND nudged_eta = 0 "  # noqa: S608 - constants only
        "AND eta_at IS NOT NULL" + _NO_OPEN_TASK
    ).fetchall()
    return [row_to_ticket(row) for row in rows]


def fixed_tickets(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM tickets WHERE state = 'fixed' ORDER BY updated_at DESC LIMIT 10"
    ).fetchall()
    return [row_to_ticket(row) for row in rows]


def unassigned_reports(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM tickets WHERE state IN ('reported', 'verified') "
        "ORDER BY updated_at DESC LIMIT 10"
    ).fetchall()
    return [row_to_ticket(row) for row in rows]


def inbox_tickets(conn: sqlite3.Connection, agent_id: str) -> list[dict[str, Any]]:
    """Tickets an agent owns and is working on, most recently updated first."""
    rows = conn.execute(
        "SELECT * FROM tickets WHERE owner = ? AND state IN ('assigned', 'fixing')"  # noqa: S608
        + _NO_OPEN_TASK
        + " ORDER BY updated_at DESC LIMIT 10",
        (agent_id,),
    ).fetchall()
    return [row_to_ticket(row) for row in rows]


def waiting_tickets(conn: sqlite3.Connection, agent_id: str) -> list[dict[str, Any]]:
    """Tickets an agent reported, or that a master is waiting on, while someone else owns them."""
    rows = conn.execute(
        "SELECT * FROM tickets WHERE state IN ('assigned', 'fixing') AND owner != ? "  # noqa: S608
        "AND (reporter = ? OR ? IN (SELECT agent_id FROM agents WHERE tier = 'master'))"
        + _NO_OPEN_TASK
        + " ORDER BY updated_at DESC LIMIT 10",
        (agent_id, agent_id, agent_id),
    ).fetchall()
    return [row_to_ticket(row) for row in rows]
