"""Context pack: rules, module, knowledge, open work, handoffs, and who is active.

The estimator is ``len(text) // 4``. Anything that does not fit is named
``context --<module|role|task> <value> --section <name>``, with the pack's own
selector so the command reads back the same content; that list is part of the
text and counts toward the budget. Rules and knowledge keep the whole lines that fit. Rules give way
first, down to a quarter of the budget, then the active list and knowledge, so
neither a long rules file nor a large knowledge bank crowds out the other. The
module briefs are trimmed by line before the overview, and both before the rules
are dropped, so a small budget keeps the rules and the overview first.

The pack stays short and nothing is lost: the active list holds only agents that
are listening or working, plus a live master, and a long knowledge list is one
line per entry. ``--section`` prints either one whole. Working is not listening,
so a recent event or registration counts, and so does unfinished work (a task, a
review, a ticket, an order in hand) unless both the work and its agent have been
silent for a day; such a line says since when the agent is silent.
"""

from __future__ import annotations

import json
import logging
import shlex
import sqlite3
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from agentplane.domain.knowledge import KnowledgeError, fold_jsonl, rel_path
from agentplane.domain.modules import (
    Module,
    ModuleMap,
    ModuleMapError,
    parse_modules,
    path_matches,
)
from agentplane.services import monitor
from agentplane.services.checkpoints import list_checkpoints
from agentplane.services.clock import parse_iso, utc_now
from agentplane.services.overview import ASK_HUMAN_SCAN, project_overview
from agentplane.services.ports import ListenerHealth
from agentplane.services.roles import registered_master
from agentplane.services.workflow import pending_reviews
from agentplane.storage.db import DatabaseNotFoundError, read_connection
from agentplane.storage.repo_paths import is_inside
from agentplane.storage.repositories import agents as agent_repo
from agentplane.storage.repositories import events as event_repo
from agentplane.storage.repositories import sessions as session_repo
from agentplane.storage.repositories import settings as settings_repo
from agentplane.storage.repositories import talk as talk_repo
from agentplane.storage.repositories import tickets as ticket_repo
from agentplane.storage.repositories import workflow as workflow_repo

__all__ = [
    "ContextError",
    "Pack",
    "est_tokens",
    "for_registration",
    "for_session_start",
    "live_agent_ids",
    "pack",
]

_log = logging.getLogger(__name__)

_DISPLAY: tuple[str, ...] = (
    "rules",
    "overview",
    "search",
    "module",
    "knowledge",
    "open-work",
    "handoffs",
    "active",
)
_TRIMMABLE: dict[str, str] = {"rules": "lines", "knowledge": "entries", "module": "lines"}
_INACTIVE: frozenset[str] = frozenset({"offline", "stale", "quarantined"})
_SELECTORS: tuple[str, ...] = ("module", "role", "task")
_DEFAULT_BUDGET = 4000
# Up to this many matching entries keep their summary in a pack.
_FULL_ENTRIES = 5
# How long unfinished work keeps a silent agent on the list. The event log is read
# back that far, a page at a time.
_HELD_WORK = timedelta(hours=24)
_EVENT_PAGE = 5000
_OWNED_STATES = ("assigned", "planning", "plan_review", "in_progress", "blocked")


class ContextError(ValueError):
    """``pack`` was called with a selector or budget it cannot use."""


@dataclass(frozen=True, slots=True)
class Pack:
    """One context pack. ``tokens`` is ``est_tokens(text)`` and is at most the budget."""

    text: str
    tokens: int
    omitted: tuple[str, ...]


def est_tokens(text: str) -> int:
    """Estimate a token count as ``len(text) // 4``."""
    return len(text) // 4


