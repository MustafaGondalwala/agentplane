"""Append-only knowledge store. The JSONL files win; the database is an index.

New writes go through the domain validators. An import copies origin lines
unchanged and does not call ``validate_entry``. Status changes are appended
event lines. This module never rewrites an existing line.

Lock order is the database write lock first, then the directory lock. A report
arrives inside the caller's write transaction, so the index is written there.
"""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import logging
import os
import re
import sqlite3
import subprocess
import threading
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

from agentplane.domain.knowledge import (
    CHANNEL,
    KINDS,
    KnowledgeEntry,
    KnowledgeError,
    automatic_candidate,
    evidence_line_hash,
    file_reference,
    fold_jsonl,
    match_contract,
    parse_lesson,
    parse_line_ref,
    rel_path,
    validate_entry,
    validate_report,
    validate_status_event,
)
from agentplane.domain.lesson_rules import touches_rules
from agentplane.domain.modules import parse_modules
from agentplane.domain.protected import SETTING as PROTECTED_SETTING
from agentplane.domain.protected import parse_protected_list
from agentplane.domain.talk import HUMAN
from agentplane.services import bus
from agentplane.services.clock import Clock, iso, new_id, utc_now
from agentplane.services.ports import SuggestionOutcome
from agentplane.services.roles import MASTER_LESSONS, is_moderator
from agentplane.storage.db import database_file, read_connection, write_connection
from agentplane.storage.repo_paths import is_inside, require_inside
from agentplane.storage.repositories import agents as agents_repo
from agentplane.storage.repositories import knowledge as repo
from agentplane.storage.repositories import settings as settings_repo
from agentplane.storage.repositories import workflow as workflow_repo

__all__ = [
    "KnowledgeStore",
    "current_evidence",
    "decided_candidates",
    "evidence_paths",
    "human_kept",
    "lesson_id",
    "lesson_refusal",
    "read_bank",
]

_log = logging.getLogger(__name__)
_ENTRIES = "entries.jsonl"
_CANDIDATES = "candidates.jsonl"
# Who kept, merged, dropped or retired which lesson, and why. Append-only.
_ACTIONS = "lesson-actions.jsonl"
# Every verdict a report gives lands here, machine-local and git-ignored (ADR-0005).
_USE_LOG = "knowledge-use.jsonl"
_REVIEW_VERDICTS = frozenset({"wrong", "outdated"})
_GIT_TIMEOUT_S = 10
_COPIED_SOURCES = ("thread", "ticket", "task")
_LINE_REF = re.compile(r"(?P<path>.+):(?P<start>[0-9]+)-(?P<end>[0-9]+)")
_locks_guard = threading.Lock()
_thread_locks: dict[str, threading.Lock] = {}


def _require_path(value: object, label: str) -> Path:
    if not isinstance(value, Path):
        raise TypeError(f"{label} must be an explicit pathlib.Path, got {type(value).__name__}")
    return value


def _thread_lock(key: str) -> threading.Lock:
    with _locks_guard:
        lock = _thread_locks.get(key)
        if lock is None:
            lock = threading.Lock()
            _thread_locks[key] = lock
        return lock


def read_bank(root: Path, *, limit: int = 50) -> dict[str, Any]:
    """Entries with their status and the waiting candidates, newest first.

    Reads the two files under ``root/.agentplane/knowledge`` and writes nothing. A
    missing file is an empty list. A file or line that cannot be read is named in
    ``warnings``, not raised.
    """
    root = _require_path(root, "root")
    directory = root / ".agentplane" / "knowledge"
    warnings: list[str] = []
    entries = _bank_entries(_bank_text(root, directory / _ENTRIES, warnings), warnings)
    candidates = _bank_candidates(_bank_text(root, directory / _CANDIDATES, warnings), warnings)
    decided = decided_candidates(_parsed(_bank_text(root, directory / _ACTIONS, warnings)))
    candidates = [row for row in candidates if row["id"] not in decided]
    return {
        "entries": entries[:limit],
        "candidates": candidates[:limit],
        "total_entries": len(entries),
        "total_candidates": len(candidates),
        "warnings": warnings,
    }


def _bank_text(root: Path, path: Path, warnings: list[str]) -> str:
    if not path.is_file():
        return ""
    if not is_inside(root, path):
        warnings.append(f"{path.name} leads outside the repository and was not read")
        return ""
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        _log.warning("knowledge file unreadable at %s: %s", path, exc)
        warnings.append(f"{path.name} could not be read")
        return ""


def _bank_entries(text: str, warnings: list[str]) -> list[dict[str, Any]]:
    try:
        records = fold_jsonl(text)
    except KnowledgeError as exc:
        _log.warning("knowledge entries could not be folded: %s", exc)
        # A later line may have withdrawn an entry, so none is shown.
        warnings.append(f"{_ENTRIES} could not be read: fix the broken line in that file")
        return []
    lines = text.splitlines()
    rows = []
    for record in records:
        raw = json.loads(lines[record.line_no - 1])
        rows.append(_bank_row(raw, record.record_id, record.status))
    return sorted(rows, key=lambda row: row["at"], reverse=True)


