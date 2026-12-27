"""The Home page's project overview (docs/ux/data-contract.md section 3.1).

Read only. Each project is read on its own: a project with no database gets nulls, and a
project whose database cannot be read is reported as unreadable, with the step that makes it
readable again. Neither blanks the page.
"""

from __future__ import annotations

import logging
import shlex
import sqlite3
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from agentplane.domain import master_gate as master_gate_rules
from agentplane.domain.pulls import ci_is_required, gate2_blockers
from agentplane.domain.tickets import TERMINAL_STATES
from agentplane.services import git_coordination, master_gate, monitor, work_size
from agentplane.services.clock import Clock, iso, utc_now
from agentplane.services.ports import ListenerHealth
from agentplane.storage.db import database_file, read_connection
from agentplane.storage.index_db import index_database_file
from agentplane.storage.migrations import NewerDatabaseError, OlderDatabaseError
from agentplane.storage.repositories import agents as agents_repo
from agentplane.storage.repositories import events as events_repo
from agentplane.storage.repositories import pulls as pulls_repo
from agentplane.storage.repositories import settings as settings_repo
from agentplane.storage.repositories import talk as talk_repo
from agentplane.storage.repositories import tickets as ticket_repo
from agentplane.storage.repositories import workflow as workflow_repo

__all__ = ["home_overview", "project_overview"]

_log = logging.getLogger(__name__)
# A task that is done or cancelled is no longer open.
_CLOSED = frozenset({"done", "cancelled"})
# The words the human reads for each gate. The link goes to the task page, where the buttons are.
_GATE_WORDS = {"plan_approval": "Plan to approve", "final_go_ahead": "Final approval"}
_GATE_WHAT = {"plan_approval": "plan", "final_go_ahead": "result"}
# An open task with no change for this long is stuck.
_STUCK_AFTER = timedelta(days=3)
# A master that is there to take a row on; unsaved work is judged by the same rule.
_HERE = ("working", "waiting")
# SQLite result names, by cause: the file may not be opened, or its content is broken.
_BLOCKED = ("SQLITE_CANTOPEN", "SQLITE_PERM", "SQLITE_READONLY", "SQLITE_AUTH")
_DAMAGED = ("SQLITE_CORRUPT", "SQLITE_NOTADB")


def _empty(project_id: str, name: str, *, readable: bool = True) -> dict[str, Any]:
    return {
        "id": project_id,
        "name": name,
        "readable": readable,
        "unreadable_step": "",
        # No database yet means none was given; an unreadable project is unknown.
        "master_permission": "off" if readable else None,
        "open_tasks": None,
        "pending_gates": None,
        "agents_active": None,
        "agents_total": None,
        "agents_hidden": None,
        "listeners_up": None,
        "listeners_total": None,
        "last_activity_at": None,
        "attention": [],
        "not_for_you": [],
        "in_progress": [],
        "stuck": [],
        "not_started": [],
        "has_master": False,
        "tickets_open": None,
        "tickets_deferred": None,
        "threads_open": None,
        "master_did": [],
    }


def _unreadable_step(project_id: str, exc: Exception) -> str:
    """What makes the project readable again; empty when the cause is not known."""
    if isinstance(exc, OlderDatabaseError):
        command = f"agentplane upgrade --project {shlex.quote(project_id)}"
        return f"Run {command} in a terminal and type yes, then reload."
    if isinstance(exc, NewerDatabaseError):
        return "A newer agentplane made its database. Upgrade agentplane, then restart the daemon."
    code = str(getattr(exc, "sqlite_errorname", ""))
    if isinstance(exc, PermissionError) or code.startswith(_BLOCKED):
        return (
            "agentplane may not read its database. Give it access to the .agentplane folder, "
            "then reload."
        )
    if code.startswith(_DAMAGED):
        return "Its database file is damaged. Restore .agentplane/plane.db from a copy."
    return ""


def _unreadable(project_id: str, name: str, exc: Exception) -> dict[str, Any]:
    _log.warning("home: project %s could not be read: %s", project_id, exc)
    step = _unreadable_step(project_id, exc)
    return {**_empty(project_id, name, readable=False), "unreadable_step": step}


