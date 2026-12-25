"""The submit-plan fields that REST and MCP both read from a JSON object."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from agentplane.api.errors import InvalidTransitionError

__all__ = ["plan_arguments"]

_LIST_FIELDS = ("steps", "inputs", "outputs", "test_plan", "files_to_touch", "risks")
_FLAGS = ("require_spec", "no_code_changes")


def plan_arguments(body: Mapping[str, Any]) -> dict[str, Any]:
    """Keyword arguments for ``WorkflowEngine.submit_plan``.

    A flag that is not a JSON boolean is refused, so that ``"false"`` cannot turn
    a check on and ``0`` cannot turn one off.
    """
    fields: dict[str, Any] = {name: list(body.get(name) or []) for name in _LIST_FIELDS}
    fields["summary"] = str(body.get("summary") or "")
    # The five plain parts (task_18afcd8d70); anything but an object counts as none.
    parts = body.get("parts")
    fields["parts"] = dict(parts) if isinstance(parts, Mapping) else {}
    for flag in _FLAGS:
        value = body.get(flag, False)
        if not isinstance(value, bool):
            raise InvalidTransitionError(f"{flag} must be true or false")
        fields[flag] = value
    return fields
