"""A repository cannot use links to make the plane read or write outside it."""

from __future__ import annotations

import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest

from agentplane.domain.knowledge import evidence_line_hash
from agentplane.runtimes.client_config import (
    ClaudeCodeWriter,
    ClientConfigError,
    apply_planned,
)
from agentplane.services.checkpoints import list_checkpoints, write_checkpoint
from agentplane.services.chunk import chunk_from_scan
from agentplane.services.context import pack
from agentplane.services.knowledge import KnowledgeStore
from agentplane.services.scan import run_scan, write_scan_outputs
from agentplane.storage.db import write_connection
from agentplane.storage.repo_paths import OutsideRepositoryError, is_inside

NOW = datetime(2026, 12, 6, 10, 0, tzinfo=UTC)
MARKER = "outside-the-repository"


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / ".agentplane").mkdir(parents=True)
    return root


@pytest.fixture
def outside(tmp_path: Path) -> Path:
    folder = tmp_path / "outside"
    folder.mkdir()
    (folder / "note.md").write_text(f"# {MARKER}\n", encoding="utf-8")
    (folder / "modules.toml").write_text(f"# {MARKER}\n", encoding="utf-8")
    return folder


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)  # noqa: S603, S607


def _pack(repo: Path) -> str:
    return pack("a1", role="coding", root=repo, state_dir=repo / ".agentplane").text


def test_the_pack_reads_no_link_that_leaves_the_repository(repo: Path, outside: Path) -> None:
    (repo / "AGENTS.md").symlink_to(outside / "note.md")
    (repo / ".agentplane" / "modules.toml").symlink_to(outside / "modules.toml")
    (repo / ".agentplane" / "knowledge" / "checkpoints").mkdir(parents=True)
    (repo / ".agentplane" / "knowledge" / "checkpoints" / "20261206-x-a1.md").symlink_to(
        outside / "note.md"
    )

    assert MARKER not in _pack(repo)
    assert list_checkpoints(repo) == []


def test_the_pack_reads_a_link_that_stays_in_the_repository(repo: Path) -> None:
    (repo / "CLAUDE.md").write_text("in-repo rules\n", encoding="utf-8")
    (repo / "AGENTS.md").symlink_to("CLAUDE.md")

    assert "in-repo rules" in _pack(repo)


def test_scan_and_index_skip_links(repo: Path, outside: Path) -> None:
    _git(repo, "init", "-q")
    (repo / "real.md").write_text("# real\n", encoding="utf-8")
    (repo / ".env").write_text(MARKER, encoding="utf-8")
    (repo / "away.md").symlink_to(outside / "note.md")
    (repo / "ignored.md").symlink_to(".env")
    (repo / "docs").mkdir()
    (repo / "docs" / "note.md").write_text("# tracked\n", encoding="utf-8")
    _git(repo, "add", "real.md", "away.md", "ignored.md", "docs")
    # A tracked directory swapped for a link afterwards.
    (repo / "docs" / "note.md").unlink()
    (repo / "docs").rmdir()
    (repo / "docs").symlink_to(outside)

    result = run_scan(repo)
    chunks = chunk_from_scan(result, root=repo)

    assert {f.path for f in result.files if f.excluded} == {"away.md", "docs/note.md", "ignored.md"}
    assert {c.path for c in chunks} == {"real.md"}
    assert not any(MARKER in c.text for c in chunks)


@pytest.mark.parametrize("name", ["scan.json", "scan.md", "modules.proposed.toml"])
def test_scan_outputs_are_not_written_through_a_link(repo: Path, outside: Path, name: str) -> None:
    _git(repo, "init", "-q")
    (repo / ".agentplane" / name).symlink_to(outside / "note.md")

    with pytest.raises(OutsideRepositoryError):
        write_scan_outputs(run_scan(repo), repo / ".agentplane")
    assert (outside / "note.md").read_text(encoding="utf-8") == f"# {MARKER}\n"


@pytest.mark.parametrize(
    ("link", "target"),
    [
        ("AGENTS.md", "note.md"),
        (".mcp.json", "missing.json"),
        (".claude", "."),
    ],
)
def test_init_plans_nothing_through_a_link(
    repo: Path, outside: Path, link: str, target: str
) -> None:
    (repo / link).symlink_to(outside / target)

    with pytest.raises(ClientConfigError, match="leads outside"):
        ClaudeCodeWriter().plan(repo, project_id="demo", port=1)


@pytest.mark.parametrize("link", ["AGENTS.md", ".agentplane/client.json", ".agentplane/backups"])
def test_init_writes_nothing_when_a_link_appears_after_the_plan(
    repo: Path, outside: Path, link: str
) -> None:
    (repo / "AGENTS.md").write_text("mine\n", encoding="utf-8")
    writer = ClaudeCodeWriter()
    planned = writer.plan(repo, project_id="demo", port=1)
    if link == "AGENTS.md":
        (repo / link).unlink()
    (repo / link).symlink_to(outside / ("note.md" if "." in link[1:] else ""))
    before = sorted(outside.rglob("*"))

    with pytest.raises(ClientConfigError, match="wrote nothing"):
        apply_planned(
            repo,
            planned,
            state_dir=repo / ".agentplane",
            project_id="demo",
            clock=lambda: NOW,
        )
    assert sorted(outside.rglob("*")) == before
    assert (outside / "note.md").read_text(encoding="utf-8") == f"# {MARKER}\n"
    assert not (repo / ".mcp.json").exists()