def _still_yours(
    state_dir: Path,
    permission: str,
    registered: Sequence[Mapping[str, Any]],
    gates: Sequence[dict[str, Any]],
) -> dict[str, str]:
    """With the permission on, the first reason each waiting gate is still the human's."""
    if permission not in master_gate_rules.ALLOWING:
        return {}
    master = next((str(a["agent_id"]) for a in registered if a["tier"] == "master"), "")
    reasons: dict[str, str] = {}
    for gate in gates:
        try:
            found = master_gate.refusals_for(state_dir, gate, master)
        except (sqlite3.Error, OSError, ValueError, KeyError) as exc:
            _log.warning("home: gate %s could not be checked: %s", gate["gate_id"], exc)
            found = ["It could not be checked."]
        if found:
            reasons[str(gate["gate_id"])] = found[0]
    return reasons


def project_overview(
    project_id: str,
    name: str,
    state_dir: Path,
    *,
    listener_health: ListenerHealth | None,
    background_jobs: Any,
    clock: Clock | None = None,
) -> dict[str, Any]:
    """Counts, waiting rows and tasks in progress for one project.

    ``attention`` holds the rows where the human acts and ``not_for_you`` the rest. While
    no master can be reached, what a master would see to moves to ``attention``.

    A project whose database cannot be read is logged and reported as unreadable; it is not
    raised, so the other projects still show on Home.
    """
    try:
        database_file(state_dir).stat()
    except FileNotFoundError:
        return _empty(project_id, name)  # none given yet
    except OSError as exc:  # there may be one: a folder we may not look into is not new
        return _unreadable(project_id, name, exc)
    now = (clock or utc_now)()
    try:
        mon = monitor.status(
            state_dir=state_dir,
            clock=clock,
            listener_health=listener_health,
            background_jobs=background_jobs,
        )
        everyone: list[Mapping[str, Any]] = list(mon.get("agents", []))
        agents = [a for a in everyone if not a.get("hidden")]
        with read_connection(state_dir) as conn:
            tasks = workflow_repo.list_tasks(
                conn, state=None, assignee=None, goal_id=None, limit=10_000
            )
            gates = workflow_repo.pending_gates(conn, gate_type=None)
            permission = settings_repo.get_setting(conn, "master.permission")
            require_ci = ci_is_required(settings_repo.get_setting(conn, "ci.enabled"))
            held = {
                str(g["gate_id"])
                for g in gates
                if g["gate_type"] == "final_go_ahead"
                and gate2_blockers(
                    pulls_repo.list_for_task(conn, str(g["task_id"])),
                    ci_required=require_ci,
                )
            }
            threads = talk_repo.open_threads(conn)
            sizes = {str(g["task_id"]): _size(state_dir, conn, str(g["task_id"])) for g in gates}
            tickets_open = _tickets_open(conn)
            tickets_deferred = _tickets_deferred(conn)
            last_at = _last_event_at(conn)
            registered = agents_repo.list_agents(conn)
            reasons = events_repo.latest_block_reasons(
                conn, [str(t["task_id"]) for t in tasks if t.get("state") == "blocked"]
            )
            expired = talk_repo.list_threads(
                conn, agent_id=None, status="escalated", kind=None, limit=1000
            )
            deaf = (
                {}
                if listener_health is None
                else monitor.deaf_agents(conn, listener_health=listener_health, now=now)
            )
            did = master_gate.master_did(conn, tasks, now=now)
        still_yours = _still_yours(state_dir, permission, registered, gates)
    except (sqlite3.DatabaseError, OSError, NewerDatabaseError, OlderDatabaseError) as exc:
        return _unreadable(project_id, name, exc)

    open_tasks = [t for t in tasks if t.get("state") not in _CLOSED]
    in_progress = [
        {
            "id": str(t["task_id"]),
            "project": project_id,
            "title": str(t.get("title") or t["task_id"]),
            "link": f"/p/{project_id}/tasks/{t['task_id']}",
        }
        for t in open_tasks
        if t.get("state") == "in_progress"
    ]
    titles = {str(t["task_id"]): str(t.get("title") or t["task_id"]) for t in tasks}
    owners = {str(t["task_id"]): str(t.get("assignee") or "") for t in tasks}
    reachable = any(a["tier"] == "master" and a.get("agent_status") in _HERE for a in everyone)
    attention = [
        {
            "id": str(g["gate_id"]),
            "project": project_id,
            "kind": "gate",
            "severity": "warn",
            "title": f"{_gate_words(g)}: {_task_title(titles, g)}",
            "held": False,
            "master_refusal": still_yours.get(str(g["gate_id"])),
            "task_title": _task_title(titles, g),
            "what": _GATE_WHAT.get(str(g["gate_type"]), "decision"),
            "from": owners.get(str(g["task_id"]), ""),
            "size": sizes.get(str(g["task_id"])),
            "since": str(g.get("created_at") or iso(now)),
            "link": f"/p/{project_id}/tasks/{g['task_id']}",
        }
        for g in gates
        if str(g["gate_id"]) not in held
    ]
    # A result that cannot be approved yet gives the human nothing to press.
    held_note = "it cannot be approved yet" + ("" if reachable else " · no master can be reached")
    not_for_you = [
        {
            **_item(
                project_id,
                str(g["gate_id"]),
                "gate",
                f"Result: {_task_title(titles, g)}",
                since=str(g.get("created_at") or iso(now)),
                link=f"/p/{project_id}/tasks/{g['task_id']}",
            ),
            "group": "not_ready",
            "note": held_note,
            "from": owners.get(str(g["task_id"]), ""),
        }
        for g in gates
        if str(g["gate_id"]) in held
    ]
    # A question a chat asked the human waits on the human, not on a gate.
    attention += [
        {
            "id": str(t["thread_id"]),
            "project": project_id,
            "kind": "thread",
            "severity": "warn",
            "title": f"Question for you from {t.get('from_agent')}: {t.get('subject')}",
            "since": str(t.get("created_at") or iso(now)),
            "link": f"/p/{project_id}/talk/{t['thread_id']}",
        }
        for t in threads
        if t.get("to_agent") == "human"
    ]
    hidden = {str(a["agent_id"]) for a in everyone if a.get("hidden")}
    attention += _waiting_masters(project_id, registered, hidden=hidden)
    stuck = _stuck_work(
        project_id,
        open_tasks,
        waiting={str(g["task_id"]) for g in gates},
        reasons=reasons,
        now=now,
    )
    not_started = [
        {
            "id": str(t["task_id"]),
            "project": project_id,
            "title": titles[str(t["task_id"])],
            "link": f"/p/{project_id}/tasks/{t['task_id']}",
        }
        for t in open_tasks
        if t.get("state") == "intake" and not t.get("assignee")
    ]
    for yours, others in (
        _expired_questions(project_id, expired, reachable=reachable),
        _stuck_tasks(
            project_id,
            open_tasks,
            reachable=reachable,
            reasons=reasons,
            in_stuck={row["id"] for row in stuck},
        ),
        _deaf_chats(
            project_id,
            {agent: n for agent, n in deaf.items() if agent not in hidden},
            reachable=reachable,
            since=_stopped_since(deaf, registered, listener_health, now=iso(now)),
        ),
    ):
        attention += yours
        not_for_you += others
    if not reachable:
        # Their rows wait for the human now, so they are not listed a second time.
        blocked = {str(t["task_id"]) for t in open_tasks if t.get("state") == "blocked"}
        stuck = [row for row in stuck if row["id"] not in blocked]
        not_started = []
    attention += _work_at_risk(
        project_id,
        state_dir,
        listener_health=listener_health,
        clock=clock or utc_now,
        now=iso(now),
    )
    return {
        "id": project_id,
        "name": name,
        "readable": True,
        "unreadable_step": "",
        "master_permission": permission,
        "open_tasks": len(open_tasks),
        "pending_gates": len(gates),
        "agents_active": sum(1 for a in agents if a.get("agent_status") == "working"),
        "agents_total": len(agents),
        "agents_hidden": len(everyone) - len(agents),
        "listeners_up": sum(1 for a in agents if a.get("listener") == "up"),
        "listeners_total": len(agents),
        "last_activity_at": last_at,
        "attention": attention,
        "not_for_you": not_for_you,
        "in_progress": in_progress,
        "stuck": stuck,
        "not_started": not_started,
        "has_master": any(a["tier"] == "master" for a in registered),
        "indexed": index_database_file(state_dir).is_file(),
        "tickets_open": tickets_open,
        "tickets_deferred": tickets_deferred,
        "threads_open": len(threads),
        "master_did": [{**item, "project": project_id} for item in did],
    }


