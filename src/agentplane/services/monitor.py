"""Activity-monitor service: allow-listed activity log, presence, rollups, and stuck rules.

Ported from the origin ``monitor.py`` (provenance in ``docs/migration.md``). All SQL lives in
``storage/repositories/monitor.py``. Includes the ``tkt_11df7bb9a9`` fix for the ``deaf`` rule
and the ADR-0004 status vocabulary (declared status vs observed activity + ``heavy_job`` flag).
"""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from agentplane.domain.agents import OLD_AFTER
from agentplane.domain.monitor import (
    ALARM_SUMMARY_MINUTES,
    FIELDS,
    FYI_RETENTION_DAYS,
    INBOX_RULES,
    LISTENING_WINDOW_MINUTES,
    RAW_RETENTION_DAYS,
    ROLLUP_RETENTION_DAYS,
    STATE_FOR,
    SUMMARISED_RULES,
    agent_status,
    listening,
    personal_items,
    recently_active,
)
from agentplane.services import bus, talk, tickets
from agentplane.services.clock import Clock, parse_iso, utc_now
from agentplane.services.ports import BackgroundJobs, ListenerHealth
from agentplane.services.roles import is_moderator, master_address
from agentplane.services.roster import old_agents
from agentplane.storage.db import database_file, read_connection, write_connection
from agentplane.storage.repo_paths import is_inside, require_inside
from agentplane.storage.repositories import agents as agents_repo
from agentplane.storage.repositories import monitor as repo
from agentplane.storage.repositories import sessions as sessions_repo
from agentplane.storage.repositories import settings as settings_repo
from agentplane.storage.repositories.workflow import tasks_for_agent_sync

__all__ = [
    "activity_dir",
    "current_status",
    "deaf_agents",
    "format_status",
    "inbox_items",
    "record",
    "record_hook",
    "status",
    "sweep",
]

log = logging.getLogger(__name__)


class _NullListenerHealth:
    """Default listener health when no listener-pidfile adapter is wired."""

    def state(self, agent_id: str) -> Mapping[str, Any]:
        return {"health": "down", "down_since": None}


class _NullBackgroundJobs:
    """Default background-jobs adapter when none is wired."""

    def crashed_jobs(self) -> Mapping[str, Sequence[str]]:
        return {}

    def local_ml_agents(self) -> set[str]:
        return set()


def activity_dir(state_dir: Path | str) -> Path:
    """Return the directory holding daily allow-listed activity JSONL files."""
    return Path(state_dir) / "activity"


def _setting_minutes(conn: sqlite3.Connection, key: str, default: float = 10.0) -> float:
    raw = settings_repo.get_setting(conn, key)
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _age_min(raw: str | None, now: datetime) -> float:
    dt = parse_iso(raw)
    return (now - dt).total_seconds() / 60.0 if dt else float("inf")


def _tool_of(payload: Mapping[str, Any]) -> tuple[str | None, str | None]:
    raw_call = payload.get("toolCall")
    call = raw_call if isinstance(raw_call, Mapping) else {}
    tool = payload.get("tool_name") or payload.get("toolName") or call.get("name")
    tuid = payload.get("tool_use_id") or payload.get("toolUseId") or call.get("id")
    return (str(tool) if tool else None), (str(tuid) if tuid else None)


# ---------------------------------------------------------------------------
# Recording (hooks, MCP)
# ---------------------------------------------------------------------------


def record(
    ev: str,
    *,
    state_dir: Path | str,
    sid: str | None = None,
    agent_id: str | None = None,
    tool: str | None = None,
    tuid: str | None = None,
    ms: float | None = None,
    nt: str | None = None,
    runtime: str | None = None,
    clock: Clock | None = None,
) -> bool:
    """Append one allow-listed activity line; logs and returns False on I/O failure."""
    try:
        when = (clock or utc_now)()
        raw_line: dict[str, Any] = {
            "ts": when.isoformat(),
            "sid": sid,
            "ag": agent_id,
            "ev": ev,
            "tool": tool,
            "tuid": tuid,
            "ms": round(float(ms), 1) if ms is not None else None,
            "nt": nt,
            "rt": runtime,
        }
        line = {k: v for k, v in raw_line.items() if v is not None and v != ""}
        adir = activity_dir(state_dir)
        target = require_inside(Path(state_dir), adir / f"{when:%Y%m%d}.jsonl")
        adir.mkdir(parents=True, exist_ok=True)
        with target.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(line, ensure_ascii=False) + "\n")
        return True
    except (OSError, ValueError, TypeError) as exc:
        log.warning("failed to record monitor activity %r: %s", ev, exc)
        return False


