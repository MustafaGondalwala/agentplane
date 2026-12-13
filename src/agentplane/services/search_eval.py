"""Measure recall@10 of search over a repository with a known query set (ADR-0006 §6).

A query set is JSONL, one ``{"q": "...", "expect": ["path", ...]}`` per line. A
question counts as found when any expected file is among the first ten hits.
A folder that is not a repository root, such as a fixture, is indexed from a
temporary git copy.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agentplane.services.index import indexed_paths, search, sync_index
from agentplane.services.ports import EmbeddingProvider

__all__ = ["Query", "evaluate", "load_queries"]

_TOP = 10


@dataclass(frozen=True, slots=True)
class Query:
    """One question and the files that answer it."""

    text: str
    expect: tuple[str, ...]


def load_queries(path: Path) -> list[Query]:
    """Read a query set; raises ValueError naming the first bad line."""
    queries: list[Query] = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path}:{number}: not JSON") from exc
        text = row.get("q") if isinstance(row, dict) else None
        expect = row.get("expect") if isinstance(row, dict) else None
        if (
            not isinstance(text, str)
            or not text.strip()
            or not isinstance(expect, list)
            or not expect
            or not all(isinstance(item, str) and item for item in expect)
        ):
            raise ValueError(f'{path}:{number}: need {{"q": text, "expect": [paths]}}')
        queries.append(Query(text=text, expect=tuple(expect)))
    if not queries:
        raise ValueError(f"{path}: no queries")
    return queries


def evaluate(
    root: Path,
    queries: Sequence[Query],
    *,
    state_dir: Path | None = None,
    provider: EmbeddingProvider,
    should_pause: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """Index ``root`` into ``state_dir`` and score keyword and hybrid search.

    ``hybrid`` is None for the ``none`` provider, which has no vectors. An expected
    path that is not indexed is an error, so a typo cannot lower the score unseen.
    """
    with _repository(root) as repo:
        index_dir = state_dir if state_dir is not None else repo / ".agentplane"
        return _measure(repo, queries, index_dir, provider, should_pause)


@contextmanager
def _repository(root: Path) -> Iterator[Path]:
    """``root`` itself when it is a repository, else a temporary git copy of it."""
    if (root / ".git").exists():
        yield root
        return
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "repo"
        shutil.copytree(root, copy, ignore=shutil.ignore_patterns(".agentplane"))
        for command in (["init", "-q"], ["add", "-A"]):
            subprocess.run(["git", "-C", str(copy), *command], check=True)  # noqa: S603, S607
        yield copy


def _measure(
    repo: Path,
    queries: Sequence[Query],
    state_dir: Path,
    provider: EmbeddingProvider,
    should_pause: Callable[[], bool] | None,
) -> dict[str, Any]:
    summary = sync_index(repo, state_dir=state_dir, provider=provider, should_pause=should_pause)
    if summary["paused"]:
        raise RuntimeError("indexing paused under memory pressure; nothing was measured")
    known = indexed_paths(state_dir)
    unknown = sorted({path for q in queries for path in q.expect} - known)
    if unknown:
        raise ValueError(f"expected paths that are not indexed: {', '.join(unknown)}")
    hybrid = None
    if provider.name != "none":
        hybrid = _score(state_dir, queries, provider)
    return {
        "queries": len(queries),
        "chunks": summary["chunks_total"],
        "provider": provider.name,
        "keyword": _score(state_dir, queries, None),
        "hybrid": hybrid,
    }


def _score(
    state_dir: Path, queries: Sequence[Query], provider: EmbeddingProvider | None
) -> dict[str, Any]:
    missed: list[str] = []
    for query in queries:
        hits = search(state_dir, query.text, provider=provider, limit=_TOP)
        if not {hit.path for hit in hits} & set(query.expect):
            missed.append(query.text)
    return {"recall_at_10": (len(queries) - len(missed)) / len(queries), "missed": missed}