def pack(
    agent: str,
    *,
    module: str | None = None,
    role: str | None = None,
    task: str | None = None,
    budget: int = _DEFAULT_BUDGET,
    section: str | None = None,
    root: Path,
    state_dir: Path,
    listener_health: ListenerHealth | None = None,
) -> Pack:
    """Build a pack for ``agent`` from ``root`` and the plane database in ``state_dir``.

    Pass exactly one of ``module``, ``role``, or ``task``. ``budget`` is a token
    ceiling (default 4000). A missing ``.agentplane/modules.toml`` is one line in
    the module section, not an error. A missing database is one line in open work.
    ``section`` returns that one section whole, whatever the budget; it is how an
    omitted section is read. ``listener_health`` says who is listening; without
    it, only recent activity counts.
    """
    if not isinstance(agent, str) or not agent.strip():
        raise ContextError("agent is required")
    root = _require_path(root, "root")
    state_dir = _require_path(state_dir, "state_dir")
    if type(budget) is not int or budget < 0:
        raise ContextError("budget must be a non-negative int")
    if section is not None and section not in _DISPLAY:
        raise ContextError(f"unknown section {section!r}; expected one of {', '.join(_DISPLAY)}")
    kind, value = _one_selector(module, role, task)
    tasks, tickets, threads, others, database_missing = _open_rows(
        state_dir, agent, value if kind == "task" else None
    )
    loaded = _read_modules(root)
    modules = () if isinstance(loaded, str) else _selected(loaded, kind, value, tasks)
    selector = f"--{kind} {shlex.quote(value)}"
    bodies = {
        "rules": _rules(root),
        "overview": project_overview(root),
        "search": _search_hint(root, agent),
        "module": _module_body(loaded, modules, kind, value, tasks),
        "knowledge": _knowledge(
            root,
            modules,
            None if section == "knowledge" else f"--as {shlex.quote(agent)} context {selector}",
        ),
        "open-work": _open_work(kind, value, tasks, tickets, threads, database_missing),
        "handoffs": _handoffs(root, kind, value, tasks),
        "active": _active(agent, others, _words(others, state_dir, listener_health))
        if section == "active"
        else _live(agent, others, state_dir, listener_health),
    }
    if section is not None:
        body = bodies[section].strip()
        text = f"## {section}\n\n{body}\n" if body else ""
        return Pack(text=text, tokens=est_tokens(text), omitted=())
    return _fit(bodies, budget, selector)


def for_registration(
    agent: str,
    *,
    role: str | None = None,
    module: str | None = None,
    root: Path,
    state_dir: Path,
    budget: int = _DEFAULT_BUDGET,
    listener_health: ListenerHealth | None = None,
) -> Pack:
    """Pack for ``agent register`` and ``bind``.

    ``module`` wins when it is set. Otherwise the pack uses ``role``, or
    ``coding`` when no role is given. The caller puts ``text``, ``tokens``,
    and ``omitted`` on the command result.
    """
    if isinstance(module, str) and module.strip():
        return pack(
            agent,
            module=module.strip(),
            budget=budget,
            root=root,
            state_dir=state_dir,
            listener_health=listener_health,
        )
    chosen = role.strip() if isinstance(role, str) and role.strip() else "coding"
    return pack(
        agent,
        role=chosen,
        budget=budget,
        root=root,
        state_dir=state_dir,
        listener_health=listener_health,
    )


def for_session_start(
    session_id: str,
    *,
    root: Path,
    state_dir: Path,
    budget: int = _DEFAULT_BUDGET,
    listener_health: ListenerHealth | None = None,
) -> Pack | None:
    """Pack for a session-start hook, or ``None`` when the session is unbound.

    The agent id comes from the session binding. The role comes from the agent
    row, or ``coding`` when the row has none.
    """
    if not isinstance(session_id, str) or not session_id.strip():
        return None
    root = _require_path(root, "root")
    state_dir = _require_path(state_dir, "state_dir")
    try:
        with read_connection(state_dir) as conn:
            agent = session_repo.resolve_session(conn, session_id.strip())
            row = agent_repo.get_agent(conn, agent) if agent else None
    except DatabaseNotFoundError:
        _log.info("plane database is missing in %s", state_dir)
        return None
    if not agent:
        return None
    role = "coding"
    if row is not None and isinstance(row.get("role"), str) and row["role"].strip():
        role = row["role"].strip()
    return pack(
        agent,
        role=role,
        budget=budget,
        root=root,
        state_dir=state_dir,
        listener_health=listener_health,
    )


def _require_path(value: object, label: str) -> Path:
    if not isinstance(value, Path):
        raise TypeError(f"{label} must be an explicit pathlib.Path, got {type(value).__name__}")
    return value