def _bank_candidates(text: str, warnings: list[str]) -> list[dict[str, Any]]:
    rows, bad = [], 0
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            raw = json.loads(line)
        except ValueError:
            raw = None
        if not isinstance(raw, dict):
            bad += 1
            continue
        if _automatic_copy(raw):
            continue
        rows.append(_bank_row(raw, lesson_id(raw), "proposed"))
    if bad:
        warnings.append(f"{_CANDIDATES}: {bad} line(s) could not be read")
    return sorted(rows, key=lambda row: row["at"], reverse=True)


def _automatic_copy(raw: Mapping[str, Any]) -> bool:
    """A title the plane copied from a thread, ticket or task, which it no longer does.

    The line stays in the file. What an agent proposed itself has another source, or no
    ``auto`` mark.
    """
    return raw.get("auto") is True and raw.get("source") in _COPIED_SOURCES


def _bank_row(raw: Mapping[str, Any], entry_id: str, status: str) -> dict[str, Any]:
    scopes = raw.get("scopes") or raw.get("scope")
    return {
        "id": entry_id,
        "kind": str(raw.get("kind") or ""),
        "scopes": [str(item) for item in scopes] if isinstance(scopes, list) else [],
        "title": str(raw.get("title") or ""),
        "summary": str(raw.get("summary") or ""),
        "evidence": _bank_evidence(raw.get("evidence")),
        "author": str(raw.get("author") or ""),
        "status": status,
        "at": str(raw.get("verified_at") or raw.get("updated_at") or raw.get("at") or ""),
    }


def _bank_evidence(evidence: object) -> list[dict[str, Any]]:
    """Every stored evidence shape as ``{path, start_line, end_line}``."""
    if not isinstance(evidence, list):
        return []
    rows: list[dict[str, Any]] = []
    for item in evidence:
        if isinstance(item, str):
            rows.append({"path": item, "start_line": None, "end_line": None})
        elif isinstance(item, Mapping):
            path = item.get("path") or item.get("ref")
            if isinstance(path, str):
                rows.append(
                    {
                        "path": path,
                        "start_line": item.get("start_line"),
                        "end_line": item.get("end_line"),
                    }
                )
    return rows


