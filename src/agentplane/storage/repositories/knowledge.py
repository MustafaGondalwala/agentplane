"""Knowledge index: one row per entry line, rebuilt when the file hash changes.

SQL for the knowledge tables lives only here. The caller owns the connection
and the transaction. The JSONL files remain the source of truth.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from typing import Any

from agentplane.domain.knowledge import IndexedRecord

__all__ = ["list_records", "replace_source", "source_indexed_at"]


def replace_source(
    conn: sqlite3.Connection,
    path: str,
    content_sha256: str,
    records: Sequence[IndexedRecord],
    *,
    now: str,
) -> bool:
    """Replace index rows for ``path``. Return False when the file hash is unchanged."""
    row = conn.execute(
        "SELECT content_sha256 FROM knowledge_sources WHERE path = ?",
        (path,),
    ).fetchone()
    if row is not None and str(row["content_sha256"]) == content_sha256:
        return False
    conn.execute("DELETE FROM knowledge_record_scopes WHERE source_path = ?", (path,))
    conn.execute("DELETE FROM knowledge_records WHERE source_path = ?", (path,))
    for record in records:
        conn.execute(
            """
            INSERT INTO knowledge_records (
                source_path, line_no, record_id, status, kind, subject, payload_sha256
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                path,
                record.line_no,
                record.record_id,
                record.status,
                record.kind,
                record.subject,
                record.payload_sha256,
            ),
        )
        for scope in record.scopes:
            conn.execute(
                """
                INSERT INTO knowledge_record_scopes (source_path, line_no, scope)
                VALUES (?, ?, ?)
                """,
                (path, record.line_no, scope),
            )
    conn.execute(
        """
        INSERT INTO knowledge_sources (path, content_sha256, indexed_at)
        VALUES (?, ?, ?)
        ON CONFLICT(path) DO UPDATE SET
            content_sha256 = excluded.content_sha256,
            indexed_at = excluded.indexed_at
        """,
        (path, content_sha256, now),
    )
    return True


def source_indexed_at(conn: sqlite3.Connection, path: str) -> str | None:
    """Return when ``path`` was last indexed, or None when it has no row."""
    row = conn.execute(
        "SELECT indexed_at FROM knowledge_sources WHERE path = ?",
        (path,),
    ).fetchone()
    if row is None:
        return None
    return str(row["indexed_at"])


def list_records(
    conn: sqlite3.Connection,
    *,
    path: str | None = None,
    status: str | None = None,
    scope: str | None = None,
) -> list[dict[str, Any]]:
    """Return index rows, optionally filtered by file, status, and one scope."""
    clauses: list[str] = []
    params: list[Any] = []
    if path is not None:
        clauses.append("r.source_path = ?")
        params.append(path)
    if status is not None:
        clauses.append("r.status = ?")
        params.append(status)
    if scope is not None:
        clauses.append(
            "EXISTS (SELECT 1 FROM knowledge_record_scopes s "
            "WHERE s.source_path = r.source_path AND s.line_no = r.line_no AND s.scope = ?)"
        )
        params.append(scope)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"""
        SELECT r.source_path, r.line_no, r.record_id, r.status, r.kind, r.subject,
               r.payload_sha256
        FROM knowledge_records r
        {where}
        ORDER BY r.source_path, r.line_no
        """,  # noqa: S608
        params,
    ).fetchall()
    found: list[dict[str, Any]] = []
    for row in rows:
        scopes = conn.execute(
            """
            SELECT scope FROM knowledge_record_scopes
            WHERE source_path = ? AND line_no = ?
            ORDER BY scope
            """,
            (row["source_path"], row["line_no"]),
        ).fetchall()
        found.append(
            {
                "source_path": str(row["source_path"]),
                "line_no": int(row["line_no"]),
                "record_id": str(row["record_id"]),
                "status": str(row["status"]),
                "kind": row["kind"],
                "subject": row["subject"],
                "payload_sha256": str(row["payload_sha256"]),
                "scopes": [str(item["scope"]) for item in scopes],
            }
        )
    return found
