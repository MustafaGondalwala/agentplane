"""Agents with only MCP or only HTTP read a question and answer it.

This is the lowest level of being reachable: no command line, no listener and no
hook, so nothing wakes them. They find out what is new when they ask.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from agentplane.storage.db import read_connection
from agentplane.storage.repositories import events as events_repo

from .harness import Plane

ASKER = "asker"
BY_MCP = "only-mcp"
BY_HTTP = "only-http"

Feed = dict[str, Any]


def _tool(plane: Plane, project: str, agent: str, tool: str, **arguments: Any) -> Any:
    status, rpc = plane.mcp(project, agent, tool, **arguments)
    assert status == 200, rpc
    assert "result" in rpc, rpc
    return json.loads(rpc["result"]["content"][0]["text"])["result"]


def _read_mark(plane: Plane, project: str, agent: str) -> int:
    """The stored read mark, looked at without asking as the agent."""
    with read_connection(plane.repos[project] / ".agentplane") as conn:
        return events_repo.get_cursor(conn, agent)


def _messages(plane: Plane, project: str, thread_id: str) -> list[tuple[str, str]]:
    thread = plane.api("GET", project, f"threads/{thread_id}")["thread"]
    return [(str(message["author"]), str(message["body"])) for message in thread["messages"]]


def test_agents_with_only_mcp_or_http_read_and_answer(plane: Plane) -> None:
    project = plane.add_repo("demo")
    plane.register(project, ASKER)
    plane.register(project, BY_MCP, tier="worker")
    plane.register(project, BY_HTTP, tier="worker")
    questions = {BY_MCP: "Which port do you use?", BY_HTTP: "Which file do you change?"}
    answers = {BY_MCP: "Port 8080.", BY_HTTP: "Only routes.py."}
    threads = {
        agent: str(
            plane.api(
                "POST",
                project,
                "threads",
                {"from_agent": ASKER, "to_agent": agent, "question": question},
            )["thread"]["thread_id"]
        )
        for agent, question in questions.items()
    }

    # Time passes and the daemon does its rounds. Neither agent has asked.
    plane.clock.advance(10)
    plane.tick()
    for agent, thread_id in threads.items():
        assert _read_mark(plane, project, agent) == 0
        assert _messages(plane, project, thread_id) == [(ASKER, questions[agent])]

    def by_mcp(advance: bool) -> Feed:
        feed: Feed = _tool(plane, project, BY_MCP, "plane_bus", action="sync", advance=advance)
        return feed

    def by_http(advance: bool) -> Feed:
        return plane.api("POST", project, f"agents/{BY_HTTP}/actions/sync", {"advance": advance})

    def reply_by_mcp(thread_id: str, body: str) -> None:
        _tool(
            plane,
            project,
            BY_MCP,
            "plane_ask",
            action="reply",
            thread_id=thread_id,
            status="answered",
            body=body,
        )

    def reply_by_http(thread_id: str, body: str) -> None:
        reply = {"author": BY_HTTP, "status": "answered", "body": body}
        plane.api("POST", project, f"threads/{thread_id}/replies", reply)

    ways: dict[str, tuple[Callable[[bool], Feed], Callable[[str, str], None]]] = {
        BY_MCP: (by_mcp, reply_by_mcp),
        BY_HTTP: (by_http, reply_by_http),
    }
    for agent, (what_is_new, answer) in ways.items():
        thread_id = threads[agent]

        new = what_is_new(False)
        assert [item["id"] for item in new["inbox"]] == [thread_id]
        assert any(questions[agent] in event["summary"] for event in new["events"]), new
        assert _read_mark(plane, project, agent) == 0

        answer(thread_id, answers[agent])

        marked = what_is_new(True)
        assert marked["cursor_seq"] == _read_mark(plane, project, agent) > 0
        again = what_is_new(False)
        assert (again["events"], again["inbox"], again["unread_count"]) == ([], [], 0)

    waiting = plane.api("POST", project, f"agents/{ASKER}/actions/sync", {})["inbox"]
    assert {item["id"]: item["action"] for item in waiting} == {
        thread_id: "close" for thread_id in threads.values()
    }
    for agent, thread_id in threads.items():
        assert _messages(plane, project, thread_id) == [
            (ASKER, questions[agent]),
            (agent, answers[agent]),
        ]
