"""Shared pieces of the verb modules: argument types and the human identity check.

``--as`` is self-declared, so the CLI treats a claim to be the human as true only at
an interactive terminal. Agent tool shells and scripts have none.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from typing import Any

from agentplane.api.errors import ForbiddenError
from agentplane.domain.talk import HUMAN
from agentplane.services.roles import HumanVia

__all__ = ["AddParser", "json_list", "json_object", "require_human_terminal", "terminal_human"]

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


def terminal_human(actor: str) -> HumanVia | None:
    """``"terminal"`` when a person at an interactive terminal acts as ``human``.

    No identity at a terminal is the human. An agent identity never is.
    """
    if actor in ("", HUMAN) and sys.stdin.isatty():
        return "terminal"
    return None
