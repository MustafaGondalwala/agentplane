"""The end of ``agentplane init``: the search index, old lessons and protected files."""

from __future__ import annotations

import json
import logging
import shlex
import sqlite3
import sys
import time
from collections.abc import Callable, Sequence
from contextlib import nullcontext
from pathlib import Path
from typing import Any

from agentplane.domain import protected
from agentplane.domain.scan import ScanError
from agentplane.embeddings import get_provider
from agentplane.embeddings.host import LOCK_NAME, loads_local_model, memory_pressure, model_slot
from agentplane.services import index as index_service
from agentplane.services.clock import Clock, iso
from agentplane.services.knowledge import KnowledgeStore
from agentplane.services.lesson_import import ImportPlan, apply_import, plan_import
from agentplane.services.roles import HumanVia, change_setting
from agentplane.storage.db import read_connection, write_connection
from agentplane.storage.repo_paths import is_inside
from agentplane.storage.repositories.settings import get_setting

__all__ = ["lessons_source", "run_offers"]

_log = logging.getLogger(__name__)
_DEFAULT_LESSONS = Path("knowledge") / "entries.jsonl"
_LISTED = 20
_NO = frozenset({"", "n", "no", "none", "no thanks", "no thank you"})
_YES = frozenset({"y", "yes", "yes please"})
_NEXT_INDEX = "agentplane index"


def progress_line(every_s: float = 2.0) -> Callable[[int, int], None]:
    """Say on stderr how far an index run is, at most once each ``every_s`` seconds."""
    said = time.monotonic()

    def show(done: int, total: int) -> None:
        nonlocal said
        if time.monotonic() - said >= every_s:
            said = time.monotonic()
            sys.stderr.write(f"indexed {done} of {total} passages...\n")

    return show


def index_command(
    repo: Path, provider: str, *, config: Path | None = None, extra: Sequence[str] = ()
) -> str:
    """``agentplane index`` as it runs from any folder."""
    named = [] if config is None else ["--config", str(config.expanduser().resolve())]
    return shlex.join(["agentplane", *named, "index", str(repo), "--provider", provider, *extra])


def pause_note(pending: int, command: str, *, with_key: bool = False) -> str:
    """Why an index run stopped early, what still works and how to finish it."""
    left = "1 passage was" if pending == 1 else f"{pending} passages were"
    # A key is never printed, so the reader adds it; the command stays last, to copy.
    key = ", with your --openai-api-key added" if with_key else ""
    return (
        f"paused because the computer is low on memory: {left} not embedded for search by "
        f"meaning. Keyword search works now. To finish, free some memory and run this{key}: "
        f"{command}"
    )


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
    skip_index: bool,
    yes: bool,
    lock_dir: Path,
    ask: Callable[[str], str],
    ask_line: Callable[[str], str],
    human_via: HumanVia | None,
    clock: Clock,
    config: Path | None = None,
) -> dict[str, Any]:
    """Build the word index, then offer lessons and the protected list. None can fail init.

    The index is built without asking, with no model and no network; ``--index`` also
    embeds it for search by meaning, and ``--no-scan`` leaves it out. Questions are asked
    only in an interactive run without ``--yes``; lessons are imported only for a typed
    yes. The protected list is stored only from what the human types (``ask_line`` keeps
    its case).
    """
    asking = not yes and sys.stdin.isatty()
    index = _build_index(repo, lock_dir, meaning=build_index, skip=skip_index, config=config)
    result = {"index": index}
    if lessons is not None:
        result["lessons"] = _offer_lessons(repo, lessons, asking, ask, clock)
    result["protected"] = _offer_protected(repo, human_via if asking else None, ask_line, clock)
    return result


def _offer_protected(
    repo: Path, human_via: HumanVia | None, ask_line: Callable[[str], str], clock: Clock
) -> dict[str, Any]:
    """Ask the human which files decide who may do what. A list already set is kept."""
    state_dir = repo / ".agentplane"
    later = _shown(
        f"agentplane settings set {protected.SETTING} '<path,path>' "
        f"--project {shlex.quote(str(repo))}"
    )
    try:
        with read_connection(state_dir) as conn:
            held = get_setting(conn, protected.SETTING)
        if held:
            return {"paths": list(protected.parse_protected_list(held))}
        if human_via is None:
            sys.stderr.write(f"protected files not set. next, the human in a terminal: {later}\n")
            return {"paths": [], "next": later}
        paths = _ask_protected(state_dir, ask_line)
        if not paths:
            sys.stderr.write(f"no protected files of your own. to add some later: {later}\n")
            return {"paths": [], "next": later}
        with write_connection(state_dir) as conn:
            change_setting(
                conn,
                protected.SETTING,
                ",".join(paths),
                human_via=human_via,
                now=iso(clock()),
            )
    except (OSError, ValueError, sqlite3.Error) as exc:
        _log.warning("init could not set the protected files: %s", exc)
        sys.stderr.write(_shown(f"protected files not set ({exc}). next: {later}") + "\n")
        return {"paths": [], "next": later, "detail": str(exc)}
    return {"paths": list(paths)}


def _ask_protected(state_dir: Path, ask_line: Callable[[str], str]) -> tuple[str, ...]:
    proposal = protected.propose_protected(_scanned(state_dir))
    sys.stderr.write(
        "A change to a protected file is always big work. Rule files, CI, secrets, migrations,\n"
        "dependencies and login code are protected in every project.\n"
    )
    if proposal:
        sys.stderr.write("These may also decide who may do what (roles, rights, access):\n")
        for path in proposal:
            sys.stderr.write(_shown(f"  {path}") + "\n")
    take = "y takes the list above, or " if proposal else ""
    question = f"Which files decide who may do what? ({take}paths with commas, Enter for none) "
    for _ in range(2):
        answer = ask_line(question)
        word = answer.strip("\"' .!").lower()
        if word in _NO:
            return ()
        if word in _YES:
            return tuple(proposal)
        listed = answer.replace('"', "").replace("'", "")
        if not any(_is_several(item.strip()) for item in listed.split(",")):
            return protected.parse_protected_list(listed)
        question = "Separate paths with commas. Which files? (Enter for none) "
    return ()


def _is_several(item: str) -> bool:
    """True for an item that looks like more than one path: it holds a space or ``;``."""
    return any(char.isspace() or char == ";" for char in item)


def _scanned(state_dir: Path) -> list[str]:
    """The files the scan found; none when there was no scan."""
    path = state_dir / "scan.json"
    if not path.is_file() or not is_inside(state_dir, path):
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return [str(item["path"]) for item in data["files"] if not item.get("excluded")]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        _log.warning("init could not read the scan: %s", exc)
        return []


def _said_yes(answer: str) -> bool:
    return answer in {"y", "yes"}


def _build_index(
    repo: Path, lock_dir: Path, *, meaning: bool, skip: bool, config: Path | None
) -> dict[str, Any]:
    if skip and not meaning:
        sys.stderr.write(f"search index not built. next: {_NEXT_INDEX}\n")
        return {"built": False, "next": _NEXT_INDEX}
    try:
        # ``none`` is words only: nothing is downloaded, loaded or sent.
        provider = get_provider("auto" if meaning else "none")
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
                progress=progress_line(),
            )
        if counts["paused"]:
            again = index_command(repo, provider.name, config=config)
            counts["note"] = pause_note(counts["pending"], again)
            sys.stderr.write(_shown(counts["note"]) + "\n")
    except (OSError, RuntimeError, ScanError, ValueError, sqlite3.Error) as exc:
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
