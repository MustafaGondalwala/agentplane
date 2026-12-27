"""End-to-end HTTP tests for DaemonServer and REST /v1 endpoints."""

from __future__ import annotations

import contextlib
import http.client
import json
import os
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from tests.plan_parts import plain_parts, plain_risks
from tests.task_text import FOR_YOU

from agentplane.api.auth import AuthManager, session_cookie_name
from agentplane.api.routes import ApiRouter
from agentplane.api.server import DaemonServer
from agentplane.cli.project import add_project
from agentplane.services.workflow import WorkflowEngine
from agentplane.storage.db import write_connection
from agentplane.storage.repositories import settings as settings_repo

START = datetime(2026, 12, 6, 10, 0, tzinfo=UTC)


def _request(
    port: int,
    method: str,
    path: str,
    *,
    body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], dict[str, Any]]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req_headers = dict(headers or {})
    if data is not None:
        req_headers.setdefault("Content-Type", "application/json")
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.request(method, path, body=data, headers=req_headers)
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8")
        return resp.status, dict(resp.getheaders()), json.loads(raw)
    finally:
        conn.close()


def _register(
    port: int, auth: AuthManager, project: str, agents: tuple[tuple[str, str], ...]
) -> None:
    """Register agents from a dashboard session: only the human may make a master."""
    session = auth.exchange_pair_code(auth.create_pair_code())
    headers = {
        "Cookie": f"{session_cookie_name(port)}={session.session_id}",
        "X-AgentPlane-CSRF": session.csrf_token,
    }
    for aid, tier in agents:
        body = {"agent_id": aid, "role": "coding", "tier": tier}
        path = f"/v1/projects/{project}/agents"
        assert _request(port, "POST", path, body=body, headers=headers)[0] == 200


@pytest.fixture()
def daemon(tmp_path: Path) -> Any:
    cfg = tmp_path / "config.toml"
    repo = tmp_path / "demo"
    (repo / ".agentplane").mkdir(parents=True)
    with write_connection(repo / ".agentplane") as conn:
        settings_repo.set_setting(conn, "qa_agent", "ap-qa", now=START.isoformat())
        settings_repo.set_setting(conn, "api_key", "super-secret", now=START.isoformat())
    add_project(repo, project_id="demo", name="Demo", config_path=cfg)

    auth = AuthManager("test-bearer", clock=lambda: START)
    router = ApiRouter(config_path=cfg, clock=lambda: START)
    srv = DaemonServer(port=0, auth=auth, router=router)
    srv.start_background()
    try:
        yield srv, auth, cfg
    finally:
        srv.stop()


def test_pair_flow_and_browser_cookie_csrf(daemon: Any) -> None:
    srv, auth, _ = daemon
    code = auth.create_pair_code()

    # GET /pair serves HTML with Referrer-Policy: no-referrer
    conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=5)
    try:
        conn.request("GET", "/pair")
        resp = conn.getresponse()
        assert resp.status == 200
        assert resp.getheader("Referrer-Policy") == "no-referrer"
        page = resp.read().decode("utf-8")
        assert "history.replaceState" in page
        # The expired-link line gives the one command for a new link, and no kill command.
        assert "run agentplane dashboard" in page
        # Signing in first; an expired link shows why, with the command ready to copy.
        assert "Signing in" in page
        assert "has expired or was already used" in page
        assert 'id="command">agentplane dashboard</code>' in page
        assert "kill" not in page
    finally:
        conn.close()

    status, hdrs, body = _request(srv.port, "POST", "/v1/auth/pair", body={"code": code})
    assert status == 200
    cookie = hdrs["Set-Cookie"].split(";")[0]
    assert "HttpOnly" in hdrs["Set-Cookie"]
    assert "SameSite=Strict" in hdrs["Set-Cookie"]
    csrf = body["csrf_token"]

    # Cookie works on GET
    st_get, _, h_body = _request(srv.port, "GET", "/v1/health", headers={"Cookie": cookie})
    assert st_get == 200
    assert h_body["status"] == "ok"

    # Mutating request without CSRF -> 403
    st_no_csrf, _, err_body = _request(
        srv.port,
        "POST",
        "/v1/projects/demo/agents",
        body={"agent_id": "ap-core", "role": "coding", "tier": "lead"},
        headers={"Cookie": cookie},
    )
    assert st_no_csrf == 403
    assert err_body["error"]["code"] == "forbidden"

    # Mutating request with CSRF -> 200
    st_ok, _, ag_body = _request(
        srv.port,
        "POST",
        "/v1/projects/demo/agents",
        body={"agent_id": "ap-core", "role": "coding", "tier": "lead"},
        headers={"Cookie": cookie, "X-AgentPlane-CSRF": csrf},
    )
    assert st_ok == 200
    assert ag_body["agent"]["agent_id"] == "ap-core"