def _one_selector(module: str | None, role: str | None, task: str | None) -> tuple[str, str]:
    raw = {"module": module, "role": role, "task": task}
    for name, value in raw.items():
        if value is not None and not isinstance(value, str):
            raise ContextError(f"{name} must be a string")
    chosen: list[tuple[str, str]] = []
    for name in _SELECTORS:
        value = raw[name]
        if isinstance(value, str) and value.strip():
            chosen.append((name, value.strip()))
    if len(chosen) != 1:
        raise ContextError("pack needs exactly one of module, role, or task")
    return chosen[0]


def _rules(root: Path) -> str:
    path = root / "AGENTS.md"
    if not path.is_file():
        return ""
    if not is_inside(root, path):
        _log.warning("AGENTS.md at %s leads outside the repository; not read", path)
        return ""
    try:
        return path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError) as exc:
        _log.warning("AGENTS.md unreadable at %s: %s", path, exc)
        return ""


def _search_hint(root: Path, agent: str) -> str:
    """Tell the agent to search the index before reading many files, or that there is none."""
    if not (root / ".agentplane" / "index.db").is_file():
        return (
            "No search index for this repository yet: `agentplane index` builds one. "
            "Until then, find code with grep."
        )
    return (
        "Search before reading many files: MCP tool plane_search, or "
        f'`agentplane --as {shlex.quote(agent)} search "<words>"`. '
        "Then open only the lines it names."
    )


def _read_modules(root: Path) -> ModuleMap | str:
    """Return the parsed map, or a single reference line when the file is missing or bad."""
    path = root / ".agentplane" / "modules.toml"
    if not path.is_file():
        return f"modules.toml is not in this repo; {ASK_HUMAN_SCAN}"
    if not is_inside(root, path):
        _log.warning("modules.toml at %s leads outside the repository; not read", path)
        return "modules.toml could not be read; the TOML in .agentplane/modules.toml needs fixing"
    try:
        text = path.read_text(encoding="utf-8")
        return parse_modules(text)
    except (OSError, UnicodeError, ModuleMapError) as exc:
        _log.warning("modules.toml unreadable at %s: %s", path, exc)
        return "modules.toml could not be read; the TOML in .agentplane/modules.toml needs fixing"


def _one_line(value: object) -> str:
    """Collapse a value from modules.toml to one printable line.

    A line break, a tab or another control character becomes a space, and runs of
    spaces collapse to one, so a value can never start a new line of a pack.
    """
    printable = "".join(ch if ch.isprintable() else " " for ch in str(value))
    return " ".join(printable.split())


def _brief(module: Module) -> str:
    fields = (
        ("title", module.title),
        ("role", module.role),
        ("lead", module.lead),
        ("summary", module.summary),
        ("paths", ", ".join(module.paths)),
        ("docs", ", ".join(module.docs)),
        ("entry", ", ".join(module.entry)),
        ("tests", ", ".join(module.tests)),
        ("outputs", ", ".join(module.outputs)),
        ("scopes", ", ".join(module.scopes)),
        ("depends_on", ", ".join(module.depends_on)),
    )
    cleaned = ((name, _one_line(value)) for name, value in fields)
    return "\n".join(f"{name}: {value}" for name, value in cleaned if value)


def _selected(
    loaded: ModuleMap, kind: str, value: str, tasks: Sequence[Mapping[str, Any]]
) -> tuple[Module, ...]:
    """The modules a selector names: one module, a role's modules, or a task's module."""
    if kind == "role":
        return tuple(item for item in loaded.modules if item.role == value)
    name = value if kind == "module" else _task_module(value, tasks)
    found = loaded.get(name) if name else None
    return () if found is None else (found,)


def _task_module(task_id: str, tasks: Sequence[Mapping[str, Any]]) -> str:
    hit = next((row for row in tasks if str(row["task_id"]) == task_id), None)
    return "" if hit is None else str(hit.get("module") or "").strip()


def _module_body(
    loaded: ModuleMap | str,
    modules: Sequence[Module],
    kind: str,
    value: str,
    tasks: Sequence[Mapping[str, Any]],
) -> str:
    if isinstance(loaded, str):
        return loaded
    if modules:
        return "\n\n".join(_brief(item) for item in modules)
    names = ", ".join(item.name for item in loaded.modules)
    if kind == "role":
        head = (
            f"modules.toml has no module for role {value}; "
            f'to fix, a module in .agentplane/modules.toml needs role = "{value}"'
        )
    else:
        name = value if kind == "module" else _task_module(value, tasks)
        if not name:
            head = f"{value} has no module brief; the task needs a module"
        else:
            head = f"modules.toml has no module {name}; known modules: {names or 'none'}"
    return head


