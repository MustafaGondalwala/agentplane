"""Semantic index sync and hybrid search (ADR-0006 §4 and §5)."""

from __future__ import annotations

import hashlib
import logging
import time
from collections import Counter
from collections.abc import Callable, Collection, Mapping, Sequence
from pathlib import Path
from typing import Any

from agentplane.domain.chunk import Chunk, EmbeddingRejectedError
from agentplane.domain.search import SearchHit
from agentplane.services.chunk import chunk_from_scan
from agentplane.services.ports import EmbeddingProvider
from agentplane.services.scan import run_scan
from agentplane.storage.index_db import IndexStore

__all__ = [
    "indexed_paths",
    "reciprocal_rank_fusion",
    "search",
    "stored_providers",
    "sync_index",
    "wanted_provider",
]


log = logging.getLogger(__name__)

# How deep each ranking is read before fusion.
_FUSION_DEPTH = 50
# From this size on, vectors are compared only for keyword candidates and the module.
_FULL_SCAN_LIMIT = 20_000
_CANDIDATES = 500
_RRF_K = 60
_MODULE_BOOST = 1.2


def sync_index(
    root: Path,
    *,
    state_dir: Path | None = None,
    provider: EmbeddingProvider,
    force: bool = False,
    batch_size: int = 16,
    pause_s: float = 0.0,
    should_pause: Callable[[], bool] | None = None,
    progress: Callable[[int, int], None] | None = None,
) -> dict[str, Any]:
    """Scan → chunk → embed new/changed chunks into ``index.db``.

    Embeds ``batch_size`` chunks at a time, committing each batch and sleeping
    ``pause_s`` between them. When ``should_pause`` returns True, the chunks left
    over are not embedded: new ones are stored for keyword search only and embedded
    by a later run, and unchanged ones keep the vector they have, even with ``force``.
    A chunk the provider rejects is logged and treated the same way; the run goes on.
    ``progress`` is called after each batch with the chunks done and the chunks to do.

    Returns counts of embedded, reused, deleted, pending and rejected chunks. Callers that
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
        rejected = 0
        for offset in range(0, len(to_embed), batch_size):
            if should_pause is not None and should_pause():
                rest = to_embed[offset:]
                pending = len(rest)
                _keep_without_vectors(store, rest, existing)
                break
            if offset and pause_s:
                time.sleep(pause_s)
            batch = to_embed[offset : offset + batch_size]
            done, vectors, refused = _embed_batch(provider, batch)
            _store(store, done, vectors, provider=provider.name)
            _keep_without_vectors(store, refused, existing)
            store.commit()
            # Only a provider with real vectors embeds anything; keyword-only (dim 0) stores none.
            embedded += len(done) if provider.dim > 0 else 0
            rejected += len(refused)
            if progress is not None:
                progress(offset + len(batch), len(to_embed))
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
        "rejected": rejected,
        "index_db": str(sdir / "index.db"),
    }


def stored_providers(state_dir: Path) -> set[str]:
    """Providers that produced the vectors in the index."""
    with IndexStore(state_dir) as store:
        return set(store.stored_chunks().values())


def indexed_paths(state_dir: Path) -> set[str]:
    """Files that have at least one chunk in the index."""
    with IndexStore(state_dir) as store:
        return {str(row["path"]) for row in store.all_chunks()}


def wanted_provider(state_dir: Path) -> str:
    """What the index should be embedded with; ``none`` when it is keyword-only.

    An index written before this was recorded counts as ``ollama`` if it holds such vectors.
    """
    with IndexStore(state_dir) as store:
        recorded = store.wanted_provider()
        if recorded is not None:
            return recorded
        return "ollama" if "ollama" in store.stored_chunks().values() else "none"


def search(
    state_dir: Path,
    query: str,
    *,
    provider: EmbeddingProvider | None = None,
    module: str = "",
    limit: int = 10,
) -> list[SearchHit]:
    """Rank chunks for ``query``: keywords, plus vectors when ``provider`` made the stored ones.

    Without a provider, without its vectors, or when embedding fails, only the
    keyword ranking is used. Chunks of ``module`` are boosted.
    """
    if not query.strip() or limit <= 0:
        return []
    depth = max(limit, _FUSION_DEPTH)
    with IndexStore(state_dir) as store:
        boosted = store.module_ids(module) if module else set()
        keywords = store.keyword_ids(query, limit=depth)
        vectors: list[str] = []
        if provider is not None and provider.name in set(store.stored_chunks().values()) - {"none"}:
            among = None
            if store.count() >= _FULL_SCAN_LIMIT:
                among = set(store.keyword_ids(query, limit=_CANDIDATES)) | boosted
            try:
                embedded = provider.embed([query])[0]
            except RuntimeError as exc:
                log.warning("query embedding failed, using keywords only: %s", exc)
            else:
                vectors = store.nearest_ids(
                    embedded, provider=provider.name, limit=depth, among=among
                )
        fused = reciprocal_rank_fusion(keywords, vectors, boosted=boosted)[:limit]
        return [_search_hit(store.span(cid), score, source) for cid, score, source in fused]


def reciprocal_rank_fusion(
    keyword_ids: Sequence[str],
    vector_ids: Sequence[str],
    *,
    boosted: Collection[str] = (),
) -> list[tuple[str, float, str]]:
    """Merge two ranked id lists into ``(id, score, source)``, best first.

    An id scores ``1 / (60 + rank)`` for each list it is in; ids in ``boosted``
    are multiplied by 1.2. Ties are ordered by id.
    """
    scores: dict[str, float] = {}
    sources: dict[str, str] = {}
    for source, ids in (("keyword", keyword_ids), ("vector", vector_ids)):
        for rank, item in enumerate(ids, start=1):
            scores[item] = scores.get(item, 0.0) + 1.0 / (_RRF_K + rank)
            sources[item] = "both" if item in sources else source
    for item in scores:
        if item in boosted:
            scores[item] *= _MODULE_BOOST
    ranked = sorted(scores, key=lambda item: (-scores[item], item))
    return [(item, scores[item], sources[item]) for item in ranked]


def _search_hit(span: Mapping[str, Any], score: float, source: str) -> SearchHit:
    return SearchHit(
        path=span["path"],
        start_line=span["start_line"],
        end_line=span["end_line"],
        score=score,
        source=source,
        symbol=span["symbol"] or None,
        module=span["module"] or None,
    )


def _embed_batch(
    provider: EmbeddingProvider, batch: Sequence[tuple[str, Chunk]]
) -> tuple[list[tuple[str, Chunk]], list[Sequence[float]], list[tuple[str, Chunk]]]:
    """``(embedded, their vectors, rejected)``; a rejected batch is retried one by one."""
    try:
        vectors = provider.embed([c.text for _, c in batch])
    except EmbeddingRejectedError as exc:
        if len(batch) == 1:
            chunk = batch[0][1]
            log.warning(
                "not embedded, keyword search only: %s:%d-%d: %s",
                chunk.path,
                chunk.start_line,
                chunk.end_line,
                exc,
            )
            return [], [], list(batch)
        done: list[tuple[str, Chunk]] = []
        found: list[Sequence[float]] = []
        refused: list[tuple[str, Chunk]] = []
        for item in batch:
            one, vector, bad = _embed_batch(provider, [item])
            done += one
            found += vector
            refused += bad
        return done, found, refused
    if len(vectors) != len(batch):
        raise RuntimeError("embedding provider returned wrong batch size")
    return list(batch), list(vectors), []


def _keep_without_vectors(
    store: IndexStore, chunks: Sequence[tuple[str, Chunk]], existing: Collection[str]
) -> None:
    """Store new chunks for keyword search; known ones keep the vector they have."""
    new: list[tuple[str, Chunk]] = []
    for cid, chunk in chunks:
        if cid in existing:
            _move(store, cid, chunk)
        else:
            new.append((cid, chunk))
    _store(store, new, [[] for _ in new], provider="none")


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
