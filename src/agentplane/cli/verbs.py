"""Shared pieces of the verb modules: argument types and the human-only checks.

``--as`` is self-declared, so the CLI treats a claim to be the human as true only at
an interactive terminal. Agent tool shells and scripts have none.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable, Mapping
from typing import Any

from agentplane.api.errors import ForbiddenError
from agentplane.domain.talk import HUMAN

__all__ = ["AddParser", "confirm_human", "json_list", "json_object", "require_human_terminal"]

AddParser = Callable[..., argparse.ArgumentParser]


def json_list(raw: str) -> list[Any]:
    """Argparse type: a JSON array."""
    try:
        value = json.loads(raw)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"not valid JSON: {exc}") from exc
    if not isinstance(value, list):
        raise argparse.ArgumentTypeError("expected a JSON array")
    return value


def json_object(raw: str) -> dict[str, Any]:
    """Argparse type: a JSON object."""
    try:
        value = json.loads(raw)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"not valid JSON: {exc}") from exc
    if not isinstance(value, dict):
        raise argparse.ArgumentTypeError("expected a JSON object")
    return value


def require_human_terminal(actor: str) -> str:
    """Return ``actor``; refuse the ``human`` identity without an interactive terminal."""
    if actor == HUMAN and not sys.stdin.isatty():
        raise ForbiddenError("acting as 'human' needs an interactive terminal")
    return actor


def confirm_human(
    as_agent: str | None, env: Mapping[str, str], *, confirm: str, prompt: str
) -> None:
    """Allow a human-only action: no agent identity, a terminal, and a typed confirmation."""
    for name in (as_agent, env.get("AGENT_PLANE_AGENT_ID")):
        claimed = (name or "").strip()
        if claimed and claimed != HUMAN:
            raise ForbiddenError(f"only the human can do this; this session acts as {claimed!r}")
    if not sys.stdin.isatty():
        raise ForbiddenError(
            "only the human can do this: run it in an interactive terminal or use the dashboard"
        )
    sys.stderr.write(f"{prompt}\nType {confirm} to confirm: ")
    sys.stderr.flush()
    if sys.stdin.readline().strip() != confirm:
        raise ForbiddenError("not confirmed; nothing was recorded")