def test_rest_v1_end_to_end_flows(daemon: Any) -> None:
    srv, auth, _ = daemon
    auth_hdr = {"Authorization": "Bearer test-bearer"}

    # Unauthenticated -> 401
    st_401, _, b_401 = _request(srv.port, "GET", "/v1/health")
    assert st_401 == 401
    assert b_401["error"]["code"] == "unauthorized"

    _register(srv.port, auth, "demo", (("master", "master"), ("ap-core", "lead"), ("ap-qa", "qa")))

    # Heartbeat validation (ADR-0004)
    st_bad_hb, _, b_bad_hb = _request(
        srv.port,
        "POST",
        "/v1/projects/demo/agents/ap-core/actions/heartbeat",
        body={"status": "done"},
        headers=auth_hdr,
    )
    assert st_bad_hb == 422
    assert b_bad_hb["error"]["code"] == "invalid_status"

    st_hb, _, _ = _request(
        srv.port,
        "POST",
        "/v1/projects/demo/agents/ap-core/actions/heartbeat",
        body={"status": "busy", "note": "working"},
        headers=auth_hdr,
    )
    assert st_hb == 200

    # Threads: ask, working without ETA -> 422 ack_required, answered -> 200
    st_ask, _, th_body = _request(
        srv.port,
        "POST",
        "/v1/projects/demo/threads",
        body={"from_agent": "master", "to_agent": "ap-core", "question": "status?"},
        headers=auth_hdr,
    )
    assert st_ask == 200
    tid = th_body["thread"]["thread_id"]

    st_ack_err, _, b_ack = _request(
        srv.port,
        "POST",
        f"/v1/projects/demo/threads/{tid}/replies",
        body={"author": "ap-core", "status": "working", "body": "on it"},
        headers=auth_hdr,
    )
    assert st_ack_err == 422
    assert b_ack["error"]["code"] == "ack_required"

    st_ans, _, b_ans = _request(
        srv.port,
        "POST",
        f"/v1/projects/demo/threads/{tid}/replies",
        body={"author": "ap-core", "status": "answered", "body": "all good"},
        headers=auth_hdr,
    )
    assert st_ans == 200
    assert b_ans["thread"]["status"] == "answered"

    # Settings redacts secrets
    st_set, _, b_set = _request(srv.port, "GET", "/v1/projects/demo/settings", headers=auth_hdr)
    assert st_set == 200
    assert b_set["settings"]["api_key"] == "***"
    assert b_set["settings"]["qa_agent"] == "ap-qa"

    # Unknown project -> 404
    st_404, _, b_404 = _request(srv.port, "GET", "/v1/projects/nope/agents", headers=auth_hdr)
    assert st_404 == 404
    assert b_404["error"]["code"] == "not_found"


