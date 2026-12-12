"""Semantic index sync and keyword search (ADR-0006 §4; D5 hybrid later)."""

from __future__ import annotations

import hashlib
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
        existing = {} if force else store.get_hashes()
        wanted_ids: set[str] = set()
        to_embed: list[Chunk] = []
        reused = 0
        for chunk in chunks:
            cid = _chunk_id(chunk)
            wanted_ids.add(cid)
            if not force and existing.get(cid) == chunk.content_hash:
                reused += 1
                continue
            to_embed.append(chunk)
        embedded = 0
        if to_embed:
            vectors = provider.embed([c.text for c in to_embed])
            if len(vectors) != len(to_embed):
                raise RuntimeError("embedding provider returned wrong batch size")
            for chunk, vec in zip(to_embed, vectors, strict=True):
                store.upsert_chunk(
                    chunk_id=_chunk_id(chunk),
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


def _chunk_id(chunk: Chunk) -> str:
    raw = f"{chunk.path}:{chunk.start_line}:{chunk.end_line}:{chunk.symbol}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]
