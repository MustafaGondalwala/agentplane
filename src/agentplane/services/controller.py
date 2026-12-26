"""Master controller service: deterministic 10-20s health table, nudges, and quarantine.

Ported from the origin ``controller.py`` (provenance in ``docs/migration.md``) with PRD M14
checks: listener up/down, declared status vs observed activity (ADR-0004), inbox age,
overdue ETAs, deduplicated nudges/escalations, and never alerting an agent about itself.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from agentplane.domain.pulls import is_stale
from agentplane.domain.talk import HUMAN
from agentplane.services import bus, monitor
from agentplane.services.clock import Clock, parse_iso, utc_now
from agentplane.services.ports import BackgroundJobs, ListenerHealth
from agentplane.services.roles import (
    is_moderator,
    master_address,
    qa_agent,
    registered_master,
)
from agentplane.services.workflow import pending_reviews
from agentplane.storage.db import database_file, read_connection, write_connection
from agentplane.storage.repositories import agents as agents_repo
from agentplane.storage.repositories import controller as repo
from agentplane.storage.repositories import settings as settings_repo

__all__ = [
    "RateLimitedError",
    "acquire_lease",
    "alert_agent",
    "current_lease",
    "escalate_agent",
    "format_status",
    "nudge_agent",
    "quarantine_agent",
    "reconcile",
    "record_shared_name",
    "release_agent",
    "status",
]

_NUDGE_MINUTES = 10
_CONTROLLER = "controller"
# Two chats found on one name, one setting per pair.
_SHARED = "agents.shared_name."
# The time the Agents page shows; ``session_binding.recent_name_clash`` reads it.
_NAME_CLASH = "agents.name_clash."


def _master(conn: sqlite3.Connection, now: datetime, created_by: str | None = None) -> str:
    """The master to address now; the ``master_address`` alias only when none is registered."""
    return registered_master(conn, created_by=created_by, now=now) or master_address(conn)


def _setting_float(conn: sqlite3.Connection, key: str, default: float) -> float:
    raw = settings_repo.get_setting(conn, key)
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _item(
    item_id: str,
    kind: str,
    owner: str | None,
    item_status: str,
    health: str,
    *,
    eta_at: str | None = None,
    priority: int = 2,
    blocked_by: str | None = None,
    next_step: str,
    next_actor: str,
    auto_action: str | None = None,
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "item_id": item_id,
        "kind": kind,
        "owner": owner,
        "status": item_status,
        "health": health,
        "eta_at": eta_at,
        "priority": priority,
        "blocked_by": blocked_by,
        "next_step": next_step,
        "next_actor": next_actor,
        "auto_action": auto_action,
        "details": details or {},
    }


def current_lease(state_dir: Path | str) -> dict[str, Any] | None:
    """Return the active controller lease if present."""
    sdir = Path(state_dir)
    if not database_file(sdir).exists():
        return None
    with read_connection(sdir) as conn:
        return repo.current_lease(conn)


def acquire_lease(
    state_dir: Path | str,
    owner: str,
    *,
    ttl_sec: int = 600,
    force: bool = False,
    clock: Clock | None = None,
) -> dict[str, Any]:
    """Acquire or renew the singleton controller lease."""
    sdir = Path(state_dir)
    now_dt = (clock or utc_now)()
    now_iso = now_dt.isoformat()
    exp_iso = (now_dt + timedelta(seconds=max(1, int(ttl_sec)))).isoformat()
    with write_connection(sdir) as conn:
        existing = repo.current_lease(conn)
        if existing and not force and existing["owner"] != owner:
            exp_dt = parse_iso(existing["expires_at"])
            if exp_dt is not None and exp_dt > now_dt:
                raise PermissionError(
                    f"controller lease held by {existing['owner']} until {existing['expires_at']}"
                )
        return repo.acquire_lease(conn, owner=owner, now_iso=now_iso, expires_at=exp_iso)


def _json_list(raw: Any) -> list[str]:
    if isinstance(raw, list):
        return [str(item) for item in raw]
    if not isinstance(raw, str) or not raw:
        return []
    try:
        parsed = json.loads(raw)
    except ValueError:
        return []
    if isinstance(parsed, list):
        return [str(item) for item in parsed]
    return []


def _file_owned(path: str, owned: Sequence[str]) -> bool:
    norm = path.replace("\\", "/").strip()
    while norm.startswith("./"):
        norm = norm[2:]
    norm = norm.lstrip("/")
    for raw in owned:
        prefix = str(raw).replace("\\", "/").strip()
        while prefix.startswith("./"):
            prefix = prefix[2:]
        prefix = prefix.strip("/")
        if prefix and (norm == prefix or norm.startswith(prefix + "/")):
            return True
    return False


def _within_own_worktree(repo: Path, agent_id: str, reported: str) -> bool:
    expected = (repo / ".worktrees" / agent_id).resolve()
    raw = Path(reported)
    candidate = raw if raw.is_absolute() else (repo / raw)
    resolved = candidate.resolve()
    if resolved == expected:
        return True
    try:
        resolved.relative_to(expected)
    except ValueError:
        return False
    return True


def _collect_policy_items(
    conn: sqlite3.Connection,
    *,
    project_id: str | None,
    repo_root: Path,
    master: str,
) -> list[dict[str, Any]]:
    """K11 worktree, K14 project binding, K15 draft-until-QA, and owned_paths.

    K15 reads the linked pull requests and owned_paths reads submit-work events.
    A submission is judged against its own task's paths; finished tasks are not.
    K11 and K14 read agent metadata, which no agentplane client writes: they fire
    only for a client that reports ``worktree`` or ``bound_project`` at register.
    """
    items: list[dict[str, Any]] = []
    board = (project_id or settings_repo.get_setting(conn, "project_id") or "").strip()
    early: dict[str, list[dict[str, Any]]] = {}
    for pull in repo.ready_pulls_of_open_tasks(conn):
        if pull["qa_verdict"] != "PASS" or is_stale(pull):
            early.setdefault(str(pull["assignee"]), []).append(pull)
    submissions: dict[str, list[dict[str, Any]]] = {}
    for submission in repo.submissions_of_open_tasks(conn):
        submissions.setdefault(submission["agent_id"], []).append(submission)
    tasks_by_agent: dict[str, list[dict[str, Any]]] = {}
    for task in repo.open_tasks_for_reconcile(conn):
        assignee = task.get("assignee")
        if assignee:
            tasks_by_agent.setdefault(str(assignee), []).append(task)

    done = agents_repo.finished_ids(conn)
    for agent in agents_repo.list_agents(conn):
        aid = str(agent["agent_id"])
        if aid == master or aid in done:
            continue
        raw_meta = agent.get("metadata")
        meta: dict[str, Any] = raw_meta if isinstance(raw_meta, dict) else {}
        declared = str(agent.get("status") or "idle")
        assigned = tasks_by_agent.get(aid, [])

        reported_wt = meta.get("worktree")
        if (
            isinstance(reported_wt, str)
            and reported_wt.strip()
            and not _within_own_worktree(repo_root, aid, reported_wt.strip())
        ):
            items.append(
                _item(
                    f"agent:{aid}:k11",
                    "agent",
                    aid,
                    declared,
                    "wrong_worktree",
                    priority=1,
                    next_step=f"{aid} must work in .worktrees/{aid} (K11)",
                    next_actor=aid,
                    auto_action="nudge",
                    details={"worktree": reported_wt.strip(), "rule": "K11"},
                )
            )

        bound = meta.get("bound_project")
        if isinstance(bound, str) and bound.strip() and board and bound.strip() != board:
            items.append(
                _item(
                    f"agent:{aid}:k14",
                    "agent",
                    aid,
                    declared,
                    "wrong_project",
                    priority=1,
                    next_step=f"{aid} is bound to {bound.strip()}, not {board} (K14)",
                    next_actor=aid,
                    auto_action="nudge",
                    details={"bound_project": bound.strip(), "project_id": board, "rule": "K14"},
                )
            )

        if aid in early:
            numbers = [int(pull["number"]) for pull in early[aid]]
            named = ", ".join(f"#{number}" for number in numbers)
            items.append(
                _item(
                    f"agent:{aid}:k15",
                    "agent",
                    aid,
                    declared,
                    "pr_not_draft",
                    priority=1,
                    next_step=f"{aid}: {named} ready without a QA PASS on its head (K15)",
                    next_actor=aid,
                    auto_action="nudge",
                    details={
                        "prs": numbers,
                        "tasks": sorted({str(pull["task_id"]) for pull in early[aid]}),
                        "rule": "K15",
                        # A new head or verdict is a new wait: the reminders start again.
                        "cycle": ",".join(
                            f"{pull['task_id']}#{pull['number']}@{pull['head_sha']}:"
                            f"{pull['qa_verdict'] or ''}"
                            for pull in early[aid]
                        ),
                    },
                )
            )

        task_owned: list[str] = []
        for task in assigned:
            task_owned.extend(_json_list(task.get("owned_paths_json")))
        agent_owned = _json_list(agent.get("owned_paths"))
        # Register metadata names no task, so it is judged against all open tasks.
        meta_files = meta.get("changed_files")
        checks = (
            [([str(path) for path in meta_files], task_owned)]
            if isinstance(meta_files, list)
            else []
        )
        checks.extend(
            (sent["changed_files"], _json_list(sent["owned_paths_json"]))
            for sent in submissions.get(aid, [])
        )
        outside: list[str] = []
        for files, owned in checks:
            constraints = [group for group in (owned, agent_owned) if group]
            outside.extend(
                path
                for path in files
                if path not in outside and any(not _file_owned(path, g) for g in constraints)
            )
        if outside:
            items.append(
                _item(
                    f"agent:{aid}:owned_paths",
                    "agent",
                    aid,
                    declared,
                    "unowned_paths",
                    priority=1,
                    next_step=f"{aid} edited paths outside its owned_paths",
                    next_actor=aid,
                    auto_action="nudge",
                    details={"paths": outside, "rule": "owned_paths"},
                )
            )
    return items


def _review_waits(
    conn: sqlite3.Connection,
    *,
    now: datetime,
    mon_by_id: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """Tasks in review, and who must record the verdict each one still lacks.

    Mirrors ``next_step._review_lines``: QA by the code reviewer waits for the review.
    Only an agent that ``may_review`` is ever nudged; a verdict nobody may record is
    for the human, who is never nudged. After the wait, a down listener is raised to
    the human instead, because a nudge to a deaf agent wakes nobody.
    """
    wait_min = _setting_float(conn, "controller_review_wait_min", 5.0)
    items: list[dict[str, Any]] = []
    for task in repo.open_tasks_for_reconcile(conn):
        if task["state"] != "in_review":
            continue
        task_id = str(task["task_id"])
        wait = repo.review_wait_since(conn, task_id)
        since = parse_iso(wait[0]) if wait else None
        waited = since is None or (now - since).total_seconds() / 60.0 >= wait_min
        master = _master(conn, now, str(task.get("created_by") or ""))
        for kind, verb, who in pending_reviews(conn, task, master):
            details: dict[str, Any] = {"task_id": task_id, "review_kind": kind, "verb": verb}
            if wait is not None and since is not None:
                # A new submit or verdict starts a new cycle: counts and alerts start over.
                details["waiting_since"] = since.isoformat()
                details["cycle"] = wait[1]
            if who is None:
                items.append(
                    _item(
                        f"{task_id}:{kind}",
                        "task",
                        task.get("assignee"),
                        "in_review",
                        "waiting_human",
                        priority=1,
                        next_step=f"no agent may record {verb} for {task_id}; the human does",
                        next_actor="human",
                        details=details,
                    )
                )
                continue
            listener = str(mon_by_id.get(who, {}).get("listener") or "up")
            action = None
            if waited:
                action = "nudge" if listener == "up" else "alert_human"
            details["listener"] = listener
            details["from_controller"] = True
            items.append(
                _item(
                    f"{task_id}:{kind}",
                    "task",
                    task.get("assignee"),
                    "in_review",
                    "waiting_review" if listener == "up" else "reviewer_deaf",
                    priority=1,
                    next_step=f"{who} must record {verb} for {task_id}",
                    next_actor=who,
                    auto_action=action,
                    details=details,
                )
            )
    return items


def _collect_items(
    conn: sqlite3.Connection,
    *,
    now: datetime,
    mon_status: dict[str, Any],
    project_id: str | None = None,
    repo_root: Path | None = None,
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    master = _master(conn, now)
    qa = qa_agent(conn)
    mon_by_id = {str(a["agent_id"]): a for a in mon_status.get("agents", [])}
    active_eta = repo.active_eta_agents(conn, now_iso=now.isoformat())

    # 1. Agent health & ADR-0004 mismatch checks (never alert an agent about itself)
    for aid, ag in sorted(mon_by_id.items()):
        if aid == master:
            continue
        declared = str(ag.get("declared_status") or "idle")
        observed = str(ag.get("observed_activity") or "offline")
        listener = str(ag.get("listener") or "down")
        inbox_cnt = int(ag.get("inbox") or 0)
        alerts = list(ag.get("alerts") or [])

        status_now = str(ag.get("agent_status") or "not reachable")
        away = status_now in ("not reachable", "gone")
        if "deaf" in alerts or (away and inbox_cnt > 0):
            items.append(
                _item(
                    f"agent:{aid}:deaf",
                    "agent",
                    aid,
                    declared,
                    "deaf" if "deaf" in alerts else "quiet",
                    priority=1,
                    next_step=f"restart listener for {aid} ({inbox_cnt} inbox item(s))",
                    next_actor=master,
                    auto_action="nudge" if "deaf" in alerts else None,
                    details={"listener": listener, "inbox": inbox_cnt, "alerts": alerts},
                )
            )
        elif declared == "busy" and status_now != "working" and aid not in active_eta:
            items.append(
                _item(
                    f"agent:{aid}:mismatch",
                    "agent",
                    aid,
                    declared,
                    "mismatch",
                    priority=2,
                    next_step=f"declared busy but observed {observed}; verify progress",
                    next_actor=aid,
                    auto_action="nudge",
                    details={"declared": declared, "observed": observed},
                )
            )

    # 2. Overdue threads
    for th in repo.open_threads_for_reconcile(conn):
        tid = str(th["thread_id"])
        th_status = str(th["status"])
        eta_at = th.get("eta_at")
        eta_dt = parse_iso(eta_at)
        if th_status == "escalated":
            items.append(
                _item(
                    tid,
                    "thread",
                    th.get("to_agent"),
                    th_status,
                    "escalated",
                    priority=1,
                    next_step="master extend or close escalated thread",
                    next_actor=master,
                )
            )
        elif eta_dt is not None and eta_dt <= now and th.get("eta_by"):
            target = str(th["eta_by"])
            items.append(
                _item(
                    tid,
                    "thread",
                    target,
                    th_status,
                    "overdue_eta",
                    eta_at=eta_at,
                    priority=1,
                    next_step=f"{target} missed ETA on {tid}",
                    next_actor=target,
                    auto_action="nudge" if target != master else None,
                )
            )

    # 3. Open tickets
    for tk in repo.open_tickets_for_reconcile(conn):
        tk_id = str(tk["ticket_id"])
        tk_state = str(tk["state"])
        owner = tk.get("owner")
        eta_dt = parse_iso(tk.get("eta_at"))
        if tk_state in ("assigned", "fixing") and eta_dt is not None and eta_dt <= now and owner:
            items.append(
                _item(
                    tk_id,
                    "ticket",
                    str(owner),
                    tk_state,
                    "overdue_eta",
                    eta_at=tk.get("eta_at"),
                    priority=1,
                    next_step=f"{owner} update ETA or mark fixed on {tk_id}",
                    next_actor=str(owner),
                    auto_action="nudge" if owner != master else None,
                )
            )
        elif tk_state == "fixed":
            next_actor = qa or master
            items.append(
                _item(
                    tk_id,
                    "ticket",
                    owner,
                    tk_state,
                    "waiting_qa",
                    priority=2,
                    next_step=f"verify fix on {tk_id}",
                    next_actor=next_actor,
                )
            )

    # 4. Pending HITL gates
    for g in repo.open_gates_for_reconcile(conn):
        gid = str(g["gate_id"])
        items.append(
            _item(
                gid,
                "gate",
                g.get("requested_by"),
                "pending",
                "waiting_human",
                priority=1,
                next_step=f"human decide {g['gate_type']} ({gid})",
                next_actor="human",
            )
        )

    items.extend(_review_waits(conn, now=now, mon_by_id=mon_by_id))

    if repo_root is not None:
        items.extend(
            _collect_policy_items(conn, project_id=project_id, repo_root=repo_root, master=master)
        )
    return items


def _nudge_key(it: dict[str, Any], target: str) -> str:
    cycle = (it.get("details") or {}).get("cycle")
    return f"{it['item_id']}:{target}" + (f"#{cycle}" if cycle is not None else "")


def _dispatch_nudges(
    conn: sqlite3.Connection,
    items: list[dict[str, Any]],
    *,
    now: datetime,
    actor: str,
) -> list[dict[str, Any]]:
    master = _master(conn, now)
    cooldown_min = _setting_float(conn, "controller_nudge_cooldown_min", 15.0)
    max_nudges = int(_setting_float(conn, "controller_max_nudges", 2.0))
    now_iso = now.isoformat()
    dispatched: list[dict[str, Any]] = []

    for it in items:
        action = it.get("auto_action")
        if action not in ("nudge", "alert_human"):
            continue
        details = it.get("details") or {}
        from_controller = bool(details.get("from_controller"))
        target = str(it.get("next_actor") or "")
        if not target or target == HUMAN or (target == actor and not from_controller):
            continue
        sender = _CONTROLLER if target == actor else actor
        if action == "alert_human":
            _alert_human(
                conn, it, sender=sender, now=now, cooldown_min=cooldown_min, max_alerts=max_nudges
            )
            continue
        nudge_key = _nudge_key(it, target)
        if details.get("cycle") is not None:
            repo.clear_nudge(conn, _nudge_key(it, HUMAN))  # the listener is up again
        prev = repo.get_nudge(conn, nudge_key)
        if prev is not None:
            wait = cooldown_min
            if details.get("rule") == "K15":
                # This reminder backs off, then stops: the escalation below is the last word.
                sent = int(prev["count"])
                if sent >= max(1, max_nudges):
                    continue
                wait = cooldown_min * 2 ** (sent - 1)
            last_dt = parse_iso(prev["last_nudged_at"])
            if last_dt is not None and (now - last_dt).total_seconds() / 60.0 < wait:
                continue

        rec = repo.record_nudge(
            conn,
            nudge_key=nudge_key,
            item_id=str(it["item_id"]),
            target_agent=target,
            now_iso=now_iso,
        )
        bus.publish(
            conn,
            channel="alert",
            from_agent=sender,
            to_agent=target,
            kind="controller.nudge",
            summary=f"Controller nudge ({it['health']}): {it['next_step']}",
            now=now_iso,
            task_id=details.get("task_id"),
            payload={"item_id": it["item_id"], "health": it["health"], "count": rec["count"]},
        )
        dispatched.append({"item_id": it["item_id"], "target": target, "count": rec["count"]})

        if int(rec["count"]) >= max_nudges and not int(rec["candidate_emitted"]):
            repo.mark_candidate_emitted(conn, nudge_key)
            # A master cannot escalate to itself: its repeated nudges go to the human.
            dest = HUMAN if is_moderator(conn, target) else master
            bus.publish(
                conn,
                channel="alert",
                from_agent=_CONTROLLER if dest == sender else sender,
                to_agent=dest,
                kind="controller.escalated",
                summary=f"{target} repeated nudge ({rec['count']}x) on {it['item_id']}",
                now=now_iso,
                payload={"item_id": it["item_id"], "target": target, "count": rec["count"]},
            )
    return dispatched


def _alert_human(
    conn: sqlite3.Connection,
    it: dict[str, Any],
    *,
    sender: str,
    now: datetime,
    cooldown_min: float,
    max_alerts: int,
) -> None:
    """Tell the human the agent who must act has no listener: at most ``max_alerts`` times.

    The count restarts when the listener comes back or the work is submitted again.
    """
    target = str(it["next_actor"])
    key = _nudge_key(it, HUMAN)
    prev = repo.get_nudge(conn, key)
    if prev is not None:
        if int(prev["count"]) >= max_alerts:
            return
        last = parse_iso(prev["last_nudged_at"])
        if last is not None and (now - last).total_seconds() / 60.0 < cooldown_min:
            return
    repo.record_nudge(
        conn, nudge_key=key, item_id=str(it["item_id"]), target_agent=HUMAN, now_iso=now.isoformat()
    )
    bus.publish(
        conn,
        channel="alert",
        from_agent=sender if sender != HUMAN else _CONTROLLER,
        to_agent=HUMAN,
        kind="alert.raised",
        summary=f"{target} has no listener and must act: {it['next_step']}",
        now=now.isoformat(),
        task_id=it["details"].get("task_id"),
        payload={"agent_id": target, "item_id": it["item_id"], "note": it["next_step"]},
    )


def record_shared_name(
    conn: sqlite3.Connection, agent_id: str, chats: Sequence[str], *, now: str
) -> None:
    """Keep that two chats use ``agent_id``. The next sweep tells the human, once per pair."""
    key = f"{_SHARED}{agent_id}/{'/'.join(sorted(chats))}"
    settings_repo.set_setting(conn, key, now, now=now)
    settings_repo.set_setting(conn, _NAME_CLASH + agent_id, now, now=now)


def _alert_shared_names(conn: sqlite3.Connection, *, now: str) -> None:
    """Tell the human of each pair of chats found on one name, and never again."""
    for key in settings_repo.all_settings(conn):
        if not key.startswith(_SHARED) or repo.get_nudge(conn, key) is not None:
            continue
        agent_id = key.removeprefix(_SHARED).split("/", 1)[0]
        note = "close one of them, or have it join with another name"
        repo.record_nudge(conn, nudge_key=key, item_id=key, target_agent=HUMAN, now_iso=now)
        bus.publish(
            conn,
            channel="alert",
            from_agent=_CONTROLLER,
            to_agent=HUMAN,
            kind="alert.raised",
            summary=f"two chats use the name {agent_id}, only the last to join is woken: {note}",
            now=now,
            payload={"agent_id": agent_id, "note": note},
        )


def reconcile(
    state_dir: Path | str,
    *,
    clock: Clock | None = None,
    listener_health: ListenerHealth | None = None,
    background_jobs: BackgroundJobs | None = None,
    apply: bool = False,
    actor: str | None = None,
    project_id: str | None = None,
    repo_path: Path | str | None = None,
) -> dict[str, Any]:
    """Build the controller health plan and optionally dispatch deduplicated nudges."""
    sdir = Path(state_dir)
    now = (clock or utc_now)()
    now_iso = now.isoformat()
    if not database_file(sdir).exists():
        return {"items": [], "dispatched": [], "generated_at": now_iso}

    repo_root = Path(repo_path) if repo_path is not None else sdir.parent
    mon_status = monitor.status(
        state_dir=sdir,
        clock=lambda: now,
        listener_health=listener_health,
        background_jobs=background_jobs,
    )
    with write_connection(sdir) as conn:
        items = _collect_items(
            conn, now=now, mon_status=mon_status, project_id=project_id, repo_root=repo_root
        )
        repo.replace_plan(conn, items, now_iso=now_iso)
        dispatched = (
            _dispatch_nudges(conn, items, now=now, actor=actor or _master(conn, now))
            if apply
            else []
        )
        if apply:
            _alert_shared_names(conn, now=now_iso)
    return {"items": items, "dispatched": dispatched, "generated_at": now_iso}


def quarantine_agent(
    state_dir: Path | str,
    agent_id: str,
    *,
    reason: str,
    actor: str | None = None,
    clock: Clock | None = None,
) -> dict[str, Any]:
    """Quarantine a dead/misbehaving agent and release its active leases and tickets."""
    sdir = Path(state_dir)
    now_iso = (clock or utc_now)().isoformat()
    with write_connection(sdir) as conn:
        master = master_address(conn)
        caller = actor or master
        if not is_moderator(conn, caller):
            raise PermissionError("only a moderator or human can quarantine an agent")
        if agents_repo.get_agent(conn, agent_id) is None:
            raise KeyError(f"unknown agent: {agent_id}")
        task_ids, ticket_ids = repo.quarantine_agent_rows(conn, agent_id, now_iso=now_iso)
        bus.publish(
            conn,
            channel="alert",
            from_agent=caller,
            to_agent=master,
            kind="agent.quarantined",
            summary=f"Quarantined {agent_id}: {reason}",
            now=now_iso,
            payload={
                "agent_id": agent_id,
                "reason": reason,
                "tasks": task_ids,
                "tickets": ticket_ids,
            },
        )
    return {"agent_id": agent_id, "status": "quarantined", "tasks": task_ids, "tickets": ticket_ids}


class RateLimitedError(ValueError):
    """A nudge was sent to this agent too recently."""


def nudge_agent(
    state_dir: Path | str, agent_id: str, *, actor: str = HUMAN, clock: Clock | None = None
) -> dict[str, Any]:
    """Wake ``agent_id`` with one reminder, at most once per ten minutes."""
    now = (clock or utc_now)()
    key = f"manual:{agent_id}"
    with write_connection(Path(state_dir)) as conn:
        _require_moderator_and_agent(conn, actor, agent_id, "nudge")
        previous = repo.get_nudge(conn, key)
        allowed_at = _next_nudge(previous)
        if allowed_at is not None and now < allowed_at:
            raise RateLimitedError(
                f"{agent_id} was nudged less than {_NUDGE_MINUTES} min ago; "
                f"try after {allowed_at.isoformat()}"
            )
        repo.record_nudge(
            conn, nudge_key=key, item_id=key, target_agent=agent_id, now_iso=now.isoformat()
        )
        bus.publish(
            conn,
            channel="alert",
            from_agent=actor,
            to_agent=agent_id,
            kind="controller.nudge",
            summary=f"Nudge from {actor}: check your inbox",
            now=now.isoformat(),
            payload={"agent_id": agent_id},
        )
    return {"agent_id": agent_id, "action": "nudge", "at": now.isoformat()}


def alert_agent(
    state_dir: Path | str,
    agent_id: str,
    *,
    actor: str = HUMAN,
    note: str = "",
    clock: Clock | None = None,
) -> dict[str, Any]:
    """Raise an alert about ``agent_id`` to the human."""
    now_iso = (clock or utc_now)().isoformat()
    with write_connection(Path(state_dir)) as conn:
        _require_moderator_and_agent(conn, actor, agent_id, "raise an alert about")
        bus.publish(
            conn,
            channel="alert",
            from_agent=actor,
            to_agent=HUMAN,
            kind="alert.raised",
            summary=f"Alert on {agent_id}" + (f": {note}" if note else ""),
            now=now_iso,
            payload={"agent_id": agent_id, "note": note},
        )
    return {"agent_id": agent_id, "action": "alert", "at": now_iso}


def escalate_agent(
    state_dir: Path | str,
    agent_id: str,
    *,
    to: str,
    note: str,
    actor: str = HUMAN,
    clock: Clock | None = None,
) -> dict[str, Any]:
    """Send ``agent_id``'s problem to the master or the human, with the reason."""
    if to not in ("master", HUMAN):
        raise ValueError("escalate to 'master' or 'human'")
    if not note:
        raise ValueError("a note is required to escalate")
    now_iso = (clock or utc_now)().isoformat()
    with write_connection(Path(state_dir)) as conn:
        _require_moderator_and_agent(conn, actor, agent_id, "escalate")
        target = master_address(conn) if to == "master" else HUMAN
        bus.publish(
            conn,
            channel="alert",
            from_agent=actor,
            to_agent=target,
            kind="escalation.sent",
            summary=f"Escalated {agent_id}: {note}",
            now=now_iso,
            payload={"agent_id": agent_id, "note": note},
        )
    return {"agent_id": agent_id, "action": "escalate", "to": target, "at": now_iso}