def test_rest_v1_tickets_tasks_gates_and_static_web(tmp_path: Path) -> None:
    cfg = tmp_path / "config.toml"
    repo = tmp_path / "proj"
    web_dir = tmp_path / "web"
    (repo / ".agentplane").mkdir(parents=True)
    web_dir.mkdir()
    (web_dir / "index.html").write_text("<html><body>Dashboard</body></html>", encoding="utf-8")

    with write_connection(repo / ".agentplane") as conn:
        settings_repo.set_setting(conn, "qa_agent", "ap-qa", now=START.isoformat())
        settings_repo.set_setting(conn, "master_address", "master", now=START.isoformat())

    auth = AuthManager("test-bearer", clock=lambda: START)
    router = ApiRouter(config_path=cfg, clock=lambda: START)
    srv = DaemonServer(port=0, auth=auth, router=router, web_dir=web_dir)
    srv.start_background()
    auth_hdr = {"Authorization": "Bearer test-bearer"}
    try:
        # Register project via REST
        st_reg, _, _ = _request(
            srv.port,
            "POST",
            "/v1/projects",
            body={"repo_path": str(repo), "project_id": "proj", "name": "Proj"},
            headers=auth_hdr,
        )
        assert st_reg == 201
        assert _request(srv.port, "GET", "/v1/projects", headers=auth_hdr)[0] == 200
        assert _request(srv.port, "GET", "/v1/projects/proj", headers=auth_hdr)[0] == 200

        _register(
            srv.port, auth, "proj", (("master", "master"), ("ap-core", "lead"), ("ap-qa", "qa"))
        )

        assert _request(srv.port, "GET", "/v1/projects/proj/agents", headers=auth_hdr)[0] == 200

        # Ticket lifecycle via REST
        st_rep, _, b_rep = _request(
            srv.port,
            "POST",
            "/v1/projects/proj/tickets",
            body={"actor": "ap-qa", "title": "bug", "severity": "minor", "evidence": ["e"]},
            headers=auth_hdr,
        )
        assert st_rep == 200
        tk_id = b_rep["ticket"]["ticket_id"]
        assert _request(srv.port, "GET", "/v1/projects/proj/tickets", headers=auth_hdr)[0] == 200
        assert (
            _request(srv.port, "GET", f"/v1/projects/proj/tickets/{tk_id}", headers=auth_hdr)[0]
            == 200
        )

        assert (
            _request(
                srv.port,
                "POST",
                f"/v1/projects/proj/tickets/{tk_id}/actions/triage",
                body={"actor": "master", "root_cause": "r", "acceptance": ["a"]},
                headers=auth_hdr,
            )[0]
            == 200
        )
        assert (
            _request(
                srv.port,
                "POST",
                f"/v1/projects/proj/tickets/{tk_id}/actions/assign",
                body={"actor": "master", "owner": "ap-core"},
                headers=auth_hdr,
            )[0]
            == 200
        )
        assert (
            _request(
                srv.port,
                "POST",
                f"/v1/projects/proj/tickets/{tk_id}/actions/start",
                body={"actor": "ap-core", "eta_minutes": 10},
                headers=auth_hdr,
            )[0]
            == 200
        )
        assert (
            _request(
                srv.port,
                "POST",
                f"/v1/projects/proj/tickets/{tk_id}/actions/fixed",
                body={
                    "actor": "ap-core",
                    "note": "patched",
                    "changed_files": ["a.py"],
                    "knowledge": {
                        "candidates": [],
                        "none_reason": "Nothing new.",
                        "used": [],
                    },
                },
                headers=auth_hdr,
            )[0]
            == 200
        )
        assert (
            _request(
                srv.port,
                "POST",
                f"/v1/projects/proj/tickets/{tk_id}/actions/verify",
                body={"actor": "ap-qa", "passed": True, "note": "verified"},
                headers=auth_hdr,
            )[0]
            == 200
        )
        assert (
            _request(
                srv.port,
                "POST",
                f"/v1/projects/proj/tickets/{tk_id}/actions/close",
                body={"actor": "master", "note": "done"},
                headers=auth_hdr,
            )[0]
            == 200
        )

        # Task & Gate lifecycle via REST
        st_t, _, b_t = _request(
            srv.port,
            "POST",
            "/v1/projects/proj/tasks",
            body={
                "title": "Build API",
                "for_you": FOR_YOU,
                "description": "REST",
                "created_by": "ap-core",
            },
            headers=auth_hdr,
        )
        assert st_t == 200
        assert b_t["task"]["for_you"] == FOR_YOU
        st_bare, _, b_bare = _request(
            srv.port,
            "POST",
            "/v1/projects/proj/tasks",
            body={"title": "Bare", "created_by": "ap-core"},
            headers=auth_hdr,
        )
        assert st_bare >= 400
        assert "For you" in b_bare["error"]["message"]
        task_id = b_t["task"]["task_id"]
        assert _request(srv.port, "GET", "/v1/projects/proj/tasks", headers=auth_hdr)[0] == 200
        assert (
            _request(srv.port, "GET", f"/v1/projects/proj/tasks/{task_id}", headers=auth_hdr)[0]
            == 200
        )

        assert (
            _request(
                srv.port,
                "POST",
                f"/v1/projects/proj/tasks/{task_id}/actions/assign",
                body={
                    "assignee": "ap-core",
                    "reviewer": "ap-architect",
                    "qa_agent": "ap-qa",
                    "assigned_by": "master",
                },
                headers=auth_hdr,
            )[0]
            == 200
        )
        st_p, _, b_p = _request(
            srv.port,
            "POST",
            f"/v1/projects/proj/tasks/{task_id}/actions/submit-plan",
            body={
                "author": "ap-core",
                "summary": "Implement REST API endpoints for tasks and gates",
                "steps": ["Step 1", "Step 2"],
                "inputs": ["in"],
                "outputs": ["out"],
                "test_plan": ["pytest"],
                "files_to_touch": ["src/a.py"],
                "risks": ["low"],
                "parts": plain_parts(),
            },
            headers=auth_hdr,
        )
        assert st_p == 200
        gate_id = b_p["gate"]["gate_id"]
        assert _request(srv.port, "GET", "/v1/projects/proj/gates", headers=auth_hdr)[0] == 200
        decide = f"/v1/projects/proj/gates/{gate_id}/actions/decide"
        st_bearer, _, b_bearer = _request(
            srv.port, "POST", decide, body={"decision": "approved"}, headers=auth_hdr
        )
        assert st_bearer == 403
        assert b_bearer["error"]["code"] == "forbidden"
        _, _, b_pending = _request(srv.port, "GET", "/v1/projects/proj/gates", headers=auth_hdr)
        assert [g["gate_id"] for g in b_pending["gates"]] == [gate_id]

        session = auth.exchange_pair_code(auth.create_pair_code())
        cookie = {"Cookie": f"{session_cookie_name(srv.port)}={session.session_id}"}
        approved = {"decision": "approved", "decided_by": "someone-else"}
        assert _request(srv.port, "POST", decide, body=approved, headers=cookie)[0] == 403
        st_ok, _, b_ok = _request(
            srv.port,
            "POST",
            decide,
            body=approved,
            headers={**cookie, "X-AgentPlane-CSRF": session.csrf_token},
        )
        assert st_ok == 200
        assert b_ok["gate"]["decided_by"] == "human"
        assert (
            _request(
                srv.port,
                "POST",
                f"/v1/projects/proj/tasks/{task_id}/actions/submit-work",
                body={
                    "author": "ap-core",
                    "summary": "done",
                    "test_summary": "pytest: passed",
                    "changed_files": ["src/a.py"],
                    "knowledge": {
                        "candidates": [],
                        "none_reason": "Nothing new.",
                        "used": [],
                    },
                },
                headers=auth_hdr,
            )[0]
            == 200
        )

        # Static web serving
        conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=5)
        try:
            conn.request("GET", "/")
            resp = conn.getresponse()
            assert resp.status == 200
            assert "Dashboard" in resp.read().decode("utf-8")
        finally:
            conn.close()
    finally:
        srv.stop()


