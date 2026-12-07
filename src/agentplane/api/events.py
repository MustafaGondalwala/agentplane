"""Server-Sent Events (SSE) stream for ``GET /v1/projects/{p}/events`` (docs/design/api.md §4)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from agentplane.storage.db import database_file, read_connection
from agentplane.storage.repositories import events as events_repo

__all__ = ["format_sse_event", "iter_sse_frames"]


def format_sse_event(
    event_name: str, data: dict[str, Any], *, event_id: int | None = None
) -> bytes:
    """Encode one SSE frame as UTF-8 bytes."""
    lines: list[str] = []
    if event_id is not None:
        lines.append(f"id: {event_id}")
    lines.append(f"event: {event_name}")
    lines.append(f"data: {json.dumps(data, ensure_ascii=False)}")
    return ("\n".join(lines) + "\n\n").encode("utf-8")


def iter_sse_frames(state_dir: Path, *, since_seq: int = 0, limit: int = 200) -> Iterator[bytes]:
    """Yield SSE frames for events after ``since_seq``, emitting a ``gap`` frame when needed."""
    if not database_file(state_dir).exists():
        return
    with read_connection(state_dir) as conn:
        rows = events_repo.list_after_seq(conn, from_seq=since_seq, limit=limit)
    if since_seq > 0 and rows:
        first_seq = int(rows[0]["seq"])
        if first_seq > since_seq + 1:
            yield format_sse_event(
                "gap",
                {"requested_since": since_seq, "first_seq": first_seq},
            )
    for row in rows:
        yield format_sse_event(
            str(row["kind"]),
            row,
            event_id=int(row["seq"]),
        )