def record_hook(
    runtime: str,
    event: str,
    payload: Mapping[str, Any],
    *,
    state_dir: Path | str,
    event_map: Mapping[str, Mapping[str, str]],
    clock: Clock | None = None,
) -> bool:
    """Map a runtime hook event to an allow-listed activity line."""
    ev_name = event or str(payload.get("hook_event_name") or payload.get("hookEventName") or "")
    ev = event_map.get(runtime, {}).get(ev_name)
    if not ev:
        return False
    sid = (
        payload.get("session_id") or payload.get("conversation_id") or payload.get("conversationId")
    )
    tool, tuid = _tool_of(payload)
    ms = (
        payload.get("duration_ms")
        if payload.get("duration_ms") is not None
        else payload.get("duration")
    )
    nt = payload.get("notification_type")
    return record(
        ev,
        state_dir=state_dir,
        sid=str(sid) if sid else None,
        tool=tool,
        tuid=tuid,
        ms=float(ms) if ms is not None else None,
        nt=str(nt) if nt else None,
        runtime=runtime,
        clock=clock,
    )


# ---------------------------------------------------------------------------
# Collector & Stuck Rules
# ---------------------------------------------------------------------------


def _read_new(conn: sqlite3.Connection, adir: Path) -> list[dict[str, Any]]:
    collected: list[dict[str, Any]] = []
    for f in sorted(adir.glob("*.jsonl")):
        if not is_inside(adir.parent, f):
            continue
        off = repo.get_offset(conn, f.name)
        size = f.stat().st_size
        if size <= off:
            continue
        with f.open("rb") as fh:
            fh.seek(off)
            chunk = fh.read(size - off)
        end = chunk.rfind(b"\n")
        if end < 0:
            continue
        for raw in chunk[: end + 1].splitlines():
            try:
                parsed = json.loads(raw)
            except ValueError as exc:
                log.debug("ignoring malformed activity line in %s: %s", f.name, exc)
                continue
            if isinstance(parsed, dict) and parsed.get("ev") and parsed.get("ts"):
                collected.append({k: parsed.get(k) for k in FIELDS})
        repo.set_offset(conn, f.name, off + end + 1)
    collected.sort(key=lambda item: str(item["ts"]))
    return collected


def _agent_for(
    conn: sqlite3.Connection, entry: Mapping[str, Any], cache: dict[str, str | None]
) -> str | None:
    if entry.get("ag"):
        return str(entry["ag"])
    sid = entry.get("sid")
    if not sid:
        return None
    sid_str = str(sid)
    if sid_str not in cache:
        cache[sid_str] = sessions_repo.resolve_session(conn, sid_str)
    return cache[sid_str]