class KnowledgeStore:
    """One knowledge directory plus the plane database that indexes it."""

    def __init__(self, knowledge_dir: Path, state_dir: Path, *, clock: Clock = utc_now) -> None:
        self.knowledge_dir = _require_path(knowledge_dir, "knowledge_dir")
        self.state_dir = _require_path(state_dir, "state_dir")
        self._clock = clock

    @property
    def entries_path(self) -> Path:
        """Path of the append-only entries file."""
        return self.knowledge_dir / _ENTRIES

    @property
    def candidates_path(self) -> Path:
        """Path of the append-only candidates file."""
        return self.knowledge_dir / _CANDIDATES

    def append_entry(self, raw: Mapping[str, Any]) -> KnowledgeEntry:
        """Validate and append one new entry. Assign an id when the caller omitted one."""
        entry = self._require_entry(raw)
        if entry.id is None:
            entry = replace(entry, id=new_id("know"))
        self._append_both(_ENTRIES, _dumps(entry.as_dict()))
        return entry

    def append_entries(self, raws: Sequence[Mapping[str, Any]]) -> None:
        """Validate and append several new entries at once: all of them or none."""
        entries = [self._require_entry(raw) for raw in raws]
        lines = [_dumps(replace(e, id=e.id or new_id("know")).as_dict()) for e in entries]
        self._append_both(_ENTRIES, *lines)

    def entry_ids(self) -> set[str]:
        """The ids already in ``entries.jsonl``."""
        lines = _objects(self._file(self.entries_path))
        return {str(line.get("id", "")).strip() for line in lines if line.get("type") != "status"}

    def supersede(self, raw: Mapping[str, Any], *, by: str, reason: str) -> KnowledgeEntry:
        """Append a replacement entry and a status event for the entry it replaces.

        The replaced line is left byte-for-byte as it was.
        """
        entry = self._require_entry(raw)
        if entry.supersedes is None:
            raise KnowledgeError("supersedes is required")
        if entry.id is None:
            entry = replace(entry, id=new_id("know"))
        event = validate_status_event(
            {
                "type": "status",
                "id": entry.supersedes,
                "status": "superseded",
                "at": iso(self._clock()),
                "by": by,
                "reason": reason,
            }
        )
        if not event.ok or event.event is None:
            raise KnowledgeError("; ".join(event.errors))
        self._append_both(_ENTRIES, _dumps(entry.as_dict()), _dumps(event.event.as_dict()))
        return entry

    def restore(
        self,
        entry_id: str,
        *,
        by: str,
        root: Path,
        evidence: Sequence[str] = (),
        at_terminal: bool = False,
        rule: str = "useful",
        reason: str = "confirmed again with the evidence as it reads now",
    ) -> KnowledgeEntry:
        """Confirm a ``needs_review`` entry again, with evidence as it reads now.

        Appends a copy that supersedes the old entry. ``evidence`` is ``path`` or
        ``path:start-end``; without it the old references are read again, where the
        cited lines are now when they only moved. ``lesson_refusal`` says who may do
        this, as for the other lesson actions. The action is recorded.
        """
        waiting = {str(row["record_id"]) for row in self.needs_review_queue()}
        if entry_id not in waiting:
            raise KnowledgeError(
                f"{entry_id} is not in needs_review; list them with 'knowledge needs-review'"
            )
        old = next(
            line
            for line in _objects(self._file(self.entries_path))
            if line.get("type") != "status" and str(line.get("id", "")).strip() == entry_id
        )
        kept_by_human = human_kept(self.lines(self.actions_path), entry_id)
        task_id = self.first_ref(entry_id)

        def allow(paths: Sequence[str]) -> None:
            with read_connection(self.state_dir) as conn:
                refusal = lesson_refusal(
                    conn,
                    by,
                    at_terminal=at_terminal,
                    author=str(old.get("author", "")),
                    paths=paths,
                    scopes=_scope_names(old),
                    kept_by_human=kept_by_human,
                    task_id=task_id,
                )
            if refusal:
                raise PermissionError(refusal)

        # Refuse before any file is read, then again with the files now cited.
        allow(evidence_paths(old.get("evidence")))
        root = _require_path(root, "root")
        refs = [str(ref) for ref in evidence] or _old_references(root, old.get("evidence"))
        cited = [_read_evidence(root, ref) for ref in refs]
        allow([*evidence_paths(old.get("evidence")), *evidence_paths(cited)])
        keep = ("kind", "scopes", "title", "summary", "author", "subject")
        entry = self.supersede(
            {
                **{key: old[key] for key in keep if key in old},
                "status": "active",
                "verified_at": iso(self._clock()),
                "supersedes": entry_id,
                "evidence": cited,
            },
            by=by,
            reason="restored: confirmed again with the evidence as it reads now",
        )
        self.record_action(
            "restore",
            target=entry_id,
            made=[entry.id],
            superseded=[{"id": entry_id, "was": "needs_review"}],
            by=by,
            rule=rule,
            reason=reason,
        )
        return entry

    def protected_paths(self) -> tuple[str, ...]:
        """The human's own protected list; empty when the project has no database."""
        if not database_file(self.state_dir).exists():
            return ()
        with read_connection(self.state_dir) as conn:
            return _project_list(conn)

    def first_ref(self, entry_id: str) -> str:
        """The task or ticket the lesson behind an entry came from, "" when none is known.

        Follows what the entry supersedes, else the action that made it, back to the
        first candidate.
        """
        entries = {
            str(raw.get("id", "")): raw
            for raw in self.lines(self.entries_path)
            if raw.get("type") != "status"
        }
        candidates = {lesson_id(raw): raw for raw in self.lines(self.candidates_path)}
        made_from = {
            str(made): str(action.get("target", ""))
            for action in _standing(self.lines(self.actions_path))
            for made in action.get("made") or []
        }
        key, seen = entry_id, set()
        while key and key not in seen:
            seen.add(key)
            if key in candidates:
                return str(candidates[key].get("ref_id", ""))
            raw = entries.get(key, {})
            if raw.get("ref_id"):
                return str(raw["ref_id"])
            key = str(raw.get("supersedes") or made_from.get(key, ""))
        return ""

    @property
    def actions_path(self) -> Path:
        """Path of the append-only record of lesson actions."""
        return self.knowledge_dir / _ACTIONS

    def lines(self, path: Path) -> list[dict[str, Any]]:
        """The JSON objects of one of this store's files."""
        return list(_objects(self._file(path)))

    def statuses(self) -> dict[str, str]:
        """The folded status of every entry."""
        path = self._file(self.entries_path)
        text = path.read_text(encoding="utf-8") if path.is_file() else ""
        return {record.record_id: record.status for record in fold_jsonl(text)}

    def set_status(self, entry_id: str, status: str, *, by: str, reason: str) -> None:
        """Append one status event for a known entry."""
        event = validate_status_event(
            {
                "type": "status",
                "id": entry_id,
                "status": status,
                "at": iso(self._clock()),
                "by": by,
                "reason": reason,
            }
        )
        if not event.ok or event.event is None:
            raise KnowledgeError("; ".join(event.errors))
        self._append_both(_ENTRIES, _dumps(event.event.as_dict()))

    def record_action(self, action: str, **fields: Any) -> dict[str, Any]:
        """Append one line saying who did what to which lesson, and why."""
        line = {"id": new_id("act"), "action": action, "at": iso(self._clock()), **fields}
        with self._locked():
            _append_line(self._file(self.actions_path), _dumps(line))
        return line

    def append_candidate(self, raw: Mapping[str, Any]) -> None:
        """Append one candidate line. This does not rewrite ``entries.jsonl``."""
        with self._locked():
            _append_line(self._file(self.candidates_path), _dumps(dict(raw)))

    def _append_candidate_once(self, line: Mapping[str, Any]) -> None:
        """Append a report candidate unless an earlier attempt already wrote it."""
        with self._locked():
            wanted = _without_time(line)
            if any(
                _without_time(old) == wanted for old in _objects(self._file(self.candidates_path))
            ):
                return
            _append_line(self._file(self.candidates_path), _dumps(line))

    def import_lines(self, source: Path, *, name: str = _ENTRIES) -> int:
        """Copy each source line unchanged, then rebuild the index. Return the count."""
        source = _require_path(source, "source")
        lines = [line for line in source.read_text(encoding="utf-8").splitlines() if line.strip()]
        with self._transaction() as conn, self._locked():
            self._append_folded(conn, name, lines)
        return len(lines)

    def reindex(self, name: str = _ENTRIES) -> bool:
        """Rebuild the index when the file hash differs. Return True when rows were replaced."""
        with self._transaction() as conn, self._locked():
            return self._reindex_unlocked(conn, name)

    def active(self, *, scope: str | None = None) -> list[dict[str, Any]]:
        """Return indexed entries whose folded status is ``active``."""
        self.reindex()
        with read_connection(self.state_dir) as conn:
            return repo.list_records(conn, path=_ENTRIES, status="active", scope=scope)

    def needs_review_queue(self) -> list[dict[str, Any]]:
        """Return indexed entries whose folded status is ``needs_review`` (curator queue)."""
        self.reindex()
        with read_connection(self.state_dir) as conn:
            return repo.list_records(conn, path=_ENTRIES, status="needs_review")

    def sweep_evidence(
        self, root: Path, *, reader: Callable[[str], str | None] | None = None
    ) -> list[dict[str, Any]]:
        """Flag active entries whose evidence file is missing or whose line hash drifted.

        ``reader`` maps a repo-relative path to its text, or ``None`` when it has no
        such file; the default reads the working tree. A reference that is not a
        file (a record id, a URL, free text) is skipped. Only ``needs_review``
        events are appended; no entry is rewritten. Returns one row per flagged id.
        """
        root = _require_path(root, "root")
        read = reader or _working_tree_reader(root)
        self.reindex()
        flagged: list[dict[str, Any]] = []
        for entry_id, body in self._entry_bodies().items():
            reason = _evidence_drift(root, body.get("evidence"), read)
            if reason is None:
                continue
            at = iso(self._clock())
            self._mark_needs_review(entry_id, by="sweep", reason=reason, at=at)
            flagged.append({"id": entry_id, "reason": reason, "at": at})
        return flagged

    def prepare_lesson(
        self, text: str, at: str, *, author: str, task_id: str, commit: str | None = None
    ) -> dict[str, Any]:
        """The proposal a reviewer's lesson makes. Nothing is written.

        The lines are read from ``commit``, the work that was reviewed, else from the
        checkout; their hash goes with the proposal, so whoever keeps it later can see
        whether they changed. Raises ``KnowledgeError`` for a lesson that cannot be
        proposed.
        """
        title, summary = parse_lesson(text)
        path, start, end = parse_line_ref(at)
        root = self.knowledge_dir.parent.parent
        there = _committed_text(root, commit, path) if commit else None
        source = there if there is not None else _working_tree_reader(root)(path)
        if source is None:
            raise KnowledgeError(f"--at is not a file of the repository: {path}")
        # Checked as an entry, so a proposal is one that could be kept as it stands.
        entry = self._require_entry(
            {
                "kind": "gotcha",
                "title": title,
                "summary": summary,
                "scopes": self._module_scopes([path]),
                "evidence": [
                    {
                        "path": path,
                        "start_line": start,
                        "end_line": end,
                        "line_hash": evidence_line_hash(source, start, end),
                    }
                ],
                "author": author,
                "status": "proposed",
            }
        ).as_dict()
        return {
            "id": new_id("know"),
            "kind": entry["kind"],
            "title": entry["title"],
            "summary": entry["summary"],
            "scopes": entry["scopes"],
            "evidence": entry["evidence"],
            "author": author,
            "source": "review",
            "ref_id": task_id,
            # Written by a person, not copied from an event: K1 does not hide it.
            "auto": False,
            "at": iso(self._clock()),
        }

    def propose_lesson(self, proposal: Mapping[str, Any]) -> str | None:
        """Add a prepared proposal to the candidates; ``None`` when this lesson is there.

        It is never written to ``entries.jsonl``: it is not active and reaches no
        context pack until someone keeps it. The same ``WHEN ... DO`` as a kept
        entry or a waiting proposal is not added again.
        """
        title = str(proposal.get("title", "")).casefold()
        with self._locked():
            known = [
                *_objects(self._file(self.entries_path)),
                *_objects(self._file(self.candidates_path)),
            ]
            if any(str(old.get("title", "")).casefold() == title for old in known):
                return None
            _append_line(self._file(self.candidates_path), _dumps(dict(proposal)))
        return str(proposal["id"])

    def _entry_bodies(self) -> dict[str, dict[str, Any]]:
        """Latest entry object per id from ``entries.jsonl`` (ignores status event lines)."""
        path = self._file(self.entries_path)
        if not path.is_file():
            return {}
        found: dict[str, dict[str, Any]] = {}
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                raw = json.loads(line)
            except json.JSONDecodeError as exc:
                _log.warning("skip bad knowledge line: %s", exc)
                continue
            if not isinstance(raw, dict) or raw.get("type") == "status":
                continue
            entry_id = raw.get("id")
            if isinstance(entry_id, str) and entry_id.strip():
                found[entry_id.strip()] = raw
        # Apply folded status from the index so we only sweep currently active ids.
        with read_connection(self.state_dir) as conn:
            active_ids = {
                str(row["record_id"])
                for row in repo.list_records(conn, path=_ENTRIES, status="active")
            }
        return {key: value for key, value in found.items() if key in active_ids}

    def note_changed(
        self,
        conn: object,
        *,
        actor: str,
        files: object,
        source: str,
        ref_id: str,
        now: str,
    ) -> None:
        """Remind ``actor`` to publish when a changed file is a contract path.

        Globs come from the ``contract_paths`` setting. The reminder is one event
        on the caller's transaction; a failure is logged and never fails the close.
        """
        if not isinstance(conn, sqlite3.Connection) or not isinstance(files, (list, tuple)):
            return
        try:
            setting = settings_repo.get_setting(conn, "contract_paths")
            patterns = [part.strip() for part in setting.split(",") if part.strip()]
            matched = match_contract([rel_path(str(item)) for item in files], patterns)
            if matched:
                bus.publish(
                    conn,
                    channel=CHANNEL,
                    from_agent="agent_plane",
                    to_agent=actor,
                    kind="knowledge.publish_reminder",
                    summary=(
                        f"{source} {ref_id} changed contract files, publish what changed: "
                        f"{', '.join(matched[:5])}"
                    ),
                    payload={"source": source, "ref_id": ref_id, "files": matched},
                    now=now,
                )
        except (ValueError, sqlite3.Error) as exc:
            _log.warning("no publish reminder for %s %s: %s", source, ref_id, exc)

    def suggest(
        self,
        conn: object,
        *,
        source: str,
        ref_id: str,
        author: str,
        title: str,
        summary: str,
        kind_hint: str,
        evidence: object,
        now: str,
    ) -> SuggestionOutcome:
        """Append an unverified candidate and say what happened.

        One per ``source`` and ``ref_id``, and none when an entry or candidate already has
        the title. Returns ``saved``, ``known`` (already recorded) or ``not_saved`` (nothing
        to save, or the write failed). A failure is logged and never fails the caller.
        """
        try:
            refs = evidence if isinstance(evidence, (list, tuple)) else []
            body = automatic_candidate(
                kind_hint=kind_hint, title=title, summary=summary, evidence=refs
            )
            if body is None:
                return "not_saved"
            line = {
                **body,
                "scopes": self._module_scopes([item["path"] for item in body["evidence"]]),
                "author": author,
                "source": source,
                "ref_id": ref_id,
                "at": now,
                "auto": True,
            }
            if not self._append_new_candidate(line):
                return "known"
            if isinstance(conn, sqlite3.Connection):
                curator = settings_repo.get_setting(conn, "knowledge_agent")
                if curator:
                    bus.publish(
                        conn,
                        channel=CHANNEL,
                        from_agent=author,
                        to_agent=curator,
                        kind="knowledge.candidate",
                        summary=f"candidate from {source} {ref_id}: {body['title']}",
                        payload={"source": source, "ref_id": ref_id},
                        now=now,
                    )
            return "saved"
        except (OSError, ValueError, sqlite3.Error) as exc:
            _log.warning("no knowledge candidate for %s %s: %s", source, ref_id, exc)
            return "not_saved"

    def _append_new_candidate(self, line: Mapping[str, Any]) -> bool:
        """Append unless this event or this title is already recorded."""
        title = str(line["title"]).casefold()
        with self._locked():
            path = self._file(self.candidates_path)
            candidates = list(_objects(path))
            event = (line["source"], line["ref_id"])
            if any((old.get("source"), old.get("ref_id")) == event for old in candidates):
                return False
            shown = [old for old in candidates if not _automatic_copy(old)]
            known = [*_objects(self._file(self.entries_path)), *shown]
            if any(str(old.get("title", "")).casefold() == title for old in known):
                return False
            _append_line(path, _dumps(line))
        return True

    def _module_scopes(self, paths: list[str]) -> list[str]:
        """The owning modules of ``paths`` from ``modules.toml``, else ``general``."""
        for folder in (self.knowledge_dir.parent, self.state_dir):
            path = folder / "modules.toml"
            if path.is_file() and is_inside(folder, path):
                modules = parse_modules(path.read_text(encoding="utf-8"))
                found = [modules.primary(item) for item in paths]
                return list(dict.fromkeys(name for name in found if name)) or ["general"]
        return ["general"]

    def accept_report(
        self,
        conn: object,
        *,
        actor: str,
        source: str,
        ref_id: str,
        report: Mapping[str, Any],
        parent_agent: str | None,
        now: str,
    ) -> None:
        """Append report candidates and move ``wrong``/``outdated`` entries to review.

        Candidates and status events live in the JSONL files (ADR-0005); the index
        is updated on ``conn``, the caller's write transaction. A retry after a
        rolled-back close writes no line twice. Callers already validated the
        report; this re-checks and refuses a bad shape. An unknown ``used`` id is
        skipped so a ticket or task close is not rolled back.
        """
        checked = validate_report(report)
        if not checked.ok or checked.report is None:
            raise KnowledgeError("invalid knowledge report: " + "; ".join(checked.errors))
        body = checked.report
        for candidate in body.candidates:
            line: dict[str, Any] = {
                **candidate.as_dict(),
                "author": actor,
                "source": source,
                "ref_id": ref_id,
                "at": now,
            }
            if parent_agent is not None:
                line["parent_agent"] = parent_agent
            self._append_candidate_once(line)
        for used in body.used:
            self._record_use(
                used.id, verdict=used.verdict, actor=actor, source=source, ref_id=ref_id, now=now
            )
            if used.verdict not in _REVIEW_VERDICTS:
                continue
            self._mark_needs_review(
                used.id,
                by=actor,
                reason=f"reported {used.verdict} via {source}:{ref_id}",
                at=now,
                conn=conn,
            )

    def _record_use(
        self, used_id: str, *, verdict: str, actor: str, source: str, ref_id: str, now: str
    ) -> None:
        """Append one verdict to local/knowledge-use.jsonl, once per (entry, verdict, source).

        The log never blocks the caller: when it cannot be written, a warning is logged and
        the work still closes.
        """
        try:
            folder = require_inside(self.state_dir, self.state_dir / "local")
            folder.mkdir(parents=True, exist_ok=True)
            path = require_inside(folder, folder / _USE_LOG)
            key = (used_id, verdict, source, ref_id)
            if any(
                (row.get("id"), row.get("verdict"), row.get("source"), row.get("ref_id")) == key
                for row in _objects(path)
            ):
                return
            line = {
                "id": used_id,
                "verdict": verdict,
                "by": actor,
                "source": source,
                "ref_id": ref_id,
                "at": now,
            }
            _append_line(path, _dumps(line))
        except OSError as exc:
            _log.warning("no knowledge use record for %s (%s): %s", used_id, verdict, exc)

    def _mark_needs_review(
        self, entry_id: str, *, by: str, reason: str, at: str, conn: object = None
    ) -> None:
        """Append a ``needs_review`` status event when ``entry_id`` is known."""
        event = validate_status_event(
            {
                "type": "status",
                "id": entry_id,
                "status": "needs_review",
                "at": at,
                "by": by,
                "reason": reason,
            }
        )
        if not event.ok or event.event is None:
            _log.warning("skip needs_review for %s: %s", entry_id, "; ".join(event.errors))
            return
        try:
            with self._transaction(conn) as tx, self._locked():
                line = event.event.as_dict()
                if _last_status(self._file(self.entries_path), entry_id) == _without_time(line):
                    # An earlier attempt wrote the line; its index rows were rolled back.
                    self._reindex_unlocked(tx, _ENTRIES)
                else:
                    self._append_folded(tx, _ENTRIES, [_dumps(line)])
        except KnowledgeError as exc:
            _log.warning("skip needs_review for %s: %s", entry_id, exc)

    def _require_entry(self, raw: Mapping[str, Any]) -> KnowledgeEntry:
        checked = validate_entry(raw)
        if not checked.ok or checked.entry is None:
            raise KnowledgeError("; ".join(checked.errors))
        return checked.entry

    def _append_both(self, name: str, *lines: str) -> None:
        with self._transaction() as conn, self._locked():
            self._append_folded(conn, name, list(lines))

    def _append_folded(self, conn: sqlite3.Connection, name: str, lines: list[str]) -> None:
        """Append only after the current file plus the new lines still folds.

        A repeated id or a status event for an unknown id raises here, before
        any byte is written, so a bad line cannot make the log unreadable.
        """
        path = self._file(self.knowledge_dir / name)
        current = path.read_text(encoding="utf-8") if path.is_file() else ""
        if current and not current.endswith("\n"):
            current += "\n"
        addition = "".join(line if line.endswith("\n") else line + "\n" for line in lines)
        fold_jsonl(current + addition)
        for line in lines:
            _append_line(path, line)
        self._reindex_unlocked(conn, name)

    def _reindex_unlocked(self, conn: sqlite3.Connection, name: str) -> bool:
        path = self._file(self.knowledge_dir / name)
        data = path.read_bytes() if path.is_file() else b""
        digest = hashlib.sha256(data).hexdigest()
        records = fold_jsonl(data.decode("utf-8"))
        replaced = repo.replace_source(conn, name, digest, records, now=iso(self._clock()))
        if replaced:
            _log.info("reindexed %s (%d records)", name, len(records))
        return replaced

    def _file(self, path: Path) -> Path:
        """``path``, refused when it or the knowledge directory is a link that leads away."""
        return require_inside(self.knowledge_dir.parent, path)

    @contextlib.contextmanager
    def _transaction(self, conn: object = None) -> Iterator[sqlite3.Connection]:
        """Yield the caller's write transaction, or open one of our own.

        A second writer on the same database waits for the first, so a call made
        inside a transaction must not open another.
        """
        if isinstance(conn, sqlite3.Connection):
            yield conn
            return
        with write_connection(self.state_dir) as own:
            yield own

    @contextlib.contextmanager
    def _locked(self) -> Iterator[None]:
        """Hold the in-process lock and an exclusive file lock for this directory."""
        lock_path = self._file(self.knowledge_dir / ".lock")
        self.knowledge_dir.mkdir(parents=True, exist_ok=True)
        key = str(lock_path.resolve())
        with _thread_lock(key):
            fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o644)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX)
                yield
            finally:
                fcntl.flock(fd, fcntl.LOCK_UN)
                os.close(fd)