def test_goals_are_created_and_listed_over_rest(daemon: Any) -> None:
    srv, _, _ = daemon
    auth_hdr = {"Authorization": "Bearer test-bearer"}
    goals = "/v1/projects/demo/goals"

    status, _, made = _request(
        srv.port,
        "POST",
        goals,
        body={"title": "Ship it", "acceptance": ["tests pass"], "created_by": "ap-master"},
        headers=auth_hdr,
    )
    assert status == 200
    goal_id = made["goal"]["goal_id"]
    status, _, task = _request(
        srv.port,
        "POST",
        "/v1/projects/demo/tasks",
        body={
            "title": "First step",
            "for_you": FOR_YOU,
            "goal_id": goal_id,
            "created_by": "ap-master",
        },
        headers=auth_hdr,
    )
    assert (status, task["task"]["goal_id"]) == (200, goal_id)

    status, _, listed = _request(srv.port, "GET", f"{goals}?status=doing", headers=auth_hdr)
    assert status == 200
    (goal,) = listed["goals"]
    assert (goal["goal_id"], goal["tasks_total"], goal["acceptance"]) == (
        goal_id,
        1,
        ["tests pass"],
    )

    for wrong in (
        {"parent_id": {"a": 1}},
        {"owner": ["x"]},
        {"title": 5},
        {"priority": {"a": 1}},
        {"acceptance": "tests pass"},
    ):
        body = {"title": "t", "created_by": "ap-master", **wrong}
        status, _, refused = _request(srv.port, "POST", goals, body=body, headers=auth_hdr)
        assert (status, refused["error"]["code"]) == (409, "invalid_transition"), wrong
    blank = {"title": " ", "created_by": "ap-master"}
    assert _request(srv.port, "POST", goals, body=blank, headers=auth_hdr)[0] == 409
    assert _request(srv.port, "GET", f"{goals}?status=nope", headers=auth_hdr)[0] == 422
    assert _request(srv.port, "DELETE", goals, headers=auth_hdr)[0] in {404, 405, 501}


