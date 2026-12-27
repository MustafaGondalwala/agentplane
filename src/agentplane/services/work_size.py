"""The size of a task's work: read what the rules need, then ask ``domain/work_size.py``."""

from __future__ import annotations

import json
import logging
import re
import sqlite3
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from agentplane.domain import protected, work_size
from agentplane.domain.modules import ModuleMapError, parse_modules
from agentplane.services.scope import _behind, commit_changes, line_changes
from agentplane.storage.db import read_connection
from agentplane.storage.repositories import pulls as pulls_repo
from agentplane.storage.repositories import settings
from agentplane.storage.repositories import workflow as repo

__all__ = ["of_change", "of_commit", "of_plan", "of_task"]

_LOG = logging.getLogger(__name__)

# States in which the work is not handed in, so a plan approved since may widen it.
_NOT_HANDED_IN = ("planning", "plan_review", "in_progress", "blocked")
# States in which a result waits for its decision.
_RESULT_WAITS = ("in_review", "final_gate")
_SHA = re.compile(r"[0-9a-fA-F]{7,64}")


def _project_list(conn: sqlite3.Connection) -> tuple[str, ...]:
    return protected.parse_protected_list(settings.get_setting(conn, protected.SETTING))


def _whole_limit(raw: str, start: int) -> int:
    """A stored limit, or ``start`` when it is missing, zero, negative or not a whole number."""
    try:
        value = int(raw)
    except ValueError:
        return start
    return value if value > 0 else start


def _limits(conn: sqlite3.Connection) -> tuple[int, int]:
    files = _whole_limit(settings.get_setting(conn, "master.small_max_files"), work_size.MAX_FILES)
    lines = _whole_limit(settings.get_setting(conn, "master.small_max_lines"), work_size.MAX_LINES)
    return files, lines


def _limits_of(size: dict[str, str]) -> tuple[int, int]:
    """The limits a hand-in was judged by; one that records none had the start values."""
    files = _whole_limit(str(size.get("max_files", "")), work_size.MAX_FILES)
    lines = _whole_limit(str(size.get("max_lines", "")), work_size.MAX_LINES)
    return files, lines


def _built_outputs(state_dir: Path) -> tuple[str, ...]:
    """The ``outputs`` of the module map; none when the project has no readable map."""
    try:
        text = (state_dir / "modules.toml").read_text(encoding="utf-8")
        return tuple(out for module in parse_modules(text).modules for out in module.outputs)
    except (OSError, UnicodeDecodeError, ModuleMapError):
        return ()


def of_plan(
    state_dir: Path,
    conn: sqlite3.Connection,
    plans: Sequence[dict[str, Any]],
    *,
    built_outputs: bool = True,
) -> dict[str, str] | None:
    """The size of all approved plans together; with none, of the waiting one, and it says so.

    A plan the check refused, or the human sent back, promises nothing.
    """
    standing = [p for p in plans if p["status"] == "approved"]
    waiting = not standing
    if waiting:
        standing = [p for p in plans if p["status"] == "pending_approval"][-1:]
    if not standing:
        return None
    files = list(dict.fromkeys(str(f) for p in standing for f in p["files_to_touch"]))
    root = state_dir.absolute().parent
    spelled = (work_size.normal_path(f) for f in files)
    max_files, _max_lines = _limits(conn)
    answer = work_size.plan_size(
        files,
        extra=_project_list(conn),
        built=_built_outputs(state_dir) if built_outputs else (),
        folders={f for f in spelled if f and (root / f).is_dir()},
        max_files=max_files,
    )
    if waiting:
        answer["reason"] += " This is the plan waiting for approval."
    return answer


def of_task(
    state_dir: Path, conn: sqlite3.Connection, task: dict[str, Any]
) -> dict[str, str] | None:
    """What a task's size is now, and what it will be once a waiting plan is approved too."""
    answer = _of_work(state_dir, conn, task)
    plans = task["plans"]
    waiting = [p for p in plans if p["status"] == "pending_approval"][-1:]
    if answer is None or not waiting or not any(p["status"] == "approved" for p in plans):
        return answer
    # What the human decides: two plans that are each small can be big together.
    both = [*(p for p in plans if p["status"] == "approved"), *waiting]
    together = of_plan(state_dir, conn, [{**p, "status": "approved"} for p in both])
    if together is not None:
        answer["reason"] += f" If the waiting plan is approved, the work is {together['reason']}"
    return answer


def _of_work(
    state_dir: Path, conn: sqlite3.Connection, task: dict[str, Any]
) -> dict[str, str] | None:
    """Of the tested commit while a result waits, else of the change last handed in,
    else of the plan.

    After a send-back the plan may have grown since, so a big plan outweighs a small change.
    """
    handed_in = repo.latest_ready_for_review(conn, task["task_id"])
    if handed_in and task["state"] in _RESULT_WAITS:
        tested = _of_tested(state_dir, conn, task["task_id"], str(handed_in["ts"]))
        if tested is not None:
            return tested
    planned = of_plan(state_dir, conn, task["plans"])
    measured = json.loads(handed_in["payload_json"]).get("size") if handed_in else None
    if not measured:
        return planned
    grown = planned is not None and planned["size"] == "big" and measured["size"] == "small"
    return planned if grown and task["state"] in _NOT_HANDED_IN else dict(measured)