def suggestion_error(args: Mapping[str, Any]) -> str | None:
    """Name the first field a suggestion lacks, or ``None`` when it can be saved.

    A suggestion needs a title, a summary and evidence: at least one repository file
    (``src/x.py`` or ``src/x.py:10-12``). ``kind`` is optional; when it is given it must
    be one of the five kinds. The check uses the same rule as a saved candidate, so a
    suggestion that passes here is never silently dropped.
    """
    for field in ("title", "summary"):
        if not str(args.get(field) or "").strip():
            return f"{field} is required: a suggestion needs a title, a summary and evidence"
    kind = args.get("kind")
    if kind is not None and kind not in KINDS:
        return f"kind must be one of {', '.join(KINDS)}"
    evidence = args.get("evidence")
    if not isinstance(evidence, list) or not evidence:
        return "evidence is required: a list of repository files, such as src/x.py:10-12"
    kept = automatic_candidate(
        kind_hint="gotcha", title="check", summary="check", evidence=evidence
    )
    if kept is None or not kept["evidence"]:
        return (
            "evidence is required: none of it looks like a repository file path, such as src/x.py"
        )
    return None


def _working_tree_reader(root: Path) -> Callable[[str], str | None]:
    """Read cited files from the checkout itself."""

    def read(path: str) -> str | None:
        target = root / path
        if not target.is_file() or not is_inside(root, target):
            return None
        return target.read_text(encoding="utf-8", errors="replace")

    return read


