"""What the dashboard's Lessons page reads: waiting, done in 7 days, kept and the switch."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from agentplane.domain.lesson_rules import RULES, touches_rules
from agentplane.domain.talk import HUMAN
from agentplane.services.clock import parse_iso
from agentplane.services.knowledge import KnowledgeStore, human_kept, lesson_id
from agentplane.services.lesson_queue import LessonQueue
from agentplane.services.roles import MASTER_LESSONS
from agentplane.storage.db import database_file, read_connection
from agentplane.storage.repositories import settings

__all__ = ["DONE_DAYS", "lesson_page"]

DONE_DAYS = 7


def lesson_page(
    state_dir: Path, root: Path, store: KnowledgeStore, *, now: datetime
) -> dict[str, Any]:
    queue = LessonQueue(store, root)
    actions = queue.log()
    entries = {
        str(raw.get("id", "")): raw
        for raw in store.lines(store.entries_path)
        if raw.get("type") != "status"
    }
    named: dict[str, Mapping[str, Any]] = {
        lesson_id(raw): raw for raw in store.lines(store.candidates_path)
    }
    named.update(entries)
    statuses = store.statuses()
    protected = store.protected_paths()

    def yours(key: str, raw: Mapping[str, Any], paths: list[str]) -> bool:
        return (
            raw.get("author") == HUMAN
            or human_kept(actions, key)
            or touches_rules(paths, list(raw.get("scopes") or []), protected)
        )

    waiting = [
        {**row, "yours": yours(row["id"], named.get(row["id"], {}), row["evidence"])}
        for row in queue.waiting()
    ]
    since = now - timedelta(days=DONE_DAYS)
    undone = {line.get("undoes") for line in actions}
    done = []
    for line in actions:
        at = parse_iso(str(line.get("at", "")))
        if line.get("action") == "undo" or at is None or at < since:
            continue
        lesson = named.get(str(line.get("target", "")), {})
        done.append(
            {
                "id": line.get("id"),
                "action": line.get("action"),
                "rule": line.get("rule", ""),
                "reason": line.get("reason", ""),
                "by": line.get("by", ""),
                "at": line.get("at"),
                "title": lesson.get("title", ""),
                "undone": line.get("id") in undone,
            }
        )
    kept = [
        {
            "id": key,
            "title": raw.get("title", ""),
            "summary": raw.get("summary", ""),
            "modules": [str(scope) for scope in raw.get("scopes") or []],
        }
        for key, raw in entries.items()
        if statuses.get(key, raw.get("status")) == "active"
    ]
    return {
        "master": _switch(state_dir),
        "waiting": waiting,
        "done": done,
        "kept": kept,
        "drop_rules": list(RULES["drop"]),
    }


def _switch(state_dir: Path) -> str:
    if not database_file(state_dir).exists():
        return "off"
    with read_connection(state_dir) as conn:
        return "on" if settings.get_setting(conn, MASTER_LESSONS) == "on" else "off"