def test_controller_status_and_quarantine(daemon: Any) -> None:
    srv, auth, _ = daemon
    auth_hdr = {"Authorization": "Bearer test-bearer"}
    _register(srv.port, auth, "demo", (("master", "master"), ("ap-core", "lead")))

    st_get, _, body = _request(srv.port, "GET", "/v1/projects/demo/controller", headers=auth_hdr)
    assert st_get == 200
    assert body["controller"]["items"] == []
    assert "agents" in body["controller"]
    st_health, _, health = _request(srv.port, "GET", "/v1/projects/demo/health", headers=auth_hdr)
    assert st_health == 200
    assert health["project"]["id"] == "demo"
    assert health["health"]["agents"] == body["controller"]["agents"]

    st_missing, _, missing = _request(
        srv.port,
        "POST",
        "/v1/projects/demo/controller/actions/quarantine",
        body={"actor": "master"},
        headers=auth_hdr,
    )
    assert st_missing == 409
    assert missing["error"]["code"] == "invalid_transition"

    st_forbid, _, forbidden = _request(
        srv.port,
        "POST",
        "/v1/projects/demo/controller/actions/quarantine",
        body={"agent_id": "ap-core", "reason": "listener down", "actor": "ap-core"},
        headers=auth_hdr,
    )
    assert st_forbid == 403
    assert forbidden["error"]["code"] == "forbidden"

    st_ok, _, ok = _request(
        srv.port,
        "POST",
        "/v1/projects/demo/controller/actions/quarantine",
        body={"agent_id": "ap-core", "reason": "listener down", "actor": "master"},
        headers=auth_hdr,
    )
    assert st_ok == 200
    assert ok["quarantine"]["status"] == "quarantined"
    assert ok["quarantine"]["agent_id"] == "ap-core"


