"""Who may file a ticket: any role-qa agent, any master, the QA agent setting and the human."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from agentplane.api.errors import ForbiddenError
from agentplane.api.routes import ApiRouter
from agentplane.cli.project import add_project
from agentplane.services.tickets import TicketDesk
from agentplane.storage.db import write_connection
from agentplane.storage.repositories import agents, settings

NOW = datetime(2026, 12, 14, 10, 0, tzinfo=UTC)
FILERS = ["human", "second-qa", "master-1", "set-qa"]
OTHERS = ["worker-1", "lead-1", "nobody"]


class _NoKnowledge:
    def __getattr__(self, name: str) -> Any:
        return lambda *args, **kwargs: None


def _desk(state: Path) -> TicketDesk:
    state.mkdir(parents=True, exist_ok=True)
    registered = {
        "second-qa": ("qa", "worker"),
        "master-1": ("coding", "master"),
        "set-qa": ("coding", "worker"),
        "worker-1": ("worker", "worker"),
        "lead-1": ("coding", "lead"),
    }
    with write_connection(state) as conn:
        for agent_id, (role, tier) in registered.items():
            agents.upsert_agent(
                conn,
                agent_id=agent_id,
                role=role,
                tier=tier,
                parent_agent=None,
                runtime="claude",
                session_ref=None,
                status="active",
                owned_paths=[],
                metadata={},
                now="t",
            )
        settings.set_setting(conn, "qa_agent", "set-qa", now="t")
    return TicketDesk(state, knowledge=_NoKnowledge(), clock=lambda: NOW)  # type: ignore[arg-type]


@pytest.mark.parametrize("actor", FILERS)
def test_filer_reports_and_accepts_a_concern(tmp_path: Path, actor: str) -> None:
    desk = _desk(tmp_path)
    assert desk.report(actor, "t", severity="minor", evidence=["e"])["state"] == "reported"
    concern = desk.raise_concern("worker-1", "c")
    accepted = desk.accept_concern(concern["concern_id"], actor, severity="minor", evidence=["e"])
    assert accepted["concern"]["status"] == "accepted"


@pytest.mark.parametrize("actor", OTHERS)
def test_others_only_raise_concerns(tmp_path: Path, actor: str) -> None:
    desk = _desk(tmp_path)
    concern = desk.raise_concern(actor, "c")
    refusal = r"only an agent with role qa, a master, the QA agent \(set-qa\) or a human can "
    with pytest.raises(PermissionError, match=refusal + "file a ticket .*raise a concern"):
        desk.report(actor, "t", severity="minor", evidence=["e"])
    with pytest.raises(PermissionError, match=refusal + "accept a concern"):
        desk.accept_concern(concern["concern_id"], actor, severity="minor", evidence=["e"])


@pytest.mark.parametrize("actor", ["second-qa", "master-1"])
def test_filing_right_does_not_give_decline_or_verify(tmp_path: Path, actor: str) -> None:
    desk = _desk(tmp_path)
    concern = desk.raise_concern("worker-1", "c")
    with pytest.raises(PermissionError, match="decline a concern"):
        desk.decline_concern(concern["concern_id"], actor, reason="no")
    ticket = desk.report(actor, "t", severity="minor", evidence=["e"])
    with pytest.raises(PermissionError, match="only the QA agent"):
        desk.verify(ticket["ticket_id"], actor, passed=True, note="n")


def test_rest_lets_a_second_qa_agent_file_and_refuses_a_worker(tmp_path: Path) -> None:
    cfg = tmp_path / "config.toml"
    _desk(tmp_path / "demo" / ".agentplane")
    add_project(tmp_path / "demo", project_id="demo", config_path=cfg)
    router = ApiRouter(config_path=cfg, clock=lambda: NOW)

    def file_as(actor: str) -> Any:
        return router.handle(
            "POST",
            "/v1/projects/demo/tickets",
            body={"actor": actor, "title": "t", "severity": "minor", "evidence": ["e"]},
            auth="session",
        )

    assert file_as("second-qa").body["ticket"]["state"] == "reported"
    with pytest.raises(ForbiddenError, match="raise a concern"):
        file_as("worker-1")
