"""The Lessons routes: anyone signed in reads, only the dashboard decides."""

from __future__ import annotations

from typing import Any

from tests.api.test_server_rest import _request, daemon  # noqa: F401

from agentplane.api.auth import session_cookie_name
from agentplane.cli.project import knowledge_store

BEARER = {"Authorization": "Bearer test-bearer"}
BASE = "/v1/projects/demo"
WHY = "It stops a known mistake."


def test_only_the_dashboard_decides_and_switches(daemon: Any) -> None:  # noqa: F811
    srv, auth, cfg = daemon
    repo = cfg.parent / "demo"
    (repo / "app.py").write_text("x = 1\n", encoding="utf-8")
    knowledge_store(repo, repo / ".agentplane").append_candidate(
        {
            "title": "WHEN x changes DO test it",
            "summary": "BECAUSE it is read",
            "author": "w1",
            "evidence": [{"path": "app.py"}],
        }
    )
    session = auth.exchange_pair_code(auth.create_pair_code())
    human = {
        "Cookie": f"{session_cookie_name(srv.port)}={session.session_id}",
        "X-AgentPlane-CSRF": session.csrf_token,
    }

    def send(
        method: str, path: str, head: dict[str, str], body: dict[str, Any] | None = None
    ) -> tuple[int, dict[str, Any]]:
        status, _, answer = _request(srv.port, method, BASE + path, headers=head, body=body)
        return status, answer

    status, page = send("GET", "/lessons", BEARER)
    assert (status, page["master"]) == (200, "off")
    [waiting] = page["waiting"]
    keep = {"id": waiting["id"], "rule": "useful", "reason": WHY}
    switch = {"key": "knowledge.master_lessons", "value": "on"}

    assert send("POST", "/lessons/actions/keep", BEARER, keep)[0] == 403
    assert send("POST", "/settings", BEARER, switch)[0] == 403
    assert send("POST", "/settings", human, switch)[0] == 200
    assert send("POST", "/settings", human, {**switch, "value": "maybe"})[0] >= 400

    status, kept = send("POST", "/lessons/actions/keep", human, keep)
    assert (status, kept["action"]["by"]) == (200, "human")
    undo = {"action_id": kept["action"]["id"], "reason": WHY}
    assert send("POST", "/lessons/actions/undo", BEARER, undo)[0] == 403
    assert send("POST", "/lessons/actions/undo", human, undo)[0] == 200
    drop = {"id": waiting["id"], "rule": "no-use", "reason": WHY}
    assert send("POST", "/lessons/actions/drop", human, drop)[0] == 200
    assert send("GET", "/lessons", BEARER)[1]["waiting"] == []
    assert send("POST", "/lessons/actions/merge", human, drop)[0] == 404
