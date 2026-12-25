"""ADR-0008: only the human changes master tiers and the settings that grant rights."""

from __future__ import annotations

import json
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import pytest

from agentplane.api.errors import ApiError
from agentplane.api.routes import ApiRouter
from agentplane.cli.main import main
from agentplane.cli.project import add_project
from agentplane.mcp.http import MCP_TOOLS
from agentplane.services.roles import HUMAN_ONLY_SETTINGS
from agentplane.storage.db import read_connection, write_connection
from agentplane.storage.repositories import agents, events, settings

SETTINGS = "/v1/projects/demo/settings"
AGENTS = "/v1/projects/demo/agents"


class _Project:
    def __init__(self, root: Path) -> None:
        self.repo = root / "demo"
        self.state = self.repo / ".agentplane"
        self.state.mkdir(parents=True)
        with write_connection(self.state):
            pass
        self.config = root / "config.toml"
        add_project(self.repo, project_id="demo", config_path=self.config)
        self.router = ApiRouter(config_path=self.config)

    def cli(self, *argv: str, env: Mapping[str, str] | None = None) -> int:
        return main(
            ["--json", "--config", str(self.config), *argv], env=dict(env or {}), cwd=self.repo
        )

    def setting(self, key: str) -> str:
        with read_connection(self.state) as conn:
            return settings.get_setting(conn, key)

    def agent(self, agent_id: str) -> dict[str, Any] | None:
        with read_connection(self.state) as conn:
            return agents.get_agent(conn, agent_id)

    def tier(self, agent_id: str) -> str | None:
        row = self.agent(agent_id)
        return None if row is None else str(row["tier"])

    def register(self, agent_id: str, *, auth: str | None = None, **body: Any) -> None:
        self.router.handle("POST", AGENTS, body={"agent_id": agent_id, **body}, auth=auth)

    def grant(self, agent_id: str, tier: str, *, auth: str | None = None) -> None:
        path = f"{AGENTS}/{agent_id}/actions/grant"
        self.router.handle("POST", path, body={"tier": tier}, auth=auth)

    def published(self, kind: str) -> list[dict[str, Any]]:
        with read_connection(self.state) as conn:
            rows = events.list_after_seq(conn, from_seq=0)
        return [json.loads(json.dumps(row["payload"])) for row in rows if row["kind"] == kind]


@pytest.fixture
def project(tmp_path: Path) -> _Project:
    return _Project(tmp_path)


def _terminal(monkeypatch: pytest.MonkeyPatch, *, attached: bool) -> None:
    monkeypatch.setattr(sys.stdin, "isatty", lambda: attached)


@pytest.mark.parametrize("key", HUMAN_ONLY_SETTINGS)
def test_a_bearer_call_cannot_set_a_human_only_setting(project: _Project, key: str) -> None:
    before = project.setting(key)
    with pytest.raises(ApiError) as refused:
        project.router.handle("POST", SETTINGS, body={"key": key, "value": "worker"})
    assert (refused.value.http_status, refused.value.code) == (403, "forbidden")
    assert project.setting(key) == before
    assert project.published("role.setting_changed") == []


@pytest.mark.parametrize("key", HUMAN_ONLY_SETTINGS)
@pytest.mark.parametrize(
    ("identity", "attached"),
    [((), False), (("--as", "human"), False), (("--as", "worker"), True)],
)
def test_cli_needs_the_human_at_a_terminal(
    project: _Project,
    monkeypatch: pytest.MonkeyPatch,
    key: str,
    identity: tuple[str, ...],
    attached: bool,
) -> None:
    before = project.setting(key)
    _terminal(monkeypatch, attached=attached)
    assert project.cli(*identity, "settings", "set", key, "worker") != 0
    assert project.setting(key) == before


