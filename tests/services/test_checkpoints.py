"""Checkpoint write and resume list under ``.agentplane/knowledge/checkpoints/``."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from agentplane.services.checkpoints import (
    CheckpointError,
    list_checkpoints,
    write_checkpoint,
)

_NOW = datetime(2026, 12, 12, 10, 30, 0, tzinfo=UTC)


def test_write_and_resume_by_module(tmp_path: Path) -> None:
    first = write_checkpoint(
        root=tmp_path,
        agent="ap-context",
        module="cards",
        done=["Shipped the pack"],
        next_steps=["Wire the CLI"],
        failed=["Old fixture"],
        clock=lambda: _NOW,
    )
    assert first.path.startswith(".agentplane/knowledge/checkpoints/")
    assert (tmp_path / first.path).is_file()
    text = (tmp_path / first.path).read_text(encoding="utf-8")
    assert "## What failed" in text
    assert "Old fixture" in text

    write_checkpoint(
        root=tmp_path,
        agent="ap-core",
        module="other",
        done=["Unrelated"],
        clock=lambda: datetime(2026, 12, 12, 11, 0, 0, tzinfo=UTC),
    )
    rows = list_checkpoints(tmp_path, module="cards", limit=3)
    assert len(rows) == 1
    assert rows[0].module == "cards"
    assert rows[0].summary.startswith("Shipped the pack")
    assert rows[0].next == ("Wire the CLI",)
    assert rows[0].failed == ("Old fixture",)


def test_checkpoint_requires_module_and_agent(tmp_path: Path) -> None:
    with pytest.raises(CheckpointError, match="module"):
        write_checkpoint(root=tmp_path, agent="ap-context", module="", done=["x"])
    with pytest.raises(CheckpointError, match="agent"):
        write_checkpoint(root=tmp_path, agent="  ", module="cards", done=["x"])


def test_two_checkpoints_in_the_same_second_are_both_kept(tmp_path: Path) -> None:
    for text in ("first", "second", "third"):
        write_checkpoint(
            root=tmp_path, agent="ada", module="cards", done=[text], clock=lambda: _NOW
        )

    rows = list_checkpoints(tmp_path)

    assert [row.summary for row in rows] == ["third", "second", "first"]
    assert len({row.id for row in rows}) == 3


def test_text_that_cannot_be_written_leaves_no_file(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="surrogate"):
        write_checkpoint(root=tmp_path, agent="ada", module="cards", done=["cut \ud800"])

    assert list(tmp_path.rglob("*.md")) == []
