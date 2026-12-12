"""ADR-0008: only the human changes the settings that grant rights."""

from __future__ import annotations

import json
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from agentplane.api.errors import ApiError
from agentplane.api.routes import ApiRouter
from agentplane.cli.main import main
from agentplane.cli.project import add_project
from agentplane.services.roles import HUMAN_ONLY_SETTINGS
from agentplane.storage.db import read_connection, write_connection
from agentplane.storage.repositories import events, settings

SETTINGS = "/v1/projects/demo/settings"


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
