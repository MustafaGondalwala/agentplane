"""``POST …/agents/{agent}/actions/sync``: what is new for one agent, over HTTP."""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from http.client import HTTPConnection
from pathlib import Path
from typing import Any

import pytest

from agentplane.api.auth import AuthManager, session_cookie_name
from agentplane.api.routes import ApiRouter
from agentplane.api.server import DaemonServer
from agentplane.cli.main import main
from agentplane.cli.project import add_project
from agentplane.storage.db import read_connection, write_connection
from agentplane.storage.repositories import agents as agents_repo

NOW = datetime(2026, 12, 6, 10, 0, tzinfo=UTC)
LATER = NOW + timedelta(minutes=5)
BASE = "/v1/projects/demo"
SYNC = f"{BASE}/agents/worker/actions/sync"


class _Plane:
    def __init__(self, tmp_path: Path) -> None:
        self.repo = tmp_path / "demo"
        self.state = self.repo / ".agentplane"
        self.config = tmp_path / "config.toml"
        self.state.mkdir(parents=True)
        with write_connection(self.state) as conn:
            for agent_id, tier in (("lead", "lead"), ("worker", "worker")):
                agents_repo.upsert_agent(
                    conn,
                    agent_id=agent_id,
                    role="coding",
                    tier=tier,
                    parent_agent=None,
                    runtime="cli",
                    session_ref=None,
                    status="idle",
                    owned_paths=[],
                    metadata={},
                    now=NOW.isoformat(),
                )
        add_project(self.repo, project_id="demo", config_path=self.config)
        self.auth = AuthManager("test-token", clock=lambda: LATER)
        self.server = DaemonServer(
            port=0,
            auth=self.auth,
            router=ApiRouter(config_path=self.config, clock=lambda: LATER),
        )
        self.bearer = {"Authorization": "Bearer test-token"}

    def post(
        self, path: str, body: dict[str, Any] | None, headers: dict[str, str] | None = None
    ) -> tuple[int, dict[str, Any]]:
        conn = HTTPConnection("127.0.0.1", self.server.port, timeout=5)
        try:
            data = None if body is None else json.dumps(body)
            conn.request("POST", path, body=data, headers=headers or self.bearer)
            response = conn.getresponse()
            return response.status, json.loads(response.read())
        finally:
            conn.close()

    def ask_worker(self, question: str) -> str:
        body = {"from_agent": "lead", "to_agent": "worker", "question": question}
        status, reply = self.post(f"{BASE}/threads", body)
        assert status == 200, reply
        return str(reply["thread"]["thread_id"])

    def command_line(self, capsys: pytest.CaptureFixture[str], *flags: str) -> dict[str, Any]:
        capsys.readouterr()
        argv = ["--json", "--config", str(self.config), "--as", "worker", "sync", *flags]
        assert main(argv, env={}, cwd=self.repo, clock=lambda: LATER) == 0
        envelope = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
        result: dict[str, Any] = envelope["result"]
        return result

    def last_seen(self) -> str:
        with read_connection(self.state) as conn:
            agent = agents_repo.get_agent(conn, "worker")
        assert agent is not None
        return str(agent["last_seen"])


@pytest.fixture
def plane(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Plane]:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    built = _Plane(tmp_path)
    built.server.start_background()
    yield built
    built.server.stop()


def _without_wrapping(payload: dict[str, Any]) -> dict[str, Any]:
    """The feed itself: each way in adds the project, the command line also adds hints."""
    return {key: value for key, value in payload.items() if key not in ("project", "next")}


def test_the_answer_is_the_one_the_command_line_gives(
    plane: _Plane, capsys: pytest.CaptureFixture[str]
) -> None:
    thread = plane.ask_worker("which port?")
    expected = plane.command_line(capsys)

    status, reply = plane.post(SYNC, {"advance": False})

    assert status == 200, reply
    assert reply["project"]["id"] == "demo"
    assert _without_wrapping(reply) == _without_wrapping(expected)
    assert reply["unread_count"] >= 1
    assert [item["id"] for item in reply["inbox"]] == [thread]


@pytest.mark.parametrize("body", [None, {}, {"advance": False}])
def test_nothing_is_marked_read_without_advance(plane: _Plane, body: dict[str, Any] | None) -> None:
    plane.ask_worker("which port?")

    _, first = plane.post(SYNC, body)
    _, second = plane.post(SYNC, body)

    assert first["unread_count"] >= 1
    assert second["events"] == first["events"]
    assert second["from_seq"] == first["from_seq"]


def test_advance_moves_the_read_mark(plane: _Plane) -> None:
    thread = plane.ask_worker("which port?")

    _, first = plane.post(SYNC, {"advance": True})
    _, second = plane.post(SYNC, {"advance": True})

    assert first["events"]
    assert second["events"] == []
    assert second["unread_count"] == 0
    assert second["from_seq"] == first["latest_seq"]
    # An unanswered question stays in the inbox after its event is read.
    assert [item["id"] for item in second["inbox"]] == [thread]


def test_the_call_counts_as_the_activity_of_the_agent(plane: _Plane) -> None:
    assert plane.last_seen() == NOW.isoformat()

    status, reply = plane.post(SYNC, {})

    assert status == 200, reply
    assert plane.last_seen() == LATER.isoformat()


def test_a_dashboard_call_is_not_the_activity_of_the_agent(plane: _Plane) -> None:
    session = plane.auth.exchange_pair_code(plane.auth.create_pair_code())
    headers = {
        "Cookie": f"{session_cookie_name(plane.server.port)}={session.session_id}",
        "X-AgentPlane-CSRF": session.csrf_token,
    }

    status, reply = plane.post(SYNC, {}, headers)

    assert status == 200, reply
    assert plane.last_seen() == NOW.isoformat()


def test_an_unknown_agent_is_refused(plane: _Plane) -> None:
    status, reply = plane.post(f"{BASE}/agents/nobody/actions/sync", {"advance": True})

    assert (status, reply["error"]["code"]) == (404, "not_found")


def test_a_project_with_no_board_yet_knows_no_agent(plane: _Plane, tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    add_project(empty, project_id="empty", config_path=plane.config)

    status, reply = plane.post("/v1/projects/empty/agents/worker/actions/sync", {})

    assert (status, reply["error"]["code"]) == (404, "not_found")


def test_a_bearer_call_cannot_read_as_the_human(plane: _Plane) -> None:
    status, reply = plane.post(f"{BASE}/agents/human/actions/sync", {"advance": True})

    assert (status, reply["error"]["code"]) == (403, "forbidden")


@pytest.mark.parametrize("advance", ["true", "false", 1, 0, None, []])
def test_advance_must_be_true_or_false(plane: _Plane, advance: object) -> None:
    plane.ask_worker("which port?")

    status, reply = plane.post(SYNC, {"advance": advance})

    assert (status, reply["error"]["code"]) == (409, "invalid_transition")
    _, after = plane.post(SYNC, {})
    assert after["unread_count"] >= 1
