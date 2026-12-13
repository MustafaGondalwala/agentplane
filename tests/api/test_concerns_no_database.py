"""GET tickets/concerns answers on a project that has no database yet (tkt_77f4718272)."""

from __future__ import annotations

from pathlib import Path

from agentplane.api.routes import ApiRouter
from agentplane.cli.project import add_project
from agentplane.storage.db import write_connection


def _project(tmp_path: Path) -> tuple[ApiRouter, Path]:
    repo = tmp_path / "demo"
    state = repo / ".agentplane"
    state.mkdir(parents=True)
    config = tmp_path / "config.toml"
    add_project(repo, project_id="demo", config_path=config)
    return ApiRouter(config_path=config), state


def test_concerns_on_a_project_without_a_database_is_an_empty_list(tmp_path: Path) -> None:
    router, state = _project(tmp_path)
    assert not (state / "plane.db").exists()

    response = router.handle("GET", "/v1/projects/demo/tickets/concerns")

    assert response.status == 200
    assert response.body["concerns"] == []
    assert not (state / "plane.db").exists()


def test_concerns_on_a_project_with_a_database_still_answers(tmp_path: Path) -> None:
    router, state = _project(tmp_path)
    with write_connection(state):
        pass

    response = router.handle("GET", "/v1/projects/demo/tickets/concerns")

    assert response.status == 200
    assert response.body["concerns"] == []
