"""Listener pidfile adapter (``ListenerHealth``) and ``agentplane listen`` (cli.md §5)."""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import subprocess
import tempfile
import time
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NamedTuple

from agentplane.domain.agents import finished_record
from agentplane.services import bus, delivery, talk, tickets
from agentplane.services.clock import Clock, iso, parse_iso, utc_now
from agentplane.services.controller import record_shared_name
from agentplane.services.roles import is_moderator, welcome_back
from agentplane.storage.db import database_file, read_connection, write_connection
from agentplane.storage.migrations import NewerDatabaseError, OlderDatabaseError
from agentplane.storage.repo_paths import require_inside
from agentplane.storage.repositories import agents as agents_repo
from agentplane.storage.repositories import events as events_repo
from agentplane.storage.repositories import sessions as sessions_repo
from agentplane.storage.repositories import workflow as workflow_repo

__all__ = [
    "DEFAULT_TIMEOUT_S",
    "FileListenerHealth",
    "Told",
    "WakeSet",
    "hook_wait",
    "listener_pid_path",
    "read_told",
    "run_listener",
    "told_path",
    "wake_set",
    "write_told",
]

log = logging.getLogger(__name__)

DEFAULT_TIMEOUT_S = 7200.0
# The processes that take over a child whose parent has exited.
_ADOPTERS = frozenset({"launchd", "systemd", "init"})
_ORPHAN_GRACE_S = 5.0
# The inbox actions an agent still owes, so they end a wait.
_OWED_ACTIONS = ("reply", "moderate", "fix", "decide", "verify")
# The hook wait: messages that arrive this close together make one notice.
_SETTLE_S = 2.0
_NAMED = 3


def listener_pid_path(state_dir: Path, agent_id: str) -> Path:
    """Return the pidfile path for ``agent_id`` under ``state_dir``."""
    return state_dir / "listeners" / f"{agent_id}.pid"


def told_path(state_dir: Path, agent_id: str) -> Path:
    """Return the path of what a waiting chat was already told, beside the pidfile."""
    return state_dir / "listeners" / f"{agent_id}.told"


class Told(NamedTuple):
    """What one chat was told: the highest event named, and how often each open item was."""

    seq: int
    items: dict[str, int]


def read_told(state_dir: Path, agent_id: str, chat_id: str) -> Told:
    """What ``chat_id`` was told. A missing, broken or other chat's record is nothing told."""
    try:
        path = require_inside(state_dir, told_path(state_dir, agent_id))
        record = json.loads(path.read_text(encoding="utf-8"))
        if record["chat"] == chat_id:
            items = {str(key): int(count) for key, count in record["items"].items()}
            return Told(int(record["seq"]), items)
    except (OSError, ValueError, OverflowError, KeyError, TypeError, AttributeError):
        log.debug("no told record for %s", agent_id, exc_info=True)
    return Told(0, {})


def write_told(state_dir: Path, agent_id: str, chat_id: str, told: Told) -> None:
    """Save what ``chat_id`` was told, written whole and then swapped in."""
    path = require_inside(state_dir, told_path(state_dir, agent_id))
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=f"{path.name}.", suffix=".tmp", dir=path.parent)
    draft = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump({"chat": chat_id, "seq": told.seq, "items": told.items}, fh)
        draft.replace(path)
    finally:
        draft.unlink(missing_ok=True)


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _starters() -> tuple[list[int], bool]:
    """``(processes above this one, whether whatever started it is already gone)``.

    The list is nearest first, up to but not including pid 1. A chat often starts
    ``listen`` through a shell that outlives it, so the direct parent alone does not
    say whether the chat is still there. A starter that exited before this ran is
    not in the list; then the parent is the system process that adopted this one.
    Without ``ps`` only the direct parent is known.
    """
    table: dict[int, tuple[int, str]] = {}
    try:
        out = subprocess.run(
            ["ps", "-A", "-o", "pid=,ppid=,comm="],  # noqa: S607
            check=True,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=10,
        ).stdout
        for row in out.splitlines():
            pid_text, ppid_text, command = [*row.split(None, 2), ""][:3]
            table[int(pid_text)] = (int(ppid_text), command.strip().rsplit("/", 1)[-1])
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        log.warning("could not list processes, watching the parent only: %s", exc)
    parent = table.get(os.getpid(), (os.getppid(), ""))[0]
    adopted = table.get(parent, (0, ""))[1] in _ADOPTERS if table else parent <= 1
    chain: list[int] = []
    pid = parent
    while pid > 1 and pid not in chain:
        chain.append(pid)
        pid = table.get(pid, (0, ""))[0]
    return chain, adopted


