"""Tokens per agent and model, from the transcripts Claude Code and Antigravity keep here.

Each app is off until the human turns it on: ``usage.read_transcripts`` for Claude Code,
``usage.read_antigravity`` for Antigravity. Only chats bound to an agent of the project are
read, in bounded pieces. From each line it takes an answer id, the time, the model and the
counts. No prompt, answer, tool text, path, file name or command line is
stored or logged: an id or a model name that does not look like one is not kept. The
transcript format is not a published interface: a line that does not parse is skipped.

Tokens per task are worked out when asked, from the stored counts and the task events: an
answer counts to a task when that was the one task its agent was working on at the time.
Only the assignee is counted.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
from bisect import bisect_right
from collections.abc import Callable, Iterator, Sequence
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Any

from agentplane.services.clock import Clock, iso, parse_iso, utc_now
from agentplane.storage.db import DatabaseNotFoundError, read_connection, write_connection
from agentplane.storage.repositories import agents as agents_repo
from agentplane.storage.repositories import settings as settings_repo
from agentplane.storage.repositories import usage as repo

__all__ = ["ANTIGRAVITY_SETTING", "SETTING", "collect", "for_task", "report"]

SETTING = "usage.read_transcripts"
ANTIGRAVITY_SETTING = "usage.read_antigravity"
_CLIENT = "claude"
_ANTIGRAVITY = "antigravity"
_BUDGET = 1024 * 1024
_MAX_LINE = 8 * 1024 * 1024
_KEEP = timedelta(days=90)
# Nothing but these may reach a glob pattern.
_SESSION_ID = re.compile(r"[A-Za-z0-9-]{1,128}")
# The only text taken from a line: an id without spaces and a model name.
_MESSAGE_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
_MODEL = re.compile(r"[a-z][a-z0-9.:-]{0,63}(?:\[[a-z0-9]{1,8}\])?|<synthetic>")
# Far above any real answer, and sums of it stay inside SQLite's integers.
_MAX_COUNT = 10**12
# Claude Code's usage fields, in the order of the stored columns.
_FIELDS = (
    "input_tokens",
    "cache_creation_input_tokens",
    "cache_read_input_tokens",
    "output_tokens",
)

Answer = tuple[str, str, str, tuple[int, int, int, int]]
# A task, and when its assignee started and stopped working on it (None: still is).
Window = tuple[str, str, datetime, datetime | None]
_WORKING_STATES = ("assigned", "planning", "in_progress")
_COUNTS = ("input", "cache_write", "cache_read", "output")

_log = logging.getLogger(__name__)


def _projects_dir(home: Path | None) -> Path:
    return (home or Path.home()) / ".claude" / "projects"


def _transcripts(root: Path, session_id: str) -> Iterator[Path]:
    """The files of one chat and its subagents, never outside ``root``."""
    base = root.resolve()
    for pattern in (f"*/{session_id}.jsonl", f"*/{session_id}/subagents/*.jsonl"):
        for path in sorted(root.glob(pattern)):
            try:
                inside = path.is_file() and path.resolve().is_relative_to(base)
            except (OSError, RuntimeError) as exc:
                # A link loop, or a folder that may not be read.
                _log.warning("a transcript was skipped: %s", type(exc).__name__)
                continue
            if inside:
                yield path


def _count(value: Any) -> int:
    return value if isinstance(value, int) and 0 <= value <= _MAX_COUNT else 0


def _answer(line: bytes) -> Answer | None:
    """``(message id, time, model, counts)`` of a transcript line, when it has a usage."""
    try:
        data = json.loads(line)
        message = data["message"]
        usage = message["usage"]
        message_id, model = message["id"], message["model"]
        at = parse_iso(data["timestamp"])
        if at is None or not _MESSAGE_ID.fullmatch(message_id):
            return None
        if not _MODEL.fullmatch(model):
            model = "unknown"
        counts = tuple(_count(usage.get(field)) for field in _FIELDS)
        stamp = iso(at.astimezone(UTC))
    except Exception:  # noqa: BLE001 - the format is not ours: no line may stop the sweep
        return None
    return message_id, stamp, model, (counts[0], counts[1], counts[2], counts[3])


def _antigravity_transcripts(root: Path, session_id: str) -> Iterator[Path]:
    """The one file of a chat that is read, never outside ``root``."""
    path = root / session_id / ".system_generated" / "logs" / "transcript.jsonl"
    try:
        if path.is_file() and path.resolve().is_relative_to(root.resolve()):
            yield path
    except (OSError, RuntimeError) as exc:
        _log.warning("a transcript was skipped: %s", type(exc).__name__)


def _antigravity_answer(session_id: str, line: bytes) -> Answer | None:
    """Like ``_answer``. The file has no answer id and no cache write count."""
    try:
        data = json.loads(line)
        if not any(isinstance(data.get(k), int) for k in ("input_tokens", "output_tokens")):
            return None  # no count is not the same as none used
        step, model = data["step_index"], data.get("model")
        at = parse_iso(data["created_at"])
        if at is None or not isinstance(step, int) or not 0 <= step <= _MAX_COUNT:
            return None
        if not isinstance(model, str) or not _MODEL.fullmatch(model):
            model = "unknown"
        counts = (
            _count(data.get("input_tokens")),
            0,
            _count(data.get("cache_read_tokens")),
            _count(data.get("output_tokens")),
        )
        stamp = iso(at.astimezone(UTC))
    except Exception:  # noqa: BLE001 - the format is not ours: no line may stop the sweep
        return None
    return f"{session_id}-{step}", stamp, model, counts


def _read(
    path: Path, start: int, budget: int, parse: Callable[[bytes], Answer | None]
) -> tuple[list[Answer], int]:
    """The answers in the complete lines after ``start``, and where the next read begins."""
    answers: list[Answer] = []
    with path.open("rb") as handle:
        if handle.seek(0, 2) < start:
            start = 0  # the file was replaced
        handle.seek(start)
        position = start
        while position - start < budget:
            line = handle.readline(_MAX_LINE)
            while line and not line.endswith(b"\n") and len(line) >= _MAX_LINE:
                # A line too long to hold is skipped whole.
                rest = handle.readline(_MAX_LINE)
                if not rest.endswith(b"\n") and len(rest) < _MAX_LINE:
                    return answers, position
                line = rest if not rest.endswith(b"\n") else b"\n"
            if not line.endswith(b"\n"):
                break  # still being written
            position = handle.tell()
            answer = parse(line)
            if answer is not None:
                answers.append(answer)
    return answers, position


def collect(
    state_dir: Path, *, clock: Clock = utc_now, home: Path | None = None, budget: int = _BUDGET
) -> int:
    """Read at most ``budget`` bytes of new transcript lines; return the answers seen.

    With a setting off, none of that app's files is looked for or opened.
    """
    cutoff = iso(clock() - _KEEP)
    try:
        with read_connection(state_dir) as conn:
            claude = settings_repo.get_setting(conn, SETTING) == "true"
            antigravity = settings_repo.get_setting(conn, ANTIGRAVITY_SETTING) == "true"
            sessions = repo.bound_sessions(conn) if claude or antigravity else []
            expired = repo.has_before(conn, cutoff)
    except (DatabaseNotFoundError, sqlite3.OperationalError):
        return 0  # no database, or one that no write has brought up to date yet
    brain = (home or Path.home()) / ".gemini" / "antigravity" / "brain"
    seen = 0
    left = budget
    for session_id, agent_id in sessions:
        if not _SESSION_ID.fullmatch(session_id):
            continue
        # A chat id says nothing sure about its app, so each app switched on is looked in.
        sources: list[tuple[str, Path, str, Callable[[bytes], Answer | None]]] = []
        if claude:
            paths = _transcripts(_projects_dir(home), session_id)
            sources.extend((_CLIENT, path, path.name, _answer) for path in paths)
        if antigravity:
            parse = partial(_antigravity_answer, session_id)
            sources.extend(
                (_ANTIGRAVITY, path, f"{_ANTIGRAVITY}/{path.name}", parse)
                for path in _antigravity_transcripts(brain, session_id)
            )
        for client, path, key, reader in sources:
            if left <= 0:
                break
            # A file name can hold anything, so only its hash is kept.
            name = hashlib.sha256(key.encode("utf-8", "surrogateescape")).hexdigest()
            with read_connection(state_dir) as conn:
                start = repo.offset(conn, session_id, name)
            try:
                answers, end = _read(path, start, left, reader)
            except OSError as exc:
                _log.warning("a transcript could not be read: %s", type(exc).__name__)
                continue
            left -= max(0, end - start)
            seen += len(answers)
            if end == start:
                continue
            with write_connection(state_dir) as conn:
                for message_id, at, model, counts in answers:
                    repo.upsert_answer(
                        conn,
                        message_id=message_id,
                        at=at,
                        agent_id=agent_id,
                        client=client,
                        model=model,
                        counts=counts,
                    )
                repo.set_offset(conn, session_id, name, end)
    # Rows age out whether the reading is on or off; a sweep writes only when one has.
    if expired or seen:
        with write_connection(state_dir) as conn:
            repo.delete_before(conn, cutoff)
    return seen


def _reason(runtimes: set[str], *, claude: bool, antigravity: bool) -> str:
    if not runtimes:
        return "no chat is bound to this agent"
    if "cursor" in runtimes:
        return (
            "Cursor keeps no token counts; its context percentage is not read, because the "
            "link from a chat to Cursor's database is not verified"
        )
    found_none = "no token count has been found for its chat"
    switched = {"claude": (SETTING, claude), _ANTIGRAVITY: (ANTIGRAVITY_SETTING, antigravity)}
    known = [switched[runtime] for runtime in sorted(runtimes) if runtime in switched]
    if known:
        off = [name for name, on in known if not on]
        return f"{off[0]} is off" if len(off) == len(known) else found_none
    # A chat bound without naming its app: either setting may be the one that matters.
    off = [name for name, on in switched.values() if not on]
    if not off:
        return found_none
    return f"{found_none}; its binding names no app, and off: {', '.join(off)}"


def _windows(events: Sequence[sqlite3.Row]) -> list[Window]:
    holder: dict[str, str] = {}
    since: dict[str, datetime] = {}
    approved: set[str] = set()  # tasks whose plan was approved once
    windows: list[Window] = []
    for event in events:
        task_id, kind, at = str(event["task_id"]), str(event["kind"]), parse_iso(event["ts"])
        try:
            payload = json.loads(event["payload_json"])
        except ValueError:
            payload = {}
        if at is None or not isinstance(payload, dict):
            continue
        agent = holder.get(task_id)
        working = task_id in since
        if kind in ("task.assigned", "task.reassigned"):
            agent = str(payload.get("assignee") or "") or agent
            if kind == "task.assigned":
                working = str(payload.get("state")) in _WORKING_STATES
        elif kind in ("gate.approved", "gate.changes_requested", "review.failed"):
            working = True
            if kind == "gate.approved" and payload.get("gate_type") == "plan_approval":
                approved.add(task_id)
        elif kind == "gate.rejected":
            # A rejected wider plan leaves the approved one in force; any other rejection ends it.
            working = payload.get("gate_type") == "plan_approval" and task_id in approved
        elif kind == "task.unblocked":
            working = str(payload.get("state")) in _WORKING_STATES
        elif kind in (
            "plan.submitted",
            "task.ready_for_review",
            "task.blocked",
            "task.done",
            "task.cancelled",
        ):
            working = False
        if task_id in since and (not working or agent != holder.get(task_id)):
            windows.append((task_id, holder[task_id], since.pop(task_id), at))
        if agent is None:
            continue
        holder[task_id] = agent
        if working and task_id not in since:
            since[task_id] = at
    windows.extend((task_id, holder[task_id], at, None) for task_id, at in since.items())
    return windows


def _segments(windows: Sequence[Window]) -> tuple[list[datetime], list[tuple[str, ...]]]:
    """Cut time at every start and stop: the tasks open from each cut to the next."""
    cuts = sorted({w[2] for w in windows} | {w[3] for w in windows if w[3] is not None})
    open_from = [
        tuple(sorted({w[0] for w in windows if w[2] <= cut and (w[3] is None or cut < w[3])}))
        for cut in cuts
    ]
    return cuts, open_from


def _task_totals(
    conn: sqlite3.Connection, *, only: str | None, since: str, clock: Clock
) -> dict[str, dict[str, Any]]:
    """What each task is known to have cost, over every answer still kept.

    A task is listed when an answer dated ``since`` or later fell into its time.
    """
    windows = _windows(repo.task_events(conn))
    wanted = {w[0] for w in windows if only is None or w[0] == only}
    agents = sorted({w[1] for w in windows if w[0] in wanted})
    measured = repo.measured_agents(conn)
    oldest_kept = clock() - _KEEP
    totals: dict[str, dict[str, Any]] = {
        task_id: {
            "agents": sorted({w[1] for w in windows if w[0] == task_id}),
            "known": False,
            # Some of its time has no counts: an unmeasured agent, or older than the counts.
            "partial": any(
                w[1] not in measured or w[2] < oldest_kept for w in windows if w[0] == task_id
            ),
            "recent": False,
            "answers": 0,
            **dict.fromkeys(_COUNTS),
        }
        for task_id in wanted
    }
    for agent_id in agents:
        cuts, open_from = _segments([w for w in windows if w[1] == agent_id])
        for row in repo.answers_of(conn, agent_id):
            at = parse_iso(row["at"])
            index = bisect_right(cuts, at) - 1 if at is not None else -1
            tasks = open_from[index] if index >= 0 else ()
            for task_id in tasks:
                if task_id not in totals:
                    continue
                total = totals[task_id]
                total["recent"] = total["recent"] or str(row["at"]) >= since
                if len(tasks) > 1:
                    total["partial"] = True  # several tasks open: not split, not guessed
                    continue
                total["known"] = True
                total["answers"] += 1
                for name in _COUNTS:
                    if name == "cache_write" and row["client"] == _ANTIGRAVITY:
                        total["partial"] = True  # the app does not say
                        continue
                    total[name] = (total[name] or 0) + row[name]
    return totals


def for_task(state_dir: Path, task_id: str, *, clock: Clock = utc_now) -> dict[str, Any]:
    """The assignee's tokens on one task; ``known`` is false when no count can be tied to it."""
    try:
        with read_connection(state_dir) as conn:
            total = _task_totals(conn, only=task_id, since="", clock=clock).get(task_id)
    except (DatabaseNotFoundError, sqlite3.OperationalError):
        total = None
    if total is None:
        total = {"agents": [], "known": False, "partial": False, "answers": 0}
        total.update(dict.fromkeys(_COUNTS))
    total.pop("recent", None)
    return total