def release_agent(
    state_dir: Path | str, agent_id: str, *, actor: str = HUMAN, clock: Clock | None = None
) -> dict[str, Any]:
    """Lift a quarantine. Tasks and tickets taken away stay unassigned.

    ``actor`` is the human or a registered moderator that is neither the
    quarantined agent nor quarantined itself.
    """
    now_iso = (clock or utc_now)().isoformat()
    with write_connection(Path(state_dir)) as conn:
        _require_moderator_and_agent(conn, actor, agent_id, "release")
        if actor != HUMAN:
            releaser = agents_repo.get_agent(conn, actor)
            if releaser is None or actor == agent_id or releaser["status"] == "quarantined":
                raise PermissionError(
                    "a quarantine is lifted by the human or another registered moderator"
                )
        if not repo.release_agent_row(conn, agent_id, now_iso=now_iso):
            raise ValueError(f"{agent_id} is not quarantined")
        bus.publish(
            conn,
            channel="alert",
            from_agent=actor,
            to_agent=agent_id,
            kind="quarantine.released",
            summary=f"Quarantine lifted for {agent_id}",
            now=now_iso,
            payload={"agent_id": agent_id},
        )
    return {"agent_id": agent_id, "action": "release", "at": now_iso}


def _require_moderator_and_agent(
    conn: sqlite3.Connection, actor: str, agent_id: str, verb: str
) -> None:
    if not is_moderator(conn, actor):
        raise PermissionError(f"only a moderator or human can {verb} an agent")
    if agents_repo.get_agent(conn, agent_id) is None:
        raise KeyError(f"unknown agent: {agent_id}")