def test_work_item_closes_over_rest_only_with_a_knowledge_report(daemon: Any) -> None:
    srv, sessions, cfg = daemon
    state = cfg.parent / "demo" / ".agentplane"
    wf = WorkflowEngine(state, clock=lambda: START)
    task = wf.create_task("Split the goal", "One step", for_you=FOR_YOU)["task_id"]
    wf.assign_task(task, "planner", assigned_by="human")
    step = {
        "file": "src/a.py",
        "action": "modify",
        "where": "new module",
        "what": "Add the step.",
        "how": "src/a.py:1-4",
        "check": "uv run pytest -q",
        "standards": [],
        "depends_on": [],
    }
    submitted = wf.submit_plan(
        task,
        "planner",
        risks=plain_risks(),
        parts=plain_parts(),
        summary="Turn the goal into one work item",
        steps=[step],
        inputs=["docs/a.md"],
        outputs=["src/a.py"],
        test_plan=["uv run pytest -q"],
        files_to_touch=["src/a.py"],
    )
    wf.decide_gate(submitted["gate"]["gate_id"], decision="approved", decided_by="human")
    auth = {"Authorization": "Bearer test-bearer"}

    def post(path: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        status, _, payload = _request(
            srv.port, "POST", f"/v1/projects/demo{path}", body=body, headers=auth
        )
        return status, payload

    _register(srv.port, sessions, "demo", (("master", "master"),))
    status, made = post("/work", {"task_id": task})
    assert status == 200
    close = f"/work/{made['items'][0]['item_id']}/close"

    status, refused = post(close, {"actor": "master"})
    assert status >= 400
    assert "knowledge report required" in json.dumps(refused)
    status, refused = post(close, {"actor": "master", "knowledge": "none"})
    assert status >= 400
    assert "must be an object" in json.dumps(refused)

    report = {"candidates": [], "none_reason": "Nothing new.", "used": []}
    status, closed = post(close, {"actor": "master", "knowledge": report})
    assert status == 200
    assert [row["status"] for row in closed["items"]] == ["done"]


def test_register_project_refuses_a_held_or_invalid_id(daemon: Any, tmp_path: Path) -> None:
    srv, _, _ = daemon
    auth_hdr = {"Authorization": "Bearer test-bearer"}
    other = tmp_path / "elsewhere"
    other.mkdir()
    for project_id, code, message in (
        ("demo", "conflict", "belongs to"),
        ("Not Valid", "invalid_transition", "invalid project id"),
    ):
        status, _, body = _request(
            srv.port,
            "POST",
            "/v1/projects",
            body={"repo_path": str(other), "project_id": project_id},
            headers=auth_hdr,
        )
        assert (status, body["error"]["code"]) == (409, code)
        assert message in body["error"]["message"]


def test_the_session_cookie_alone_gets_no_csrf_token_and_changes_nothing(daemon: Any) -> None:
    srv, auth, _ = daemon
    _, hdrs, paired = _request(
        srv.port, "POST", "/v1/auth/pair", body={"code": auth.create_pair_code()}
    )
    # Cookies are not bound to a port, so another origin may hold this one (ADR-0002).
    cookie = {"Cookie": hdrs["Set-Cookie"].split(";")[0]}

    status, got_headers, body = _request(srv.port, "GET", "/v1/auth/session", headers=cookie)
    assert status == 404
    assert paired["csrf_token"] not in str(body)
    assert paired["csrf_token"] not in str(got_headers)
    assert _request(srv.port, "POST", "/v1/auth/session", headers=cookie, body={})[0] == 403


def test_the_pair_page_keeps_the_csrf_token_in_origin_scoped_storage(daemon: Any) -> None:
    srv, _, _ = daemon
    conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=10)
    try:
        conn.request("GET", "/pair")
        page = conn.getresponse().read().decode()
    finally:
        conn.close()
    assert 'localStorage.setItem("ap_csrf"' in page
    assert "document.cookie" not in page


def test_submit_plan_require_spec_over_rest(daemon: Any) -> None:
    srv, sessions, cfg = daemon
    repo = cfg.parent / "demo"
    (repo / "mod.py").write_text("def main() -> None:\n    pass\n", encoding="utf-8")
    hdr = {"Authorization": "Bearer test-bearer"}
    tasks = "/v1/projects/demo/tasks"
    _register(srv.port, sessions, "demo", (("master", "master"),))
    spec = {"title": "Spec", "for_you": FOR_YOU, "created_by": "master"}
    created = _request(srv.port, "POST", tasks, body=spec, headers=hdr)[2]
    base = f"{tasks}/{created['task']['task_id']}/actions"
    assignment = {"assignee": "ap-core", "assigned_by": "master"}
    assert _request(srv.port, "POST", f"{base}/assign", body=assignment, headers=hdr)[0] == 200

    def submit(**overrides: Any) -> tuple[int, dict[str, Any]]:
        step = {
            "file": "mod.py",
            "action": "test",
            "where": "after `main`",
            "what": "Cover it.",
            "how": "mod.py:1-2",
            "check": "pytest",
        }
        body: dict[str, Any] = {
            "author": "ap-core",
            "summary": "Cover the main function",
            "steps": [step],
            "inputs": ["mod.py"],
            "outputs": ["test"],
            "test_plan": ["pytest"],
            "files_to_touch": ["mod.py"],
            "require_spec": True,
            "parts": plain_parts(),
            "risks": plain_risks(),
        }
        body.update(overrides)
        status, _, out = _request(srv.port, "POST", f"{base}/submit-plan", body=body, headers=hdr)
        return status, out

    for flag in ("require_spec", "no_code_changes"):
        status, out = submit(**{flag: "false"})
        assert status == 409
        assert out["error"]["message"] == f"{flag} must be true or false"

    status, out = submit(steps=["free text"])
    assert (status, out["error"]["code"]) == (422, "plan_refused")
    assert out["error"]["details"]["plan_id"]
    assert any("step must be an object" in e for e in out["error"]["details"]["errors"])

    bad = {"file": "mod.py", "action": "test", "where": "after `gone`", "what": "x"}
    status, out = submit(steps=[{**bad, "how": "mod.py:1-9", "check": "pytest"}])
    assert status == 422
    assert out["error"]["details"]["errors"] == [
        "step 1: where anchor not in the symbol map: gone",
        "step 1: how range 1-9 is outside mod.py (2 lines)",
    ]

    status, out = submit()
    assert out["validation"]["errors"] == []
    assert out["plan"]["require_spec"] is True
    assert out["gate"]["status"] == "pending"


