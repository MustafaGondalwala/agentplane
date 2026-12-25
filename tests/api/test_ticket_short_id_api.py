"""REST: GET /tickets/<id> accepts the short id (T-12) as well as the long id."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from agentplane.api.errors import NotFoundError
from agentplane.api.routes import ApiRouter
from agentplane.cli.project import add_project
from agentplane.services.tickets import TicketDesk
from agentplane.storage.db import write_connection
from agentplane.storage.repositories import settings

START = datetime(2026, 12, 24, 10, 0, tzinfo=UTC)
BASE = "/v1/projects/demo/tickets"


class _NoKnowledge:
    def __getattr__(self, name: str) -> Any:
        return lambda *args, **kwargs: None


def _router_with_ticket(tmp_path: Path) -> tuple[ApiRouter, str, str]:
    cfg = tmp_path / "config.toml"
    state = tmp_path / "demo" / ".agentplane"
    state.mkdir(parents=True)
    with write_connection(state) as conn:
        settings.set_setting(conn, "qa_agent", "ap-qa", now="2026-12-24T10:00:00+00:00")
    desk = TicketDesk(state, knowledge=_NoKnowledge(), clock=lambda: START)  # type: ignore[arg-type]
    long_id = str(
        desk.report("ap-qa", "login broken", severity="minor", evidence=["e"])["ticket_id"]
    )
    short_id = str(desk.show(long_id)["short_id"])
    add_project(tmp_path / "demo", project_id="demo", config_path=cfg)
    return ApiRouter(config_path=cfg, clock=lambda: START), long_id, short_id


def test_get_by_short_id_returns_the_same_ticket_as_the_long_id(tmp_path: Path) -> None:
    router, long_id, short_id = _router_with_ticket(tmp_path)

    by_short = router.handle("GET", f"{BASE}/{short_id}", auth="session")
    by_long = router.handle("GET", f"{BASE}/{long_id}", auth="session")

    assert by_short.status == by_long.status == 200
    assert by_short.body["ticket"]["ticket_id"] == long_id
    assert by_short.body["ticket"] == by_long.body["ticket"]


def test_get_by_unknown_short_id_gives_a_clear_error(tmp_path: Path) -> None:
    router, _long_id, _short_id = _router_with_ticket(tmp_path)

    with pytest.raises(NotFoundError, match="no ticket has that short id"):
        router.handle("GET", f"{BASE}/T-999", auth="session")
