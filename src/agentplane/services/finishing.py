"""A master or the human says that an agent's work is done: finish, reopen, remove.

The folder and the handovers are read first, without a lock: git may take a while. Then one
write transaction reads the agent again, repeats every check on the board and writes. The
limits themselves are ``domain.agents.finish_refusal``.
"""

from __future__ import annotations

import logging
import os
import sqlite3
import subprocess
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from agentplane.domain.agents import (
    FINISHED,
    FinishFacts,
    finish_refusal,
    finished_record,
    is_old,
)
from agentplane.domain.monitor import personal_items
from agentplane.domain.talk import HUMAN
from agentplane.services import bus, checkpoints, monitor, scope, tickets
from agentplane.services.clock import Clock, clip, iso, parse_iso, utc_now
from agentplane.services.git_coordination import read_folder
from agentplane.services.ports import ListenerHealth
from agentplane.services.roles import HumanVia, is_moderator, registered_master
from agentplane.storage.db import read_connection, write_connection
from agentplane.storage.repositories import agents as agents_repo
from agentplane.storage.repositories import events as events_repo
from agentplane.storage.repositories import monitor as monitor_repo
from agentplane.storage.repositories import settings as settings_repo
from agentplane.storage.repositories import talk as talk_repo

__all__ = ["finish", "remove_finished", "reopen"]

_log = logging.getLogger(__name__)
_GIT_TIMEOUT_S = 30
_WAITING = ("open", "escalated")
# What a question that had expired gets when it is passed on: as ``thread extend``.
_EXTRA_ROUNDS = 20
_EXTRA_TIME = timedelta(minutes=30)
_NOT_CHECKED = "no folder of its own found, unsaved files were not checked"


def finish(
    state_dir: Path,
    agent_id: str,
    *,
    actor: str,
    human_via: HumanVia | None,
    listener_health: ListenerHealth,
    clock: Clock | None = None,
) -> dict[str, Any]:
    """Mark ``agent_id`` finished, or raise with the reason and change nothing."""
    clk = clock or utc_now
    repo_root = state_dir.absolute().parent
    by_human = human_via is not None
    by = HUMAN if by_human else actor
    with read_connection(state_dir) as conn:
        _require_master(conn, actor, human_via)
        before = _signs_of_life(conn, agent_id)
        agent = _known(conn, agent_id)
        folders = _folders(conn, repo_root, agent)
        leftovers = _leftover_owners(conn, agent_id, folders)
    unsaved, checked = _unsaved(folders, clk, leftovers)
    newest = checkpoints.list_checkpoints(repo_root, agent=agent_id, limit=1)
    now = clk()
    with write_connection(state_dir) as conn:
        _require_master(conn, actor, human_via)
        agent = _known(conn, agent_id)
        if _signs_of_life(conn, agent_id) != before:
            raise ValueError(
                f"cannot finish {agent_id}: it ran a command while being checked; "
                "nothing changed, run it again"
            )
        held = _held(conn, agent_id)
        if agent["status"] == FINISHED and finished_record(agent) and not held:
            raise ValueError(f"{agent_id} is already finished")
        given = agents_repo.last_given_by_master(conn, agent_id)
        handover = newest[0] if newest and _covers(newest[0].at, given) else None
        status = monitor.current_status(conn, agent, listener_health=listener_health, now=now)
        reason = finish_refusal(
            FinishFacts(
                agent_id=agent_id,
                actor=by,
                by_human=by_human,
                is_master=agent["tier"] == "master",
                quarantined=agent["status"] == "quarantined",
                named_in=_named_in(conn, agent_id),
                waits_for_human=_waits_for_human(conn, agent),
                from_a_master=given is not None,
                unsaved=unsaved,
                open_work=held,
                busy=status == "working",
                owes_handover=status == "waiting" and handover is None,
            )
        )
        if reason:
            raise ValueError(f"cannot finish {agent_id}: {reason}")
        passed, closed = _move_messages(conn, agent_id, by=by, now=now)
        record = {"at": iso(now), "by": by, "handover": handover.path if handover else None}
        agents_repo.set_finished(conn, agent_id, record)
        bus.publish(
            conn,
            channel="system",
            from_agent=by,
            to_agent="all",
            kind="agent.finished",
            summary=f"{by} finished {agent_id}"
            + ("" if handover else " without a handover")
            + (f"; passed on: {', '.join(passed)}" if passed else ""),
            payload={"agent_id": agent_id, **record, "passed": passed, "closed": closed},
            now=iso(now),
        )
    undo = "" if by_human else f"--as {actor} "
    return {
        "agent_id": agent_id,
        "finished_by": by,
        "handover": record["handover"] or "finished without a handover",
        "checked": ", ".join(checked) or _NOT_CHECKED,
        "passed_on": passed,
        "closed": closed,
        "undo": f"agentplane {undo}agent reopen --id {agent_id}",
    }


