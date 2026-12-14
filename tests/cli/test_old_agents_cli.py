"""``agent remove`` and ``status --all`` at the command line."""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from agentplane.cli.main import main
from agentplane.services.roles import grant_tier, register_agent
from agentplane.storage.db import write_connection


class _Project:
    def __init__(self, root: Path, capsys: pytest.CaptureFixture[str]) -> None:
        self.repo = root / "demo"
        self.state = self.repo / ".agentplane"
        self.state.mkdir(parents=True)
        self.config = root / "config.toml"
        self.capsys = capsys
        long_ago = (datetime.now(UTC) - timedelta(days=30)).isoformat()
        for agent_id in ("boss", "gone-1", "gone-2"):
            self._register(agent_id, long_ago)
        with write_connection(self.state) as conn:
            grant_tier(conn, "boss", "master", human_via="terminal", now=long_ago)

    def _register(self, agent_id: str, now: str) -> None:
        with write_connection(self.state) as conn:
            register_agent(
                conn,
                agent_id=agent_id,
                role="coding",
                tier=None,
                parent_agent=None,
                runtime="cli",
                session_ref=None,
                status="idle",
                owned_paths=[],
                metadata={},
                human_via=None,
                now=now,
            )

    def run(self, *argv: str) -> tuple[int, str, str]:
        code = main(["--config", str(self.config), *argv], env={}, cwd=self.repo)
        captured = self.capsys.readouterr()
        return code, captured.out, captured.err

    def result(self, *argv: str) -> Any:
        code, out, err = self.run("--json", *argv)
        assert code == 0, err
        return json.loads(out.strip().splitlines()[-1])["result"]


@pytest.fixture
def project(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> _Project:
    return _Project(tmp_path, capsys)


def test_status_hides_old_agents_unless_all_is_asked(project: _Project) -> None:
    short = project.run("status")[1]
    full = project.run("status", "--all")[1]

    assert "gone-1" not in short and "3 hidden" in short
    assert "gone-1" in full
    rows = project.result("status")["agents"]
    assert [row["hidden"] for row in rows] == [True, True, True]


def test_a_master_removes_one_and_then_the_rest(project: _Project) -> None:
    assert project.result("--as", "boss", "agent", "remove", "--id", "gone-1") == {
        "removed": ["gone-1"]
    }
    swept = project.result("--as", "boss", "agent", "remove", "--old")

    assert swept == {"removed": ["gone-2"], "kept": []}
    assert [row["agent_id"] for row in project.result("agent", "list")] == ["boss"]


def test_the_human_removes_at_a_terminal(
    project: _Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)

    swept = project.result("agent", "remove", "--old")

    assert swept["removed"] == ["boss", "gone-1", "gone-2"]


def test_remove_is_refused_without_a_master_or_a_terminal(
    project: _Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)

    code, _, err = project.run("agent", "remove", "--old")

    assert code != 0
    assert "master or the human" in err


@pytest.mark.parametrize("flags", [[], ["--id", "gone-1", "--old"]])
def test_remove_takes_exactly_one_of_id_and_old(project: _Project, flags: list[str]) -> None:
    assert project.run("--as", "boss", "agent", "remove", *flags)[0] != 0