def _apply(
    conn: sqlite3.Connection, agent_id: str, entry: Mapping[str, Any], *, now_iso: str
) -> None:
    ts, ev = str(entry["ts"]), str(entry["ev"])
    existing = repo.get_presence(conn, agent_id)
    cur = existing or {
        "state": "idle",
        "state_since": ts,
        "last_tool": None,
        "tool_started_at": None,
        "last_mcp_at": None,
    }
    last_mcp_at = cur["last_mcp_at"]
    if ev == "mcp":
        new_state = str(cur["state"])
        last_tool = str(entry.get("tool")) if entry.get("tool") else cur["last_tool"]
        tool_started = cur["tool_started_at"]
        last_mcp_at = ts
    else:
        new_state = STATE_FOR.get(ev, str(cur["state"]))
        if ev == "notification":
            new_state = (
                "waiting_human" if "permission" in str(entry.get("nt") or "") else str(cur["state"])
            )
        last_tool = str(entry.get("tool")) if entry.get("tool") else cur["last_tool"]
        if ev == "pre_tool":
            tool_started = ts
        elif ev in ("post_tool", "tool_fail", "stop"):
            tool_started = None
        else:
            tool_started = cur["tool_started_at"]

    since = str(cur["state_since"]) if new_state == cur["state"] else ts
    repo.upsert_presence(
        conn,
        agent_id=agent_id,
        session_id=str(entry["sid"]) if entry.get("sid") else None,
        runtime=str(entry["rt"]) if entry.get("rt") else None,
        state=new_state,
        state_since=since,
        last_event=ev,
        last_event_at=ts,
        last_tool=str(last_tool) if last_tool else None,
        tool_started_at=str(tool_started) if tool_started else None,
        last_mcp_at=str(last_mcp_at) if last_mcp_at else None,
        updated_at=now_iso,
    )
    col = {"post_tool": "tool_calls", "tool_fail": "tool_failures", "prompt": "prompts"}.get(ev)
    if col:
        repo.increment_hourly(conn, agent_id, ts[:13], col)


def _listener(health: Mapping[str, Any], now: datetime) -> str:
    """``up`` while the agent counts as listening, else ``down``."""
    since = health.get("down_since")
    ended = _age_min(since, now) if isinstance(since, str) else float("inf")
    return "up" if listening(health.get("health"), ended_min_ago=ended) else "down"


def _active_now(presence: Mapping[str, Any] | None, last_seen: str | None, now: datetime) -> bool:
    last_event = presence["last_event_at"] if presence else None
    return recently_active(_age_min(last_event, now), _age_min(last_seen, now))


def _status(
    presence: Mapping[str, Any] | None,
    health: Mapping[str, Any],
    last_seen: str | None,
    *,
    stale_m: float,
    now: datetime,
) -> str:
    """The one status of an agent (``domain.monitor.agent_status``)."""
    state = str((presence or {}).get("state") or "unknown")
    last_event = (presence or {}).get("last_event_at")
    event_age = _age_min(last_event, now)
    seen_age = _age_min(last_seen, now)
    ended = state == "offline" and event_age <= seen_age
    if state in ("busy", "in_tool") and event_age >= stale_m:
        state = "stale"
    return agent_status(
        state=state,
        listener_up=_listener(health, now) == "up",
        listening_now=health.get("health") == "up",
        active_age_min=min(event_age, seen_age),
        ended=ended,
    )


def current_status(
    conn: sqlite3.Connection,
    agent: Mapping[str, Any],
    *,
    listener_health: ListenerHealth,
    now: datetime,
) -> str:
    """The one status of one registered agent."""
    agent_id = str(agent["agent_id"])
    return _status(
        repo.get_presence(conn, agent_id),
        listener_health.state(agent_id),
        agent.get("last_seen"),
        stale_m=_setting_minutes(conn, "stuck_stale_minutes"),
        now=now,
    )


def _blocks_someone(conn: sqlite3.Connection, agent_id: str) -> bool:
    """True when someone waits for it: a question to answer, or a verdict it owes."""
    if any(
        item.get("action") == "reply" and item.get("kind") in ("ask", "order")
        for item in talk.inbox_items(conn, agent_id)
    ):
        return True
    return any(task["state"] == "in_review" for task in tasks_for_agent_sync(conn, agent_id))


