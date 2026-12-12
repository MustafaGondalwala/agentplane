"""``agentplane thread extend`` and ``agentplane bus poll|recent`` (docs/design/cli.md)."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

from agentplane.cli.verbs import AddParser, require_human_terminal
from agentplane.services import bus
from agentplane.services.clock import Clock, iso
from agentplane.services.talk import Talk
from agentplane.storage.db import database_file, read_connection, write_connection
from agentplane.storage.repositories import events

__all__ = ["add_parsers", "extend", "poll", "recent"]


def add_parsers(add: AddParser, thread_sub: Any, bus_sub: Any) -> None:
    """Register ``thread extend``, ``bus poll`` and ``bus recent``."""
    sp = add(thread_sub, "extend", help="Master or human: resume a paused thread")
    sp.add_argument("--id", required=True)
    sp.add_argument("--rounds", type=int, default=20, help="Extra rounds")
    sp.add_argument("--minutes", type=float, default=30.0, help="New deadline if expired")
    sp.add_argument("--note", default="")

    sp = add(bus_sub, "poll", help="Events addressed to --as that it has not read")
    sp.add_argument("--since", type=int, default=None, help="Sequence number to read after")
    sp.add_argument("--channel", action="append", default=[])
    sp.add_argument("--task", default=None)
    sp.add_argument("--limit", type=int, default=50)
    sp.add_argument("--advance", action="store_true", help="Move the read cursor")

    sp = add(bus_sub, "recent", help="The latest events of the project; moves no cursor")
    sp.add_argument("--limit", type=int, default=20)


def extend(args: argparse.Namespace, talk: Talk, *, actor: str) -> Any:
    """Resume a paused thread. ``Talk`` allows only a master or the human."""
    require_human_terminal(actor)
    return talk.extend(
        args.id, actor, extra_rounds=args.rounds, extra_minutes=args.minutes, note=args.note
    )


def poll(args: argparse.Namespace, state_dir: Path, *, actor: str, clock: Clock) -> Any:
    """Return unread events for ``actor``; move its cursor only with ``--advance``."""
    if args.advance:
        require_human_terminal(actor)
    elif not database_file(state_dir).exists():
        return {"agent_id": actor, "unread_count": 0, "events": []}
    connect = write_connection if args.advance else read_connection
    with connect(state_dir) as conn:
        return bus.poll(
            conn,
            actor,
            now=iso(clock()),
            since_seq=args.since,
            channels=args.channel,
            task_id=args.task,
            limit=args.limit,
            advance_cursor=args.advance,
        )


def recent(args: argparse.Namespace, state_dir: Path) -> Any:
    """Return the last ``--limit`` events, oldest first."""
    if not database_file(state_dir).exists():
        return []
    limit = max(1, args.limit)
    with read_connection(state_dir) as conn:
        after = max(0, events.latest_seq(conn) - limit)
        return events.list_after_seq(conn, from_seq=after, limit=limit)