def _committed_text(root: Path, commit: str, path: str) -> str | None:
    """``path`` as ``commit`` holds it; ``None`` when git cannot say."""
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    try:
        # Fixed argv, no shell; both values only form a "<commit>:./<path>" argument.
        proc = subprocess.run(  # noqa: S603
            ["git", "-C", str(root), "cat-file", "blob", f"{commit}:./{path}"],  # noqa: S607
            check=False,
            capture_output=True,
            timeout=_GIT_TIMEOUT_S,
            env=env,
        )
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None
    return proc.stdout.decode("utf-8", errors="replace") if proc.returncode == 0 else None


def _read_evidence(root: Path, ref: str) -> dict[str, Any]:
    """One reference with the hash of what it cites now; the file must be in the repository."""
    match = _LINE_REF.fullmatch(ref.strip())
    path = match["path"] if match else ref.strip()
    start = int(match["start"]) if match else None
    end = int(match["end"]) if match else None
    target = root / path
    if not path or not target.is_file() or not is_inside(root, target):
        raise KnowledgeError(f"evidence is not a file of the repository: {ref}")
    text = target.read_text(encoding="utf-8", errors="replace")
    item: dict[str, Any] = {"path": path, "line_hash": evidence_line_hash(text, start, end)}
    if start is not None:
        item.update(start_line=start, end_line=end)
    return item