def _unheard(
    conn: sqlite3.Connection,
    agent_id: str,
    *,
    down_since: object,
    state: str,
    presence: Mapping[str, Any] | None,
    last_seen: str | None,
    deaf_m: float,
    now: datetime,
) -> int:
    """How many things wait for an agent that is deaf; 0 when it is not deaf.

    Deaf means: its listener ended, and it was last active, longer ago than ``deaf_m``
    and the listening window, and something for it alone is ``deaf_m`` old
    (tkt_11df7bb9a9). An agent in the middle of a command or a turn is not deaf,
    however long that takes, until it counts as stale.
    """
    if state in ("busy", "in_tool"):
        return 0
    quiet_m = max(deaf_m, LISTENING_WINDOW_MINUTES)
    if not isinstance(down_since, str) or _age_min(down_since, now) < quiet_m:
        return 0
    active = [presence["last_event_at"] if presence else None, last_seen]
    if any(_age_min(raw, now) < quiet_m for raw in active):
        return 0
    personal = personal_items(
        talk.inbox_items(conn, agent_id) + tickets.inbox_items(conn, agent_id)
    )
    if not personal:
        return 0
    oldest = repo.oldest_updated_at(
        conn,
        thread_ids=[str(it["id"]) for it in personal if it.get("kind") != "ticket"],
        ticket_ids=[str(it["id"]) for it in personal if it.get("kind") == "ticket"],
    )
    return len(personal) if oldest and _age_min(oldest, now) >= deaf_m else 0


def deaf_agents(
    conn: sqlite3.Connection, *, listener_health: ListenerHealth, now: datetime
) -> dict[str, int]:
    """``{agent: things waiting}`` for every agent the ``deaf`` rule names right now."""
    deaf_m = _setting_minutes(conn, "stuck_deaf_minutes")
    stale_m = _setting_minutes(conn, "stuck_stale_minutes")
    presence = repo.all_presence(conn)
    found: dict[str, int] = {}
    for agent_id, row in repo.active_agents(conn).items():
        health = listener_health.state(agent_id)
        if health.get("health") == "up" or agent_id == master_address(conn):
            continue
        p = presence.get(agent_id)
        state = str(p["state"]) if p else "unknown"
        if p and state != "offline" and _age_min(p["last_event_at"], now) >= stale_m:
            state = "stale"
        waiting = _unheard(
            conn,
            agent_id,
            down_since=health.get("down_since"),
            state=state,
            presence=p,
            last_seen=row["last_seen"],
            deaf_m=deaf_m,
            now=now,
        )
        if waiting:
            found[agent_id] = waiting
    return found


def _conditions(
    conn: sqlite3.Connection,
    now: datetime,
    *,
    listener_health: ListenerHealth,
    background_jobs: BackgroundJobs,
    health_fn: Callable[[], Mapping[str, Any]] | None,
) -> tuple[dict[tuple[str, str], str], set[str]]:
    silent = _setting_minutes(conn, "stuck_silent_minutes")
    tool_m = _setting_minutes(conn, "stuck_tool_minutes")
    deaf_m = _setting_minutes(conn, "stuck_deaf_minutes")
    wait_m = _setting_minutes(conn, "stuck_waiting_minutes")
    stale_m = _setting_minutes(conn, "stuck_stale_minutes")

    master = master_address(conn)
    hits: dict[tuple[str, str], str] = {}
    listeners_up: set[str] = set()

    finished = repo.finished_agent_ids(conn)
    presence = {aid: row for aid, row in repo.all_presence(conn).items() if aid not in finished}
    agents = repo.active_agents(conn)
    has_work = repo.agents_with_open_work(conn)

    for aid in sorted(set(presence) | set(agents)):
        p = presence.get(aid)
        state = str(p["state"]) if p else "unknown"
        if p and state not in ("offline",) and _age_min(p["last_event_at"], now) >= stale_m:
            state = "stale"
        if p and state == "busy" and _age_min(p["last_event_at"], now) >= silent:
            hits[(aid, "silent")] = (
                f"busy, no event for {int(_age_min(p['last_event_at'], now))} min"
            )
        if p and state == "in_tool" and _age_min(p["tool_started_at"], now) >= tool_m:
            hits[(aid, "long_tool")] = (
                f"{p['last_tool']} running {int(_age_min(p['tool_started_at'], now))} min"
            )
        if p and state == "waiting_human" and _age_min(p["state_since"], now) >= wait_m:
            hits[(aid, "waiting")] = (
                f"waiting on the human for {int(_age_min(p['state_since'], now))} min"
            )
        if aid not in agents:
            continue

        l_state = listener_health.state(aid)
        listener = _listener(l_state, now)
        recent = _active_now(p, agents[aid]["last_seen"], now)
        if listener == "up" or recent:
            listeners_up.add(aid)
        down_since = l_state.get("down_since")
        # A gone agent that blocks nobody is not worth an alarm.
        status_now = _status(p, l_state, agents[aid]["last_seen"], stale_m=stale_m, now=now)
        if status_now == "gone" and not _blocks_someone(conn, aid):
            continue
        # tkt_11df7bb9a9: never alert the master address about itself.
        if (
            listener != "up"
            and aid != master
            and _unheard(
                conn,
                aid,
                down_since=down_since,
                state=state,
                presence=p,
                last_seen=agents[aid]["last_seen"],
                deaf_m=deaf_m,
                now=now,
            )
        ):
            hits[(aid, "deaf")] = (
                f"listener {listener} >= {int(max(deaf_m, LISTENING_WINDOW_MINUTES))}m "
                "with unhandled inbox"
            )

        last = p["last_event_at"] if p else agents[aid]["last_seen"]
        # An agent with no open work that went quiet has simply finished; do not flag it.
        if (
            listener != "up"
            and not recent
            and aid in has_work
            and state in ("stale", "unknown")
            and _age_min(last, now) >= stale_m
        ):
            hits[(aid, "stale")] = (
                f"no activity for {int(_age_min(last, now))} min, listener {listener}"
            )

    for aid, jobs in background_jobs.crashed_jobs().items():
        if jobs:
            hits[(aid, "bg_crashed")] = "; ".join(jobs)[:300]

    if health_fn:
        try:
            h = health_fn() or {}
            if h.get("safe_for_local_ml") is False:
                hits[("host", "host")] = "host pressure: safe_for_local_ml=false"
        except (OSError, ValueError, RuntimeError) as exc:
            log.warning("health_fn failed during monitor sweep: %s", exc)

    return hits, listeners_up