def _tested_heads(conn: sqlite3.Connection, task_id: str, since: str) -> list[str]:
    """The commits the tester passed since the hand-in at ``since``.

    A verdict given on a pull request is newer than the review record it may replace.
    """
    heads = [
        str(pull["qa_head_sha"])
        for pull in pulls_repo.list_for_task(conn, task_id)
        if pull["state"] != "closed"
        and pull["qa_verdict"] == "PASS"
        and pull["qa_head_sha"]
        and str(pull["qa_at"]) >= since
    ]
    if heads:
        return list(dict.fromkeys(heads))
    last: dict[str, Any] = {}
    seq = repo.ready_for_review_seq(conn, task_id)
    for raw in repo.review_payloads_after(conn, task_id, seq):
        payload = json.loads(raw)
        if payload.get("kind") == "qa_test":
            last = payload
    head = str(last.get("head_sha") or "")
    return [head] if head and last.get("verdict") == "pass" else []


def _of_tested(
    state_dir: Path, conn: sqlite3.Connection, task_id: str, since: str
) -> dict[str, str] | None:
    """The size of what the tester passed; ``None`` when the tester passed no commit.

    Two tested commits may each be small and big together, so the whole is not measured.
    """
    heads = _tested_heads(conn, task_id, since)
    if len(heads) > 1:
        return work_size.big("Big: more than one commit was tested, so the whole is not measured.")
    return _of_head(state_dir, task_id, heads[0]) if heads else None


def _of_head(state_dir: Path, task_id: str, head: str) -> dict[str, str]:
    # A tester types the head: a branch name or HEAD would measure whatever it names today.
    if _SHA.fullmatch(head):
        answer = of_commit(state_dir, task_id, head)
        if answer is not None:
            return answer
    return work_size.big("Big: the tested commit could not be measured.")


def of_change(state_dir: Path, task_id: str, folder: Path | None) -> dict[str, str]:
    """The size of the real change under ``folder``. A failure to measure reads as big."""
    unmeasured = work_size.big("Big: the change could not be measured.")
    if folder is None:
        return unmeasured
    try:
        with read_connection(state_dir) as conn:
            planned = repo.approved_files(conn, task_id)
            if not planned:
                return work_size.big("Big: there is no approved plan to compare with.")
            baseline = repo.first_approval(conn, task_id)[1]
            extra = _project_list(conn)
            max_files, max_lines = _limits(conn)
        changes = line_changes(folder, baseline)
        if changes is None:
            return unmeasured
        answer = work_size.change_size(
            changes,
            planned=planned,
            extra=extra,
            built=_built_outputs(state_dir),
            max_files=max_files,
            max_lines=max_lines,
        )
        if (max_files, max_lines) != (work_size.MAX_FILES, work_size.MAX_LINES):
            # The human may set other limits before this hand-in is tested.
            answer.update(max_files=str(max_files), max_lines=str(max_lines))
        return answer
    except (OSError, ValueError, KeyError, sqlite3.Error) as exc:
        _LOG.warning("could not measure the change of %s: %s", task_id, exc)
        return unmeasured


def _not_holding(root: Path, head: str, handed: str) -> dict[str, str] | None:
    """Why ``head`` cannot stand for the work handed in at ``handed``; ``None`` when it can.

    A test of an earlier commit says nothing about what was committed afterwards.
    """
    try:
        if handed and _behind(root, handed, head):
            return None
        if handed:
            if _behind(root, head, handed):
                return work_size.big("Big: the tested version is older than the work handed in.")
            return work_size.big("Big: the tested version does not contain the work handed in.")
    except (OSError, ValueError) as exc:
        _LOG.warning("could not compare commit %s with %s: %s", head, handed, exc)
    return work_size.big("Big: the tested version cannot be compared with the work handed in.")


def of_commit(state_dir: Path, task_id: str, head: str) -> dict[str, str] | None:
    """The size of what commit ``head`` changes, for a decision nobody else looks at.

    Built outputs count like any file: the module map that names them is not the human's.
    A commit that does not hold the work handed in is big, whatever it changes itself.
    ``None`` when the change cannot be measured.
    """
    root = state_dir.absolute().parent
    try:
        with read_connection(state_dir) as conn:
            planned = repo.approved_files(conn, task_id)
            extra = _project_list(conn)
            max_files, max_lines = _limits(conn)
            handed_in = repo.latest_ready_for_review(conn, task_id)
        changes = commit_changes(root, head)
        if changes is None:
            return None
        if not planned:
            return work_size.big("Big: there is no approved plan to compare with.")
        answer = work_size.change_size(
            changes, planned=planned, extra=extra, max_files=max_files, max_lines=max_lines
        )
        if handed_in is None:
            return answer
        work = json.loads(handed_in["payload_json"])
        commit = str(work.get("commit") or "")
        missing = _not_holding(root, head, commit)
        if missing is not None:
            return missing
        at_hand_in = work.get("size") or {}
        if answer["size"] == "small" and at_hand_in.get("size") == "big":
            # A hand-in also measures what is not committed, which no tested commit holds.
            # Judged by the limits of the hand-in, a commit that holds all of it reads the same.
            alone = commit_changes(root, commit)
            files_then, lines_then = _limits_of(at_hand_in)
            judged = work_size.change_size(
                alone or [],
                planned=planned,
                extra=extra,
                built=_built_outputs(state_dir),
                max_files=files_then,
                max_lines=lines_then,
            )
            if not alone or judged["size"] == "small" or judged["reason"] != at_hand_in["reason"]:
                return work_size.big("Big: the hand-in measured more than its commit holds.")
        return answer
    except (OSError, ValueError, KeyError, sqlite3.Error) as exc:
        _LOG.warning("could not measure commit %s of %s: %s", head, task_id, exc)
        return None
