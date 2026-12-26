"""Tests for user config, project registry, and ADR-0003 project resolution."""

from __future__ import annotations

import stat
from pathlib import Path

import pytest

from agentplane.api.errors import NotFoundError, ProjectMismatchError, ProjectRequiredError
from agentplane.cli.project import (
    add_project,
    ensure_bearer_token,
    format_project_banner,
    get_project,
    is_registered,
    list_projects,
    read_bearer_token,
    remove_project,
    resolve_project,
)


def test_bearer_token_generation_permissions_and_rotation(tmp_path: Path) -> None:
    cfg = tmp_path / "cfg" / "config.toml"
    assert read_bearer_token(cfg) is None
    tok1 = ensure_bearer_token(cfg)
    assert len(tok1) >= 32
    assert ensure_bearer_token(cfg) == tok1
    mode = stat.S_IMODE(cfg.stat().st_mode)
    assert mode == 0o600

    tok2 = ensure_bearer_token(cfg, rotate=True)
    assert tok2 != tok1
    assert read_bearer_token(cfg) == tok2


def test_project_registry_add_list_get_remove(tmp_path: Path) -> None:
    cfg = tmp_path / "config.toml"
    repo = tmp_path / "my-repo"
    (repo / ".agentplane").mkdir(parents=True)

    rec = add_project(repo, project_id="my-proj", name="My Project", config_path=cfg)
    assert rec.id == "my-proj"
    assert rec.db_path == (repo / ".agentplane" / "plane.db").resolve()
    assert [p.id for p in list_projects(cfg)] == ["my-proj"]
    assert get_project("my-proj", cfg).name == "My Project"

    assert remove_project("my-proj", cfg) is True
    assert remove_project("my-proj", cfg) is False
    with pytest.raises(NotFoundError, match="unknown project"):
        get_project("my-proj", cfg)


def test_resolve_project_order_and_mismatch_refusal(tmp_path: Path) -> None:
    cfg = tmp_path / "config.toml"
    repo_a = tmp_path / "repo-a"
    repo_b = tmp_path / "repo-b"
    (repo_a / ".agentplane").mkdir(parents=True)
    (repo_b / ".agentplane").mkdir(parents=True)
    add_project(repo_a, project_id="proj-a", config_path=cfg)

    # 1. Explicit registry id
    res_flag = resolve_project(project_arg="proj-a", env={}, cwd=tmp_path, config_path=cfg)
    assert res_flag.id == "proj-a"
    assert res_flag.source == "--project proj-a"
    assert format_project_banner(res_flag) == "project: repo-a (source: --project proj-a)"

    # 2. Environment AGENT_PLANE_DIR
    res_env = resolve_project(
        env={"AGENT_PLANE_DIR": str(repo_b / ".agentplane")}, cwd=tmp_path, config_path=cfg
    )
    assert res_env.state_dir == (repo_b / ".agentplane").resolve()
    assert res_env.source == "env AGENT_PLANE_DIR"

    # 3. CWD walk-up
    nested = repo_b / "src" / "pkg"
    nested.mkdir(parents=True)
    res_cwd = resolve_project(env={}, cwd=nested, config_path=cfg)
    assert res_cwd.state_dir == (repo_b / ".agentplane").resolve()

    # 4. Mismatch between --project and AGENT_PLANE_DIR -> exit 65 / 409
    with pytest.raises(ProjectMismatchError) as exc_info:
        resolve_project(
            project_arg="proj-a",
            env={"AGENT_PLANE_DIR": str(repo_b / ".agentplane")},
            cwd=tmp_path,
            config_path=cfg,
        )
    assert exc_info.value.cli_exit == 65
    assert exc_info.value.http_status == 409

    # 5. No project anywhere -> exit 66 / 400
    empty = tmp_path / "nowhere"
    empty.mkdir()
    with pytest.raises(ProjectRequiredError) as req_exc:
        resolve_project(env={}, cwd=empty, config_path=cfg)
    assert req_exc.value.cli_exit == 66
    assert req_exc.value.http_status == 400


def test_same_directory_name_never_borrows_another_projects_id(tmp_path: Path) -> None:
    cfg = tmp_path / "config.toml"
    first, second, stranger = (tmp_path / name / "app" for name in ("x", "y", "z"))
    for repo in (first, second, stranger):
        (repo / ".agentplane").mkdir(parents=True)
    add_project(first, project_id="app", config_path=cfg)
    add_project(second, project_id="app-two", name="Second", config_path=cfg)

    for found in (
        resolve_project(env={}, cwd=second, config_path=cfg),
        resolve_project(
            env={"AGENT_PLANE_DIR": str(second / ".agentplane")}, cwd=first, config_path=cfg
        ),
        resolve_project(project_arg=str(second), env={}, cwd=first, config_path=cfg),
    ):
        assert (found.id, found.name) == ("app-two", "Second")

    unregistered = resolve_project(env={}, cwd=stranger, config_path=cfg)
    assert unregistered.id.startswith("app-")
    assert unregistered.id not in {"app", "app-two"}
    assert is_registered(unregistered, cfg) is False
    assert add_project(stranger, config_path=cfg).id == unregistered.id


def test_add_project_keeps_ids_and_refuses_to_repoint_one(tmp_path: Path) -> None:
    cfg = tmp_path / "config.toml"
    first, second = tmp_path / "x" / "app", tmp_path / "y" / "app"
    first.mkdir(parents=True)
    second.mkdir(parents=True)

    assert add_project(first, config_path=cfg).id == "app"
    other = add_project(second, config_path=cfg)
    assert other.id != "app"
    assert get_project("app", cfg).repo_path == first.resolve()
    # A second init keeps the id and the name.
    add_project(second, project_id="app-two", name="Second", config_path=cfg)
    assert remove_project(other.id, cfg)
    again = add_project(second, config_path=cfg)
    assert (again.id, again.name) == ("app-two", "Second")

    with pytest.raises(ValueError, match="agentplane project remove app"):
        add_project(second, project_id="app", config_path=cfg)
    # A repository that moved away may give its id to the new location.
    first.rmdir()
    assert add_project(second, project_id="app", config_path=cfg).repo_path == second.resolve()


def test_resolve_project_refuses_unknown_missing_name(tmp_path: Path) -> None:
    cfg = tmp_path / "config.toml"
    repo = tmp_path / "demo"
    (repo / ".agentplane").mkdir(parents=True)
    add_project(repo, project_id="demo", config_path=cfg)

    with pytest.raises(NotFoundError, match="unknown project"):
        resolve_project(project_arg="nosuch", env={}, cwd=tmp_path, config_path=cfg)
    assert not (tmp_path / "nosuch").exists()

    by_id = resolve_project(project_arg="demo", env={}, cwd=tmp_path, config_path=cfg)
    assert by_id.id == "demo"
    by_path = resolve_project(project_arg=str(repo), env={}, cwd=tmp_path, config_path=cfg)
    assert by_path.repo_path == repo.resolve()