def _evaluate(
    conn: sqlite3.Connection,
    now: datetime,
    *,
    listener_health: ListenerHealth,
    background_jobs: BackgroundJobs,
    health_fn: Callable[[], Mapping[str, Any]] | None,
) -> tuple[list[str], list[str]]:
    hits, listeners_up = _conditions(
        conn,
        now,
        listener_health=listener_health,
        background_jobs=background_jobs,
        health_fn=health_fn,
    )
    open_rows = {(r["agent_id"], r["rule"]): int(r["id"]) for r in repo.open_alerts(conn)}
    active_ids = set(repo.active_agents(conn))
    opened: list[str] = []
    cleared: list[str] = []
    master = master_address(conn)
    now_iso = now.isoformat()
    # Alarms opened while their agent blocked nobody: only the summary names them.
    unwoken = set(json.loads(settings_repo.get_setting(conn, _UNWOKEN) or "[]"))

    for key, detail in hits.items():
        if key in open_rows:
            continue
        aid, rule = key
        repo.open_alert(conn, agent_id=aid, rule=rule, detail=detail, opened_at=now_iso)
        if master != aid:
            summarised = rule in SUMMARISED_RULES and not _blocks_someone(conn, aid)
            if summarised:
                unwoken.add(f"{aid}:{rule}")
            bus.publish(
                conn,
                channel="alert",
                from_agent="agentplane",
                to_agent=master,
                kind=f"agent.stuck.{rule}",
                summary=f"{aid}: {rule} ({detail})",
                now=now_iso,
                payload={
                    "agent_id": aid,
                    "rule": rule,
                    "detail": detail,
                    # Recorded, but the summary wakes the master, not this event.
                    "summarised": summarised,
                },
            )
        opened.append(f"{aid}:{rule}")

    for key, row_id in open_rows.items():
        aid, rule = key
        if rule == "deaf":
            # Re-arm deaf only once the agent is heard again: it listens or runs a command
            # (or it deregisters).
            if aid in listeners_up or aid not in active_ids:
                repo.clear_alert(conn, row_id, cleared_at=now_iso)
                cleared.append(f"{aid}:{rule}")
            continue
        if key not in hits:
            repo.clear_alert(conn, row_id, cleared_at=now_iso)
            cleared.append(f"{aid}:{rule}")

    _wake_blocking(conn, now_iso, master, unwoken)
    _summarise(conn, now, master)
    return opened, cleared