def _next_nudge(previous: dict[str, Any] | None) -> datetime | None:
    if previous is None:
        return None
    last = parse_iso(previous["last_nudged_at"])
    return None if last is None else last + timedelta(minutes=_NUDGE_MINUTES)


def _action_fields(conn: sqlite3.Connection, row: dict[str, Any]) -> dict[str, Any]:
    """Add what the action buttons need: quarantine state and the last manual nudge."""
    agent_id = str(row["agent_id"])
    agent = agents_repo.get_agent(conn, agent_id) or {}
    previous = repo.get_nudge(conn, f"manual:{agent_id}")
    allowed_at = _next_nudge(previous)
    nudge = None
    if previous is not None:
        nudge = {
            "last_sent_at": previous["last_nudged_at"],
            "next_allowed_at": None if allowed_at is None else allowed_at.isoformat(),
        }
    return {**row, "quarantined": agent.get("status") == "quarantined", "nudge": nudge}


def status(
    state_dir: Path | str,
    *,
    clock: Clock | None = None,
    listener_health: ListenerHealth | None = None,
    background_jobs: BackgroundJobs | None = None,
) -> dict[str, Any]:
    """Return the current controller plan, lease, and monitor summary."""
    sdir = Path(state_dir)
    now_iso = (clock or utc_now)().isoformat()
    if not database_file(sdir).exists():
        return {"items": [], "lease": None, "agents": [], "generated_at": now_iso}
    mon = monitor.status(
        state_dir=sdir,
        clock=clock,
        listener_health=listener_health,
        background_jobs=background_jobs,
    )
    with read_connection(sdir) as conn:
        items = repo.list_plan(conn)
        lease = repo.current_lease(conn)
        agent_rows = [_action_fields(conn, row) for row in mon["agents"]]
    return {
        "items": items,
        "lease": lease,
        "agents": agent_rows,
        "alerts": mon["alerts"],
        "generated_at": now_iso,
    }


def format_status(st: dict[str, Any]) -> str:
    """Format the controller health table for CLI and master sync banners."""
    items = st.get("items") or []
    lines = [f"[CONTROLLER · {len(items)} item(s) · {len(st.get('agents') or [])} agent(s)]"]
    for it in items:
        lines.append(
            f"  P{it.get('priority', 2)} [{it['health']}] {it['item_id']} "
            f"({it['kind']}) -> {it['next_actor']}: {it['next_step']}"
        )
    return "\n".join(lines)
