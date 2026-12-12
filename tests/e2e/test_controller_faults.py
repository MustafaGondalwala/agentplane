"""Fault injection against the daemon's scheduler and controller.

PRD success metric "Worker-chat problems flagged, with one alert per incident"
(M14). Each fault is injected into real files, then one scheduler pass runs.
"""

from __future__ import annotations

import os
from typing import Any

from .harness import Plane

MASTER = "ap-master"
WORKER = "ap-worker"


def _project(plane: Plane, *parts: str) -> str:
    project = plane.add_repo(*parts)
    plane.register(project, MASTER, tier="master")
    plane.register(project, WORKER, tier="worker", parent=MASTER)
    plane.api("POST", project, "settings", {"key": "master_address", "value": MASTER})
    return project


def _kill_listener(plane: Plane, project: str, agent: str, pid: int) -> None:
    """Leave the pidfile of a listener that died just now."""
    pidfile = plane.repos[project] / ".agentplane" / "listeners" / f"{agent}.pid"
    pidfile.parent.mkdir(parents=True, exist_ok=True)
    pidfile.write_text(f"{pid}\n", encoding="utf-8")
    stamp = plane.clock().timestamp()
    os.utime(pidfile, (stamp, stamp))


def _events(plane: Plane, project: str, agent: str, kind: str) -> list[dict[str, Any]]:
    rc, out = plane.cli("--as", agent, "sync", "--limit", "200", cwd=plane.repos[project])
    assert rc == 0, out
    return [event for event in out["result"]["events"] if event["kind"] == kind]


def _health(plane: Plane, project: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = plane.api("GET", project, "health")["health"]["items"]
    return items


def test_dead_listener_with_unread_work_raises_one_alert(plane: Plane, dead_pid: int) -> None:
    project = _project(plane, "app")
    plane.api(
        "POST",
        project,
        "threads",
        {"from_agent": MASTER, "to_agent": WORKER, "question": "status?"},
    )
    _kill_listener(plane, project, WORKER, dead_pid)

    plane.tick()
    assert not _events(plane, project, MASTER, "agent.stuck.deaf")

    plane.clock.advance(11)
    for _ in range(3):
        plane.tick()

    alerts = _events(plane, project, MASTER, "agent.stuck.deaf")
    assert len(alerts) == 1, alerts
    deaf = [item for item in _health(plane, project) if item["health"] == "deaf"]
    assert [(item["owner"], item["next_actor"]) for item in deaf] == [(WORKER, MASTER)]
    assert not _events(plane, project, WORKER, "agent.stuck.deaf")


def test_missed_eta_wakes_the_owner_once(plane: Plane) -> None:
    project = _project(plane, "app")
    thread_id = plane.api(
        "POST", project, "threads", {"from_agent": MASTER, "to_agent": WORKER, "question": "fix it"}
    )["thread"]["thread_id"]
    plane.api(
        "POST",
        project,
        f"threads/{thread_id}/replies",
        {"author": WORKER, "status": "working", "body": "on it", "eta_minutes": 5},
    )

    plane.tick()
    assert not _events(plane, project, WORKER, "ask.eta_missed")

    plane.clock.advance(6)
    for _ in range(3):
        plane.tick()

    assert len(_events(plane, project, WORKER, "ask.eta_missed")) == 1
    overdue = [item for item in _health(plane, project) if item["health"] == "overdue_eta"]
    assert [(item["item_id"], item["next_actor"]) for item in overdue] == [(thread_id, WORKER)]
    assert len(_events(plane, project, WORKER, "controller.nudge")) == 1


def test_quarantine_releases_a_dead_agents_ticket(plane: Plane) -> None:
    project = _project(plane, "app")
    plane.register(project, "ap-qa")
    plane.api("POST", project, "settings", {"key": "qa_agent", "value": "ap-qa"})
    ticket_id = plane.api(
        "POST",
        project,
        "tickets",
        {"actor": "ap-qa", "title": "a defect", "evidence": ["src/x.py:1"]},
    )["ticket"]["ticket_id"]
    plane.api(
        "POST",
        project,
        f"tickets/{ticket_id}/actions/triage",
        {"actor": MASTER, "root_cause": "c", "acceptance": ["fixed"], "owner": WORKER},
    )
    assert plane.api("GET", project, f"tickets/{ticket_id}")["ticket"]["owner"] == WORKER

    plane.api(
        "POST",
        project,
        "controller/actions/quarantine",
        {"agent_id": WORKER, "reason": "stopped answering", "actor": MASTER},
    )

    ticket = plane.api("GET", project, f"tickets/{ticket_id}")["ticket"]
    assert (ticket["owner"], ticket["state"]) == (None, "triaged")


def test_one_corrupt_database_does_not_stop_the_other_projects(plane: Plane) -> None:
    broken = _project(plane, "a-broken")
    healthy = _project(plane, "b-healthy")
    thread_id = plane.api(
        "POST", healthy, "threads", {"from_agent": MASTER, "to_agent": WORKER, "question": "ping"}
    )["thread"]["thread_id"]
    state = plane.repos[broken] / ".agentplane"
    for leftover in state.glob("plane.db-*"):
        leftover.unlink()
    (state / "plane.db").write_bytes(b"this is not a database\n" * 200)
    plane.clock.advance(31)

    swept = plane.tick()

    assert "error" in swept[broken]
    assert swept[healthy]["overdue"] == [thread_id]
    status, _body = plane.request("GET", f"/v1/projects/{broken}/threads")
    assert status >= 500
    status, _body = plane.request("GET", "/v1/health")
    assert status == 200
    assert plane.api("GET", healthy, "threads")["threads"][0]["status"] == "escalated"