_SUMMARY_AT = "monitor.alarm_summary_at"
_UNWOKEN = "monitor.alarms_not_woken"


def _wake_blocking(conn: sqlite3.Connection, now_iso: str, master: str, unwoken: set[str]) -> None:
    """Wake the master for an open, summarised alarm whose agent now blocks someone."""
    still: list[str] = []
    for row in repo.open_alerts(conn):
        aid, rule = str(row["agent_id"]), str(row["rule"])
        if f"{aid}:{rule}" not in unwoken:
            continue
        if not _blocks_someone(conn, aid):
            still.append(f"{aid}:{rule}")
            continue
        bus.publish(
            conn,
            channel="alert",
            from_agent="agentplane",
            to_agent=master,
            kind=f"agent.stuck.{rule}",
            summary=f"{aid}: {rule}, and someone now waits for it ({row['detail']})",
            now=now_iso,
            payload={"agent_id": aid, "rule": rule, "detail": row["detail"]},
        )
    settings_repo.set_setting(conn, _UNWOKEN, json.dumps(sorted(still)), now=now_iso)


def _summarise(conn: sqlite3.Connection, now: datetime, master: str) -> None:
    """Wake the master once for the quiet agents reported since the last summary."""
    last = parse_iso(settings_repo.get_setting(conn, _SUMMARY_AT))
    if last and (now - last).total_seconds() / 60.0 < ALARM_SUMMARY_MINUTES:
        return
    quiet = [
        (str(row["agent_id"]), str(row["rule"]))
        for row in repo.open_alerts(conn)
        if row["rule"] in SUMMARISED_RULES
        and row["agent_id"] != master
        and (last is None or (parse_iso(row["opened_at"]) or now) > last)
        and not _blocks_someone(conn, str(row["agent_id"]))
    ]
    if not quiet:
        return
    names = ", ".join(f"{aid} ({rule})" for aid, rule in quiet)
    bus.publish(
        conn,
        channel="alert",
        from_agent="agentplane",
        to_agent=master,
        kind="agent.stuck.summary",
        summary=f"{len(quiet)} quiet: {names}",
        now=now.isoformat(),
        payload={"agents": [aid for aid, _ in quiet]},
    )
    settings_repo.set_setting(conn, _SUMMARY_AT, now.isoformat(), now=now.isoformat())


def _retention(conn: sqlite3.Connection, adir: Path, now: datetime) -> None:
    repo.delete_old_fyi_events(conn, (now - timedelta(days=FYI_RETENTION_DAYS)).isoformat())
    cutoff = (now - timedelta(days=RAW_RETENTION_DAYS)).strftime("%Y%m%d")
    if adir.is_dir():
        for f in adir.glob("*.jsonl"):
            if f.stem < cutoff:
                f.unlink(missing_ok=True)
                repo.delete_offset(conn, f.name)
    repo.delete_old_hourly(
        conn, (now - timedelta(days=ROLLUP_RETENTION_DAYS)).strftime("%Y-%m-%dT%H")
    )