def _moved_to(text: str, start: int, end: int, expected: str) -> int | None:
    """The first line where the cited block is now, when it is still in the file unchanged."""
    lines, size = text.splitlines(), end - start + 1
    if start < 1 or size < 1:
        return None
    for index in range(len(lines) - size + 1):
        block = "\n".join(lines[index : index + size]).encode("utf-8")
        if hashlib.sha256(block).hexdigest() == expected:
            return index + 1
    return None


def _old_references(root: Path, evidence: object) -> list[str]:
    """An entry's own references, with line numbers moved to where the lines are now."""
    refs: list[str] = []
    for item in evidence if isinstance(evidence, list) else []:
        if isinstance(item, str):
            if file_reference(item):
                refs.append(item)
            continue
        if not isinstance(item, Mapping):
            continue
        path, start, end = item.get("path"), item.get("start_line"), item.get("end_line")
        if not isinstance(path, str):
            ref = str(item.get("ref", ""))
            if file_reference(ref):
                refs.append(ref)
            continue
        if not (isinstance(start, int) and isinstance(end, int)):
            refs.append(path)
            continue
        target = root / path
        if target.is_file() and is_inside(root, target):
            text = target.read_text(encoding="utf-8", errors="replace")
            found = _moved_to(text, start, end, str(item.get("line_hash", "")).lower())
            if found is not None:
                start, end = found, found + end - start
        refs.append(f"{path}:{start}-{end}")
    if not refs:
        raise KnowledgeError("the entry cites no file; give --evidence path:start-end")
    return refs