class FileListenerHealth:
    """Implements ``services.ports.ListenerHealth`` from listener pidfiles."""

    def __init__(self, state_dir: Path | str) -> None:
        self._state_dir = Path(state_dir)

    def state(self, agent_id: str) -> Mapping[str, Any]:
        pidfile = listener_pid_path(self._state_dir, agent_id)
        if not pidfile.is_file():
            return {"health": "down", "down_since": None}
        try:
            raw = pidfile.read_text(encoding="utf-8").strip()
            pid = int(raw.splitlines()[0]) if raw else 0
            mtime = datetime.fromtimestamp(pidfile.stat().st_mtime, tz=UTC).isoformat()
        except (OSError, ValueError):
            return {"health": "down", "down_since": None}
        if _pid_alive(pid):
            return {"health": "up", "down_since": None}
        return {"health": "down", "down_since": mtime}


def run_listener(
    state_dir: Path,
    agent_id: str,
    *,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    poll_s: float = 1.0,
    clock: Clock | None = None,
    session_id: str = "",
) -> tuple[int, str]:
    """Block until a wake event for ``agent_id``, timeout, supersession, or a lost chat.

    Returns ``(exit_code, message)`` where exit codes follow ``docs/design/cli.md`` §5:
    0 = wake arrived, 2 = timeout or a process that started this one is gone,
    3 = superseded.

    ``session_id`` is the chat that listens. It is kept on the pidfile's second line, so
    that a listener superseded by another chat can say so.
    """
    pidfile = require_inside(state_dir, listener_pid_path(state_dir, agent_id))
    pidfile.parent.mkdir(parents=True, exist_ok=True)
    my_pid = os.getpid()
    pidfile.write_text(f"{my_pid}\n{session_id}\n", encoding="utf-8")
    _come_back(state_dir, agent_id, clock or utc_now)

    try:
        return _wait_for_wake(
            state_dir, agent_id, pidfile, timeout_s, poll_s, clock or utc_now, session_id
        )
    finally:
        _stamp_exit(pidfile, my_pid)


def _stamp_exit(pidfile: Path, pid: int) -> None:
    """Set the pidfile mtime to the exit time, so ``down_since`` is not the start time."""
    try:
        if int(pidfile.read_text(encoding="utf-8").split()[0]) == pid:
            os.utime(pidfile)
    except (OSError, ValueError, IndexError) as exc:
        log.debug("could not stamp listener exit on %s: %s", pidfile, exc)


def _poll_wake_events(
    conn: Any,
    agent_id: str,
    *,
    now: str,
    aliases: list[str],
    local_seen_seq: int,
) -> tuple[list[dict[str, Any]], int]:
    """Scan unread events past ``local_seen_seq`` without moving the sync cursor."""
    scan_from = max(events_repo.get_cursor(conn, agent_id), local_seen_seq)
    wake_events: list[dict[str, Any]] = []
    batch_limit = 200
    while True:
        delta = bus.poll(
            conn,
            agent_id,
            now=now,
            since_seq=scan_from,
            limit=batch_limit,
            advance_cursor=False,
            aliases=aliases,
        )
        rows = delta["events"]
        if not rows:
            break
        moderators = {
            str(ev["from_agent"])
            for ev in rows
            if ev.get("to_agent") == "all"
            and isinstance(ev.get("payload"), Mapping)
            and ev["payload"].get("wake") is True
            and is_moderator(conn, str(ev.get("from_agent") or ""))
        }
        for ev in rows:
            if bus.is_wake_event(ev, moderator_senders=moderators) or _is_assigned_task_block(
                conn, ev, agent_id, aliases
            ):
                wake_events.append(ev)
        scan_from = max(scan_from, max(int(ev["seq"]) for ev in rows))
        local_seen_seq = max(local_seen_seq, scan_from)
        if len(rows) < batch_limit:
            break
    return wake_events, local_seen_seq


def _is_assigned_task_block(
    conn: Any,
    ev: Mapping[str, Any],
    agent_id: str,
    aliases: list[str],
) -> bool:
    """Wake the task's assignee when ``task.blocked`` is broadcast to ``all``."""
    if ev.get("kind") != "task.blocked" or ev.get("to_agent") != "all":
        return False
    task_id = ev.get("task_id")
    if not task_id:
        return False
    task = workflow_repo.get_task(conn, str(task_id))
    if task is None:
        return False
    assignee = str(task.get("assignee") or "")
    return bool(assignee and (assignee == agent_id or assignee in aliases))


