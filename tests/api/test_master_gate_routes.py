"""Send back is the human's alone, and Home says why a gate is still theirs."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from tests.services.test_master_gate import NOW, Project, _git, install_open_gh

from agentplane.api.errors import ForbiddenError, InvalidTransitionError
from agentplane.api.routes import ApiRouter
from agentplane.cli.project import add_project
from agentplane.services import master_gate
from agentplane.storage.db import write_connection
from agentplane.storage.repositories import settings


@pytest.fixture
def demo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Project, ApiRouter]:
    install_open_gh(tmp_path, monkeypatch)
    project = Project(tmp_path)
    config = tmp_path / "config.toml"
    add_project(project.root, project_id="demo", config_path=config)
    return project, ApiRouter(config_path=config)


def test_only_a_dashboard_session_sends_an_approval_back(
    demo: tuple[Project, ApiRouter],
) -> None:
    project, router = demo
    task_id = project.plan(["src/app/a.py"])
    master_gate.approve(project.wf, task_id, "boss")
    path = f"/v1/projects/demo/gates/{project.gates(task_id)[0]['gate_id']}/actions/send-back"

    with pytest.raises(ForbiddenError):
        router.handle("POST", path, body={"note": "no"}, auth="bearer")
    assert project.task(task_id)["state"] == "in_progress"

    done = router.handle("POST", path, body={"note": "no"}, auth="session")
    assert done.status == 200
    assert project.task(task_id)["state"] == "planning"


def test_home_names_the_reason_and_lists_what_the_master_did(
    demo: tuple[Project, ApiRouter],
) -> None:
    project, router = demo
    big = project.plan(["pyproject.toml"])

    home = router.handle("GET", "/v1/projects").body
    found = next(p for p in home["projects"] if p["id"] == "demo")
    gate = next(item for item in home["attention"] if item["kind"] == "gate")
    assert gate["master_refusal"] == "Big: pyproject.toml is a dependency or build file."
    assert found["master_did"] == []

    small = project.plan(["src/app/new.py"])
    master_gate.approve(project.wf, small, "boss")
    home = router.handle("GET", "/v1/projects").body
    found = next(p for p in home["projects"] if p["id"] == "demo")
    assert [(item["task_id"], item["what"]) for item in found["master_did"]] == [(small, "plan")]
    assert big != small


def test_send_back_on_merged_work_opens_a_revert(
    demo: tuple[Project, ApiRouter], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, router = demo
    task_id = project.plan(["src/app/a.py"])
    master_gate.approve(project.wf, task_id, "boss")
    head = project.hand_in(task_id)
    master_gate.approve(project.wf, task_id, "boss")
    gate_id = project.gates(task_id)[-1]["gate_id"]
    _git(project.root, "push", "-q", "origin", f"{head}:main")
    _git(project.root, "fetch", "-q")
    project.pulls.mark_merged(task_id, 1, by="boss")
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    gh = bindir / "gh"
    gh.write_text(
        "#!/bin/sh\n"
        'if [ "$1" = "pr" ] && [ "$2" = "create" ]; then\n'
        '  echo "$@" | grep -q -- "--draft" || exit 1\n'
        "  echo https://example.test/pull/2; exit 0\n"
        "fi\n"
        "exit 1\n",
        encoding="utf-8",
    )
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}")
    path = f"/v1/projects/demo/gates/{gate_id}/actions/send-back"
    done = router.handle("POST", path, body={"note": "undo"}, auth="session")
    assert done.status == 200
    assert done.body["revert"]["url"] == "https://example.test/pull/2"
    assert project.task(task_id)["state"] == "done"


def test_send_back_of_a_plan_on_merged_work_opens_nothing(
    demo: tuple[Project, ApiRouter], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, router = demo
    task_id = project.plan(["src/app/a.py"])
    plan_gate = project.gates(task_id)[0]["gate_id"]
    master_gate.approve(project.wf, task_id, "boss")
    head = project.hand_in(task_id)
    master_gate.approve(project.wf, task_id, "boss")
    _git(project.root, "push", "-q", "origin", f"{head}:main")
    _git(project.root, "fetch", "-q")
    project.pulls.mark_merged(task_id, 1, by="boss")
    marker = tmp_path / "gh-create"
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    gh = bindir / "gh"
    gh.write_text(
        "#!/bin/sh\n"
        'if [ "$1" = "pr" ] && [ "$2" = "create" ]; then\n'
        f"  echo created > {marker}\n"
        "  echo https://example.test/pull/2; exit 0\n"
        "fi\n"
        "exit 1\n",
        encoding="utf-8",
    )
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}")
    path = f"/v1/projects/demo/gates/{plan_gate}/actions/send-back"
    with pytest.raises(InvalidTransitionError, match="already merged") as refused:
        router.handle("POST", path, body={"note": "undo"}, auth="session")
    assert refused.value.http_status == 409
    assert not marker.exists()
    _git(project.root, "fetch", "-q", "origin")
    remote = _git(project.root, "ls-remote", "--heads", "origin")
    assert "revert-" not in remote
    assert not (project.gates(task_id)[0]["payload"] or {}).get("sent_back")


def test_home_says_nothing_about_the_master_with_the_permission_off(
    demo: tuple[Project, ApiRouter],
) -> None:
    project, router = demo
    project.plan(["pyproject.toml"])
    with write_connection(project.state) as conn:
        settings.set_setting(conn, "master.permission", "off", now=NOW)

    home = router.handle("GET", "/v1/projects").body

    assert [item["master_refusal"] for item in home["attention"] if item["kind"] == "gate"] == [
        None
    ]