def report(state_dir: Path, *, days: int = 7, clock: Clock = utc_now) -> dict[str, Any]:
    """Totals per agent, model and day, per task, and the agents that are not measured."""
    days = max(1, min(int(days), _KEEP.days))
    since = (clock() - timedelta(days=days - 1)).astimezone(UTC).date().isoformat()
    empty: dict[str, Any] = {
        "enabled": False,
        "enabled_antigravity": False,
        "days": days,
        "rows": [],
        "tasks": [],
        "not_measured": [],
        "not_measured_reasons": {},
    }
    try:
        with read_connection(state_dir) as conn:
            enabled = settings_repo.get_setting(conn, SETTING) == "true"
            antigravity = settings_repo.get_setting(conn, ANTIGRAVITY_SETTING) == "true"
            rows = repo.totals(conn, since)
            runtimes = repo.bound_runtimes(conn)
            measured = repo.measured_agents(conn)
            agents = [str(a["agent_id"]) for a in agents_repo.list_agents(conn)]
            names = repo.task_names(conn)
            per_task = _task_totals(conn, only=None, since=since, clock=clock)
    except (DatabaseNotFoundError, sqlite3.OperationalError):
        return empty
    for row in rows:
        if row["client"] == _ANTIGRAVITY:
            row["cache_write"] = None  # the app does not say
    missing = sorted(a for a in agents if a not in measured)
    return {
        "enabled": enabled,
        "enabled_antigravity": antigravity,
        "days": days,
        "rows": rows,
        "tasks": [
            {
                "task_id": task_id,
                "title": names[task_id][0],
                "state": names[task_id][1],
                **{key: value for key, value in total.items() if key != "recent"},
            }
            for task_id, total in sorted(per_task.items())
            if total["recent"] and task_id in names
        ],
        "not_measured": missing,
        "not_measured_reasons": {
            a: _reason(runtimes.get(a, set()), claude=enabled, antigravity=antigravity)
            for a in missing
        },
    }