class WakeSet(NamedTuple):
    """What would wake an agent now, and how far its events were read."""

    events: list[dict[str, Any]]
    inbox: list[dict[str, Any]]
    seen_seq: int


def wake_set(conn: Any, agent_id: str, *, now: str, seen_seq: int = 0) -> WakeSet:
    """The one rule for what wakes ``agent_id``, for every way of waiting.

    Reads only: the sync cursor does not move and nothing is recorded as shown.
    ``seen_seq`` skips events an earlier call of the same wait already looked at.
    """
    aliases = agents_repo.addresses(conn, agent_id)[1:]
    events, seen_seq = _poll_wake_events(
        conn, agent_id, now=now, aliases=aliases, local_seen_seq=seen_seq
    )
    items = talk.wake_items(conn, agent_id) + tickets.wake_items(conn, agent_id, now)
    owed = [item for item in items if item.get("action") in _OWED_ACTIONS]
    return WakeSet(events, owed, seen_seq)


def _come_back(state_dir: Path, agent_id: str, clk: Clock) -> None:
    """A new listen brings a finished agent back before it waits."""
    if not database_file(state_dir).exists():
        return
    try:
        with read_connection(state_dir) as conn:
            agent = agents_repo.get_agent(conn, agent_id)
        if agent and finished_record(agent):
            with write_connection(state_dir) as conn:
                welcome_back(conn, agent_id, now=iso(clk()))
    except (NewerDatabaseError, OlderDatabaseError) as exc:
        log.debug("%s not brought back, the wait reports the database: %s", agent_id, exc)


def _finished_since(conn: Any, agent_id: str, since: datetime) -> bool:
    record = finished_record(agents_repo.get_agent(conn, agent_id) or {})
    at = parse_iso(str(record.get("at") or "")) if record else None
    return at is not None and at >= since


def _wait_for_wake(
    state_dir: Path,
    agent_id: str,
    pidfile: Path,
    timeout_s: float,
    poll_s: float,
    clk: Clock,
    session_id: str = "",
) -> tuple[int, str]:
    my_pid = os.getpid()
    began = clk()
    deadline = time.monotonic() + max(0.05, float(timeout_s))
    local_seen_seq = 0
    starters, adopted = _starters()
    # A wake that is already waiting is still reported before an orphan gives up.
    orphan_at = time.monotonic() + _ORPHAN_GRACE_S if adopted else None
    while True:
        # Check supersession
        try:
            holder = pidfile.read_text(encoding="utf-8").strip().splitlines()
            if holder:
                current_pid = int(holder[0])
                if current_pid != my_pid:
                    message = f"[LISTEN agent={agent_id}] superseded by pid {current_pid}"
                    if session_id and len(holder) > 1 and holder[1] != session_id:
                        message += (
                            f": another chat now listens as {agent_id}. Two chats on one name: "
                            "tell the human, or join with another name"
                        )
                    return 3, message
        except (OSError, ValueError):
            return 3, f"[LISTEN agent={agent_id}] pidfile removed"

        gone = next((pid for pid in starters if not _pid_alive(pid)), None)
        if gone is not None:
            return 2, (
                f"[LISTEN agent={agent_id}] the chat that started it is gone "
                f"(process {gone} ended); if you are still there, start listen again"
            )

        if database_file(state_dir).exists():
            try:
                with read_connection(state_dir) as conn:
                    if _finished_since(conn, agent_id, began):
                        return 3, (
                            f"[LISTEN agent={agent_id}] you are finished: stop here and "
                            "start no listener"
                        )
                    wake_events, inbox, local_seen_seq = wake_set(
                        conn, agent_id, now=iso(clk()), seen_seq=local_seen_seq
                    )
            except (NewerDatabaseError, OlderDatabaseError) as exc:
                return 1, f"[LISTEN agent={agent_id}] {exc}"
            if wake_events or inbox:
                lines = [
                    f"[WAKE agent={agent_id} · {len(wake_events)} new · {len(inbox)} in inbox]"
                ]
                for ev in wake_events[:5]:
                    lines.append(
                        f"  - #{ev['seq']} {ev['kind']} from {ev['from_agent']}: {ev['summary']}"
                    )
                for item in inbox:
                    lines.append(
                        f"  - {item['id']} {item['kind']} {item['action']}: {item['summary']}"
                    )
                with write_connection(state_dir) as conn:
                    tickets.record_shown(conn, agent_id, inbox)
                return 0, "\n".join(lines)

        if orphan_at is not None and time.monotonic() >= orphan_at:
            return 2, (
                f"[LISTEN agent={agent_id}] whatever started it had already exited; "
                "if you are still there, start listen again as a background task"
            )
        if time.monotonic() >= deadline:
            return 2, f"[LISTEN agent={agent_id}] timeout after {int(timeout_s)}s"
        time.sleep(min(poll_s, max(0.01, deadline - time.monotonic())))