def home_overview(
    projects: Iterable[tuple[str, str, Path]],
    *,
    listener_health_for: Any,
    background_jobs: Any,
    clock: Clock | None = None,
) -> dict[str, Any]:
    """Every project's overview, plus the ranked rows and the coordination totals."""
    now = (clock or utc_now)()
    rows: list[dict[str, Any]] = []
    for project_id, name, state_dir in projects:
        rows.append(
            project_overview(
                project_id,
                name,
                state_dir,
                listener_health=listener_health_for(state_dir),
                background_jobs=background_jobs,
                clock=clock,
            )
        )
    attention = sorted(
        (item for row in rows for item in row.pop("attention")), key=lambda item: str(item["since"])
    )
    not_for_you = sorted(
        (item for row in rows for item in row.pop("not_for_you")),
        key=lambda item: str(item["since"]),
    )
    in_progress = [item for row in rows for item in row.pop("in_progress")]
    stuck = sorted(
        (item for row in rows for item in row.pop("stuck")), key=lambda item: str(item["since"])
    )
    not_started = [item for row in rows for item in row.pop("not_started")]
    coordination = {
        "agents_active": sum(int(row["agents_active"] or 0) for row in rows),
        "tickets_open": sum(int(row["tickets_open"] or 0) for row in rows),
        "tickets_deferred": sum(int(row["tickets_deferred"] or 0) for row in rows),
        "threads_open": sum(int(row["threads_open"] or 0) for row in rows),
    }
    return {
        "projects": rows,
        "attention": attention,
        "not_for_you": not_for_you,
        "in_progress": in_progress,
        "stuck": stuck,
        "not_started": not_started,
        "coordination": coordination,
        "as_of": iso(now),
    }


