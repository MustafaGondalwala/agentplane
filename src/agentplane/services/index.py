"""Semantic index sync and keyword search (ADR-0006 §4; D5 hybrid later)."""

from __future__ import annotations

import hashlib
from collections import Counter
from pathlib import Path
from typing import Any

from agentplane.domain.chunk import Chunk
from agentplane.services.chunk import chunk_from_scan
from agentplane.services.ports import EmbeddingProvider
from agentplane.services.scan import run_scan
from agentplane.storage.index_db import IndexStore

__all__ = ["keyword_search", "sync_index"]


def sync_index(
    root: Path,
    *,
    state_dir: Path | None = None,
    provider: EmbeddingProvider,
    force: bool = False,
) -> dict[str, Any]:
    """Scan → chunk → embed new/changed chunks into ``index.db``.

    Returns counts of embedded, reused, and deleted chunks. Callers that use a
    real model on the origin Mac must hold the ``local-ml`` lock.
    """
    repo = root.resolve()
    sdir = state_dir if state_dir is not None else repo / ".agentplane"
    scan = run_scan(repo)
    chunks = chunk_from_scan(scan, root=repo)
    with IndexStore(sdir) as store:
        existing = store.stored_chunks()
        wanted_ids: set[str] = set()
        to_embed: list[tuple[str, Chunk]] = []
        reused = 0
        seen: Counter[tuple[str, str]] = Counter()
        for chunk in chunks:
            key = (chunk.path, chunk.content_hash)
            cid = _chunk_id(chunk, seen[key])
            seen[key] += 1
            wanted_ids.add(cid)
            stored = existing.get(cid)
            # ``none`` has no vectors to add, so it keeps whatever another provider stored.
            if not force and stored is not None and provider.name in (stored, "none"):
                store.move_chunk(
                    chunk_id=cid,
                    start_line=chunk.start_line,
                    end_line=chunk.end_line,
                    symbol=chunk.symbol,
                    module=chunk.module,
                    file_hash=chunk.file_hash,
                )
                reused += 1
                continue
            to_embed.append((cid, chunk))
        embedded = 0
        if to_embed:
            vectors = provider.embed([c.text for _, c in to_embed])
            if len(vectors) != len(to_embed):
                raise RuntimeError("embedding provider returned wrong batch size")
            for (cid, chunk), vec in zip(to_embed, vectors, strict=True):
                store.upsert_chunk(
                    chunk_id=cid,
                    path=chunk.path,
                    start_line=chunk.start_line,
                    end_line=chunk.end_line,
                    symbol=chunk.symbol,
                    language=chunk.language,
                    module=chunk.module,
                    content_hash=chunk.content_hash,
                    file_hash=chunk.file_hash,
                    embedding=list(vec),
                    provider=provider.name,
                    body=chunk.text,
                )
                embedded += 1
        stale = set(existing) - wanted_ids
        if stale:
            store.delete_ids(stale)
        store.commit()
        total = store.count()
    return {
        "root": str(repo),
        "provider": provider.name,
        "chunks_total": total,
        "embedded": embedded,
        "reused": reused,
        "deleted": len(stale),
        "index_db": str(sdir / "index.db"),
    }


def keyword_search(
    state_dir: Path,
    query: str,
    *,
    limit: int = 20,
) -> list[dict[str, Any]]:
    """FTS5 keyword search over the index (works with provider ``none`` / empty vectors)."""
    with IndexStore(state_dir) as store:
        return store.keyword_search(query, limit=limit)


def _chunk_id(chunk: Chunk, occurrence: int) -> str:
    """Identity by path and content, so a chunk that only moved keeps its vector.

    ``occurrence`` tells apart identical chunks within one file.
    """
    raw = f"{chunk.path}:{chunk.content_hash}:{occurrence}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]
