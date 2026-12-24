"""The daemon task list sends the filters it was given (tkt T-66)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast

import pytest

from agentplane.cli import daemon_client
from agentplane.cli.project import ResolvedProject

_CALLER = "test-caller"


def _list_args(**overrides: Any) -> SimpleNamespace:
    values: dict[str, Any] = {"cmd": "task", "ts_cmd": "list", "state": None, "assignee": None}
    values.update(overrides)
    return SimpleNamespace(**values)


def _run_list(monkeypatch: pytest.MonkeyPatch, args: SimpleNamespace) -> list[str]:
    paths: list[str] = []

    def fake_request(method: str, path: str, **_: Any) -> tuple[int, dict[str, Any]]:
        paths.append(path)
        return 200, {"tasks": [{"task_id": "task_1"}], "next": None}

    monkeypatch.setattr(daemon_client, "_request", fake_request)
    project = cast(ResolvedProject, SimpleNamespace(id="app"))
    code, tasks = cast(
        tuple[int, Any],
        daemon_client._http_command(args, project, port=1, token=_CALLER, actor="ap-master"),
    )
    assert code == 0
    assert tasks == [{"task_id": "task_1"}]
    return paths


def test_state_and_assignee_reach_the_server_query(monkeypatch: pytest.MonkeyPatch) -> None:
    paths = _run_list(monkeypatch, _list_args(state="planning", assignee="dev-8"))

    assert paths == ["/v1/projects/app/tasks?limit=200&state=planning&assignee=dev-8"]


def test_no_filter_sends_only_the_row_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    paths = _run_list(monkeypatch, _list_args())

    assert paths == ["/v1/projects/app/tasks?limit=200"]


def test_one_filter_is_sent_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    paths = _run_list(monkeypatch, _list_args(assignee="dev-8"))

    assert paths == ["/v1/projects/app/tasks?limit=200&assignee=dev-8"]
