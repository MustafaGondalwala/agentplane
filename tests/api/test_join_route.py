"""GET /v1/projects/{project}/join: the text join prints, the same for the dashboard and a chat."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from agentplane.api.routes import ApiRouter
from agentplane.cli.join import build_join_prompt, join_payload
from agentplane.cli.project import add_project
from agentplane.storage.db import write_connection
from agentplane.storage.repositories import agents as agents_repo

START = datetime(2026, 12, 6, 10, 0, tzinfo=UTC)


def _router(tmp_path: Path) -> ApiRouter:
    cfg = tmp_path / "config.toml"
    repo = tmp_path / "demo"
    state = repo / ".agentplane"
    state.mkdir(parents=True)
    with write_connection(state):
        pass
    add_project(repo, project_id="demo", name="Demo", config_path=cfg)
    return ApiRouter(config_path=cfg, clock=lambda: START)


def _join(router: ApiRouter, role: str, **query: str) -> dict[str, object]:
    params = {"role": [role], **{k: [v] for k, v in query.items()}}
    response = router.handle("GET", "/v1/projects/demo/join", query=params, auth="session")
    assert response.status == 200
    return response.body


@pytest.mark.parametrize("role", ["master", "worker", "qa", "research"])
def test_the_route_returns_the_text_join_prints_for_each_role(tmp_path: Path, role: str) -> None:
    body = _join(_router(tmp_path), role)

    expected = build_join_prompt(project_id="demo", role=role, agent_id=f"{role}-1")
    assert body["prompt"] == expected
    assert body["prompt"] == join_payload(project_id="demo", role=role)["prompt"]


def test_an_agent_id_and_a_module_reach_the_text(tmp_path: Path) -> None:
    body = _join(_router(tmp_path), "worker", agent="alice", module="cli")

    assert body["agent_id"] == "alice"
    assert body["prompt"] == build_join_prompt(
        project_id="demo", role="worker", agent_id="alice", module="cli"
    )


def test_an_unknown_role_gets_the_worker_text(tmp_path: Path) -> None:
    body = _join(_router(tmp_path), "reviewer")

    assert "You are a WORKER" in str(body["prompt"])


def test_the_route_includes_the_context_pack(tmp_path: Path) -> None:
    body = _join(_router(tmp_path), "qa")

    context = body["context"]
    assert isinstance(context, dict)
    assert isinstance(context["text"], str)
    assert isinstance(context["tokens"], int)
    assert context["tokens"] <= 4000


def _register(tmp_path: Path, agent_id: str) -> None:
    with write_connection(tmp_path / "demo" / ".agentplane") as conn:
        agents_repo.upsert_agent(
            conn,
            agent_id=agent_id,
            role="worker",
            tier="worker",
            parent_agent=None,
            runtime="cli",
            session_ref=None,
            status="idle",
            owned_paths=[],
            metadata={},
            now=START.isoformat(),
        )


def test_the_route_suggests_the_next_free_worker_name(tmp_path: Path) -> None:
    router = _router(tmp_path)
    _register(tmp_path, "worker-1")

    body = _join(router, "worker")

    assert body["agent_id"] == "worker-2"
    assert body["warning"] is None


def test_the_route_returns_a_warning_for_a_taken_name(tmp_path: Path) -> None:
    router = _router(tmp_path)
    _register(tmp_path, "worker-1")

    body = _join(router, "worker", agent="worker-1")

    assert body["agent_id"] == "worker-1"
    assert isinstance(body["warning"], str)
    assert "already registered" in body["warning"]
