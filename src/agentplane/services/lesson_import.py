"""Import the lessons of an earlier tool after checking each one and its evidence.

:func:`plan_import` reads and writes nothing, so the caller can show what would
happen and ask. :func:`apply_import` writes what was accepted.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agentplane.domain.knowledge import (
    KnowledgeError,
    evidence_line_hash,
    validate_entry,
    validate_status_event,
)
from agentplane.domain.lesson_import import legacy_entry
from agentplane.services.clock import Clock, iso, utc_now
from agentplane.services.knowledge import KnowledgeStore
from agentplane.storage.repo_paths import is_inside

__all__ = ["ImportPlan", "Refused", "apply_import", "plan_import"]

_MAX_SOURCE_BYTES = 10_000_000


@dataclass(frozen=True, slots=True)
class Refused:
    """One source line that will not be imported, and why."""

    line: int
    entry_id: str
    reason: str


@dataclass(frozen=True, slots=True)
class ImportPlan:
    """What an import would do. ``unhashed`` counts lessons that stored no line hash."""

    accepted: tuple[Mapping[str, Any], ...]
    refused: tuple[Refused, ...]
    present: int
    unhashed: int


def plan_import(
    source: Path, *, root: Path, store: KnowledgeStore, clock: Clock = utc_now
) -> ImportPlan:
    """Check every lesson in ``source`` against the files under ``root``.

    A lesson is accepted when it makes a valid entry and each piece of evidence is a
    file of the repository that holds the cited lines. A stored line hash must still
    match them; without one, the hash of the lines as they read now is taken.
    Raises ``KnowledgeError`` when ``source`` cannot be read at all.
    """
    lines, statuses, refused = _read(source)
    known = store.entry_ids()
    accepted: list[Mapping[str, Any]] = []
    present = unhashed = 0
    now = iso(clock())
    seen: set[str] = set()
    for number, raw in lines:
        entry_id = str(raw.get("id") or "")
        status = statuses.get(entry_id) or str(raw.get("status") or "proposed")
        body = legacy_entry(raw, status=status, now=now)
        entry_id = str(body["id"])
        if entry_id in seen:
            refused.append(Refused(number, entry_id, "the file already has this id"))
            continue
        seen.add(entry_id)
        if entry_id in known:
            present += 1
            continue
        if not _writable(body):
            reason = "the lesson holds characters that are not valid text"
            refused.append(Refused(number, entry_id, reason))
            continue
        try:
            body["evidence"], hashed = _checked_evidence(root, body["evidence"])
        except KnowledgeError as exc:
            refused.append(Refused(number, entry_id, str(exc)))
            continue
        checked = validate_entry(body)
        if checked.entry is None:
            refused.append(Refused(number, entry_id, "; ".join(checked.errors)))
            continue
        accepted.append(checked.entry.as_dict())
        unhashed += 0 if hashed else 1
    refused.sort(key=lambda item: item.line)
    return ImportPlan(tuple(accepted), tuple(refused), present, unhashed)


def apply_import(plan: ImportPlan, store: KnowledgeStore) -> int:
    """Append the accepted lessons and return how many were written."""
    if plan.accepted:
        store.append_entries(plan.accepted)
    return len(plan.accepted)


def _writable(body: Mapping[str, Any]) -> bool:
    """False when the entry could not be written: JSON can hold a lone surrogate, UTF-8 cannot."""
    try:
        json.dumps(body, ensure_ascii=False).encode("utf-8")
    except UnicodeError:
        return False
    return True


def _read(source: Path) -> tuple[list[tuple[int, dict[str, Any]]], dict[str, str], list[Refused]]:
    """Lesson lines, the newest status each status line gives, and the unreadable lines."""
    try:
        if not source.is_file():
            raise KnowledgeError(f"{source} is not a file")
        if source.stat().st_size > _MAX_SOURCE_BYTES:
            raise KnowledgeError(f"{source} is larger than {_MAX_SOURCE_BYTES} bytes")
        text = source.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise KnowledgeError(f"{source} could not be read: {exc}") from exc
    lessons: list[tuple[int, dict[str, Any]]] = []
    statuses: dict[str, str] = {}
    refused: list[Refused] = []
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            raw = json.loads(line)
        except (ValueError, RecursionError):
            raw = None
        if not isinstance(raw, dict):
            refused.append(Refused(number, "", "not a JSON object"))
        elif raw.get("type") == "status":
            event = validate_status_event(raw).event
            if event is None:
                refused.append(Refused(number, str(raw.get("id") or ""), "bad status line"))
            else:
                statuses[event.id] = event.status
        else:
            lessons.append((number, raw))
    return lessons, statuses, refused


def _checked_evidence(root: Path, evidence: object) -> tuple[list[dict[str, Any]], bool]:
    """Evidence with a current line hash, and True when every item stored one."""
    if not isinstance(evidence, list) or not evidence:
        raise KnowledgeError("evidence is missing")
    checked: list[dict[str, Any]] = []
    hashed = True
    for item in evidence:
        path = item.get("path") if isinstance(item, Mapping) else None
        if not isinstance(path, str) or not path.strip():
            raise KnowledgeError("evidence names no file")
        target = root / path
        text = None
        try:
            if not Path(path).is_absolute() and is_inside(root, target) and target.is_file():
                text = target.read_text(encoding="utf-8", errors="replace")
        except (OSError, ValueError) as exc:
            raise KnowledgeError(f"evidence could not be read: {path}") from exc
        if text is None:
            raise KnowledgeError(f"evidence is not a file of the repository: {path}")
        start, end = item.get("start_line"), item.get("end_line")
        if not all(line is None or isinstance(line, int) for line in (start, end)):
            raise KnowledgeError(f"evidence line numbers are not numbers: {path}")
        try:
            current = evidence_line_hash(text, start, end)
        except KnowledgeError as exc:
            raise KnowledgeError(f"{exc}: {path}") from exc
        stored = item.get("line_hash")
        if stored is None:
            hashed = False
        elif str(stored).lower() != current:
            raise KnowledgeError(f"evidence changed since the lesson was written: {path}")
        checked.append({**item, "line_hash": current})
    return checked, hashed
