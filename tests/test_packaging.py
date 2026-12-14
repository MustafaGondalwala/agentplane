"""The built dashboard reaches the wheel, including a wheel built from the sdist."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import pytest

import agentplane
from agentplane.api.routes import ApiRouter
from agentplane.cli.main import main

_ROOT = Path(__file__).resolve().parents[1]


def test_committed_dashboard_is_complete() -> None:
    web = _ROOT / "src" / "agentplane" / "web"
    page = (web / "index.html").read_text(encoding="utf-8")
    referenced = set(re.findall(r'(?:src|href)="/(assets/[^"]+)"', page))
    present = {path.relative_to(web).as_posix() for path in (web / "assets").iterdir()}

    assert referenced
    assert referenced == present


def test_dashboard_is_not_ignored() -> None:
    # hatchling reads .gitignore: an ignored bundle would be left out of the wheel.
    ignored = (_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()

    assert not [line for line in ignored if line.startswith(("src/", "web", "assets"))]


def test_sdist_ships_only_listed_paths() -> None:
    build = tomllib.loads((_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    listed = build["tool"]["hatch"]["build"]["targets"]["sdist"]["only-include"]

    assert {"src", "tests", "ui", "pyproject.toml"} <= set(listed)
    # Neither the whole tree nor local state: those would carry worktrees and the plane database.
    assert not {"", ".", ".agentplane", ".worktrees"} & set(listed)
    assert all((_ROOT / path).exists() for path in listed)


def test_ci_builds_the_wheel_from_the_sdist() -> None:
    ci = (_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")

    assert "uv build\n" in ci
    assert "uv build --wheel" not in ci


def test_ci_refuses_a_stale_dashboard() -> None:
    ci = (_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")

    check = "git status --porcelain -- src/agentplane/web"
    assert ci.index("pnpm build\n") < ci.index(check)


def test_the_release_version_is_the_same_everywhere() -> None:
    project = tomllib.loads((_ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    locked = tomllib.loads((_ROOT / "uv.lock").read_text(encoding="utf-8"))["package"]
    response = ApiRouter().handle("GET", "/v1/health")

    assert agentplane.__version__ == project["version"]
    assert [p["version"] for p in locked if p["name"] == "agentplane"] == [project["version"]]
    assert response.body["version"] == project["version"]


def test_the_cli_prints_the_release_version(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--version"]) == 0
    assert capsys.readouterr().out == f"agentplane {agentplane.__version__}\n"