def reopen(
    state_dir: Path,
    agent_id: str,
    *,
    actor: str,
    human_via: HumanVia | None,
    clock: Clock | None = None,
) -> dict[str, Any]:
    """Undo ``finish``. Messages that were passed on or closed stay as they are."""
    now = iso((clock or utc_now)())
    by = HUMAN if human_via else actor
    with write_connection(state_dir) as conn:
        _require_master(conn, actor, human_via)
        _known(conn, agent_id)
        if not agents_repo.clear_finished(conn, agent_id):
            raise ValueError(f"{agent_id} is not finished")
        bus.publish(
            conn,
            channel="system",
            from_agent=by,
            to_agent=agent_id,
            kind="agent.reopened",
            summary=f"{by} reopened {agent_id}",
            payload={"agent_id": agent_id},
            now=now,
        )
    return {"agent_id": agent_id, "reopened_by": by}


def remove_finished(state_dir: Path, *, clock: Clock | None = None) -> list[str]:
    """Remove the agents finished 7 days ago or more, never a master. History stays.

    Each is checked again inside the transaction that removes it: still finished, with no
    open work and named in no setting.
    """
    now = (clock or utc_now)()
    with read_connection(state_dir) as conn:
        if not agents_repo.finished_ids(conn):
            return []
    with write_connection(state_dir) as conn:
        removed: list[str] = []
        kept: list[dict[str, Any]] = []
        for agent_id in sorted(agents_repo.finished_ids(conn)):
            agent = _known(conn, agent_id)
            record = finished_record(agent)
            if record is None or agent["tier"] == "master" or _named_in(conn, agent_id):
                continue
            if not is_old(parse_iso(str(record.get("at") or "")), now) or _held(conn, agent_id):
                continue
            removed.append(agent_id)
            kept.append({"agent_id": agent_id, "role": agent["role"], "finished": dict(record)})
            agents_repo.delete_agent(conn, agent_id, now=iso(now))
        if removed:
            bus.publish(
                conn,
                channel="system",
                from_agent="agentplane",
                to_agent="all",
                kind="agent.removed",
                summary=f"agentplane removed {len(removed)} finished agent(s): "
                f"{', '.join(removed)}",
                payload={"agents": kept, "by": "agentplane"},
                now=iso(now),
            )
    return removed


def _require_master(conn: sqlite3.Connection, actor: str, human_via: HumanVia | None) -> None:
    if human_via is None and (actor in ("", HUMAN) or not is_moderator(conn, actor)):
        raise PermissionError(
            "only a master or the human can finish or reopen an agent: pass --as <master-id>, "
            "or run it as the human at an interactive terminal"
        )


def _known(conn: sqlite3.Connection, agent_id: str) -> dict[str, Any]:
    agent = agents_repo.get_agent(conn, agent_id)
    if agent is None:
        raise KeyError(f"unknown agent: {agent_id}")
    return agent


def _signs_of_life(conn: sqlite3.Connection, agent_id: str) -> tuple[Any, Any]:
    agent = agents_repo.get_agent(conn, agent_id) or {}
    presence = monitor_repo.get_presence(conn, agent_id) or {}
    return agent.get("last_seen"), presence.get("last_event_at")


def _covers(written: str, given: str | None) -> bool:
    """True when a handover written at ``written`` is not older than the last given work."""
    at, since = parse_iso(written), parse_iso(given)
    if at is None:
        return False
    # A handover keeps whole seconds.
    return since is None or at >= since.replace(microsecond=0)


def _named_in(conn: sqlite3.Connection, agent_id: str) -> str:
    keys = ("qa_agent", "master_address")
    return next(
        (key for key in keys if settings_repo.get_setting(conn, key).strip() == agent_id), ""
    )


def _threads(conn: sqlite3.Connection, agent_id: str) -> list[dict[str, Any]]:
    return talk_repo.list_threads(conn, agent_id=agent_id, status=None, kind=None, limit=10_000)


def _waits_for_human(conn: sqlite3.Connection, agent: dict[str, Any]) -> tuple[str, ...]:
    agent_id = str(agent["agent_id"])
    waiting = [
        str(thread["thread_id"])
        for thread in _threads(conn, agent_id)
        if thread["from_agent"] == agent_id
        and thread["to_agent"] == HUMAN
        and thread["status"] in _WAITING
    ]
    if agent["role"] == "master" and agent["tier"] != "master":
        waiting.append("permission to be master")
    return tuple(waiting)