def _size(state_dir: Path, conn: sqlite3.Connection, task_id: str) -> str | None:
    """``Small`` or ``Big`` for a task with a plan; the reason stays on the task page."""
    answer = work_size.of_plan(state_dir, conn, workflow_repo.plans_for_task(conn, task_id))
    return None if answer is None else str(answer["size"]).capitalize()


def _stuck_work(
    project_id: str,
    open_tasks: Iterable[Mapping[str, Any]],
    *,
    waiting: set[str],
    reasons: Mapping[str, str],
    now: datetime,
) -> list[dict[str, Any]]:
    """Open tasks the human is not asked about that have not changed for a while, and why."""
    out = []
    for task in open_tasks:
        task_id, state = str(task["task_id"]), str(task.get("state"))
        owner = str(task.get("assignee") or "")
        since = str(task.get("updated_at") or "")
        if task_id in waiting or (state == "intake" and not owner):
            continue
        if not since or now - datetime.fromisoformat(since) < _STUCK_AFTER:
            continue
        if state == "blocked":
            why = f"Blocked: {reasons.get(task_id) or 'no reason recorded'}"
        elif state == "planning":
            why = f"{owner} has not sent a plan"
        elif state == "in_progress":
            why = f"In work by {owner}"
        elif state == "in_review":
            why = f"Waits for {task.get('reviewer') or 'a reviewer'} to review it"
        else:
            why = f"Waits with {owner or 'nobody'}"
        out.append(
            {
                "id": task_id,
                "project": project_id,
                "title": str(task.get("title") or task_id),
                "why": why,
                "since": since,
                "link": f"/p/{project_id}/tasks/{task_id}",
            }
        )
    return out


def _waiting_masters(
    project_id: str, registered: Iterable[Mapping[str, Any]], *, hidden: set[str]
) -> list[dict[str, Any]]:
    """Agents that joined to lead and still have no rights. Only the human can give them.

    A ``lead`` tier was chosen by someone, so only a plain ``worker`` tier counts.
    """
    return [
        {
            "id": f"permission:{project_id}:{a['agent_id']}",
            "project": project_id,
            "kind": "permission",
            "severity": "warn",
            "agent_id": str(a["agent_id"]),
            "title": f"{a['agent_id']} needs your permission to lead: it cannot assign work yet",
            "since": str(a.get("registered_at") or ""),
            "link": "",
        }
        for a in registered
        if a["role"] == "master"
        and a["tier"] == "worker"
        and a["status"] != "quarantined"
        and str(a["agent_id"]) not in hidden
    ]