def hook_wait(
    state_dir: Path,
    payload: Mapping[str, Any],
    *,
    timeout_s: float | None = None,
    poll_s: float = 1.0,
    settle_s: float = _SETTLE_S,
    clock: Clock | None = None,
) -> str:
    """Wait as a Claude Code hook and return the notice that should wake the chat.

    ``payload`` is what the app gives the hook. An empty string is every other ending: the
    chat is no agent's, another chat joined the name after it, its own ``listen`` runs, a
    newer wait or a listener took the pidfile, the chat is gone, the board cannot be read,
    or ``timeout_s`` passed. Without ``timeout_s`` it has no limit.
    """
    chat = str(payload.get("session_id") or "").strip()
    # Cursor reads the same hook file and would hold its turn open.
    if "cursor_version" in payload or not chat or not database_file(state_dir).exists():
        return ""
    try:
        with read_connection(state_dir) as conn:
            agent_id = sessions_repo.resolve_session(conn, chat)
            owner = delivery.owning_chat(conn, agent_id) if agent_id else ""
        if not agent_id:
            return ""
        clk = clock or utc_now
        if owner != chat:
            _give_way(state_dir, agent_id, chat, owner, clk)
            return ""
        pidfile = require_inside(state_dir, listener_pid_path(state_dir, agent_id))
        if _listens_itself(pidfile, chat):
            return ""
        pidfile.parent.mkdir(parents=True, exist_ok=True)
        my_pid = os.getpid()
        pidfile.write_text(f"{my_pid}\n{chat}\nhook\n", encoding="utf-8")
        try:
            return _wait_as_hook(
                state_dir,
                agent_id,
                chat,
                str(payload.get("hook_event_name") or ""),
                pidfile,
                timeout_s=timeout_s,
                poll_s=poll_s,
                settle_s=settle_s,
                clk=clk,
            )
        finally:
            _stamp_exit(pidfile, my_pid)
    except (NewerDatabaseError, OlderDatabaseError, sqlite3.Error, OSError) as exc:
        log.debug("hook wait of chat %s ended: %s", chat, exc)
        return ""


