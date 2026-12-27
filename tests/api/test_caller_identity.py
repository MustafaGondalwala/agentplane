"""Only a dashboard session is ``human``; a release is not something an agent can self-serve."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from http.client import HTTPConnection
from pathlib import Path
from typing import Any

import pytest
from tests.plan_parts import plain_parts, plain_risks
from tests.task_text import FOR_YOU

from agentplane.api.auth import AuthManager, session_cookie_name
from agentplane.api.routes import ApiRouter
from agentplane.api.server import DaemonServer
from agentplane.cli.project import add_project
from agentplane.mcp.http import McpHttpHandler
from agentplane.services.workflow import WorkflowEngine
from agentplane.storage.db import write_connection
from agentplane.storage.repositories import agents as agents_repo

NOW = datetime(2026, 12, 6, 10, 0, tzinfo=UTC)
BASE = "/v1/projects/demo"
ACTIONS = f"{BASE}/controller/actions"


class _Plane:
    def __init__(self, tmp_path: Path) -> None:
        config = tmp_path / "config.toml"
        state = tmp_path / "demo" / ".agentplane"
        state.mkdir(parents=True)
        with write_connection(state) as conn:
            for agent_id, tier in (("lead", "master"), ("worker", "worker")):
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
        add_project(tmp_path / "demo", project_id="demo", config_path=config)
        self.state = state
        self.auth = AuthManager("test-token", clock=lambda: NOW)
        self.server = DaemonServer(
            port=0,
            auth=self.auth,
            router=ApiRouter(config_path=config, clock=lambda: NOW),
            mcp_handler=McpHttpHandler(config_path=config, clock=lambda: NOW),
        )
        session = self.auth.exchange_pair_code(self.auth.create_pair_code())
        self.bearer = {"Authorization": "Bearer test-token"}
        self.session = {
            "Cookie": f"{session_cookie_name(self.server.port)}={session.session_id}",
            "X-AgentPlane-CSRF": session.csrf_token,
        }

    def post(
        self, path: str, body: dict[str, Any], headers: dict[str, str]
    ) -> tuple[int, dict[str, Any]]:
        conn = HTTPConnection("127.0.0.1", self.server.port, timeout=5)
        try:
            conn.request("POST", path, body=json.dumps(body), headers=headers)
            response = conn.getresponse()
            return response.status, json.loads(response.read())
        finally:
            conn.close()

    def status_of(self, agent_id: str) -> str:
        with write_connection(self.state) as conn:
            agent = agents_repo.get_agent(conn, agent_id)
        assert agent is not None
        return str(agent["status"])


@pytest.fixture
def plane(tmp_path: Path) -> Any:
    built = _Plane(tmp_path)
    built.server.start_background()
    yield built
    built.server.stop()


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("threads", {"from_agent": "human", "to_agent": "worker", "question": "q"}),
        ("threads/t/replies", {"author": "human", "status": "done", "body": "b"}),
        ("threads/t/actions/close", {"actor": " human "}),
        ("tickets", {"actor": "human", "title": "t"}),
        ("tasks", {"created_by": "human", "title": "t"}),
        ("tasks", {"title": "t"}),
        ("goals", {"title": "t"}),
        ("goals", {"title": "t", "created_by": "human"}),
        ("tasks/t/actions/assign", {"assignee": "worker", "assigned_by": "human"}),
        ("tasks/t/actions/submit-review", {"reviewer": "human", "verdict": "approved"}),
        ("tasks/t/actions/cancel", {"reason": "r"}),
        ("tasks/t/actions/block", {"reason": "r"}),
        ("tasks/t/actions/unblock", {}),
        ("tasks/t/actions/block", {"actor": "human", "reason": "r"}),
        ("work/w/block", {"by": "human", "reason": "r"}),
        ("agents", {"agent_id": "human"}),
        ("agents/human/actions/heartbeat", {"status": "idle"}),
        ("controller/actions/nudge", {"agent_id": "worker"}),
        ("controller/actions/alert", {"agent_id": "worker"}),
        ("controller/actions/escalate", {"agent_id": "worker", "to": "master", "note": "n"}),
        ("controller/actions/quarantine", {"agent_id": "worker", "reason": "r"}),
        ("controller/actions/release", {"agent_id": "worker"}),
        ("controller/actions/release", {"agent_id": "worker", "actor": "human"}),
    ],
)
def test_a_bearer_call_is_never_human(plane: _Plane, path: str, body: dict[str, Any]) -> None:
    status, reply = plane.post(f"{BASE}/{path}", body, plane.bearer)
    assert (status, reply["error"]["code"]) == (403, "forbidden")


def test_the_review_route_takes_a_lesson(plane: _Plane) -> None:
    body = {"reviewer": "lead", "verdict": "fail", "lesson": "WHEN a DO b BECAUSE c"}
    status, reply = plane.post(f"{BASE}/tasks/t/actions/submit-review", body, plane.bearer)
    assert status == 409, reply
    assert "passing submit-review" in reply["error"]["message"]


def test_a_passing_review_over_rest_proposes_the_lesson(plane: _Plane) -> None:
    (plane.state.parent / "a.py").write_text("limit = 3\n", encoding="utf-8")
    wf = WorkflowEngine(plane.state)
    tid = str(wf.create_task("Task", "Desc", for_you=FOR_YOU)["task_id"])
    wf.assign_task(tid, "worker", assigned_by="human", reviewer="lead")
    plan = wf.submit_plan(
        tid,
        "worker",
        summary="Add a limit to a.py",
        steps=["a.py: one step"],
        inputs=["a.py"],
        outputs=["a.py"],
        test_plan=["pytest"],
        files_to_touch=["a.py"],
        parts=plain_parts(),
        risks=plain_risks(),
    )
    assert plan["gate"], plan["validation"]
    wf.decide_gate(plan["gate"]["gate_id"], decision="approved")
    none = {"candidates": [], "none_reason": "nothing new", "used": []}
    wf.submit_work(tid, "worker", summary="done", knowledge=none, test_summary="pytest: ok")
    body = {
        "reviewer": "lead",
        "verdict": "pass",
        "summary": "ok",
        "lesson": "WHEN you add a limit DO test one over it BECAUSE nobody does",
        "at": "a.py:1",
    }
    status, reply = plane.post(f"{BASE}/tasks/{tid}/actions/submit-review", body, plane.bearer)
    assert status == 200, reply
    proposed = reply["lesson_proposed"]
    bank = plane.state / "knowledge"
    assert proposed in (bank / "candidates.jsonl").read_text("utf-8")
    assert not (bank / "entries.jsonl").is_file() or proposed not in (
        bank / "entries.jsonl"
    ).read_text("utf-8")


def test_a_dashboard_session_is_the_human(plane: _Plane) -> None:
    asked = {"from_agent": "human", "to_agent": "worker", "question": "q"}
    assert plane.post(f"{BASE}/threads", asked, plane.session)[0] == 200
    held = {"agent_id": "worker", "reason": "looping"}
    assert plane.post(f"{ACTIONS}/quarantine", held, plane.session)[0] == 200
    assert plane.post(f"{ACTIONS}/release", {"agent_id": "worker"}, plane.session)[0] == 200
    assert plane.status_of("worker") == "idle"
    created = plane.post(
        f"{BASE}/tasks", {"title": "t", "for_you": FOR_YOU, "description": "d"}, plane.session
    )
    assert created[1]["task"]["created_by"] == "human"
    goal = plane.post(f"{BASE}/goals", {"title": "g"}, plane.session)
    assert goal[1]["goal"]["owner"] == "human"
    task = f"{BASE}/tasks/{created[1]['task']['task_id']}/actions"
    assert plane.post(f"{task}/block", {"reason": "r"}, plane.session)[0] == 200
    assert plane.post(f"{task}/unblock", {}, plane.session)[0] == 200


def test_a_quarantined_agent_cannot_release_itself(plane: _Plane) -> None:
    held = {"agent_id": "worker", "actor": "lead", "reason": "looping"}
    assert plane.post(f"{ACTIONS}/quarantine", held, plane.bearer)[0] == 200

    for actor in ("worker", "master"):  # "master" is only an address here, not an agent
        body = {"agent_id": "worker", "actor": actor}
        assert plane.post(f"{ACTIONS}/release", body, plane.bearer)[0] == 403
    again = {"agent_id": "worker", "status": "idle"}
    assert plane.post(f"{BASE}/agents", again, plane.bearer)[0] == 200
    beat = f"{BASE}/agents/worker/actions/heartbeat"
    assert plane.post(beat, {"status": "busy"}, plane.bearer)[0] == 200
    assert plane.status_of("worker") == "quarantined"

    body = {"agent_id": "worker", "actor": "lead"}
    assert plane.post(f"{ACTIONS}/release", body, plane.bearer)[0] == 200
    assert plane.status_of("worker") == "idle"


def test_a_quarantined_moderator_cannot_release_itself(plane: _Plane) -> None:
    held = {"agent_id": "lead", "reason": "looping"}
    assert plane.post(f"{ACTIONS}/quarantine", held, plane.session)[0] == 200
    body = {"agent_id": "lead", "actor": "lead"}
    assert plane.post(f"{ACTIONS}/release", body, plane.bearer)[0] == 403
    assert plane.status_of("lead") == "quarantined"


@pytest.mark.parametrize("via_header", [False, True], ids=["argument", "header"])
def test_an_mcp_call_is_never_human(plane: _Plane, via_header: bool) -> None:
    arguments: dict[str, Any] = {"action": "list"}
    headers = dict(plane.bearer)
    if via_header:
        headers["X-AgentPlane-Agent"] = "human"
    else:
        arguments["agent_id"] = "human"
    call = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "plane_ticket", "arguments": arguments},
    }
    for credentials in (headers, {**plane.session, **headers}):
        status, reply = plane.post("/mcp/demo", call, credentials)
        assert (status, reply["error"]["code"]) == (403, "forbidden")
