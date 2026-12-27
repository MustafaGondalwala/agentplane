"""The daemon task list sends its filters and says when the list was cut (T-66)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast

import pytest

from agentplane.cli import daemon_client
from agentplane.cli.project import ResolvedProject

_CALLER = "test-caller"


def _list_args(**overrides: Any) -> SimpleNamespace:
    values: dict[str, Any] = {
        "cmd": "task",
        "ts_cmd": "list",
        "state": None,
        "assignee": None,
        "as_json": False,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _run_list(
    monkeypatch: pytest.MonkeyPatch, args: SimpleNamespace, body: dict[str, Any] | None = None
) -> tuple[list[str], Any]:
    paths: list[str] = []
    answer = body if body is not None else {"tasks": [{"task_id": "task_1"}], "truncated": False}

    def fake_request(method: str, path: str, **_: Any) -> tuple[int, dict[str, Any]]:
        paths.append(path)
        return 200, answer

    monkeypatch.setattr(daemon_client, "_request", fake_request)
    project = cast(ResolvedProject, SimpleNamespace(id="app"))
    code, tasks = cast(
        tuple[int, Any],
        daemon_client._http_command(args, project, port=1, token=_CALLER, actor="ap-master"),
    )
    assert code == 0
    return paths, tasks


def test_state_and_assignee_reach_the_server_query(monkeypatch: pytest.MonkeyPatch) -> None:
    paths, tasks = _run_list(monkeypatch, _list_args(state="planning", assignee="dev-8"))

    assert paths == ["/v1/projects/app/tasks?limit=1000&state=planning&assignee=dev-8"]
    assert tasks == [{"task_id": "task_1"}]


def test_no_filter_sends_only_the_row_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    paths, _ = _run_list(monkeypatch, _list_args())

    assert paths == ["/v1/projects/app/tasks?limit=1000"]


def test_one_filter_is_sent_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    paths, _ = _run_list(monkeypatch, _list_args(assignee="dev-8"))

    assert paths == ["/v1/projects/app/tasks?limit=1000&assignee=dev-8"]


def test_a_cut_json_list_says_so_and_how_to_narrow_it(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _run_list(
        monkeypatch,
        _list_args(as_json=True),
        {"tasks": [{"task_id": "t"}], "truncated": True},
    )

    err = capsys.readouterr().err
    assert "showing the first 1000 tasks" in err
    assert "--state or --assignee" in err


def test_a_cut_text_list_writes_no_note_to_stderr(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _run_list(monkeypatch, _list_args(), {"tasks": [{"task_id": "t"}], "truncated": True})

    assert capsys.readouterr().err == ""


def test_a_full_list_writes_nothing_to_stderr(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _run_list(monkeypatch, _list_args(), {"tasks": [{"task_id": "t"}], "truncated": False})

    assert capsys.readouterr().err == ""
