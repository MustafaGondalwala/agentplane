"""The goal fields that REST and MCP both read from a JSON object."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from agentplane.api.errors import InvalidStatusError, InvalidTransitionError
from agentplane.domain.talk import HUMAN
from agentplane.domain.workflow import GOAL_STATUSES

__all__ = ["goal_arguments", "goal_status"]


def _text(body: Mapping[str, Any], name: str) -> str:
    value = body.get(name)
    if value is None:
        return ""
    if not isinstance(value, str):
        raise InvalidTransitionError(f"{name} must be a string or null")
    return value


def goal_arguments(body: Mapping[str, Any]) -> dict[str, Any]:
    """Keyword arguments for ``WorkflowEngine.create_goal``, without ``created_by``.

    A field of the wrong JSON type is refused before it reaches the database.
    ``owner`` is who the goal is for, not who is calling, so it defaults to the human.
    """
    priority = body.get("priority")
    if priority is not None and type(priority) is not int:
        raise InvalidTransitionError("priority must be an integer or null")
    acceptance = body.get("acceptance")
    if acceptance is not None and not (
        isinstance(acceptance, list) and all(isinstance(item, str) for item in acceptance)
    ):
        raise InvalidTransitionError("acceptance must be a list of strings or null")
    return {
        "title": _text(body, "title"),
        "description": _text(body, "description"),
        "parent_id": _text(body, "parent_id") or None,
        "owner": _text(body, "owner") or HUMAN,
        "priority": priority or 2,
        "acceptance": acceptance or [],
    }


def goal_status(value: object) -> str | None:
    """The status filter of a goal list; ``None`` lists every goal."""
    if value is None:
        return None
    if not isinstance(value, str) or value not in GOAL_STATUSES:
        raise InvalidStatusError(
            f"goal status must be one of {GOAL_STATUSES}",
            details={"allowed": list(GOAL_STATUSES)},
        )
    return value