def _wait_as_hook(
    state_dir: Path,
    agent_id: str,
    chat: str,
    event: str,
    pidfile: Path,
    *,
    timeout_s: float | None,
    poll_s: float,
    settle_s: float,
    clk: Clock,
) -> str:
    my_pid = os.getpid()
    deadline = None if timeout_s is None else time.monotonic() + timeout_s
    starters, adopted = _starters()
    if adopted:
        return ""
    # A chat that starts or is reopened hears everything unread again.
    told = Told(0, {}) if event == "SessionStart" else read_told(state_dir, agent_id, chat)
    seen_seq = told.seq
    due: float | None = None
    # The mark of what was named, as this wait found it.
    began_at: int | None = None
    # The latest event about each open item, read again only when the board has moved.
    about: dict[str, int] = {}
    about_at: tuple[int, int] | None = None
    while all(_pid_alive(pid) for pid in starters):
        if not database_file(state_dir).exists():
            break
        with read_connection(state_dir) as conn:
            if finished_record(agents_repo.get_agent(conn, agent_id) or {}):
                break
            owner = delivery.owning_chat(conn, agent_id)
            found = wake_set(conn, agent_id, now=iso(clk()), seen_seq=seen_seq)
            mark = delivery.named_up_to(conn, agent_id, chat=chat)
        # Asked first: the new owner's wait may have taken the pidfile already.
        if owner != chat:
            _give_way(state_dir, agent_id, chat, owner, clk)
            break
        if not _holds(pidfile, my_pid):
            break
        owed = {f"{item['kind']}:{item['id']}:{item['action']}": item for item in found.inbox}
        # A closed item is forgotten, so that it is named again if it comes back.
        kept = {key: count for key, count in told.items.items() if key in owed}
        if kept != told.items:
            told = Told(told.seq, kept)
            write_told(state_dir, agent_id, chat, told)
        if began_at is None:
            began_at = mark
        # Left out: what the note after a tool call has named. A reopened chat hears
        # again what was named before it.
        after = began_at if event == "SessionStart" else 0
        new = [ev for ev in found.events if not delivery.was_named(ev, after=after, upto=mark)]
        counts = dict(told.items)
        fresh = [key for key in owed if key not in counts]
        # Named after a tool call since this wait began.
        inside: list[str] = []
        if fresh:
            if about_at != (mark, found.seen_seq):
                with read_connection(state_dir) as conn:
                    about = delivery.latest_about(conn, agent_id, told.seq)
                about_at = (mark, found.seen_seq)
            for key in list(fresh):
                at = about.get(str(owed[key]["id"]), 0)
                if began_at < at <= mark:
                    # Named inside a turn that is still going: nothing to add yet.
                    fresh.remove(key)
                    inside.append(key)
                elif 0 < at <= began_at and event != "SessionStart":
                    fresh.remove(key)
                    counts[key] = 1
        # One reminder for what is still open when a turn has ended, then quiet.
        again = [key for key in owed if event == "Stop" and counts.get(key) == 1]
        if not (new or fresh or again):
            seen_seq, due = found.seen_seq, None
        elif due is None:
            due = time.monotonic() + settle_s
        elif time.monotonic() >= due:
            named = [*fresh, *again]
            # What was named inside the turn is told once: the record saved here moves
            # past its event, so a later wait could not tell that from never told.
            told_now = {*named, *inside}
            counts = {
                key: counts.get(key, 0) + (key in told_now)
                for key in owed
                if key in counts or key in told_now
            }
            highest = max([told.seq, *(int(ev["seq"]) for ev in new)])
            # Saved first: a notice that cannot be recorded would wake the chat for ever.
            write_told(state_dir, agent_id, chat, Told(highest, counts))
            if new:
                _share_mark(state_dir, agent_id, chat, highest, clk)
            return _hook_notice(agent_id, new, [owed[key] for key in named])
        if deadline is not None and time.monotonic() >= deadline:
            break
        time.sleep(poll_s)
    return ""


def _share_mark(state_dir: Path, agent_id: str, chat: str, seq: int, clk: Clock) -> None:
    """Tell the note after a tool call what the wait named."""
    try:
        with write_connection(state_dir) as conn:
            delivery.mark_named(conn, agent_id, seq, chat=chat, now=iso(clk()))
    except sqlite3.Error as exc:
        # The notice is still sent: the worst is that the one after a tool call repeats it.
        log.debug("could not mark what %s was told: %s", agent_id, exc)


def _give_way(state_dir: Path, agent_id: str, chat: str, owner: str, clk: Clock) -> None:
    """Record that ``chat`` may not wait, because ``owner`` joined the name after it."""
    with write_connection(state_dir) as conn:
        # A chat that has since taken another name is no second chat on this one.
        if owner and sessions_repo.resolve_session(conn, chat) == agent_id:
            record_shared_name(conn, agent_id, (chat, owner), now=iso(clk()))


def _listens_itself(pidfile: Path, chat: str) -> bool:
    """Whether ``chat``'s own ``listen`` is alive. It stays in charge."""
    try:
        lines = pidfile.read_text(encoding="utf-8").splitlines()
        pid = int(lines[0])
    except (OSError, ValueError, IndexError):
        return False
    # A hook wait's pidfile has a third line, so it never matches.
    return lines[1:] == [chat] and _pid_alive(pid)


def _holds(pidfile: Path, pid: int) -> bool:
    """Whether the pidfile still names ``pid``: a newer wait or a listener writes its own."""
    try:
        return int(pidfile.read_text(encoding="utf-8").split()[0]) == pid
    except (OSError, ValueError, IndexError):
        return False


def _hook_notice(agent_id: str, events: list[dict[str, Any]], owed: list[dict[str, Any]]) -> str:
    """The note that wakes a chat: kinds and senders only, never what was written."""
    parts = []
    if events:
        named = "; ".join(f"{ev['kind']} from {ev['from_agent']}" for ev in events[:_NAMED])
        parts.append(f"{len(events)} new ({named})")
    if owed:
        named = "; ".join(f"{item['kind']} {item['action']}" for item in owed[:_NAMED])
        parts.append(f"{len(owed)} to do ({named})")
    return f"agentplane: {', '.join(parts)}. Run: agentplane --as {agent_id} sync --advance"
