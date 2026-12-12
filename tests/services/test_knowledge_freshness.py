"""Evidence sweep on a new commit: temporary git repository and an injected clock."""

from __future__ import annotations

import json
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from agentplane.domain.knowledge import evidence_line_hash
from agentplane.services.knowledge import KnowledgeStore
from agentplane.services.knowledge_freshness import FreshnessSweeper
from agentplane.storage.db import read_connection, write_connection
from agentplane.storage.repositories import events as events_repo
from agentplane.storage.repositories import settings as settings_repo

_SOURCE = "line-one\nline-two\n"


class _Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 12, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


def _git(repo: Path, *args: str) -> None:
    subprocess.run(  # noqa: S603
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],  # noqa: S607
        check=True,
        capture_output=True,
    )


def _commit(repo: Path) -> None:
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "--allow-empty", "--no-gpg-sign", "-m", "c")


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "x.py").write_text(_SOURCE, encoding="utf-8")
    _git(repo, "init", "-q")
    _commit(repo)
    return repo


def _store(tmp_path: Path, clock: _Clock, *evidence: object) -> KnowledgeStore:
    store = KnowledgeStore(tmp_path / "knowledge", tmp_path / "state", clock=clock)
    store.knowledge_dir.mkdir()
    line = {
        "id": "gotcha-v1",
        "kind": "gotcha",
        "scopes": ["api"],
        "title": "A gotcha",
        "summary": "Watch this.",
        "evidence": list(evidence) or [_hashed()],
        "author": "ap-context",
        "status": "active",
    }
    store.entries_path.write_text(json.dumps(line) + "\n", encoding="utf-8")
    return store


def _hashed() -> dict[str, object]:
    return {
        "path": "src/x.py",
        "start_line": 1,
        "end_line": 2,
        "line_hash": evidence_line_hash(_SOURCE, 1, 2),
    }


def _events(store: KnowledgeStore) -> list[str]:
    with read_connection(store.state_dir) as conn:
        rows = events_repo.list_after_seq(conn, from_seq=0)
    return [str(row["to_agent"]) for row in rows if row["kind"] == "knowledge.needs_review"]


def test_committed_change_is_flagged_once_within_the_interval(tmp_path: Path) -> None:
    clock = _Clock()
    repo = _repo(tmp_path)
    store = _store(tmp_path, clock)
    with write_connection(store.state_dir) as conn:
        settings_repo.set_setting(conn, "knowledge_agent", "curator", now="2026-12-12T00:00:00")
    sweeper = FreshnessSweeper(clock=clock)
    assert sweeper.tick(store, repo) == []

    (repo / "src" / "x.py").write_text("changed\nline-two\n", encoding="utf-8")
    clock.advance(60)
    assert sweeper.tick(store, repo) == []  # uncommitted

    _commit(repo)
    clock.advance(59)
    assert sweeper.tick(store, repo) == []  # throttled
    clock.advance(15)
    flagged = sweeper.tick(store, repo)
    assert [row["id"] for row in flagged] == ["gotcha-v1"]
    assert "hash changed" in flagged[0]["reason"]
    assert store.active() == []
    assert _events(store) == ["curator"]

    _commit(repo)
    clock.advance(60)
    assert sweeper.tick(store, repo) == []
    assert _events(store) == ["curator"]


def test_unchanged_head_is_not_swept_again(tmp_path: Path) -> None:
    clock = _Clock()
    repo = _repo(tmp_path)
    store = _store(tmp_path, clock)
    sweeper = FreshnessSweeper(clock=clock)
    assert sweeper.tick(store, repo) == []

    store.entries_path.write_text(
        store.entries_path.read_text(encoding="utf-8").replace("src/x.py", "src/gone.py"),
        encoding="utf-8",
    )
    clock.advance(60)
    assert sweeper.tick(store, repo) == []


def test_committed_delete_is_flagged(tmp_path: Path) -> None:
    clock = _Clock()
    repo = _repo(tmp_path)
    store = _store(tmp_path, clock, "src/x.py:main:1-2")
    (repo / "src" / "x.py").unlink()
    _commit(repo)
    flagged = FreshnessSweeper(clock=clock).tick(store, repo)
    assert [row["reason"] for row in flagged] == ["evidence file missing: src/x.py"]
    assert _events(store) == []  # no knowledge_agent configured


def test_references_that_are_not_committed_files_flag_nothing(tmp_path: Path) -> None:
    clock = _Clock()
    repo = _repo(tmp_path)
    (repo / "build").mkdir()
    (repo / "build" / "out.txt").write_text("ignored", encoding="utf-8")
    store = _store(
        tmp_path,
        clock,
        "tkt_b91e3f608d",
        "ask_f35a5bf91a",
        "order_aacfaf00ef",
        {"ref": "task_0123456789"},
        "b918ae2",
        "https://example.invalid/pull/1",
        "thread ask_af29b13d9d",
        "src/x.py#anchor",
        "build/out.txt",
        "build/",
        "src",
    )
    assert FreshnessSweeper(clock=clock).tick(store, repo) == []
    assert [row["record_id"] for row in store.active()] == ["gotcha-v1"]


def test_folder_without_a_checkout_or_entries_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = _Clock()
    plain = tmp_path / "plain"
    plain.mkdir()
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    store = _store(tmp_path, clock)
    assert FreshnessSweeper(clock=clock).tick(store, plain) == []
    assert len(store.active()) == 1

    empty = KnowledgeStore(tmp_path / "none", tmp_path / "state", clock=clock)
    assert FreshnessSweeper(clock=clock).tick(empty, plain) == []
    assert not empty.knowledge_dir.exists()


def test_a_failed_sweep_is_logged_and_retried(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    clock = _Clock()
    repo = _repo(tmp_path)
    store = _store(tmp_path, clock, "src/gone.py")
    good = store.entries_path.read_text(encoding="utf-8")
    store.entries_path.write_text(good + "<<<<<<< merge marker\n", encoding="utf-8")
    sweeper = FreshnessSweeper(clock=clock)
    assert sweeper.tick(store, repo) == []
    assert "knowledge sweep failed" in caplog.text

    store.entries_path.write_text(good, encoding="utf-8")
    clock.advance(60)
    assert len(sweeper.tick(store, repo)) == 1
