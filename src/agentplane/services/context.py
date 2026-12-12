"""Context pack: rules, the module brief, open work, and handoffs inside a budget.

The estimator is ``len(text) // 4``. A section that does not fit is dropped and
named ``context --section <name>``. That omitted list is part of the text and
counts toward the budget. Rules are dropped before the module brief, handoffs
before open work, so a long rules file does not crowd out the work.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agentplane.domain.modules import Module, ModuleMap, ModuleMapError, parse_modules
from agentplane.services.checkpoints import list_checkpoints
from agentplane.storage.db import DatabaseNotFoundError, read_connection
from agentplane.storage.repo_paths import is_inside
from agentplane.storage.repositories import agents as agent_repo
from agentplane.storage.repositories import sessions as session_repo
from agentplane.storage.repositories import talk as talk_repo
from agentplane.storage.repositories import tickets as ticket_repo
from agentplane.storage.repositories import workflow as workflow_repo

__all__ = [
    "ContextError",
    "Pack",
    "est_tokens",
    "for_registration",
    "for_session_start",
    "pack",
]

_log = logging.getLogger(__name__)

_DISPLAY: tuple[str, ...] = ("rules", "module", "open-work", "handoffs")
_DROP_FIRST: tuple[str, ...] = ("rules", "module", "handoffs", "open-work")
_SELECTORS: tuple[str, ...] = ("module", "role", "task")
_DEFAULT_BUDGET = 4000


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
    root: Path,
    state_dir: Path,
) -> Pack:
    """Build a pack for ``agent`` from ``root`` and the plane database in ``state_dir``.

    Pass exactly one of ``module``, ``role``, or ``task``. ``budget`` is a token
    ceiling (default 4000). A missing ``.agentplane/modules.toml`` is one line in
    the module section, not an error. A missing database is one line in open work.
    """
    if not isinstance(agent, str) or not agent.strip():
        raise ContextError("agent is required")
    root = _require_path(root, "root")
    state_dir = _require_path(state_dir, "state_dir")
    if type(budget) is not int or budget < 0:
        raise ContextError("budget must be a non-negative int")
    kind, value = _one_selector(module, role, task)
    tasks, tickets, threads, database_missing = _open_rows(state_dir, agent)
    bodies = {
        "rules": _rules(root),
        "module": _module_body(root, kind, value, tasks),
        "open-work": _open_work(kind, value, tasks, tickets, threads, database_missing),
        "handoffs": _handoffs(root, kind, value, tasks),
    }
    return _fit(bodies, budget)


def for_registration(
    agent: str,
    *,
    role: str | None = None,
    module: str | None = None,
    root: Path,
    state_dir: Path,
    budget: int = _DEFAULT_BUDGET,
) -> Pack:
    """Pack for ``agent register`` and ``bind``.

    ``module`` wins when it is set. Otherwise the pack uses ``role``, or
    ``coding`` when no role is given. The caller puts ``text``, ``tokens``,
    and ``omitted`` on the command result.
    """
    if isinstance(module, str) and module.strip():
        return pack(agent, module=module.strip(), budget=budget, root=root, state_dir=state_dir)
    chosen = role.strip() if isinstance(role, str) and role.strip() else "coding"
    return pack(agent, role=chosen, budget=budget, root=root, state_dir=state_dir)


def for_session_start(
    session_id: str,
    *,
    root: Path,
    state_dir: Path,
    budget: int = _DEFAULT_BUDGET,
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
    return pack(agent, role=role, budget=budget, root=root, state_dir=state_dir)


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


def _read_modules(root: Path) -> ModuleMap | str:
    """Return the parsed map, or a single reference line when the file is missing or bad."""
    path = root / ".agentplane" / "modules.toml"
    if not path.is_file():
        return "modules.toml is not in this repo"
    if not is_inside(root, path):
        _log.warning("modules.toml at %s leads outside the repository; not read", path)
        return "modules.toml could not be read"
    try:
        text = path.read_text(encoding="utf-8")
        return parse_modules(text)
    except (OSError, UnicodeError, ModuleMapError) as exc:
        _log.warning("modules.toml unreadable at %s: %s", path, exc)
        return "modules.toml could not be read"


def _brief(module: Module) -> str:
    return "\n".join(
        [
            module.title,
            f"role: {module.role}",
            f"lead: {module.lead}",
            f"summary: {module.summary}",
            f"paths: {', '.join(module.paths)}",
            f"docs: {', '.join(module.docs)}",
            f"entry: {', '.join(module.entry)}",
            f"tests: {', '.join(module.tests)}",
            f"outputs: {', '.join(module.outputs)}",
            f"scopes: {', '.join(module.scopes)}",
            f"depends_on: {', '.join(module.depends_on)}",
            "symbols: lane D",
        ]
    )


def _module_body(root: Path, kind: str, value: str, tasks: Sequence[Mapping[str, Any]]) -> str:
    loaded = _read_modules(root)
    if isinstance(loaded, str):
        return loaded
    if kind == "role":
        matched = [item for item in loaded.modules if item.role == value]
        if not matched:
            return f"modules.toml has no module for role {value}"
        return "\n\n".join(_brief(item) for item in matched)
    name = value
    if kind == "task":
        hit = next((row for row in tasks if str(row["task_id"]) == value), None)
        module_name = "" if hit is None else str(hit.get("module") or "").strip()
        if not module_name:
            return f"{value} has no module brief"
        name = module_name
    found = loaded.get(name)
    if found is None:
        return f"modules.toml has no module {name}"
    return _brief(found)


def _open_rows(
    state_dir: Path, agent: str
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], bool]:
    try:
        with read_connection(state_dir) as conn:
            return (
                workflow_repo.tasks_for_agent_sync(conn, agent),
                ticket_repo.inbox_tickets(conn, agent),
                talk_repo.inbox_threads(conn, agent),
                False,
            )
    except DatabaseNotFoundError:
        _log.info("plane database is missing in %s", state_dir)
        return [], [], [], True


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
        return "plane.db is not in this state dir"
    lines: list[str] = []
    matched = False
    for row in tasks:
        if not _task_matches(row, kind, value):
            continue
        matched = True
        lines.append(f"{row['task_id']} [{row['state']}] {row['title']}")
    if kind == "task" and not matched:
        lines.append(f"{value} is not in this agent's open work")
    for row in tickets:
        lines.append(f"{row['ticket_id']} [{row['state']}] {row['title']}")
    for row in threads:
        lines.append(f"{row['thread_id']} [{row['kind']}] {row['subject']}")
    return "\n".join(lines) if lines else "none"


def _handoffs(root: Path, kind: str, value: str, tasks: Sequence[Mapping[str, Any]]) -> str:
    """Latest checkpoints for the selected module (or none for a bare role pack)."""
    module_name = _handoff_module(kind, value, tasks)
    if module_name is None:
        return "none"
    rows = list_checkpoints(root, module=module_name, limit=3)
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


def _render(bodies: Mapping[str, str], included: Sequence[str], omitted: Sequence[str]) -> str:
    kept = set(included)
    chunks: list[str] = []
    for name in _DISPLAY:
        if name not in kept:
            continue
        chunks.append(f"## {name}\n\n{bodies[name].strip()}\n")
    if omitted:
        refs = ", ".join(f"context --section {name}" for name in omitted)
        chunks.append(f"Omitted: {refs}\n")
    return "\n".join(chunks)


def _fit(bodies: Mapping[str, str], budget: int) -> Pack:
    present = [name for name in _DROP_FIRST if bodies.get(name, "").strip()]
    if budget < 1 or not present:
        return Pack(text="", tokens=0, omitted=tuple(present))
    limit = budget * 4
    included = list(present)
    while True:
        omitted = tuple(name for name in _DISPLAY if name in present and name not in included)
        text = _render(bodies, included, omitted)
        if len(text) <= limit:
            return Pack(text=text, tokens=est_tokens(text), omitted=omitted)
        if not included:
            text = text[:limit]
            return Pack(text=text, tokens=est_tokens(text), omitted=omitted)
        included.pop(0)
