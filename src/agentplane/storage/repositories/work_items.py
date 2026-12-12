"""Work-item rows. The caller owns the transaction and the clock."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

__all__ = [
    "claim_order",
    "clear_order_claim",
    "get_item",
    "insert_item",
    "list_by_status",
    "list_for_plan",
    "list_for_task",
    "open_load",
    "set_owner",
    "set_status",
]

ORDER_CLAIM = "pending"


def _loads(raw: str) -> list[int]:
    value = json.loads(raw)
    if not isinstance(value, list):
        return []
    return [int(item) for item in value]


def row_to_item(row: sqlite3.Row) -> dict[str, Any]:
    """Map one ``work_items`` row to a dict."""
    module = row["module"]
    owner = row["owner"]
    thread_id = row["order_thread_id"]
    return {
        "item_id": row["item_id"],
        "task_id": row["task_id"],
        "plan_id": row["plan_id"],
        "step_index": int(row["step_index"]),
        "file": row["file"],
        "module": None if module is None else str(module),
        "acceptance": row["acceptance"],
        "depends_on": _loads(str(row["depends_on_json"])),
        "status": row["status"],
        "created_at": row["created_at"],
        "owner": None if owner is None else str(owner),
        "order_thread_id": None if thread_id is None else str(thread_id),
    }


def insert_item(
    conn: sqlite3.Connection,
    *,
    item_id: str,
    task_id: str,
    plan_id: str,
    step_index: int,
    file: str,
    module: str | None,
    acceptance: str,
    depends_on: list[int],
    status: str,
    created_at: str,
) -> None:
    """Insert one work item. ``depends_on`` is stored as JSON."""
    conn.execute(
        """
        INSERT INTO work_items (
            item_id, task_id, plan_id, step_index, file, module, acceptance,
            depends_on_json, status, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            item_id,
            task_id,
            plan_id,
            step_index,
            file,
            module,
            acceptance,
            json.dumps(depends_on),
            status,
            created_at,
        ),
    )


def get_item(conn: sqlite3.Connection, item_id: str) -> dict[str, Any] | None:
    """Return one work item, or ``None`` when the id is unknown."""
    row = conn.execute("SELECT * FROM work_items WHERE item_id = ?", (item_id,)).fetchone()
    if row is None:
        return None
    return row_to_item(row)


def list_for_plan(conn: sqlite3.Connection, plan_id: str) -> list[dict[str, Any]]:
    """Items created from one plan, in step order."""
    rows = conn.execute(
        "SELECT * FROM work_items WHERE plan_id = ? ORDER BY step_index",
        (plan_id,),
    ).fetchall()
    return [row_to_item(row) for row in rows]


def list_for_task(conn: sqlite3.Connection, task_id: str) -> list[dict[str, Any]]:
    """Items for one task, in step order."""
    rows = conn.execute(
        "SELECT * FROM work_items WHERE task_id = ? ORDER BY step_index",
        (task_id,),
    ).fetchall()
    return [row_to_item(row) for row in rows]


def list_by_status(
    conn: sqlite3.Connection,
    status: str,
    *,
    module: str | None = None,
) -> list[dict[str, Any]]:
    """Items in ``status``, optionally limited to one module."""
    if module is None:
        rows = conn.execute(
            "SELECT * FROM work_items WHERE status = ? ORDER BY task_id, step_index",
            (status,),
        ).fetchall()
    else:
        rows = conn.execute(
            """
            SELECT * FROM work_items
            WHERE status = ? AND module = ?
            ORDER BY task_id, step_index
            """,
            (status, module),
        ).fetchall()
    return [row_to_item(row) for row in rows]


def set_status(conn: sqlite3.Connection, item_id: str, status: str) -> None:
    """Set one item's status. The service recomputes the rest of the task."""
    conn.execute("UPDATE work_items SET status = ? WHERE item_id = ?", (status, item_id))


def claim_order(conn: sqlite3.Connection, item_id: str, claim: str) -> bool:
    """Mark the item as being ordered, but only when no thread is stored yet.

    A second caller sees no row change and must not send another order.
    """
    cursor = conn.execute(
        """
        UPDATE work_items
        SET order_thread_id = ?
        WHERE item_id = ? AND order_thread_id IS NULL
        """,
        (claim, item_id),
    )
    return cursor.rowcount == 1


def clear_order_claim(conn: sqlite3.Connection, item_id: str, claim: str) -> None:
    """Drop a claim left behind when sending the order failed."""
    conn.execute(
        """
        UPDATE work_items
        SET order_thread_id = NULL
        WHERE item_id = ? AND order_thread_id = ?
        """,
        (item_id, claim),
    )


def set_owner(
    conn: sqlite3.Connection,
    item_id: str,
    *,
    owner: str,
    order_thread_id: str,
) -> None:
    """Record who was ordered to do the item, and the order thread."""
    conn.execute(
        "UPDATE work_items SET owner = ?, order_thread_id = ? WHERE item_id = ?",
        (owner, order_thread_id, item_id),
    )


def open_load(conn: sqlite3.Connection, owner: str) -> int:
    """Count items this owner still has open."""
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM work_items WHERE owner = ? AND status != 'done'",
        (owner,),
    ).fetchone()
    return int(row["n"]) if row else 0
