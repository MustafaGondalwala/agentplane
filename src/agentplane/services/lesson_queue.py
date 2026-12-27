"""The lesson queue: what waits, and keep, merge, drop, retire and undo.

Every action checks who asks and what they ask before anything is written, then
appends to the knowledge files and records itself. Nothing is rewritten.
"""

from __future__ import annotations

import contextlib
import fcntl
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

from agentplane.domain.knowledge import KnowledgeError, parse_lesson
from agentplane.domain.lesson_rules import check_form, check_reason, check_rule, touches_rules
from agentplane.services.clock import iso, utc_now
from agentplane.services.knowledge import (
    KnowledgeStore,
    current_evidence,
    decided_candidates,
    evidence_paths,
    human_kept,
    lesson_id,
    lesson_refusal,
)
from agentplane.storage.db import read_connection

__all__ = ["LessonQueue"]

_WAITING = frozenset({"active", "needs_review"})


class LessonQueue:
    """``at_terminal`` is true only for the human at an interactive terminal."""

    def __init__(self, store: KnowledgeStore, root: Path, *, at_terminal: bool = False) -> None:
        self._store = store
        self._root = root
        self._at_terminal = at_terminal

    def waiting(self) -> list[dict[str, Any]]:
        """Proposals nobody decided, then kept lessons that need a new check."""
        extra = self._store.protected_paths()
        rows = [
            self._shown(lesson_id(raw), raw, "proposed", extra)
            for raw in self._candidates().values()
        ]
        statuses = self._store.statuses()
        rows += [
            self._shown(key, raw, "needs_review", extra)
            for key, raw in self._entries().items()
            if statuses.get(key) == "needs_review"
        ]
        return rows

    def log(self) -> list[dict[str, Any]]:
        """Every action, newest first."""
        return self._store.lines(self._store.actions_path)[::-1]

    def keep(
        self,
        target: str,
        *,
        by: str,
        rule: str,
        reason: str,
        lesson: str = "",
        at: Sequence[str] = (),
    ) -> dict[str, Any]:
        rule, reason = check_rule("keep", rule), check_reason(reason)
        with self._deciding():
            if self._store.statuses().get(target) == "needs_review":
                if lesson:
                    raise KnowledgeError("a kept lesson keeps its wording; merge or retire it")
                self._store.restore(
                    target,
                    by=by,
                    root=self._root,
                    evidence=at,
                    at_terminal=self._at_terminal,
                    rule=rule,
                    reason=reason,
                )
                return self.log()[0]
            raw = self._candidate(target)
            title, summary = (
                parse_lesson(lesson) if lesson else (raw.get("title", ""), raw.get("summary", ""))
            )
            title, summary = check_form(str(title), str(summary))
            cited = current_evidence(self._root, raw.get("evidence"), at)
            self._allow(by, raw, target, extra=cited)
            entry = self._store.append_entry(
                {
                    "kind": raw.get("kind") or "gotcha",
                    "scopes": raw.get("scopes") or ["general"],
                    "title": title,
                    "summary": summary,
                    "author": raw.get("author"),
                    "subject": raw.get("subject"),
                    "status": "active",
                    "verified_at": iso(utc_now()),
                    "evidence": cited,
                }
            )
            return self._store.record_action(
                "keep",
                target=target,
                made=[entry.id],
                superseded=[],
                by=by,
                rule=rule,
                reason=reason,
            )

    def merge(self, target: str, *, into: str, by: str, rule: str, reason: str) -> dict[str, Any]:
        rule, reason = check_rule("merge", rule), check_reason(reason)
        if target == into:
            raise KnowledgeError("--into names another lesson")
        with self._deciding():
            statuses = self._store.statuses()
            if statuses.get(into) != "active":
                raise KnowledgeError(f"--into is not a kept lesson: {into}")
            kept = self._entries()[into]
            was = statuses.get(target)
            source = self._entries()[target] if was in _WAITING else self._candidate(target)
            cited = current_evidence(self._root, kept.get("evidence"), ())
            # The second lesson's evidence goes along where it can still be read.
            with contextlib.suppress(KnowledgeError):
                more = current_evidence(self._root, source.get("evidence"), ())
                cited += [item for item in more if item not in cited]
            self._allow(by, source, target, extra=cited)
            self._allow(by, kept, into, extra=cited)
            fields = ("kind", "scopes", "title", "summary", "author", "subject")
            entry = self._store.supersede(
                {
                    **{key: kept[key] for key in fields if key in kept},
                    "status": "active",
                    "verified_at": iso(utc_now()),
                    "supersedes": into,
                    "evidence": cited,
                },
                by=by,
                reason=f"merged {target}: {reason}",
            )
            superseded = [{"id": into, "was": "active"}]
            if was in _WAITING:
                self._store.set_status(target, "superseded", by=by, reason=f"merged: {reason}")
                superseded.append({"id": target, "was": was})
            return self._store.record_action(
                "merge",
                target=target,
                into=into,
                made=[entry.id],
                superseded=superseded,
                by=by,
                rule=rule,
                reason=reason,
            )

    def drop(self, target: str, *, by: str, rule: str, reason: str) -> dict[str, Any]:
        rule, reason = check_rule("drop", rule), check_reason(reason)
        with self._deciding():
            self._allow(by, self._candidate(target), target)
            return self._store.record_action(
                "drop", target=target, made=[], superseded=[], by=by, rule=rule, reason=reason
            )

    def retire(self, target: str, *, by: str, rule: str, reason: str) -> dict[str, Any]:
        rule, reason = check_rule("retire", rule), check_reason(reason)
        with self._deciding():
            was = self._store.statuses().get(target)
            if was not in _WAITING:
                raise KnowledgeError(f"not a kept lesson: {target}")
            self._allow(by, self._entries()[target], target)
            self._store.set_status(target, "superseded", by=by, reason=f"retired: {reason}")
            return self._store.record_action(
                "retire",
                target=target,
                made=[],
                superseded=[{"id": target, "was": was}],
                by=by,
                rule=rule,
                reason=reason,
            )

    def undo(self, action_id: str, *, by: str, reason: str) -> dict[str, Any]:
        """Put the lessons an action touched back where they were."""
        reason = check_reason(reason)
        with self._deciding():
            actions = self._store.lines(self._store.actions_path)
            found = next((line for line in actions if line.get("id") == action_id), None)
            if found is None or found.get("action") == "undo":
                raise KnowledgeError(f"no such action: {action_id}")
            if any(line.get("undoes") == action_id for line in actions):
                raise KnowledgeError(f"already undone: {action_id}")
            self._allow_undo(by, found)
            made = [str(item) for item in found.get("made") or []]
            statuses = self._store.statuses()
            if any(statuses.get(item) == "superseded" for item in made):
                raise KnowledgeError("a later action changed this lesson; undo that one first")
            for item in made:
                self._store.set_status(item, "superseded", by=by, reason=f"undone: {reason}")
            for old in found.get("superseded") or []:
                self._store.set_status(old["id"], old["was"], by=by, reason=f"undone: {reason}")
            return self._store.record_action(
                "undo", undoes=action_id, target=found.get("target"), by=by, reason=reason
            )

    def _allow_undo(self, by: str, action: Mapping[str, Any]) -> None:
        if action.get("by") == "human" and by != "human":
            raise PermissionError("only the human can undo what the human did")
        target = str(action.get("target", ""))
        raw = self._entries().get(target) or self._candidates(decided=True).get(target) or {}
        # Whoever did it may take it back.
        if by != action.get("by") or by == "human":
            self._allow(by, raw, target)

    def _allow(
        self,
        by: str,
        raw: Mapping[str, Any],
        target: str,
        *,
        extra: Sequence[Mapping[str, Any]] = (),
    ) -> None:
        with read_connection(self._store.state_dir) as conn:
            refusal = lesson_refusal(
                conn,
                by,
                at_terminal=self._at_terminal,
                author=str(raw.get("author", "")),
                paths=[*evidence_paths(raw.get("evidence")), *evidence_paths(list(extra))],
                scopes=list(raw.get("scopes") or []),
                kept_by_human=human_kept(self._store.lines(self._store.actions_path), target),
                # A kept entry names no task; follow it back to its first lesson.
                task_id=str(raw.get("ref_id") or self._store.first_ref(target)),
            )
        if refusal:
            raise PermissionError(refusal)

    def _candidates(self, *, decided: bool = False) -> dict[str, dict[str, Any]]:
        gone = set() if decided else decided_candidates(self.log())
        found = {}
        for raw in self._store.lines(self._store.candidates_path):
            copied = raw.get("auto") is True and raw.get("source") in ("thread", "ticket", "task")
            if not copied and lesson_id(raw) not in gone:
                found[lesson_id(raw)] = raw
        return found

    def _candidate(self, target: str) -> dict[str, Any]:
        raw = self._candidates().get(target)
        if raw is None:
            raise KnowledgeError(f"not waiting: {target}; list them with 'knowledge queue'")
        return raw

    def _entries(self) -> dict[str, dict[str, Any]]:
        return {
            str(raw.get("id", "")): raw
            for raw in self._store.lines(self._store.entries_path)
            if raw.get("type") != "status"
        }

    def _shown(
        self, key: str, raw: Mapping[str, Any], status: str, extra: Sequence[str]
    ) -> dict[str, Any]:
        paths = evidence_paths(raw.get("evidence"))
        return {
            "id": key,
            "status": status,
            "title": raw.get("title", ""),
            "summary": raw.get("summary", ""),
            "author": raw.get("author", ""),
            "evidence": paths,
            "touches_rules": touches_rules(paths, list(raw.get("scopes") or []), extra),
        }

    @contextlib.contextmanager
    def _deciding(self) -> Iterator[None]:
        """One decision at a time, so two callers cannot both take the same lesson."""
        with (self._store.state_dir / "lesson-decisions.lock").open("a") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            yield
