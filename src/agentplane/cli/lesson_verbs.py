"""``agentplane knowledge queue|keep|merge|drop|retire|undo|log``."""

from __future__ import annotations

import argparse
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from agentplane.cli.verbs import terminal_human
from agentplane.domain.lesson_rules import RULES
from agentplane.services.knowledge import KnowledgeStore
from agentplane.services.lesson_queue import LessonQueue

__all__ = ["add_parsers", "lesson_actor", "run"]


def add_parsers(sub: Any, add: Callable[..., argparse.ArgumentParser]) -> None:
    add(sub, "queue", help="List lessons that wait for a decision")
    add(sub, "log", help="List lesson actions, newest first")
    for name, text in (
        ("keep", "Keep a waiting lesson"),
        ("merge", "Merge a lesson into a kept one"),
        ("drop", "Drop a proposed lesson"),
        ("retire", "Retire a kept lesson"),
    ):
        parser = add(sub, name, help=text)
        parser.add_argument("--id", required=True)
        parser.add_argument("--rule", required=True, help=", ".join(RULES[name]))
        parser.add_argument("--reason", required=True, help="One sentence")
        if name == "keep":
            parser.add_argument("--lesson", default="", help="WHEN ... DO ... BECAUSE ...")
            parser.add_argument("--at", nargs="*", default=[], help="path or path:start-end")
        if name == "merge":
            parser.add_argument("--into", required=True)
    undo = add(sub, "undo", help="Undo a lesson action")
    undo.add_argument("--id", required=True, help="An action id from 'knowledge log'")
    undo.add_argument("--reason", required=True, help="One sentence")


def lesson_actor(args: argparse.Namespace, env: Mapping[str, str]) -> tuple[str, bool]:
    """``(actor, at_terminal)``: no identity at a terminal is the human."""
    actor = (getattr(args, "as_agent", None) or env.get("AGENT_PLANE_AGENT_ID") or "").strip()
    if terminal_human(actor) is not None:
        return "human", True
    if not actor:
        raise ValueError("agent identity required: pass --as <agent-id>")
    return actor, False


def run(args: argparse.Namespace, store: KnowledgeStore, root: Path, env: Mapping[str, str]) -> Any:
    if args.know_cmd == "queue":
        return LessonQueue(store, root).waiting()
    if args.know_cmd == "log":
        return LessonQueue(store, root).log()
    by, at_terminal = lesson_actor(args, env)
    queue = LessonQueue(store, root, at_terminal=at_terminal)
    if args.know_cmd == "undo":
        return queue.undo(args.id, by=by, reason=args.reason)
    said = {"by": by, "rule": args.rule, "reason": args.reason}
    if args.know_cmd == "keep":
        return queue.keep(args.id, lesson=args.lesson, at=args.at, **said)
    if args.know_cmd == "merge":
        return queue.merge(args.id, into=args.into, **said)
    if args.know_cmd == "drop":
        return queue.drop(args.id, **said)
    return queue.retire(args.id, **said)
