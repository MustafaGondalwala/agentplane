"""The task list filters on state and assignee and says when it was cut (T-66)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from agentplane.api.routes import TASK_LIST_LIMIT, ApiRouter
from agentplane.cli.project import add_project
from agentplane.storage.db import write_connection

NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)
STAMP = NOW.isoformat()
_INSERT = (
    "INSERT INTO tasks (task_id, title, description, role, state, assignee, owned_paths_json, "
    "created_by, created_at, updated_at) "
    "VALUES (?, 'task', '', 'coding', ?, ?, '[]', 'human', ?, ?)"
)


def _router(tmp_path: Path, rows: list[tuple[str, str, str]]) -> tuple[ApiRouter, str]:
    """A project with the given (task id, state, assignee) rows."""
    repo = tmp_path / "demo"
    state = repo / ".agentplane"
    state.mkdir(parents=True)
    with write_connection(state) as conn:
        conn.executemany(_INSERT, [(tid, st, who, STAMP, STAMP) for tid, st, who in rows])
    config = tmp_path / "c.toml"
    add_project(repo, project_id="demo", config_path=config)
    return ApiRouter(config_path=config, clock=lambda: NOW), "/v1/projects/demo/tasks"


def _ids(body: dict[str, object]) -> list[str]:
    tasks = body["tasks"]
    assert isinstance(tasks, list)
    return sorted(str(task["task_id"]) for task in tasks)


def test_state_and_assignee_filter_the_rows(tmp_path: Path) -> None:
    router, path = _router(
        tmp_path,
        [
            ("t1", "planning", "w1"),
            ("t2", "planning", "w1"),
            ("t3", "planning", "w2"),
            ("t4", "done", "w1"),
        ],
    )

    body = router.handle(
        "GET", path, query={"state": ["planning"], "assignee": ["w1"]}, auth="bearer"
    ).body

    assert _ids(body) == ["t1", "t2"]
    assert body["truncated"] is False


def test_a_short_list_is_not_cut(tmp_path: Path) -> None:
    router, path = _router(tmp_path, [("t1", "planning", "w1"), ("t2", "planning", "w1")])

    body = router.handle("GET", path, auth="bearer").body

    assert len(body["tasks"]) == 2  # type: ignore[arg-type]
    assert body["truncated"] is False


def test_more_than_the_limit_is_cut_and_says_so(tmp_path: Path) -> None:
    rows = [(f"t{i:04d}", "planning", "w1") for i in range(TASK_LIST_LIMIT + 1)]
    router, path = _router(tmp_path, rows)

    body = router.handle("GET", path, auth="bearer").body

    assert len(body["tasks"]) == TASK_LIST_LIMIT  # type: ignore[arg-type]
    assert body["truncated"] is True