def _knowledge(root: Path, modules: Sequence[Module], reread: str | None) -> str:
    """One line per active entry that shares a scope or cites a file of the modules.

    With a ``reread`` command and more than ``_FULL_ENTRIES`` matches, a line is the id,
    kind and title, under a line naming the command that prints them whole.
    ``reread`` None always prints them whole.

    Entries of scope ``general`` reach every pack. With no module selected, every
    active entry is listed, newest first.

    The entries file is read directly, so a pack is never behind it and never
    writes the database. When it cannot be folded nothing is listed, because a
    later line may have withdrawn an entry.
    """
    path = root / ".agentplane" / "knowledge" / "entries.jsonl"
    if not path.is_file():
        return ""
    if not is_inside(root, path):
        _log.warning("knowledge entries at %s lead outside the repository; not read", path)
        return "knowledge entries could not be read: .agentplane/knowledge/entries.jsonl"
    try:
        text = path.read_text(encoding="utf-8")
        records = fold_jsonl(text)
    except (OSError, UnicodeError, KnowledgeError) as exc:
        _log.warning("knowledge unreadable at %s: %s", path, exc)
        return "knowledge entries could not be read: .agentplane/knowledge/entries.jsonl"
    lines = text.splitlines()
    scopes = {scope for item in modules for scope in item.scopes} | {"general"}
    patterns = [pattern for item in modules for pattern in item.paths]
    found: list[tuple[str, str, str]] = []
    for record in records:
        if record.status != "active":
            continue
        raw = json.loads(lines[record.line_no - 1])
        cited = _cited(raw.get("evidence"))
        files = [rel_path(item.split(":", 1)[0]) for item in cited]
        if (
            modules
            and not scopes.intersection(record.scopes)
            and not any(path_matches(file, pattern) for file in files for pattern in patterns)
        ):
            continue
        when = str(raw.get("verified_at") or raw.get("updated_at") or "")
        line = (
            f"- {record.record_id} [{record.kind}] {raw.get('title', '')}: {raw.get('summary', '')}"
        )
        if cited:
            line += f" (evidence: {', '.join(cited)})"
        short = f"- {record.record_id} [{record.kind}] {raw.get('title', '')}"
        found.append((when, " ".join(line.split()), " ".join(short.split())))
    found.sort(key=lambda item: item[0], reverse=True)
    if reread is None or len(found) <= _FULL_ENTRIES:
        return "\n".join(full for _, full, _ in found)
    head = f"Titles only. Full text: agentplane {reread} --section knowledge"
    return "\n".join([head, *(short for _, _, short in found)])


def _cited(evidence: object) -> list[str]:
    """Evidence as ``path`` or ``path:start-end`` from any of the stored shapes."""
    if not isinstance(evidence, list):
        return []
    out: list[str] = []
    for item in evidence:
        if isinstance(item, str):
            out.append(item)
        elif isinstance(item, Mapping):
            ref = item.get("path") or item.get("ref")
            if not isinstance(ref, str):
                continue
            start, end = item.get("start_line"), item.get("end_line")
            out.append(f"{ref}:{start}-{end}" if start and end else ref)
    return out


def _active(
    agent: str, others: Sequence[Mapping[str, Any]], words: Mapping[str, str] | None = None
) -> str:
    """One line each; ``words`` holds the one status, the declared one stands in for it."""
    lines: list[str] = []
    for row in others:
        if row["agent_id"] == agent or row["status"] in _INACTIVE:
            continue
        owned = ", ".join(str(item) for item in row["owned_paths"]) or "no owned paths"
        word = (words or {}).get(str(row["agent_id"]), row["status"])
        lines.append(f"{row['agent_id']} [{row['role']}] {word}: {owned}")
    return "\n".join(lines)


def _words(
    others: Sequence[Mapping[str, Any]], state_dir: Path, listener_health: ListenerHealth | None
) -> dict[str, str]:
    """The one status of each agent; nothing to look up in an empty registry."""
    return _signs(state_dir, listener_health)[4] if others else {}