def test_an_agent_identity_in_the_environment_is_not_the_human(
    project: _Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    _terminal(monkeypatch, attached=True)
    env = {"AGENT_PLANE_AGENT_ID": "worker"}
    assert project.cli("settings", "set", "qa_agent", "worker", env=env) != 0
    assert project.setting("qa_agent") == ""


def test_the_terminal_and_the_dashboard_succeed_and_publish(
    project: _Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    _terminal(monkeypatch, attached=True)
    assert project.cli("settings", "set", "qa_agent", "ap-qa") == 0
    body = {"key": "qa_agent", "value": "ap-qa-2"}
    assert project.router.handle("POST", SETTINGS, body=body, auth="session").status == 200
    # Storing the same value again changes nothing, so it publishes nothing.
    project.router.handle("POST", SETTINGS, body=body, auth="session")

    assert project.published("role.setting_changed") == [
        {"key": "qa_agent", "old": "", "new": "ap-qa", "via": "terminal"},
        {"key": "qa_agent", "old": "ap-qa", "new": "ap-qa-2", "via": "dashboard"},
    ]


def test_other_settings_stay_open(project: _Project, monkeypatch: pytest.MonkeyPatch) -> None:
    _terminal(monkeypatch, attached=False)
    assert project.cli("settings", "set", "ack_minutes", "5") == 0
    project.router.handle("POST", SETTINGS, body={"key": "max_rounds", "value": "7"})
    assert (project.setting("ack_minutes"), project.setting("max_rounds")) == ("5", "7")


def test_master_address_grants_nothing(project: _Project) -> None:
    body = {"key": "master_address", "value": "worker"}
    project.router.handle("POST", SETTINGS, body=body, auth="session")
    for actor in ("master", "worker"):
        with pytest.raises(ApiError, match="only a moderator"):
            project.router.handle(
                "POST",
                "/v1/projects/demo/controller/actions/nudge",
                body={"agent_id": "worker", "actor": actor},
            )


def test_doctor_lists_the_settings_that_grant_rights(
    project: _Project, capsys: pytest.CaptureFixture[str]
) -> None:
    project.cli("doctor")
    captured = capsys.readouterr()
    text = captured.out + captured.err
    assert "master_address=master" in text
    assert "qa_agent=" in text


def _forbidden(call: Callable[[], object]) -> None:
    with pytest.raises(ApiError) as refused:
        call()
    assert (refused.value.http_status, refused.value.code) == (403, "forbidden")


def test_a_bearer_call_cannot_give_or_remove_master(project: _Project) -> None:
    project.register("lead", tier="master", auth="session")
    project.register("worker")
    _forbidden(lambda: project.register("worker", tier="master"))
    _forbidden(lambda: project.register("new", tier="master"))
    _forbidden(lambda: project.register("lead", tier="worker"))
    _forbidden(lambda: project.grant("worker", "master"))
    _forbidden(lambda: project.grant("lead", "worker"))
    assert (project.tier("lead"), project.tier("worker"), project.tier("new")) == (
        "master",
        "worker",
        None,
    )


def test_cli_without_the_human_cannot_give_or_remove_master(
    project: _Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    project.register("lead", tier="master", auth="session")
    project.register("worker")
    attempts = (
        ("agent", "register", "--id", "worker", "--tier", "master"),
        ("agent", "register", "--id", "new", "--tier", "master"),
        ("agent", "register", "--id", "lead", "--tier", "worker"),
        ("agent", "grant", "worker", "--tier", "master"),
        ("agent", "grant", "lead", "--tier", "worker"),
    )
    _terminal(monkeypatch, attached=False)
    for argv in attempts:
        assert project.cli(*argv) != 0
    _terminal(monkeypatch, attached=True)
    for argv in attempts:
        assert project.cli("--as", "worker", *argv) != 0
    assert (project.tier("lead"), project.tier("worker"), project.tier("new")) == (
        "master",
        "worker",
        None,
    )


@pytest.mark.parametrize("again", [{}, {"tier": "master"}])
def test_registering_again_keeps_a_master_and_its_parent(
    project: _Project, monkeypatch: pytest.MonkeyPatch, again: dict[str, str]
) -> None:
    project.register("lead", tier="master", parent_agent="boss", auth="session")
    project.register("lead", **again)
    _terminal(monkeypatch, attached=False)
    flags = [part for key, value in again.items() for part in (f"--{key}", value)]
    assert project.cli("agent", "register", "--id", "lead", *flags) == 0
    row = project.agent("lead")
    assert row is not None
    assert (row["tier"], row["parent_agent"]) == ("master", "boss")
    assert len(project.published("role.tier_changed")) == 1


def test_the_terminal_and_the_dashboard_grant_and_publish(
    project: _Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    project.register("lead")
    _terminal(monkeypatch, attached=True)
    assert project.cli("agent", "grant", "lead", "--tier", "master") == 0
    assert project.tier("lead") == "master"
    project.grant("lead", "worker", auth="session")

    assert project.published("role.tier_changed") == [
        {"agent_id": "lead", "old": "worker", "new": "master", "via": "terminal"},
        {"agent_id": "lead", "old": "master", "new": "worker", "via": "dashboard"},
    ]


def test_a_grant_needs_a_registered_agent(project: _Project) -> None:
    with pytest.raises(ApiError) as missing:
        project.grant("ghost", "master", auth="session")
    assert missing.value.http_status == 404


def test_mcp_offers_no_way_to_register_grant_or_set() -> None:
    for tool in MCP_TOOLS:
        properties = tool["inputSchema"]["properties"]
        actions = set(properties.get("action", {}).get("enum", ()))
        assert not actions & {"register", "grant", "set"}, tool["name"]
        assert not set(properties) & {"tier", "key"}, tool["name"]


def test_doctor_lists_masters_and_an_address_without_the_tier(
    project: _Project, capsys: pytest.CaptureFixture[str]
) -> None:
    project.register("lead", tier="master", auth="session")
    project.register("old")
    project.router.handle(
        "POST", SETTINGS, body={"key": "master_address", "value": "old"}, auth="session"
    )
    project.cli("doctor")
    captured = capsys.readouterr()
    text = captured.out + captured.err
    assert "tier master: lead" in text
    assert "agentplane agent grant old --tier master" in text


def test_only_a_dashboard_session_raises_the_master_permission(
    project: _Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    _terminal(monkeypatch, attached=True)
    assert project.cli("settings", "set", "master.permission", "approve") != 0
    body = {"key": "master.permission", "value": "approve_and_merge"}
    _forbidden(lambda: project.router.handle("POST", SETTINGS, body=body))
    assert project.setting("master.permission") == "off"

    assert project.router.handle("POST", SETTINGS, body=body, auth="session").status == 200
    assert project.setting("master.permission") == "approve_and_merge"
    assert project.cli("settings", "set", "master.permission", "off") == 0
    assert project.setting("master.permission") == "off"