def sweep(
    *,
    state_dir: Path | str,
    clock: Clock | None = None,
    listener_health: ListenerHealth | None = None,
    background_jobs: BackgroundJobs | None = None,
    health_fn: Callable[[], Mapping[str, Any]] | None = None,
    token_counter: Callable[[sqlite3.Connection], int] | None = None,
) -> dict[str, Any]:
    """Collect new activity, update presence/rollups, and open or clear stuck alerts."""
    sdir = Path(state_dir)
    if not database_file(sdir).exists():
        return {"events": 0, "applied": 0, "tokens": 0, "opened": [], "cleared": []}
    now = (clock or utc_now)()
    now_iso = now.isoformat()
    adir = activity_dir(sdir)
    l_health = listener_health or _NullListenerHealth()
    bg_jobs = background_jobs or _NullBackgroundJobs()

    with write_connection(sdir) as conn:
        collected = _read_new(conn, adir) if adir.is_dir() else []
        cache: dict[str, str | None] = {}
        applied = 0
        for entry in collected:
            aid = _agent_for(conn, entry, cache)
            if aid:
                _apply(conn, aid, entry, now_iso=now_iso)
                applied += 1
        tokens = 0
        if token_counter is not None:
            try:
                tokens = int(token_counter(conn))
            except OSError as exc:
                log.warning("token counter failed during monitor sweep: %s", exc)
        opened, cleared = _evaluate(
            conn,
            now,
            listener_health=l_health,
            background_jobs=bg_jobs,
            health_fn=health_fn,
        )
        _retention(conn, adir, now)
    return {
        "events": len(collected),
        "applied": applied,
        "tokens": tokens,
        "opened": opened,
        "cleared": cleared,
    }


# ---------------------------------------------------------------------------
# Read side
# ---------------------------------------------------------------------------


def inbox_items(conn: sqlite3.Connection, agent_id: str) -> list[dict[str, Any]]:
    """Open stuck alerts for moderators; ``stale`` and ``host`` stay on the dashboard."""
    if not is_moderator(conn, agent_id):
        return []
    rows = repo.open_inbox_alerts(conn, INBOX_RULES, limit=10)
    return [
        {
            "kind": "alert",
            "id": f"stuck:{r['agent_id']}:{r['rule']}",
            "action": "check",
            "summary": (
                f"{r['agent_id']} {r['rule']}: {r['detail']} "
                f"(since {str(r['opened_at'])[11:16]} UTC)"
            ),
        }
        for r in rows
    ]


def _observed_activity(
    presence_row: Mapping[str, Any] | None,
    *,
    listener: str,
    last_seen: str | None,
    silent_m: float,
    stale_m: float,
    now: datetime,
) -> tuple[str, str]:
    """Return ``(presence_state, adr0004_observed_activity)``.

    An agent that ran a command within the window is not ``offline``, unless its
    session ended after that command.
    """
    recent = recently_active(_age_min(last_seen, now))
    if not presence_row:
        if listener == "up":
            return "unknown", "listening"
        return "unknown", "quiet" if recent else "offline"
    raw_state = str(presence_row.get("state") or "unknown")
    last_at = presence_row.get("last_event_at")
    if raw_state != "offline" and _age_min(last_at, now) >= stale_m:
        raw_state = "stale"
    if raw_state == "offline":
        if listener == "up":
            return raw_state, "listening"
        back = recent and _age_min(last_seen, now) < _age_min(last_at, now)
        return raw_state, "quiet" if back else "offline"
    if raw_state == "stale" and listener != "up":
        return raw_state, "quiet" if recent else "offline"
    if raw_state in ("idle", "stale") or _age_min(last_at, now) >= silent_m:
        return raw_state, "quiet"
    return raw_state, "active"