@pytest.mark.parametrize("bad_id", ["bad\nid", "bad[id]", "bad id"])
def test_rest_register_refuses_invalid_agent_id(daemon: Any, bad_id: str) -> None:
    srv, _, _ = daemon
    hdr = {"Authorization": "Bearer test-bearer"}
    status, _, out = _request(
        srv.port,
        "POST",
        "/v1/projects/demo/agents",
        body={"agent_id": bad_id, "role": "worker"},
        headers=hdr,
    )
    assert status in (400, 409)
    assert "invalid agent id" in out["error"]["message"]


def test_rest_in_progress_task_notes_when_assignee_is_not_listening(daemon: Any) -> None:
    from agentplane.api.routes import ApiRouter
    from agentplane.services.workflow import WorkflowEngine

    srv, sessions, cfg = daemon
    _register(srv.port, sessions, "demo", (("master", "master"), ("ap-core", "worker")))
    wf = WorkflowEngine(cfg.parent / "demo" / ".agentplane")
    tid = wf.create_task("Approved task", "Check listener note", for_you=FOR_YOU)["task_id"]
    wf.assign_task(tid, "ap-core", assigned_by="human")
    plan = wf.submit_plan(
        tid,
        risks=plain_risks(),
        parts=plain_parts(),
        author="ap-core",
        summary="Plan for testing listener note",
        steps=["step 1"],
        inputs=["a.py"],
        outputs=["b.py"],
        test_plan=["pytest"],
        files_to_touch=["b.py"],
    )
    wf.decide_gate(plan["gate"]["gate_id"], decision="approved", decided_by="human")

    class _StubListeners:
        def __init__(self, state: str) -> None:
            self._state = state

        def state(self, agent_id: str) -> dict[str, Any]:
            return {"agent_id": agent_id, "health": self._state}

    down_router = ApiRouter(config_path=cfg, listeners=lambda _sdir: _StubListeners("down"))
    detail = down_router.handle("GET", f"/v1/projects/demo/tasks/{tid}")
    assert (
        detail.body["task"]["next_action"]
        == "approved; ap-core can start (ap-core is not listening)"
    )

    listed = down_router.handle("GET", "/v1/projects/demo/tasks")
    row = next(t for t in listed.body["tasks"] if t["task_id"] == tid)
    assert row["next_action"] == "approved; ap-core can start (ap-core is not listening)"

    up_router = ApiRouter(config_path=cfg, listeners=lambda _sdir: _StubListeners("up"))
    detail_up = up_router.handle("GET", f"/v1/projects/demo/tasks/{tid}")
    assert detail_up.body["task"]["next_action"] == "approved; ap-core can start"