def _evidence_drift(root: Path, evidence: object, read: Callable[[str], str | None]) -> str | None:
    """Return a reason when any evidence file is missing or its hash no longer matches.

    A path that ``read`` does not have but that exists under ``root`` (a directory,
    an untracked or ignored file) is left alone: there is nothing to compare.
    """
    if not isinstance(evidence, list) or not evidence:
        return "evidence is missing"
    for item in evidence:
        path_text: str | None = None
        start: int | None = None
        end: int | None = None
        expected: str | None = None
        if isinstance(item, str):
            path_text = file_reference(item)
            if path_text is None:
                continue
        elif isinstance(item, Mapping):
            path_text = item.get("path") if isinstance(item.get("path"), str) else None
            if path_text is None and isinstance(item.get("ref"), str):
                path_text = file_reference(str(item["ref"]))
                if path_text is None:
                    continue
            start = item.get("start_line") if isinstance(item.get("start_line"), int) else None
            end = item.get("end_line") if isinstance(item.get("end_line"), int) else None
            raw_hash = item.get("line_hash")
            expected = raw_hash.lower() if isinstance(raw_hash, str) else None
        if not path_text:
            return "evidence path is missing"
        try:
            text = read(path_text)
            if text is None:
                if (root / path_text).exists() and is_inside(root, root / path_text):
                    continue
                return f"evidence file missing: {path_text}"
            if (
                expected is not None
                and start is not None
                and end is not None
                and _moved_to(text, start, end, expected) is not None
            ):
                continue  # the cited lines are unchanged, here or further up or down
            actual = None if expected is None else evidence_line_hash(text, start, end)
        except (OSError, KnowledgeError) as exc:
            return f"evidence unreadable: {path_text} ({exc})"
        if actual != expected:
            return f"evidence hash changed: {path_text}"
    return None


