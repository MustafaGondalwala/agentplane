"""A lesson set aside can be confirmed again, and moved lines do not set one aside."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agentplane.cli.main import main
from agentplane.domain.knowledge import KnowledgeError, evidence_line_hash
from agentplane.services.knowledge import KnowledgeStore
from agentplane.storage.db import write_connection
from agentplane.storage.repositories import agents, settings

NOW = "2026-12-14T08:00:00+00:00"
CODE = "import os\n\ndef a():\n    return 1\n"


def _setup(tmp_path: Path) -> tuple[Path, KnowledgeStore, str]:
    repo = tmp_path / "demo"
    state = repo / ".agentplane"
    state.mkdir(parents=True)
    (repo / "app.py").write_text(CODE, encoding="utf-8")
    with write_connection(state) as conn:
        for agent_id, tier in (("boss", "master"), ("curator", "worker"), ("w1", "worker")):
            agents.upsert_agent(
                conn,
                agent_id=agent_id,
                role="coding",
                tier=tier,
                parent_agent=None,
                runtime="cli",
                session_ref=None,
                status="idle",
                owned_paths=[],
                metadata={},
                now=NOW,
            )
        settings.set_setting(conn, "knowledge_agent", "curator", now=NOW)
    store = KnowledgeStore(state / "knowledge", state)
    entry = store.append_entry(
        {
            "kind": "gotcha",
            "scopes": ["general"],
            "title": "a returns one",
            "summary": "BECAUSE it does",
            "author": "w1",
            "status": "active",
            "verified_at": NOW,
            "evidence": [
                {
                    "path": "app.py",
                    "start_line": 3,
                    "end_line": 4,
                    "line_hash": evidence_line_hash(CODE, 3, 4),
                }
            ],
        }
    )
    assert entry.id
    return repo, store, entry.id


def _write(repo: Path, text: str) -> None:
    (repo / "app.py").write_text(text, encoding="utf-8")


@pytest.mark.parametrize("text", ["# added\n" + CODE, CODE.replace("import os\n\n", "")])
def test_lines_that_only_moved_set_nothing_aside(tmp_path: Path, text: str) -> None:
    repo, store, _ = _setup(tmp_path)
    _write(repo, text)
    assert store.sweep_evidence(repo) == []


def test_changed_lines_still_set_it_aside_and_restore_brings_it_back(tmp_path: Path) -> None:
    repo, store, old = _setup(tmp_path)
    _write(repo, CODE.replace("return 1", "return 2"))
    assert [row["id"] for row in store.sweep_evidence(repo)] == [old]

    new = store.restore(old, by="curator", root=repo, evidence=["app.py:3-4"])

    assert new.supersedes == old and new.status == "active" and new.id != old
    assert [row["record_id"] for row in store.active()] == [new.id]
    assert store.needs_review_queue() == []
    assert store.sweep_evidence(repo) == []


def test_without_evidence_the_old_lines_are_followed(tmp_path: Path) -> None:
    repo, store, old = _setup(tmp_path)
    _write(repo, CODE.replace("return 1", "return 2"))
    store.sweep_evidence(repo)
    _write(repo, "# added\n" + CODE)

    new = store.restore(old, by="boss", root=repo)

    assert (new.evidence[0].start_line, new.evidence[0].end_line) == (4, 5)


def test_who_may_restore_and_what_is_refused(tmp_path: Path) -> None:
    repo, store, old = _setup(tmp_path)
    with pytest.raises(KnowledgeError, match="not in needs_review"):
        store.restore(old, by="boss", root=repo)
    _write(repo, "changed\n")
    store.sweep_evidence(repo)
    with pytest.raises(PermissionError):
        store.restore(old, by="w1", root=repo)
    (tmp_path / "outside.py").write_text("x\n", encoding="utf-8")
    for ref in ("gone.py", "../outside.py", "app.py:3-4"):
        with pytest.raises(KnowledgeError):
            store.restore(old, by="boss", root=repo, evidence=[ref])
    assert [row["record_id"] for row in store.needs_review_queue()] == [old]


def test_the_command(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    repo, store, old = _setup(tmp_path)
    _write(repo, "changed\n")
    store.sweep_evidence(repo)
    argv = ["--json", "knowledge", "restore", "--id", old, "--evidence", "app.py"]
    assert main(["--as", "w1", *argv], env={}, cwd=repo) != 0
    assert main(["--as", "curator", *argv], env={}, cwd=repo) == 0
    shown = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert shown["result"]["supersedes"] == old


def test_restore_leaves_a_lesson_that_touches_the_rules_to_the_human(tmp_path: Path) -> None:
    repo, store, old = _setup(tmp_path)
    (repo / "AGENTS.md").write_text("rules\n", encoding="utf-8")
    _write(repo, CODE.replace("return 1", "return 2"))
    store.sweep_evidence(repo)

    for actor in ("boss", "curator", "human"):
        with pytest.raises(PermissionError):
            store.restore(old, by=actor, root=repo, evidence=["AGENTS.md"])
    new = store.restore(old, by="human", root=repo, evidence=["AGENTS.md"], at_terminal=True)

    assert new.supersedes == old
    [action] = store.lines(store.actions_path)
    assert (action["action"], action["by"], action["made"]) == ("keep", "human", [new.id])
