"""Routes the dashboard calls: concern list and controller actions."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from agentplane.api.errors import ApiError
from agentplane.api.routes import ApiRouter
from agentplane.cli.project import add_project
from agentplane.storage.db import read_connection, write_connection
from agentplane.storage.repositories import agents as agents_repo
from agentplane.storage.repositories import events as events_repo

START = datetime(2026, 12, 6, 10, 0, tzinfo=UTC)
BASE = "/v1/projects/demo"


class _Clock:
    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> datetime:
        return self.now


def _router(tmp_path: Path) -> tuple[ApiRouter, Path, _Clock]:
    cfg = tmp_path / "config.toml"
    state = tmp_path / "demo" / ".agentplane"
    state.mkdir(parents=True)
    with write_connection(state) as conn:
        for agent_id, tier in (("master", "master"), ("worker", "worker")):
            agents_repo.upsert_agent(
                conn,
                agent_id=agent_id,
                role="coding",
                tier=tier,
                parent_agent=None,
                runtime="claude",
                session_ref=None,
                status="idle",
                owned_paths=[],
                metadata={},
                now=START.isoformat(),
            )
    add_project(tmp_path / "demo", project_id="demo", config_path=cfg)
    clock = _Clock()
    return ApiRouter(config_path=cfg, clock=clock), state, clock


def _post(router: ApiRouter, action: str, **body: Any) -> dict[str, Any]:
    body = {"agent_id": "worker", **body}
    path = f"{BASE}/controller/actions/{action}"
    return router.handle("POST", path, body=body, auth="session").body


def _row(router: ApiRouter) -> dict[str, Any]:
    rows = router.handle("GET", f"{BASE}/controller").body["controller"]["agents"]
    return next(row for row in rows if row["agent_id"] == "worker")


def test_concerns_are_listed(tmp_path: Path) -> None:
    router, _, _ = _router(tmp_path)
    router.handle(
        "POST", f"{BASE}/tickets/concerns", body={"actor": "worker", "title": "Flaky test"}
    )
    listed = router.handle("GET", f"{BASE}/tickets/concerns").body["concerns"]
    assert [(item["title"], item["status"], item["raised_by"]) for item in listed] == [
        ("Flaky test", "open", "worker")
    ]
    empty = router.handle("GET", f"{BASE}/tickets/concerns", query={"status": ["declined"]})
    assert empty.body["concerns"] == []


def test_nudge_alert_and_escalate_reach_their_targets(tmp_path: Path) -> None:
    router, state, clock = _router(tmp_path)
    assert _row(router)["nudge"] is None
    assert _post(router, "nudge", to=None, note="")["action"] == "nudge"
    with pytest.raises(ApiError) as limited:
        _post(router, "nudge")
    assert (limited.value.http_status, limited.value.code) == (429, "rate_limited")
    assert _row(router)["nudge"]["next_allowed_at"] == (START + timedelta(minutes=10)).isoformat()
    clock.now = START + timedelta(minutes=11)
    _post(router, "nudge")
    _post(router, "alert")
    assert _post(router, "escalate", to="master", note="stuck")["to"] == "master"

    with read_connection(state) as conn:
        sent = [
            (event["kind"], event["to_agent"])
            for event in events_repo.list_after_seq(conn, from_seq=0)
        ]
    assert sent.count(("controller.nudge", "worker")) == 2
    assert ("alert.raised", "human") in sent
    assert ("escalation.sent", "master") in sent


def test_quarantine_then_release(tmp_path: Path) -> None:
    router, _, _ = _router(tmp_path)
    with pytest.raises(ApiError, match="not quarantined"):
        _post(router, "release")
    _post(router, "quarantine", reason="looping")
    assert _row(router)["quarantined"] is True
    _post(router, "release", note="fixed")
    assert _row(router)["quarantined"] is False


def test_controller_actions_refuse_bad_requests(tmp_path: Path) -> None:
    router, _, _ = _router(tmp_path)
    for action, body, message in (
        ("nudge", {"agent_id": ""}, "agent_id is required"),
        ("nudge", {"agent_id": "ghost"}, "unknown agent"),
        ("nudge", {"actor": "worker"}, "only a moderator"),
        ("escalate", {"to": "worker", "note": "x"}, "escalate to"),
        ("escalate", {"to": "human"}, "note is required"),
        ("reboot", {}, "unknown controller action"),
    ):
        with pytest.raises(ApiError, match=message):
            _post(router, action, **body)
