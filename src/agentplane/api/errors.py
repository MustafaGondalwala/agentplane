"""Typed API error hierarchy and uniform JSON error envelope (docs/design/api.md §3)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

__all__ = [
    "AckRequiredError",
    "ApiError",
    "ConfigUnreadableError",
    "ConflictError",
    "DaemonUnreachableError",
    "ForbiddenError",
    "GateRequiredError",
    "InternalError",
    "InvalidStatusError",
    "InvalidTransitionError",
    "NotFoundError",
    "ProjectMismatchError",
    "ProjectRequiredError",
    "RateLimitedError",
    "UnauthorizedError",
    "error_envelope",
]


class ApiError(Exception):
    """Base typed error mapped to an HTTP status, CLI exit code, and JSON error envelope."""

    code: str = "internal"
    http_status: int = 500
    cli_exit: int = 1

    def __init__(
        self,
        message: str,
        *,
        details: dict[str, Any] | None = None,
        code: str | None = None,
        http_status: int | None = None,
        cli_exit: int | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.details: dict[str, Any] = details or {}
        if code is not None:
            self.code = code
        if http_status is not None:
            self.http_status = http_status
        if cli_exit is not None:
            self.cli_exit = cli_exit


class UnauthorizedError(ApiError):
    code = "unauthorized"
    http_status = 401


class ConfigUnreadableError(ApiError):
    """The user config is there but this process may not use it, as in an app's sandbox."""

    code = "config_unreadable"


class ForbiddenError(ApiError):
    code = "forbidden"
    http_status = 403


class ProjectRequiredError(ApiError):
    code = "project_required"
    http_status = 400
    cli_exit = 66


class ProjectMismatchError(ApiError):
    code = "project_mismatch"
    http_status = 409
    cli_exit = 65


class NotFoundError(ApiError):
    code = "not_found"
    http_status = 404


class InvalidStatusError(ApiError):
    code = "invalid_status"
    http_status = 422


class AckRequiredError(ApiError):
    code = "ack_required"
    http_status = 422


class InvalidTransitionError(ApiError):
    code = "invalid_transition"
    http_status = 409


class GateRequiredError(ApiError):
    code = "gate_required"
    http_status = 409


class ConflictError(ApiError):
    code = "conflict"
    http_status = 409


class RateLimitedError(ApiError):
    code = "rate_limited"
    http_status = 429


class UpgradeFailedError(ApiError):
    """A migration did not start: the copy before it failed. Nothing was migrated or changed."""

    code = "upgrade_failed"
    http_status = 503
    cli_exit = 1


class SchemaNewerError(ApiError):
    """The project database was written by a newer agentplane; nothing was changed."""

    code = "schema_newer"
    http_status = 409
    cli_exit = 1


class SchemaOlderError(ApiError):
    """The project database is older than this agentplane; run agentplane upgrade."""

    code = "schema_older"
    http_status = 409
    cli_exit = 1


class InternalError(ApiError):
    code = "internal"
    http_status = 500


class DaemonUnreachableError(ApiError):
    """The daemon did not answer and ``--no-fallback`` forbids the direct database path."""

    code = "daemon_unreachable"
    http_status = 503
    cli_exit = 67


def error_envelope(err: ApiError, *, project: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Build the uniform error JSON payload from ``docs/design/api.md`` §3."""
    return {
        "error": {
            "code": err.code,
            "message": err.message,
            "details": dict(err.details),
        },
        "project": dict(project) if project is not None else None,
    }