def _held(conn: sqlite3.Connection, agent_id: str) -> tuple[str, ...]:
    """Unfinished tasks, reviews, tests and tickets. Messages are passed on, not counted."""
    threads = {str(thread["thread_id"]) for thread in _threads(conn, agent_id)}
    held = [i for i in agents_repo.open_work(conn).get(agent_id, []) if i not in threads]
    held += [str(item["id"]) for item in personal_items(tickets.inbox_items(conn, agent_id))]
    return tuple(dict.fromkeys(held))


def _move_messages(
    conn: sqlite3.Connection, agent_id: str, *, by: str, now: datetime
) -> tuple[list[str], list[str]]:
    """Pass what was asked of the agent to a master and close what it asked.

    A question of the human passes too and stays the human's; only what a master asked is
    closed. Returns ``(passed, closed)``. What the agent asked of the human refused the
    finish before this.
    """
    passed: list[str] = []
    closed: list[str] = []
    for thread in _threads(conn, agent_id):
        thread_id, asker = str(thread["thread_id"]), str(thread["from_agent"])
        receiver, state = str(thread["to_agent"]), str(thread["status"])
        asked_of_it = receiver == agent_id and state in _WAITING
        asked_by_it = asker == agent_id and receiver != HUMAN and state != "closed"
        # ``is_moderator`` is true for the human too, whose question must not be lost.
        if asked_of_it and (asker == HUMAN or not is_moderator(conn, asker)):
            taker = _taker(conn, agent_id, by)
            talk_repo.set_receiver(conn, thread_id, taker)
            talk_repo.clear_eta(conn, thread_id)
            _give_time(conn, thread, now)
            passed.append(thread_id)
            bus.publish(
                conn,
                channel=thread["kind"],
                from_agent=asker,
                to_agent=taker,
                kind=f"{thread['kind']}.new",
                summary=f"[{thread_id}] passed to you, {agent_id} is finished: "
                f"{clip(thread['subject'])}",
                payload={"thread_id": thread_id},
                now=iso(now),
            )
        elif asked_of_it or asked_by_it:
            decision = thread["decision"] or f"{agent_id} is finished"
            talk_repo.close_thread(conn, thread_id, decision=decision, now=iso(now))
            closed.append(thread_id)
            other = receiver if asker == agent_id else asker
            if other != by:
                bus.publish(
                    conn,
                    channel="chat",
                    from_agent=by,
                    to_agent=other,
                    kind=f"{thread['kind']}.closed",
                    summary=f"[{thread_id}] closed: {agent_id} is finished",
                    payload={"thread_id": thread_id, "decision": decision},
                    now=iso(now),
                )
    return sorted(passed), sorted(closed)


def _give_time(conn: sqlite3.Connection, thread: dict[str, Any], now: datetime) -> None:
    """Make a passed question that had expired one its new receiver can answer at once."""
    deadline = parse_iso(thread["deadline_at"])
    late = deadline is not None and deadline <= now
    if thread["status"] != "escalated" and not late:
        return
    talk_repo.reopen_thread(
        conn,
        str(thread["thread_id"]),
        max_rounds=max(int(thread["max_rounds"]), int(thread["rounds"]) + _EXTRA_ROUNDS),
        deadline_at=iso(now + _EXTRA_TIME) if late else thread["deadline_at"],
        now=iso(now),
    )


def _taker(conn: sqlite3.Connection, agent_id: str, by: str) -> str:
    """The master that takes over its unanswered messages."""
    if by != HUMAN:
        return by
    masters = [
        str(row["agent_id"])
        for row in agents_repo.list_agents(conn)
        if row["tier"] == "master" and row["agent_id"] != agent_id
    ]
    if not masters:
        raise ValueError(
            f"cannot finish {agent_id}: messages wait for it and no master can take them"
        )
    preferred = registered_master(conn)
    return preferred if preferred in masters else masters[0]


def _folders(conn: sqlite3.Connection, repo_root: Path, agent: dict[str, Any]) -> list[Path]:
    """The folders whose unsaved files are this agent's.

    Its own one, and every work tree named ``<id>-...``, unless another registered agent
    has a longer name that matches the folder.
    """
    agent_id = str(agent["agent_id"])
    longer = [
        str(row["agent_id"])
        for row in agents_repo.list_agents(conn)
        if len(str(row["agent_id"])) > len(agent_id)
    ]
    own = _own_folder(conn, repo_root, agent)
    seen = {repo_root.resolve(), *([own.resolve()] if own else [])}
    named = sorted(
        tree
        for tree in scope.worktrees(repo_root)
        if tree.name.startswith(f"{agent_id}-")
        and tree not in seen
        and not any(tree.name == o or tree.name.startswith(f"{o}-") for o in longer)
        and not _gone(tree)
    )
    return [own, *named] if own else named