def _item(
    project_id: str, item_id: str, kind: str, title: str, *, since: str, link: str
) -> dict[str, Any]:
    return {
        "id": item_id,
        "project": project_id,
        "kind": kind,
        "severity": "warn",
        "title": title,
        "since": since,
        "link": link,
    }


_Rows = tuple[list[dict[str, Any]], list[dict[str, Any]]]
"""The rows the human acts on, and the rows somebody else sees to."""


def _expired_questions(
    project_id: str, threads: Iterable[Mapping[str, Any]], *, reachable: bool
) -> _Rows:
    """Questions that ran out of time or rounds. Between agents, a master answers them."""
    yours: list[dict[str, Any]] = []
    others: list[dict[str, Any]] = []
    for t in threads:
        asker, asked, tid = t["from_agent"], t["to_agent"], str(t["thread_id"])
        between = "human" not in (asker, asked)
        if asker == "human":
            what = f"Your {t['kind']} to {asked} expired. You: extend or close it"
        elif between and reachable:
            noun = "Order" if t["kind"] == "order" else "Question"
            what = f"{noun} from {asker} to {asked} ran out of time"
        elif between:
            what = (
                f"Expired {t['kind']} from {asker} to {asked}, and no master can be reached. "
                "You: answer it"
            )
        else:
            what = f"Expired {t['kind']} from {asker} to {asked}. You: answer it"
        item = _item(
            project_id,
            tid,
            "thread",
            f"{what}: {t['subject']}",
            since=str(t["updated_at"]),
            link=f"/p/{project_id}/talk/{tid}",
        )
        if between and reachable:
            others.append({**item, "group": "agent_question", "note": "the master answers it"})
        else:
            yours.append(item)
    return yours, others


def _stuck_tasks(
    project_id: str,
    open_tasks: Iterable[Mapping[str, Any]],
    *,
    reachable: bool,
    reasons: Mapping[str, str],
    in_stuck: set[str],
) -> _Rows:
    """Blocked tasks and tasks nobody owns.

    With a master there, a blocked task is the master's (and stays under Stuck when it is
    already listed there) and a task nobody owns is under Not started.
    """
    yours: list[dict[str, Any]] = []
    others: list[dict[str, Any]] = []
    for task in open_tasks:
        task_id, title = str(task["task_id"]), str(task.get("title") or task["task_id"])
        blocked = task.get("state") == "blocked"
        # Only a new task waits for an owner; every later state was given one.
        free = task.get("state") == "intake" and not task.get("assignee")
        if not (blocked or free) or (reachable and (free or task_id in in_stuck)):
            continue
        if blocked:
            what = f"Blocked task: {title} ({reasons.get(task_id) or 'no reason recorded'})"
            if not reachable:
                what += ". No master can be reached. You: start a master to unblock it"
        else:
            what = (
                f"Task without an owner: {title}. No master can be reached. "
                "You: start a master to give it to someone"
            )
        item = _item(
            project_id,
            f"task:{project_id}:{task_id}",
            "alert",
            what,
            since=str(task.get("updated_at") or ""),
            link=f"/p/{project_id}/tasks/{task_id}",
        )
        if reachable:
            others.append({**item, "group": "blocked_task", "note": "the master unblocks it"})
        else:
            yours.append(item)
    return yours, others


def _work_at_risk(
    project_id: str,
    state_dir: Path,
    *,
    listener_health: ListenerHealth | None,
    clock: Clock,
    now: str,
) -> list[dict[str, Any]]:
    """Unfinished work a gone chat left that nobody can save."""
    try:
        rows = git_coordination.unsaved(state_dir, listener_health=listener_health, clock=clock)
    except (OSError, ValueError, sqlite3.Error) as exc:
        _log.warning("home: unsaved work of %s could not be read: %s", project_id, exc)
        return []
    return [
        _item(
            project_id,
            f"risk:{project_id}:{row['agent_id']}",
            "alert",
            _risk_sentence(row),
            since=str(row.get("reported_at") or row.get("read_at") or now),
            link=f"/p/{project_id}/agents",
        )
        for row in rows
    ]