def test_health_names_an_unreadable_project(tmp_path: Path) -> None:
    cfg = tmp_path / "config.toml"
    alpha = tmp_path / "alpha"
    beta = tmp_path / "beta"
    for repo, pid in ((alpha, "alpha"), (beta, "beta")):
        (repo / ".agentplane").mkdir(parents=True)
        with write_connection(repo / ".agentplane") as conn:
            settings_repo.set_setting(conn, "project_name", pid, now=START.isoformat())
        add_project(repo, project_id=pid, name=pid, config_path=cfg)

    auth = AuthManager("test-bearer", clock=lambda: START)
    router = ApiRouter(config_path=cfg, clock=lambda: START)
    srv = DaemonServer(port=0, auth=auth, router=router)
    srv.start_background()
    headers = {"Authorization": "Bearer test-bearer"}
    beta_state = beta / ".agentplane"
    saved_mode = beta_state.stat().st_mode
    try:
        st_401, _, body_401 = _request(srv.port, "GET", "/v1/health")
        assert st_401 == 401
        assert body_401["error"]["code"] == "unauthorized"

        os.chmod(beta_state, 0)
        st, _, body = _request(srv.port, "GET", "/v1/health", headers=headers)
        assert st == 200
        by_id = {row["id"]: row for row in body["projects"]}
        assert by_id["beta"]["unreadable"] is True
        assert by_id["alpha"]["unreadable"] is False
        assert by_id["alpha"]["db_exists"] is True
        os.chmod(beta_state, saved_mode)

        shutil.rmtree(beta_state)
        beta_state.write_text("not a folder", encoding="utf-8")
        st_file, _, file_body = _request(srv.port, "GET", "/v1/health", headers=headers)
        assert st_file == 200
        file_by_id = {row["id"]: row for row in file_body["projects"]}
        assert file_by_id["beta"]["unreadable"] is True
        assert file_by_id["alpha"]["unreadable"] is False
        assert file_by_id["alpha"]["db_exists"] is True
        beta_state.unlink()
        beta_state.mkdir()
        with write_connection(beta_state) as conn:
            settings_repo.set_setting(conn, "project_name", "beta", now=START.isoformat())

        (beta_state / "plane.db").write_text("not a database", encoding="utf-8")
        st_bad, _, bad = _request(srv.port, "GET", "/v1/health", headers=headers)
        assert st_bad == 200
        assert {row["id"] for row in bad["projects"]} == {"alpha", "beta"}

        shutil.rmtree(beta_state)
        st_gone, _, gone = _request(srv.port, "GET", "/v1/health", headers=headers)
        assert st_gone == 200
        gone_by_id = {row["id"]: row for row in gone["projects"]}
        assert gone_by_id["beta"]["db_exists"] is False
        assert gone_by_id["beta"]["unreadable"] is False
        assert gone_by_id["alpha"]["db_exists"] is True
    finally:
        with contextlib.suppress(OSError):
            os.chmod(beta_state, saved_mode)
        srv.stop()


def test_two_daemons_stay_signed_in_in_one_browser(tmp_path: Path) -> None:
    """A browser sends the cookies of 127.0.0.1 to every port, so both travel together."""
    auths = [AuthManager("test-bearer", clock=lambda: START) for _ in range(2)]
    router = ApiRouter(config_path=tmp_path / "config.toml", clock=lambda: START)
    servers = [DaemonServer(port=0, auth=auth, router=router) for auth in auths]
    try:
        cookies, csrfs = [], []
        for server, auth in zip(servers, auths, strict=True):
            server.start_background()
            status, headers, body = _request(
                server.port, "POST", "/v1/auth/pair", body={"code": auth.create_pair_code()}
            )
            assert status == 200
            cookies.append(headers["Set-Cookie"].split(";")[0])
            csrfs.append(body["csrf_token"])
        jar = {"Cookie": "; ".join(cookies)}

        for server in servers:
            assert _request(server.port, "GET", "/v1/health", headers=jar)[0] == 200
        others = {**jar, "X-AgentPlane-CSRF": csrfs[1]}
        status, _, refused = _request(
            servers[0].port, "POST", "/v1/projects/demo/agents", body={}, headers=others
        )
        assert (status, refused["error"]["code"]) == (403, "forbidden")
    finally:
        for server in servers:
            server.stop()