def status(
    *,
    state_dir: Path | str,
    clock: Clock | None = None,
    listener_health: ListenerHealth | None = None,
    background_jobs: BackgroundJobs | None = None,
) -> dict[str, Any]:
    """Per-agent presence with ADR-0004 observed activity, ``heavy_job``, listener, and counts."""
    sdir = Path(state_dir)
    now = (clock or utc_now)()
    if not database_file(sdir).exists():
        return {"agents": [], "alerts": [], "generated_at": now.isoformat()}
    l_health = listener_health or _NullListenerHealth()
    bg_jobs = background_jobs or _NullBackgroundJobs()
    local_ml = bg_jobs.local_ml_agents()

    with read_connection(sdir) as conn:
        silent_m = _setting_minutes(conn, "stuck_silent_minutes")
        stale_m = _setting_minutes(conn, "stuck_stale_minutes")
        presence = repo.all_presence(conn)
        agents = repo.all_agents(conn)
        hour = (now - timedelta(hours=1)).strftime("%Y-%m-%dT%H")
        day = (now - timedelta(hours=24)).strftime("%Y-%m-%dT%H")
        counts: dict[str, dict[str, int]] = {}
        for r in repo.hourly_since(conn, day):
            c = counts.setdefault(
                r["agent_id"],
                {
                    "tools_1h": 0,
                    "tools_24h": 0,
                    "failures_24h": 0,
                    "prompts_24h": 0,
                    "tokens_1h": 0,
                    "tokens_24h": 0,
                },
            )
            c["tools_24h"] += int(r["tool_calls"])
            c["failures_24h"] += int(r["tool_failures"])
            c["prompts_24h"] += int(r["prompts"])
            c["tokens_24h"] += int(r["tokens_out"])
            if str(r["hour"]) >= hour:
                c["tools_1h"] += int(r["tool_calls"])
                c["tokens_1h"] += int(r["tokens_out"])
        alerts = repo.open_alerts(conn)
        old = old_agents(conn, now=now, listener_health=l_health)
        done = agents_repo.finished_ids(conn)
        out: list[dict[str, Any]] = []
        for aid in sorted(set(presence) | set(agents)):
            p = presence.get(aid) or {}
            a = agents.get(aid) or {}
            listener = _listener(l_health.state(aid), now)
            p_state, observed = _observed_activity(
                p or None,
                listener=listener,
                last_seen=a.get("last_seen"),
                silent_m=silent_m,
                stale_m=stale_m,
                now=now,
            )
            inbox = talk.inbox_items(conn, aid) + tickets.inbox_items(conn, aid)
            out.append(
                {
                    "agent_id": aid,
                    "tier": a.get("tier"),
                    "parent": a.get("parent_agent"),
                    "runtime": p.get("runtime") or a.get("runtime"),
                    "declared_status": a.get("status"),
                    "observed_activity": observed,
                    "agent_status": _status(
                        p or None,
                        l_health.state(aid),
                        a.get("last_seen"),
                        stale_m=stale_m,
                        now=now,
                    ),
                    "heavy_job": aid in local_ml,
                    "state": p_state,
                    "state_since": p.get("state_since"),
                    "last_event": p.get("last_event"),
                    "last_event_at": p.get("last_event_at"),
                    "last_tool": p.get("last_tool"),
                    "tool_started_at": p.get("tool_started_at"),
                    "last_mcp_at": p.get("last_mcp_at"),
                    "listener": listener,
                    "hidden": aid in old,
                    "finished": aid in done,
                    "inbox": len(inbox),
                    **counts.get(aid, {}),
                    "alerts": [x["rule"] for x in alerts if x["agent_id"] == aid],
                }
            )
    return {"agents": out, "alerts": alerts, "generated_at": now.isoformat()}


def format_status(st: Mapping[str, Any], *, show_all: bool = False) -> str:
    """Render a compact status summary table for CLI and logs; old agents on request."""
    lines = [f"[ACTIVITY · {len(st['agents'])} agents · {len(st['alerts'])} open alert(s)]"]
    shown = [a for a in st["agents"] if show_all or not (a.get("hidden") or a.get("finished"))]
    for a in shown:
        tool = f" tool={a['last_tool']}" if a.get("last_tool") and a["state"] == "in_tool" else ""
        heavy = " [heavy]" if a.get("heavy_job") else ""
        alert = f" ALERT={','.join(a['alerts'])}" if a["alerts"] else ""
        lines.append(
            f"  {a['agent_id']:<28} {a['agent_status']:<13} ({a['state']:<13}) "
            f"listener={a['listener']:<5} inbox={a['inbox']:<2} "
            f"tools1h={a.get('tools_1h', 0):<4} last={str(a.get('last_event_at') or '-')[11:16]}"
            f"{heavy}{tool}{alert}"
        )
    hidden = len(st["agents"]) - len(shown)
    if hidden:
        finished = any(a.get("finished") for a in st["agents"])
        lines.append(
            f"  {hidden} hidden ({'finished, or ' if finished else ''}"
            f"not seen for {OLD_AFTER.days} days, no open work): agentplane status --all"
        )
    return "\n".join(lines)
