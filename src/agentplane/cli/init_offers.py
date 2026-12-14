"""The two offers at the end of ``agentplane init``: the search index and old lessons."""

from __future__ import annotations

import logging
import shlex
import sqlite3
import sys
from collections.abc import Callable
from contextlib import nullcontext
from pathlib import Path
from typing import Any

from agentplane.embeddings import get_provider
from agentplane.embeddings.host import LOCK_NAME, loads_local_model, memory_pressure, model_slot
from agentplane.services import index as index_service
from agentplane.services.clock import Clock
from agentplane.services.knowledge import KnowledgeStore
from agentplane.services.lesson_import import ImportPlan, apply_import, plan_import
from agentplane.storage.repo_paths import is_inside

__all__ = ["lessons_source", "run_offers"]

_log = logging.getLogger(__name__)
_DEFAULT_LESSONS = Path("knowledge") / "entries.jsonl"
_LISTED = 20
_NEXT_INDEX = "agentplane index"


def lessons_source(repo: Path, given: str | None, cwd: Path) -> Path | None:
    """The lessons file to offer: ``given``, else the repository's own, else none.

    A ``given`` file that does not exist is refused here, before init writes anything.
    """
    if given:
        source = cwd / Path(given).expanduser()
        if not source.is_file():
            raise ValueError(f"lessons file not found: {source}")
        return source
    default = repo / _DEFAULT_LESSONS
    return default if default.is_file() and is_inside(repo, default) else None


def run_offers(
    repo: Path,
    *,
    lessons: Path | None,
    build_index: bool,
    yes: bool,
    lock_dir: Path,
    ask: Callable[[str], str],
    clock: Clock,
) -> dict[str, Any]:
    """Offer the index, then the lessons. Neither can make init fail.

    Questions are asked only in an interactive run without ``--yes``. The index is
    also built for ``--index``; lessons are imported only for a typed yes.
    """
    asking = not yes and sys.stdin.isatty()
    result = {"index": _offer_index(repo, lock_dir, build_index, asking, ask)}
    if lessons is not None:
        result["lessons"] = _offer_lessons(repo, lessons, asking, ask, clock)
    return result


def _said_yes(answer: str) -> bool:
    return answer in {"y", "yes"}


def _offer_index(
    repo: Path, lock_dir: Path, build: bool, asking: bool, ask: Callable[[str], str]
) -> dict[str, Any]:
    if not build and not (asking and _said_yes(ask("Build the search index now? [y/N] "))):
        sys.stderr.write(f"search index not built. next: {_NEXT_INDEX}\n")
        return {"built": False, "next": _NEXT_INDEX}
    try:
        provider = get_provider("auto")
        local = loads_local_model(provider.name)
        with model_slot(lock_dir / LOCK_NAME) if local else nullcontext(True) as free:
            if not free:
                sys.stderr.write(f"another local model job is running. next: {_NEXT_INDEX}\n")
                return {"built": False, "next": _NEXT_INDEX}
            sys.stderr.write(f"building the search index (provider: {provider.name})...\n")
            counts = index_service.sync_index(
                repo,
                state_dir=repo / ".agentplane",
                provider=provider,
                should_pause=memory_pressure if local else None,
            )
    except (OSError, RuntimeError, ValueError, sqlite3.Error) as exc:
        _log.warning("init could not build the search index: %s", exc)
        sys.stderr.write(f"search index not built ({exc}). next: {_NEXT_INDEX}\n")
        return {"built": False, "next": _NEXT_INDEX, "detail": str(exc)}
    return {"built": True, "provider": provider.name, **counts}


def _offer_lessons(
    repo: Path, source: Path, asking: bool, ask: Callable[[str], str], clock: Clock
) -> dict[str, Any]:
    state_dir = repo / ".agentplane"
    store = KnowledgeStore(state_dir / "knowledge", state_dir, clock=clock)
    # The repository is named: run from another folder, a bare init would set up that folder.
    later = _shown(f"agentplane init {shlex.quote(str(repo))} --lessons {shlex.quote(str(source))}")
    try:
        plan = plan_import(source, root=repo, store=store, clock=clock)
        _show(source, plan)
        summary: dict[str, Any] = {
            "source": str(source),
            "imported": 0,
            "already_present": plan.present,
            "refused": len(plan.refused),
        }
        if not plan.accepted:
            return summary
        if not asking:
            sys.stderr.write(f"lessons not imported. next, in a terminal: {later}\n")
            return {**summary, "next": later}
        if _said_yes(ask(f"Import {len(plan.accepted)} lessons? [y/N] ")):
            summary["imported"] = apply_import(plan, store)
        else:
            sys.stderr.write(f"lessons not imported. next: {later}\n")
            summary["next"] = later
    except (OSError, ValueError, sqlite3.Error) as exc:
        _log.warning("init could not import lessons from %s: %s", source, exc)
        sys.stderr.write(f"lessons not imported ({_shown(str(exc))})\n")
        return {"source": str(source), "imported": 0, "detail": str(exc)}
    return summary


def _show(source: Path, plan: ImportPlan) -> None:
    sys.stderr.write(
        f"Lessons in {_shown(str(source))}: {len(plan.accepted)} can be imported, "
        f"{len(plan.refused)} refused, {plan.present} already here.\n"
    )
    for item in plan.refused[:_LISTED]:
        name = f" {item.entry_id}" if item.entry_id else ""
        sys.stderr.write(_shown(f"  refused line {item.line}{name}: {item.reason}") + "\n")
    if len(plan.refused) > _LISTED:
        sys.stderr.write(f"  and {len(plan.refused) - _LISTED} more refused\n")
    if plan.unhashed:
        sys.stderr.write(
            f"  {plan.unhashed} stored no line hash: their evidence is taken as it reads now.\n"
        )


def _shown(text: str) -> str:
    """``text`` from a file, safe to print: no control characters."""
    return "".join(char if char.isprintable() else "?" for char in text)