def _leftover_owners(
    conn: sqlite3.Connection, agent_id: str, folders: list[Path]
) -> dict[Path, str]:
    """Folders named after an agent that is no longer registered, mapped to that id."""
    registered = {str(row["agent_id"]) for row in agents_repo.list_agents(conn)}
    gone = sorted(
        (other for other in _seen_ids(conn) if other not in registered and other != agent_id),
        key=len,
        reverse=True,
    )
    found: dict[Path, str] = {}
    for folder in folders:
        owner = next(
            (
                other
                for other in gone
                if folder.name == other or folder.name.startswith(f"{other}-")
            ),
            "",
        )
        if owner:
            found[folder] = owner
    return found


def _seen_ids(conn: sqlite3.Connection) -> set[str]:
    """Agent ids that history still names, including ones no longer registered."""
    seen: set[str] = set()
    seq = 0
    while True:
        batch = events_repo.list_after_seq(conn, from_seq=seq, limit=500)
        if not batch:
            break
        for event in batch:
            seen.add(str(event.get("from_agent") or ""))
            seen.add(str(event.get("to_agent") or ""))
            payload = event.get("payload") or {}
            for item in payload.get("agents") or []:
                if isinstance(item, dict) and item.get("agent_id"):
                    seen.add(str(item["agent_id"]))
        seq = int(batch[-1]["seq"])
        if len(batch) < 500:
            break
    for thread in talk_repo.list_threads(conn, agent_id=None, status=None, kind=None, limit=10_000):
        seen.add(str(thread["from_agent"]))
        seen.add(str(thread["to_agent"]))
    seen.discard("")
    return seen


def _gone(folder: Path) -> bool:
    """True for a work tree git still lists whose folder was deleted."""
    try:
        folder.stat()
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return False


def _own_folder(conn: sqlite3.Connection, repo_root: Path, agent: dict[str, Any]) -> Path | None:
    """The folder whose unsaved files are this agent's, or None when it has none of its own."""
    agent_id = str(agent["agent_id"])
    own = scope.agent_folder(repo_root, agent_id, agent)
    if own is not None:
        return own
    mine = repo_root / ".worktrees" / agent_id
    if mine.is_dir() and not os.access(mine, os.R_OK | os.X_OK):
        return mine
    told = events_repo.latest_payload(conn, kind="git.work_at_risk", from_agent=agent_id)
    path = Path(str(told["folder"])) if told and told.get("folder") else None
    if path is None or not path.is_dir() or path.resolve() == repo_root.resolve():
        return None
    return path


def _unsaved(
    folders: list[Path], clock: Clock, leftovers: dict[Path, str] | None = None
) -> tuple[str, list[str]]:
    """What may exist nowhere else, as ``<folder>: <what>``, and the folders that were read."""
    found: list[str] = []
    checked: list[str] = []
    leftover = leftovers or {}
    for folder in folders:
        facts = read_folder(folder, clock=clock)
        if facts is None:
            continue
        checked.append(str(folder))
        what = _left_in(folder, facts)
        if what:
            owner = leftover.get(folder)
            if owner:
                found.append(
                    f"{folder}: leftover folder of {owner}, no longer registered; "
                    f"save or remove it ({what})"
                )
            else:
                found.append(f"{folder}: {what}")
    return "; ".join(found), checked


def _left_in(folder: Path, facts: dict[str, Any]) -> str:
    """What of ``folder`` may exist nowhere else, else empty."""
    if facts["unknown"]:
        return f"unknown, {facts['unknown']}"
    if _skips_a_folder(folder):
        return "unknown, a folder inside cannot be read"
    counts = (
        (len(facts["changed"]), "changed"),
        (len(facts["new"]), "new"),
        (facts["unpushed"] or 0, "commit(s) only on this machine"),
    )
    return ", ".join(f"{number} {what}" for number, what in counts if number)


def _skips_a_folder(folder: Path) -> bool:
    """True when git cannot open a folder inside, which it only warns about.

    Its files are then in no list, so the folder would read as clean.
    """
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    try:
        # Fixed argv, no shell. Listing untracked files starts no filter or hook.
        proc = subprocess.run(  # noqa: S603
            [
                *("git", "-C", str(folder), "-c", "core.fsmonitor=false"),
                *("ls-files", "--others", "--exclude-standard", "-z"),
            ],
            check=False,
            capture_output=True,
            timeout=_GIT_TIMEOUT_S,
            env={**env, "LC_ALL": "C"},
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        _log.warning("cannot list the files of %s: %s", folder, exc)
        return True
    return proc.returncode != 0 or b"could not open directory" in proc.stderr