def _signs(
    state_dir: Path, listener_health: ListenerHealth | None
) -> tuple[
    Callable[[Mapping[str, Any]], datetime | None],
    Callable[[Mapping[str, Any]], bool],
    Callable[[Mapping[str, Any]], bool],
    dict[str, list[tuple[str, datetime | None]]],
    dict[str, str],
]:
    """The one rule for which agents count as here: ``sign_of_life``, ``present``, ``shown``,
    the unfinished work they rest on and the status word of each."""
    seen = {
        str(row["agent_id"]): row
        for row in monitor.status(state_dir=state_dir, listener_health=listener_health)["agents"]
    }
    now = utc_now()
    with read_connection(state_dir) as conn:
        work = _unfinished_work(conn)
        sent = _last_sent(conn, now - _HELD_WORK)
        stale = _stale_window(conn)

    def sign_of_life(row: Mapping[str, Any]) -> datetime | None:
        name = str(row["agent_id"])
        times = (
            sent.get(name),
            parse_iso(row.get("last_seen")),
            parse_iso(seen.get(name, {}).get("last_event_at")),
        )
        return max((t for t in times if t), default=None)

    def present(row: Mapping[str, Any]) -> bool:
        observed = seen.get(str(row["agent_id"]), {})
        activity = observed.get("observed_activity")
        if observed.get("agent_status") in ("working", "waiting"):
            return True
        if row.get("tier") == "master" and activity == "quiet":
            return True
        last = sign_of_life(row)
        return last is not None and now - last <= stale

    def shown(row: Mapping[str, Any]) -> bool:
        if present(row):
            return True
        # Work keeps its agent for a day after either of the two last moved.
        last = sign_of_life(row)
        return any(
            now - max(t for t in (last, moved) if t) <= _HELD_WORK
            for _, moved in work.get(str(row["agent_id"]), [])
            if last or moved
        )

    words = {name: str(row["agent_status"]) for name, row in seen.items()}
    return sign_of_life, present, shown, work, words


def live_agent_ids(
    rows: Sequence[Mapping[str, Any]],
    state_dir: Path,
    listener_health: ListenerHealth | None,
) -> set[str]:
    """Ids of the agents a context pack lists: listening or working, and the live master."""
    declared = [row for row in rows if row["status"] not in _INACTIVE]
    if not declared:
        return set()
    _, _, shown, _, _ = _signs(state_dir, listener_health)
    return {str(row["agent_id"]) for row in declared if shown(row)}


def _live(
    agent: str,
    others: Sequence[Mapping[str, Any]],
    state_dir: Path,
    listener_health: ListenerHealth | None,
) -> str:
    """The agents that are listening or working, the live master, and a count of the rest."""
    declared = [
        row for row in others if row["agent_id"] != agent and row["status"] not in _INACTIVE
    ]
    if not declared:
        return ""
    sign_of_life, present, shown, work, words = _signs(state_dir, listener_health)

    listed = [row for row in declared if shown(row)]
    lines: list[str] = []
    for row in listed:
        line = _active(agent, [row], words)
        notes: list[str] = []
        items = sorted({item for item, _ in work.get(str(row["agent_id"]), []) if item})
        if items:
            notes.append(f"working on: {', '.join(items)}")
        if not present(row):
            last = sign_of_life(row)
            since = f"since {last:%Y-%m-%d %H:%M} UTC" if last else "so far"
            notes.append(f"silent {since}")
        lines.append(f"{line} ({'; '.join(notes)})" if notes else line)
    hidden = len(declared) - len(listed)
    if hidden:
        lines.append(f"{hidden} more not listening or working. All agents: agentplane status")
    return "\n".join(lines)


