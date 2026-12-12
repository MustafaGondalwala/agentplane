"""Two repositories with the same folder name never read or write each other's board.

PRD success metric "Wrong-project actions: zero" (K14, M6), through the real
daemon, CLI and MCP endpoint.
"""

from __future__ import annotations

import json

import pytest

from .harness import Plane


def _two_projects(plane: Plane) -> tuple[str, str]:
    first = plane.add_repo("one", "app")
    second = plane.add_repo("two", "app")
    for project in (first, second):
        for agent in ("ap-a", "ap-b"):
            plane.register(project, agent)
    return first, second


def _threads(plane: Plane, project: str) -> list[str]:
    return [row["thread_id"] for row in plane.api("GET", project, "threads")["threads"]]


def test_same_named_repos_keep_separate_boards_on_every_interface(plane: Plane) -> None:
    first, second = _two_projects(plane)
    assert first == "app"
    assert second != first

    for project in (first, second):
        repo = plane.repos[project]
        rc, out = plane.cli("whoami", cwd=repo)
        assert rc == 0, out
        assert out["project"]["id"] == project

    rc, asked = plane.cli(
        "--as",
        "ap-a",
        "ask",
        "--to",
        "ap-b",
        "--question",
        "only on the first board",
        cwd=plane.repos[first],
    )
    assert rc == 0, asked
    assert asked["project"]["id"] == first
    thread_id = asked["result"]["thread_id"]

    assert _threads(plane, first) == [thread_id]
    assert _threads(plane, second) == []

    status, rpc = plane.mcp(second, "ap-b", "plane_ask", action="list")
    assert status == 200, rpc
    envelope = json.loads(rpc["result"]["content"][0]["text"])
    assert envelope["project"]["id"] == second
    assert envelope["result"] == []
    assert envelope["_plane_delta"]["unread_count"] == 0

    rc, reply = plane.cli(
        "--as",
        "ap-b",
        "reply",
        "--thread",
        thread_id,
        "--status",
        "answered",
        "--body",
        "from the wrong repo",
        cwd=plane.repos[second],
    )
    assert rc != 0, reply
    shown = plane.api("GET", first, f"threads/{thread_id}")["thread"]
    assert "from the wrong repo" not in json.dumps(shown)

    for project in (first, second):
        assert (plane.repos[project] / ".agentplane" / "plane.db").is_file()


def test_conflicting_or_missing_project_is_refused_and_writes_nothing(plane: Plane) -> None:
    first, second = _two_projects(plane)
    ask = ("--as", "ap-a", "ask", "--to", "ap-b", "--question", "must not land")

    rc, out = plane.cli(
        "--project",
        first,
        *ask,
        cwd=plane.repos[second],
        env={"AGENT_PLANE_DIR": str(plane.repos[second] / ".agentplane")},
    )
    assert rc == 65, out
    assert out["error"]["code"] == "project_mismatch"

    rc, out = plane.cli(*ask, cwd=plane.root)
    assert rc == 66, out

    status, body = plane.mcp(
        first,
        "ap-a",
        "plane_ask",
        action="ask",
        to_agent="ap-b",
        question="must not land",
        project_id=second,
    )
    assert status == 409, body

    status, body = plane.mcp("app-unknown", "ap-a", "plane_ask", action="list")
    assert status == 404, body

    assert _threads(plane, first) == []
    assert _threads(plane, second) == []


def test_an_id_held_by_another_live_repo_cannot_be_taken(plane: Plane) -> None:
    first = plane.add_repo("one", "app")
    other = plane.root / "two" / "app"
    other.mkdir(parents=True)

    rc, out = plane.cli("project", "add", str(other), "--id", first, cwd=plane.root)
    assert rc != 0, out

    rc, listed = plane.cli("project", "list", cwd=plane.root)
    assert rc == 0, listed
    assert [(row["id"], row["repo_path"]) for row in listed["result"]] == [
        (first, str(plane.repos[first].resolve()))
    ]


@pytest.mark.xfail(reason="CLI error output has no project (K14c); raised to ap-qa", strict=False)
def test_a_refused_command_names_the_project_it_ran_against(plane: Plane) -> None:
    _first, second = _two_projects(plane)

    rc, out = plane.cli("thread", "show", "--id", "thr_nope", cwd=plane.repos[second])

    assert rc != 0, out
    assert out["project"]["id"] == second
