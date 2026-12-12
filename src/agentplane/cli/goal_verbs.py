"""``agentplane goal`` verbs over ``WorkflowEngine`` (docs/design/cli.md)."""

from __future__ import annotations

import argparse
from typing import Any

from agentplane.cli.verbs import AddParser, require_human_terminal
from agentplane.domain.workflow import GOAL_STATUSES
from agentplane.services.workflow import WorkflowEngine

__all__ = ["add_parsers", "create"]


def add_parsers(add: AddParser, sub: Any) -> None:
    """Register the verbs on the ``goal`` subparsers."""
    sp = add(sub, "create", help="Create a goal")
    sp.add_argument("--title", required=True)
    sp.add_argument("--description", default="")
    sp.add_argument("--priority", type=int, default=2)
    sp.add_argument(
        "--accept", action="append", default=[], help="Acceptance criterion; repeat for more"
    )
    sp.add_argument("--parent", default=None, help="Parent goal id")

    sp = add(sub, "list", help="List goals with their task progress")
    sp.add_argument("--status", default=None, choices=GOAL_STATUSES)


def create(args: argparse.Namespace, wf: WorkflowEngine, *, actor: str) -> dict[str, Any]:
    """Create a goal as ``actor``."""
    require_human_terminal(actor)
    return wf.create_goal(
        args.title,
        description=args.description,
        parent_id=args.parent,
        priority=args.priority,
        acceptance=list(args.accept),
        created_by=actor,
    )
