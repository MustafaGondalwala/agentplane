"""``agentplane bus stats``: event counts per channel and read cursors."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from agentplane.cli.main import main


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "repo" / ".agentplane").mkdir(parents=True)
    return tmp_path / "repo"


def _run(repo: Path, capsys: pytest.CaptureFixture[str], *argv: str) -> Any:
    config = str(repo.parent / "config.toml")
    rc = main(["--config", config, "--project", str(repo), "--json", *argv])
    assert rc == 0
    return json.loads(capsys.readouterr().out)


def test_stats_without_a_database_are_zero_and_create_none(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = _run(repo, capsys, "bus", "stats")

    assert out["result"] == {"total_events": 0, "latest_seq": 0, "channels": {}, "cursors": 0}
    assert out["project"]["name"] == "repo"
    assert not (repo / ".agentplane" / "plane.db").exists()


def test_stats_count_events_per_channel_and_cursors(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    publish = ("--as", "a", "bus", "publish", "--to", "b", "--kind", "note", "--summary", "s")
    _run(repo, capsys, *publish)
    _run(repo, capsys, *publish)
    _run(repo, capsys, *publish, "--channel", "alert")
    _run(repo, capsys, "--as", "b", "sync", "--advance")

    result = _run(repo, capsys, "bus", "stats")["result"]

    assert result["total_events"] == 3
    assert result["latest_seq"] == 3
    assert result["channels"] == {"alert": 1, "chat": 2}
    assert result["cursors"] == 1
