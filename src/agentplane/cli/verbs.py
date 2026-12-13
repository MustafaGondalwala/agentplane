"""Shared pieces of the verb modules: argument types and the human identity check.

``--as`` is self-declared, so the CLI treats a claim to be the human as true only at
an interactive terminal. Agent tool shells and scripts have none.
"""

from __future__ import annotations

import argparse
import json
import math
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


_MAX_MINUTES = 525_600.0


def minutes_value(raw: str) -> float:
    """Argparse type: minutes as a number, with an optional m, min or mins suffix (5, 5m, 5 min)."""
    text = raw.strip().lower()
    for suffix in ("minutes", "mins", "min", "m"):
        if text.endswith(suffix):
            text = text[: -len(suffix)].strip()
            break
    try:
        value = float(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            f"minutes must be a number such as 5 or 5m, not {raw!r}"
        ) from exc
    if not math.isfinite(value) or value <= 0:
        raise argparse.ArgumentTypeError(f"minutes must be more than 0, not {raw!r}")
    if value > _MAX_MINUTES:
        raise argparse.ArgumentTypeError(f"minutes must be at most one year (525600), not {raw!r}")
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