def _unfinished_work(conn: sqlite3.Connection) -> dict[str, list[tuple[str, datetime | None]]]:
    """``(task or ticket id, when it last moved)`` per agent that owes something on it.

    An order in hand has no id to show, so its item is "".
    """
    work: dict[str, list[tuple[str, datetime | None]]] = {}

    def add(agent_id: object, item: object, moved: object) -> None:
        if agent_id:
            when = parse_iso(str(moved)) if moved else None
            work.setdefault(str(agent_id), []).append((str(item), when))

    def tasks(state: str) -> list[dict[str, Any]]:
        return workflow_repo.list_tasks(conn, state=state, assignee=None, goal_id=None, limit=1000)

    for state in _OWNED_STATES:
        for row in tasks(state):
            add(row["assignee"], row["task_id"], row["updated_at"])
    master = registered_master(conn) or ""
    for row in tasks("in_review"):
        for _, _, who in pending_reviews(conn, row, master):
            add(who, row["task_id"], row["updated_at"])
    for ticket in ticket_repo.list_tickets(
        conn, state=None, owner=None, module=None, include_closed=False, limit=1000
    ):
        if ticket["state"] in ("assigned", "fixing"):
            add(ticket["owner"], ticket["ticket_id"], ticket["updated_at"])
    for thread in talk_repo.list_threads(
        conn, agent_id=None, status="open", kind="order", limit=1000
    ):
        receiver = str(thread["to_agent"])
        if talk_repo.has_message_by(conn, str(thread["thread_id"]), receiver):
            add(receiver, "", thread["updated_at"])
    return work


def _last_sent(conn: sqlite3.Connection, since: datetime) -> dict[str, datetime]:
    """When each agent last published an event after ``since``; a message publishes one."""
    last: dict[str, datetime] = {}
    top = event_repo.latest_seq(conn)
    while top > 0:
        first = max(0, top - _EVENT_PAGE)
        page = event_repo.list_after_seq(conn, from_seq=first, limit=top - first)
        times = [parse_iso(str(event["ts"])) for event in page]
        for event, at in zip(page, times, strict=True):
            sender = str(event["from_agent"])
            if at is not None and at >= since and (sender not in last or at > last[sender]):
                last[sender] = at
        # Events are appended as they happen: stop once a page starts before the horizon.
        if times and times[0] is not None and times[0] < since:
            break
        top = first
    return last


def _stale_window(conn: sqlite3.Connection) -> timedelta:
    try:
        return timedelta(minutes=float(settings_repo.get_setting(conn, "stuck_stale_minutes")))
    except ValueError:
        return timedelta(minutes=60)


def _open_rows(
    state_dir: Path, agent: str, task_id: str | None
) -> tuple[
    list[dict[str, Any]],
    list[dict[str, Any]],
    list[dict[str, Any]],
    list[dict[str, Any]],
    bool,
]:
    try:
        with read_connection(state_dir) as conn:
            tasks = workflow_repo.tasks_for_agent_sync(conn, agent)
            # A named task is read whatever its state or assignee.
            named = workflow_repo.get_task(conn, task_id) if task_id else None
            if named is not None and all(row["task_id"] != task_id for row in tasks):
                tasks.insert(0, named)
            return (
                tasks,
                ticket_repo.inbox_tickets(conn, agent),
                talk_repo.inbox_threads(conn, agent),
                agent_repo.list_agents(conn),
                False,
            )
    except DatabaseNotFoundError:
        _log.info("plane database is missing in %s", state_dir)
        return [], [], [], [], True


def _task_matches(row: Mapping[str, Any], kind: str, value: str) -> bool:
    if kind == "task":
        return str(row["task_id"]) == value
    if kind == "role":
        return str(row["role"]) == value
    module = str(row.get("module") or "").strip()
    return module == "" or module == value


def _open_work(
    kind: str,
    value: str,
    tasks: Sequence[Mapping[str, Any]],
    tickets: Sequence[Mapping[str, Any]],
    threads: Sequence[Mapping[str, Any]],
    database_missing: bool,
) -> str:
    if database_missing:
        return "plane.db is not in this state dir; ask the human to run: agentplane init"
    lines: list[str] = []
    matched = False
    for row in tasks:
        if not _task_matches(row, kind, value):
            continue
        matched = True
        lines.append(f"{row['task_id']} [{row['state']}] {row['title']}")
    if kind == "task" and not matched:
        lines.append(f"{value} is not a task on this board")
    for row in tickets:
        lines.append(f"{row['ticket_id']} [{row['state']}] {row['title']}")
    for row in threads:
        lines.append(f"{row['thread_id']} [{row['kind']}] {row['subject']}")
    return "\n".join(lines) if lines else "none"


