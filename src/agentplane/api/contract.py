"""Committed REST /v1 catalogue (docs/design/api.md §6, docs/testing.md §7)."""

from __future__ import annotations

from typing import Any

from agentplane.api.errors import (
    AckRequiredError,
    ConflictError,
    DaemonUnreachableError,
    ForbiddenError,
    GateRequiredError,
    InternalError,
    InvalidStatusError,
    InvalidTransitionError,
    NotFoundError,
    ProjectMismatchError,
    ProjectRequiredError,
    UnauthorizedError,
)

__all__ = ["api_v1_contract"]

_ERROR_TYPES = (
    UnauthorizedError,
    ForbiddenError,
    ProjectRequiredError,
    ProjectMismatchError,
    NotFoundError,
    InvalidStatusError,
    AckRequiredError,
    InvalidTransitionError,
    GateRequiredError,
    ConflictError,
    InternalError,
    DaemonUnreachableError,
)

_ROUTES: tuple[dict[str, str], ...] = (
    {"method": "GET", "path": "/v1/health"},
    {"method": "GET", "path": "/v1/projects"},
    {"method": "POST", "path": "/v1/projects"},
    {"method": "GET", "path": "/v1/projects/{project}"},
    {"method": "GET", "path": "/v1/projects/{project}/agents"},
    {"method": "POST", "path": "/v1/projects/{project}/agents"},
    {"method": "POST", "path": "/v1/projects/{project}/agents/{agent}/actions/heartbeat"},
    {"method": "GET", "path": "/v1/projects/{project}/threads"},
    {"method": "POST", "path": "/v1/projects/{project}/threads"},
    {"method": "GET", "path": "/v1/projects/{project}/threads/{thread}"},
    {"method": "POST", "path": "/v1/projects/{project}/threads/{thread}/replies"},
    {"method": "POST", "path": "/v1/projects/{project}/threads/{thread}/actions/close"},
    {"method": "POST", "path": "/v1/projects/{project}/threads/{thread}/actions/extend"},
    {"method": "GET", "path": "/v1/projects/{project}/tickets"},
    {"method": "POST", "path": "/v1/projects/{project}/tickets"},
    {"method": "POST", "path": "/v1/projects/{project}/tickets/concerns"},
    {"method": "GET", "path": "/v1/projects/{project}/tickets/{ticket}"},
    {"method": "POST", "path": "/v1/projects/{project}/tickets/{ticket}/actions/{action}"},
    {"method": "POST", "path": "/v1/projects/{project}/work"},
    {"method": "GET", "path": "/v1/projects/{project}/work/ready"},
    {"method": "POST", "path": "/v1/projects/{project}/work/{item}/assign"},
    {"method": "POST", "path": "/v1/projects/{project}/work/{item}/packet"},
    {"method": "POST", "path": "/v1/projects/{project}/work/{item}/block"},
    {"method": "GET", "path": "/v1/projects/{project}/tasks"},
    {"method": "POST", "path": "/v1/projects/{project}/tasks"},
    {"method": "GET", "path": "/v1/projects/{project}/tasks/{task}"},
    {"method": "POST", "path": "/v1/projects/{project}/tasks/{task}/actions/{action}"},
    {"method": "GET", "path": "/v1/projects/{project}/tasks/{task}/pulls"},
    {"method": "POST", "path": "/v1/projects/{project}/tasks/{task}/pulls"},
    {
        "method": "POST",
        "path": "/v1/projects/{project}/tasks/{task}/pulls/{number}/actions/verdict",
    },
    {"method": "GET", "path": "/v1/projects/{project}/gates"},
    {"method": "POST", "path": "/v1/projects/{project}/gates/{gate}/actions/decide"},
    {"method": "GET", "path": "/v1/projects/{project}/settings"},
    {"method": "POST", "path": "/v1/projects/{project}/settings"},
    {"method": "GET", "path": "/v1/projects/{project}/events"},
    {"method": "GET", "path": "/v1/projects/{project}/health"},
    {"method": "GET", "path": "/v1/projects/{project}/controller"},
    {"method": "POST", "path": "/v1/projects/{project}/controller/actions/quarantine"},
    {"method": "POST", "path": "/v1/auth/pair"},
    {"method": "POST", "path": "/mcp/{project}"},
)


def api_v1_contract() -> dict[str, Any]:
    """Return the v1 route and error catalogue compared to the snapshot fixture."""
    return {
        "version": "v1",
        "errors": [
            {"code": err.code, "http": err.http_status, "cli_exit": err.cli_exit}
            for err in _ERROR_TYPES
        ],
        "routes": [dict(route) for route in _ROUTES],
    }
