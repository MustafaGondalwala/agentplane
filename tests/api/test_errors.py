"""Tests for typed API errors and uniform JSON error envelope (api/errors.py)."""

from __future__ import annotations

from agentplane.api.errors import (
    AckRequiredError,
    ConflictError,
    ForbiddenError,
    GateRequiredError,
    InternalError,
    InvalidStatusError,
    InvalidTransitionError,
    NotFoundError,
    ProjectMismatchError,
    ProjectRequiredError,
    UnauthorizedError,
    error_envelope,
)


def test_error_codes_and_http_statuses() -> None:
    cases = [
        (UnauthorizedError("bad token"), "unauthorized", 401, 1),
        (ForbiddenError("bad origin"), "forbidden", 403, 1),
        (ProjectRequiredError("missing"), "project_required", 400, 66),
        (ProjectMismatchError("mismatch"), "project_mismatch", 409, 65),
        (NotFoundError("missing id"), "not_found", 404, 1),
        (InvalidStatusError("bad status"), "invalid_status", 422, 1),
        (AckRequiredError("need eta"), "ack_required", 422, 1),
        (InvalidTransitionError("bad move"), "invalid_transition", 409, 1),
        (GateRequiredError("need gate"), "gate_required", 409, 1),
        (ConflictError("stale"), "conflict", 409, 1),
        (InternalError("boom"), "internal", 500, 1),
    ]
    for err, code, status, cli_exit in cases:
        assert err.code == code
        assert err.http_status == status
        assert err.cli_exit == cli_exit


def test_error_envelope_shape() -> None:
    err = InvalidStatusError("bad", details={"allowed": ["idle", "busy", "blocked"]})
    env = error_envelope(err, project={"id": "demo", "name": "demo", "source": "path"})
    assert env == {
        "error": {
            "code": "invalid_status",
            "message": "bad",
            "details": {"allowed": ["idle", "busy", "blocked"]},
        },
        "project": {"id": "demo", "name": "demo", "source": "path"},
    }
    assert error_envelope(ProjectRequiredError("none"))["project"] is None