def lesson_id(raw: Mapping[str, Any]) -> str:
    """A candidate's own id, else one made from its line, which never changes."""
    own = str(raw.get("id") or "").strip()
    return own or "cand_" + hashlib.sha256(_dumps(raw).encode("utf-8")).hexdigest()[:12]


def _standing(actions: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """The actions nobody has undone."""
    undone = {line.get("undoes") for line in actions if line.get("action") == "undo"}
    return [
        line for line in actions if line.get("action") != "undo" and line.get("id") not in undone
    ]


def decided_candidates(actions: Sequence[Mapping[str, Any]]) -> set[str]:
    """The ids that no longer wait: an action that stands names them."""
    return {str(line.get("target", "")) for line in _standing(actions)}


def human_kept(actions: Sequence[Mapping[str, Any]], entry_id: str) -> bool:
    """Whether the human made this entry by keeping or merging."""
    return any(
        line.get("by") == HUMAN and entry_id in (line.get("made") or [])
        for line in _standing(actions)
    )


def evidence_paths(evidence: object) -> list[str]:
    return [row["path"] for row in _bank_evidence(evidence)]


def _scope_names(raw: Mapping[str, Any]) -> list[str]:
    scopes = raw.get("scopes") or raw.get("scope")
    return [str(item) for item in scopes] if isinstance(scopes, list) else []


def _project_list(conn: sqlite3.Connection) -> tuple[str, ...]:
    return parse_protected_list(settings_repo.get_setting(conn, PROTECTED_SETTING))


def lesson_refusal(
    conn: sqlite3.Connection,
    actor: str,
    *,
    at_terminal: bool,
    author: str,
    paths: Sequence[str],
    scopes: Sequence[str],
    kept_by_human: bool,
    task_id: str = "",
) -> str | None:
    """Why ``actor`` may not decide this lesson, or ``None`` when they may.

    ``at_terminal`` says the caller is the human at an interactive terminal; the name
    ``human`` alone proves nothing.
    """
    if actor == HUMAN:
        return None if at_terminal else "only the human can act as human, at a terminal"
    if author == HUMAN or kept_by_human:
        return "the human wrote or kept this lesson, so only the human changes it"
    if touches_rules(paths, scopes, _project_list(conn)):
        return "this lesson touches the rules, so only the human decides it, at a terminal"
    if actor == author:
        return "nobody decides a lesson they wrote; ask the task's tester or the human"
    if is_moderator(conn, actor) or actor == settings_repo.get_setting(conn, "knowledge_agent"):
        if settings_repo.get_setting(conn, MASTER_LESSONS) != "on":
            return "the human has not switched on the master's lesson work (dashboard, Lessons)"
        return None
    writer = agents_repo.get_agent(conn, author)
    if writer and writer["tier"] == "master":
        task = workflow_repo.get_task(conn, task_id) if task_id else None
        tester = (task or {}).get("qa_agent") or settings_repo.get_setting(conn, "qa_agent")
        if actor == tester:
            return None
    return "only a master, the knowledge agent or the human can decide a lesson"


def current_evidence(root: Path, evidence: object, at: Sequence[str]) -> list[dict[str, Any]]:
    """The evidence a kept lesson cites, hashed as it reads now.

    ``at`` replaces the stored references. Without it, stored line hashes must still
    match; lines that only moved are followed.
    """
    if not at:
        drift = _evidence_drift(root, evidence, _working_tree_reader(root))
        if drift:
            raise KnowledgeError(f"{drift}; give --at path:start-end")
        at = _old_references(root, evidence)
    return [_read_evidence(root, ref) for ref in at]


def _parsed(text: str) -> list[dict[str, Any]]:
    rows = []
    for line in text.splitlines():
        try:
            raw = json.loads(line)
        except ValueError as exc:
            _log.warning("skip bad lesson action line: %s", exc)
            continue
        if isinstance(raw, dict):
            rows.append(raw)
    return rows


def _without_time(line: Mapping[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in line.items() if key != "at"}


def _objects(path: Path) -> Iterator[dict[str, Any]]:
    """Yield the JSON objects in a JSONL file, skipping any other line.

    Both files are git-tracked, so a left-over merge marker is possible. It must
    not stop a ticket or task from closing.
    """
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            raw = json.loads(line)
        except json.JSONDecodeError as exc:
            _log.warning("skip bad line %d in %s: %s", number, path.name, exc)
            continue
        if isinstance(raw, dict):
            yield raw


def _last_status(path: Path, entry_id: str) -> dict[str, Any] | None:
    """The newest status event for ``entry_id``, without its time."""
    found: dict[str, Any] | None = None
    for raw in _objects(path):
        if raw.get("type") == "status" and raw.get("id") == entry_id:
            found = _without_time(raw)
    return found


def _dumps(body: Mapping[str, Any]) -> str:
    return json.dumps(body, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def _append_line(path: Path, line: str) -> None:
    """Append one JSONL line. The file is opened append-only, so earlier bytes stay put."""
    payload = line if line.endswith("\n") else line + "\n"
    fd = os.open(path, os.O_CREAT | os.O_APPEND | os.O_WRONLY, 0o644)
    try:
        os.write(fd, payload.encode("utf-8"))
        os.fsync(fd)
    finally:
        os.close(fd)
