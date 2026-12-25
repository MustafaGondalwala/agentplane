"""``agentplane knowledge queue|keep|merge|drop|retire|undo|log`` from the command line."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import pytest

from agentplane.cli import lesson_verbs
from agentplane.cli.main import main
from agentplane.cli.project import add_project
from agentplane.services.knowledge import KnowledgeStore
from agentplane.storage.db import write_connection
from agentplane.storage.repositories import agents, settings


def test_the_commands_keep_list_and_undo(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "repo"
    state = repo / ".agentplane"
    (state / "knowledge").mkdir(parents=True)
    (repo / "app.py").write_text("x = 1\n", encoding="utf-8")
    with write_connection(state) as conn:
        agents.upsert_agent(
            conn,
            agent_id="boss",
            role="coding",
            tier="master",
            parent_agent=None,
            runtime="cli",
            session_ref=None,
            status="idle",
            owned_paths=[],
            metadata={},
            now="2026-12-24T00:00:00+00:00",
        )
        settings.set_setting(
            conn, "knowledge.master_lessons", "on", now="2026-12-24T00:00:00+00:00"
        )
    config = tmp_path / "config.toml"
    add_project(repo, project_id="demo", config_path=config)
    KnowledgeStore(state / "knowledge", state).append_candidate(
        {
            "id": "know_abc1234",
            "title": "WHEN x DO y",
            "summary": "BECAUSE z",
            "author": "w1",
            "evidence": ["app.py"],
        }
    )

    def run(*argv: str) -> tuple[int, Any]:
        rc = main(["--as", "boss", "--json", *argv, "--config", str(config)], env={}, cwd=repo)
        out = capsys.readouterr().out
        return rc, json.loads(out)["result"] if rc == 0 else None

    said = ("--rule", "useful", "--reason", "It helps.")
    assert [row["id"] for row in run("knowledge", "queue")[1]] == ["know_abc1234"]
    rc, kept = run("knowledge", "keep", "--id", "know_abc1234", *said)
    assert rc == 0
    [entry] = kept["made"]
    assert [row["id"] for row in run("knowledge", "log")[1]] == [kept["id"]]
    rc, retired = run(
        "knowledge", "retire", "--id", entry, "--rule", "outdated", "--reason", "It is old."
    )
    assert rc == 0 and retired["action"] == "retire"
    assert run("knowledge", "undo", "--id", retired["id"], "--reason", "Not old.")[0] == 0
    assert run("knowledge", "drop", "--id", "know_abc1234", *said)[0] != 0
    assert run("knowledge", "merge", "--id", "none", "--into", entry, *said)[0] != 0


def test_no_identity_is_the_human_only_at_a_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    nobody = argparse.Namespace(as_agent=None)
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    assert lesson_verbs.lesson_actor(nobody, {}) == ("human", True)
    assert lesson_verbs.lesson_actor(argparse.Namespace(as_agent="w1"), {}) == ("w1", False)
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    assert lesson_verbs.lesson_actor(argparse.Namespace(as_agent="human"), {}) == ("human", False)
    with pytest.raises(ValueError, match="identity"):
        lesson_verbs.lesson_actor(nobody, {})
