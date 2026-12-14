"""REST: a master unassigns or defers a ticket through the actions route."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agentplane.api.routes import ApiRouter
from agentplane.cli.project import add_project
from agentplane.services.tickets import TicketDesk
from agentplane.storage.db import write_connection
from agentplane.storage.repositories import settings

START = datetime(2026, 12, 13, 10, 0, tzinfo=UTC)


class _NoKnowledge:
    def __getattr__(self, name: str) -> Any:
        return lambda *args, **kwargs: None


def test_rest_unassigns_and_defers_a_ticket(tmp_path: Path) -> None:
    cfg = tmp_path / "config.toml"
    state = tmp_path / "demo" / ".agentplane"
    state.mkdir(parents=True)
    with write_connection(state) as conn:
        settings.set_setting(conn, "qa_agent", "ap-qa", now="2026-12-13T10:00:00+00:00")
    desk = TicketDesk(state, knowledge=_NoKnowledge(), clock=lambda: START)  # type: ignore[arg-type]
    tid = desk.report("ap-qa", "t", severity="minor", evidence=["e"])["ticket_id"]
    desk.triage(tid, "human", root_cause="r", acceptance=["a"], owner="ap-core")
    add_project(tmp_path / "demo", project_id="demo", config_path=cfg)
    router = ApiRouter(config_path=cfg, clock=lambda: START)

    freed = router.handle(
        "POST",
        f"/v1/projects/demo/tickets/{tid}/actions/unassign",
        body={"actor": "human", "note": "owner left"},
        auth="session",
    )
    assert freed.body["ticket"]["state"] == "triaged"
    assert freed.body["ticket"]["owner"] is None

    parked = router.handle(
        "POST",
        f"/v1/projects/demo/tickets/{tid}/actions/defer",
        body={"actor": "human", "reason": "after 1.1"},
        auth="session",
    )
    assert parked.body["ticket"]["state"] == "deferred"