def _risk_sentence(row: Mapping[str, Any]) -> str:
    agent = str(row["agent_id"])
    if row.get("unknown"):
        return f"{agent} left work that could not be checked. You: look at what that chat was doing"
    bits: list[str] = []
    changed = int(row.get("changed_count") or 0)
    new = int(row.get("new_count") or 0)
    unpushed = row.get("unpushed")
    if changed:
        bits.append(f"{changed} changed file{'s' if changed != 1 else ''}")
    if new:
        bits.append(f"{new} new file{'s' if new != 1 else ''}")
    if unpushed:
        n = int(unpushed)
        bits.append(f"{n} change{'s' if n != 1 else ''} only on this machine")
    stashed = int(row.get("stashed_count") or 0)
    if stashed:
        aside = f"{stashed} set-aside change{'s' if stashed != 1 else ''} (git stash)"
        if row.get("shared"):
            # A stash in the shared folder may be anyone's: the human decides about it.
            if not bits:
                return (
                    f"The shared project folder holds {aside}, perhaps not from {agent}. "
                    "You: decide what happens to it"
                )
            aside += " that may be anyone's"
        bits.append(aside)
    how = ", ".join(bits) if bits else "unfinished work"
    return f"{agent} left {how}. You: save that work, or name who should"


def _stopped_since(
    deaf: Mapping[str, int],
    registered: Iterable[Mapping[str, Any]],
    listener_health: ListenerHealth | None,
    *,
    now: str,
) -> dict[str, str]:
    """When each of these chats stopped: its listener's end or its last command, the later."""
    last_seen = {str(a["agent_id"]): str(a.get("last_seen") or "") for a in registered}
    found: dict[str, str] = {}
    for agent in deaf:
        ended = None if listener_health is None else listener_health.state(agent).get("down_since")
        moments = [m for m in (str(ended or ""), last_seen.get(agent, "")) if m]
        found[agent] = max(moments, key=datetime.fromisoformat, default=now)
    return found


def _deaf_chats(
    project_id: str, deaf: Mapping[str, int], *, reachable: bool, since: Mapping[str, str]
) -> _Rows:
    """Chats that stopped listening while something waits for them."""
    yours: list[dict[str, Any]] = []
    others: list[dict[str, Any]] = []
    for agent, waiting in sorted(deaf.items()):
        what = f"{agent} stopped listening with {waiting} waiting"
        if not reachable:
            what += (
                f", and no master can be reached. You: run agentplane --as {agent} listen "
                "in that chat, or start a master"
            )
        item = _item(
            project_id,
            f"deaf:{project_id}:{agent}",
            "alert",
            what,
            since=since[agent],
            link=f"/p/{project_id}/listeners",
        )
        if reachable:
            others.append({**item, "group": "stopped_chat", "note": "the master sees to it"})
        else:
            yours.append({**item, "group": "stopped_chat"})
    return yours, others


def _gate_words(gate: Mapping[str, Any]) -> str:
    return _GATE_WORDS.get(str(gate.get("gate_type") or ""), "Decision needed")


def _task_title(titles: Mapping[str, str], gate: Mapping[str, Any]) -> str:
    task_id = str(gate["task_id"])
    return titles.get(task_id, task_id)


def _tickets_open(conn: sqlite3.Connection) -> int:
    """Open tickets: not closed, not parked. A deferred ticket is counted by _tickets_deferred."""
    counts, _concerns = ticket_repo.ticket_counts(conn)
    return sum(
        n for state, n in counts.items() if state not in TERMINAL_STATES and state != "deferred"
    )


def _tickets_deferred(conn: sqlite3.Connection) -> int:
    counts, _concerns = ticket_repo.ticket_counts(conn)
    return int(counts.get("deferred", 0))


def _last_event_at(conn: sqlite3.Connection) -> str | None:
    """The time of the newest event, read through the events repository (no SQL here)."""
    latest = events_repo.latest_seq(conn)
    if latest <= 0:
        return None
    [newest] = events_repo.list_after_seq(conn, from_seq=latest - 1, limit=1)
    return str(newest["ts"])
