"""The built dashboard reaches the wheel, including a wheel built from the sdist."""

from __future__ import annotations

import tomllib
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]


def test_sdist_and_wheel_both_carry_the_built_dashboard() -> None:
    build = tomllib.loads((_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    build = build["tool"]["hatch"]["build"]

    for target in ("sdist", "wheel"):
        settings = build.get("targets", {}).get(target, {})
        artifacts = settings.get("artifacts", build.get("artifacts", []))
        assert "src/agentplane/web/**" in artifacts, target


def test_ci_builds_the_wheel_from_the_sdist() -> None:
    ci = (_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")

    assert "uv build\n" in ci
    assert "uv build --wheel" not in ci