def test_a_checkpoint_is_not_written_through_a_link(repo: Path, outside: Path) -> None:
    (repo / ".agentplane" / "knowledge").mkdir()
    (repo / ".agentplane" / "knowledge" / "checkpoints").symlink_to(outside)
    before = sorted(outside.iterdir())

    with pytest.raises(OutsideRepositoryError):
        write_checkpoint(
            root=repo, agent="a1", module="x", done=["d"], next_steps=["n"], clock=lambda: NOW
        )
    assert sorted(outside.iterdir()) == before


@pytest.mark.parametrize("link", ["knowledge", "knowledge/candidates.jsonl"])
def test_knowledge_is_not_written_through_a_link(repo: Path, outside: Path, link: str) -> None:
    state = repo / ".agentplane"
    (state / link).parent.mkdir(exist_ok=True)
    (state / link).symlink_to(outside / ("note.md" if "." in link else ""))
    before = sorted(outside.iterdir())

    with pytest.raises(OutsideRepositoryError):
        KnowledgeStore(state / "knowledge", state, clock=lambda: NOW).append_candidate(
            {"title": "t"}
        )
    assert sorted(outside.iterdir()) == before
    assert (outside / "note.md").read_text(encoding="utf-8") == f"# {MARKER}\n"


def test_the_pack_reads_no_linked_knowledge(repo: Path, outside: Path) -> None:
    state = repo / ".agentplane"
    (state / "modules.toml").write_text(
        """[modules.core]
title = "Core"
role = "coding"
lead = "a1"
summary = "s"
paths = ["src/**"]
scopes = ["core"]
""",
        encoding="utf-8",
    )
    entry = {
        "id": "kn_1",
        "kind": "gotcha",
        "title": MARKER,
        "summary": "s",
        "scopes": ["core"],
        "status": "active",
        "evidence": [{"path": "src/a.py", "start_line": 1, "end_line": 1, "line_hash": "0" * 64}],
        "author": "a1",
        "verified_at": NOW.isoformat(),
    }
    (outside / "entries.jsonl").write_text(json.dumps(entry) + "\n", encoding="utf-8")
    (state / "knowledge").mkdir()
    (state / "knowledge" / "entries.jsonl").symlink_to(outside / "entries.jsonl")

    text = pack("a1", module="core", section="knowledge", root=repo, state_dir=state).text

    assert MARKER not in text
    assert "knowledge entries could not be read" in text


def test_an_automatic_candidate_is_not_written_through_a_link(repo: Path, outside: Path) -> None:
    state = repo / ".agentplane"
    (state / "knowledge").mkdir()
    (state / "knowledge" / "candidates.jsonl").symlink_to(outside / "note.md")

    KnowledgeStore(state / "knowledge", state, clock=lambda: NOW).suggest(
        None,
        source="ticket",
        ref_id="tkt_1",
        author="a1",
        title="A verified fix",
        summary="What was fixed",
        kind_hint="fix",
        evidence=["src/a.py:1"],
        now=NOW.isoformat(),
    )

    assert (outside / "note.md").read_text(encoding="utf-8") == f"# {MARKER}\n"


def test_the_sweep_does_not_read_evidence_through_a_link(repo: Path, outside: Path) -> None:
    (repo / "cited.md").symlink_to(outside / "note.md")
    state = repo / ".agentplane"
    store = KnowledgeStore(state / "knowledge", state, clock=lambda: NOW)
    store.append_entry(
        {
            "id": "kn_1",
            "kind": "gotcha",
            "title": "t",
            "summary": "s",
            "scopes": ["general"],
            "status": "active",
            # The hash matches the outside file, so reading it would flag nothing.
            "evidence": [
                {
                    "path": "cited.md",
                    "start_line": 1,
                    "end_line": 1,
                    "line_hash": evidence_line_hash(f"# {MARKER}\n", 1, 1),
                }
            ],
            "author": "a1",
            "verified_at": NOW.isoformat(),
        }
    )

    assert [row["reason"] for row in store.sweep_evidence(repo)] == [
        "evidence file missing: cited.md"
    ]


def test_the_database_is_not_opened_through_a_link(repo: Path, outside: Path) -> None:
    (repo / ".agentplane" / "plane.db").symlink_to(outside / "plane.db")

    with pytest.raises(OutsideRepositoryError), write_connection(repo / ".agentplane"):
        pass
    assert not (outside / "plane.db").exists()


def test_a_link_loop_is_not_inside(repo: Path) -> None:
    (repo / "a").symlink_to("b")
    (repo / "b").symlink_to("a")

    assert is_inside(repo, repo / "real")
    assert not (repo / "a").exists()