def _handoffs(root: Path, kind: str, value: str, tasks: Sequence[Mapping[str, Any]]) -> str:
    """The latest checkpoints: the selected module's, or the newest of any when there is none.

    A chat joins by role, so it names no module and is shown whatever was left last.
    """
    rows = list_checkpoints(root, module=_handoff_module(kind, value, tasks), limit=3)
    if not rows:
        return "none"
    return "\n".join(f"{row.at} {row.module}/{row.agent}: {row.summary}" for row in rows)


def _handoff_module(kind: str, value: str, tasks: Sequence[Mapping[str, Any]]) -> str | None:
    if kind == "module":
        return value
    if kind == "task":
        hit = next((row for row in tasks if str(row["task_id"]) == value), None)
        if hit is None:
            return None
        name = str(hit.get("module") or "").strip()
        return name or None
    return None


def _render(parts: Mapping[str, Sequence[str]], kept: Mapping[str, int], selector: str) -> str:
    chunks: list[str] = []
    refs: list[str] = []
    for name in _DISPLAY:
        if name not in parts:
            continue
        if kept[name]:
            body = "\n".join(parts[name][: kept[name]]).strip()
            chunks.append(f"## {name}\n\n{body}\n")
        missing = len(parts[name]) - kept[name]
        if missing:
            count = f" ({missing} more {_TRIMMABLE[name]})" if name in _TRIMMABLE else ""
            refs.append(f"context {selector} --section {name}{count}")
    if refs:
        chunks.append(f"Omitted: {', '.join(refs)}\n")
    return "\n".join(chunks)


def _head_lines(lines: Sequence[str], chars: int) -> int:
    """How many leading lines fit in ``chars``."""
    used = 0
    for count, line in enumerate(lines):
        used += len(line) + 1
        if used > chars:
            return count
    return len(lines)


def _fit_whole_lines(
    parts: Mapping[str, Sequence[str]], kept: Mapping[str, int], selector: str, limit: int
) -> str:
    """The longest text that fits ``limit`` and cuts no line: whole ``context --section`` refs only.

    Drops the last refs first, then trailing sections, so a command is never printed half
    written and never names a section that is not shown.
    """
    chunks: list[str] = []
    refs: list[str] = []
    for name in _DISPLAY:
        if name not in parts:
            continue
        if kept[name]:
            body = "\n".join(parts[name][: kept[name]]).strip()
            chunks.append(f"## {name}\n\n{body}\n")
        missing = len(parts[name]) - kept[name]
        if missing:
            count = f" ({missing} more {_TRIMMABLE[name]})" if name in _TRIMMABLE else ""
            refs.append(f"context {selector} --section {name}{count}")
    for shown in range(len(refs), -1, -1):
        line = [f"Omitted: {', '.join(refs[:shown])}\n"] if shown else []
        text = "\n".join([*chunks, *line])
        if len(text) <= limit:
            return text
    while chunks:
        chunks.pop()
        text = "\n".join(chunks)
        if len(text) <= limit:
            return text
    return ""


def _fit(bodies: Mapping[str, str], budget: int, selector: str) -> Pack:
    parts = {
        name: bodies[name].strip().splitlines() for name in _DISPLAY if bodies.get(name, "").strip()
    }
    if budget < 1 or not parts:
        return Pack(text="", tokens=0, omitted=tuple(parts))
    limit = budget * 4
    kept = {name: len(lines) for name, lines in parts.items()}
    # What gives way, in order, and how many lines each step must leave.
    steps = (
        ("rules", _head_lines(parts.get("rules", []), limit // 4)),
        ("active", 0),
        ("knowledge", 0),
        ("module", 0),
        ("overview", 0),
        ("search", 0),
        ("rules", 0),
        ("handoffs", 0),
        ("open-work", 0),
    )
    for name, floor in steps:
        if len(_render(parts, kept, selector)) <= limit:
            break
        if name not in parts:
            continue
        low, high = floor, kept[name] if name in _TRIMMABLE else floor
        while low < high:
            middle = (low + high + 1) // 2
            kept[name] = middle
            if len(_render(parts, kept, selector)) <= limit:
                low = middle
            else:
                high = middle - 1
        kept[name] = low
    text = _render(parts, kept, selector)
    if len(text) > limit:
        text = _fit_whole_lines(parts, kept, selector, limit)
    omitted = tuple(name for name, lines in parts.items() if kept[name] < len(lines))
    return Pack(text=text, tokens=est_tokens(text), omitted=omitted)
