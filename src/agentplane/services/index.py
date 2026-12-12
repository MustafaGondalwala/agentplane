"""Semantic index sync and keyword search (ADR-0006 §4; D5 hybrid later)."""

from __future__ import annotations

import hashlib
import time
from collections import Counter
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from agentplane.domain.chunk import Chunk
from agentplane.services.chunk import chunk_from_scan
from agentplane.services.ports import EmbeddingProvider
from agentplane.services.scan import run_scan
from agentplane.storage.index_db import IndexStore

__all__ = ["keyword_search", "stored_providers", "sync_index", "wanted_provider"]


def sync_index(
    root: Path,
    *,
    state_dir: Path | None = None,
    provider: EmbeddingProvider,
    force: bool = False,
    batch_size: int = 16,
    pause_s: float = 0.0,
    should_pause: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """Scan → chunk → embed new/changed chunks into ``index.db``.

    Embeds ``batch_size`` chunks at a time, committing each batch and sleeping
    ``pause_s`` between them. When ``should_pause`` returns True, the chunks left
    over are not embedded: new ones are stored for keyword search only and embedded
    by a later run, and unchanged ones keep the vector they have, even with ``force``.

    Returns counts of embedded, reused, deleted and pending chunks. Callers that
    use a real local model must hold the model lock.
    """
    repo = root.resolve()
    sdir = state_dir if state_dir is not None else repo / ".agentplane"
    scan = run_scan(repo)
    chunks = chunk_from_scan(scan, root=repo)
    with IndexStore(sdir) as store:
        # ``none`` asks for nothing, so an outage does not forget the model.
        if provider.name != "none":
            store.set_wanted_provider(provider.name)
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
            # ``none`` has no vectors to add, so even ``force`` keeps what is stored.
            if stored is not None and (
                provider.name == "none" or (not force and stored == provider.name)
            ):
                _move(store, cid, chunk)
                reused += 1
                continue
            to_embed.append((cid, chunk))
        store.commit()
        embedded = 0
        pending = 0
        for offset in range(0, len(to_embed), batch_size):
            if should_pause is not None and should_pause():
                rest = to_embed[offset:]
                pending = len(rest)
                new: list[tuple[str, Chunk]] = []
                for cid, chunk in rest:
                    if cid in existing:
                        _move(store, cid, chunk)
                    else:
                        new.append((cid, chunk))
                _store(store, new, [[] for _ in new], provider="none")
                break
            if offset and pause_s:
                time.sleep(pause_s)
            batch = to_embed[offset : offset + batch_size]
            vectors = provider.embed([c.text for _, c in batch])
            if len(vectors) != len(batch):
                raise RuntimeError("embedding provider returned wrong batch size")
            _store(store, batch, vectors, provider=provider.name)
            store.commit()
            embedded += len(batch)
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
        "paused": pending > 0,
        "pending": pending,
        "index_db": str(sdir / "index.db"),
    }


def stored_providers(state_dir: Path) -> set[str]:
    """Providers that produced the vectors in the index."""
    with IndexStore(state_dir) as store:
        return set(store.stored_chunks().values())


def wanted_provider(state_dir: Path) -> str:
    """What the index should be embedded with; ``none`` when it is keyword-only.

    An index written before this was recorded counts as ``ollama`` if it holds such vectors.
    """
    with IndexStore(state_dir) as store:
        recorded = store.wanted_provider()
        if recorded is not None:
            return recorded
        return "ollama" if "ollama" in store.stored_chunks().values() else "none"


def keyword_search(
    state_dir: Path,
    query: str,
    *,
    limit: int = 20,
) -> list[dict[str, Any]]:
    """FTS5 keyword search over the index (works with provider ``none`` / empty vectors)."""
    with IndexStore(state_dir) as store:
        return store.keyword_search(query, limit=limit)


def _move(store: IndexStore, chunk_id: str, chunk: Chunk) -> None:
    store.move_chunk(
        chunk_id=chunk_id,
        start_line=chunk.start_line,
        end_line=chunk.end_line,
        symbol=chunk.symbol,
        module=chunk.module,
        file_hash=chunk.file_hash,
    )


def _store(
    store: IndexStore,
    chunks: Sequence[tuple[str, Chunk]],
    vectors: Sequence[Sequence[float]],
    *,
    provider: str,
) -> None:
    for (cid, chunk), vec in zip(chunks, vectors, strict=True):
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
            provider=provider,
            body=chunk.text,
        )


def _chunk_id(chunk: Chunk, occurrence: int) -> str:
    """Identity by path and content, so a chunk that only moved keeps its vector.

    ``occurrence`` tells apart identical chunks within one file.
    """
    raw = f"{chunk.path}:{chunk.content_hash}:{occurrence}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]
