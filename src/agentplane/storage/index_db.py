"""``.agentplane/index.db`` — vectors + FTS5, separate from ``plane.db`` (ADR-0006 §4)."""

from __future__ import annotations

import sqlite3
import struct
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

__all__ = [
    "IndexStore",
    "blob_to_floats",
    "floats_to_blob",
    "index_database_file",
]

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS chunks (
  chunk_id TEXT PRIMARY KEY,
  path TEXT NOT NULL,
  start_line INTEGER NOT NULL,
  end_line INTEGER NOT NULL,
  symbol TEXT NOT NULL,
  language TEXT NOT NULL,
  module TEXT NOT NULL,
  content_hash TEXT NOT NULL,
  file_hash TEXT NOT NULL,
  embedding BLOB NOT NULL,
  provider TEXT NOT NULL,
  dim INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chunks_path ON chunks(path);
CREATE INDEX IF NOT EXISTS idx_chunks_hash ON chunks(content_hash);
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
  chunk_id UNINDEXED,
  path,
  symbol,
  module,
  body
);
"""


def index_database_file(state_dir: Path) -> Path:
    """Return ``<state_dir>/index.db``."""
    return state_dir / "index.db"


def floats_to_blob(values: Sequence[float]) -> bytes:
    """Pack float32 little-endian."""
    return struct.pack(f"<{len(values)}f", *[float(v) for v in values])


def blob_to_floats(blob: bytes) -> list[float]:
    """Unpack float32 little-endian."""
    if not blob:
        return []
    n = len(blob) // 4
    return list(struct.unpack(f"<{n}f", blob[: n * 4]))


class IndexStore:
    """SQLite store for chunk embeddings and keyword FTS."""

    def __init__(self, state_dir: Path) -> None:
        self.state_dir = state_dir
        self.path = index_database_file(state_dir)
        state_dir.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.path)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(_SCHEMA)
        self._conn.commit()

    def close(self) -> None:
        """Close the underlying connection."""
        self._conn.close()

    def __enter__(self) -> IndexStore:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def stored_chunks(self) -> dict[str, str]:
        """Map chunk_id to the provider that produced its stored vector."""
        rows = self._conn.execute("SELECT chunk_id, provider FROM chunks").fetchall()
        return {str(r["chunk_id"]): str(r["provider"]) for r in rows}

    def move_chunk(
        self,
        *,
        chunk_id: str,
        start_line: int,
        end_line: int,
        symbol: str,
        module: str,
        file_hash: str,
    ) -> None:
        """Refresh the position and labels of an unchanged chunk, keeping its vector."""
        self._conn.execute(
            """
            UPDATE chunks
            SET start_line = ?, end_line = ?, symbol = ?, module = ?, file_hash = ?
            WHERE chunk_id = ?
            """,
            (start_line, end_line, symbol, module, file_hash, chunk_id),
        )
        self._conn.execute(
            "UPDATE chunks_fts SET symbol = ?, module = ? WHERE chunk_id = ?",
            (symbol, module, chunk_id),
        )

    def upsert_chunk(
        self,
        *,
        chunk_id: str,
        path: str,
        start_line: int,
        end_line: int,
        symbol: str,
        language: str,
        module: str,
        content_hash: str,
        file_hash: str,
        embedding: Sequence[float],
        provider: str,
        body: str,
    ) -> None:
        """Insert or replace one chunk and its FTS row."""
        blob = floats_to_blob(embedding)
        self._conn.execute(
            """
            INSERT INTO chunks (
              chunk_id, path, start_line, end_line, symbol, language, module,
              content_hash, file_hash, embedding, provider, dim
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(chunk_id) DO UPDATE SET
              path=excluded.path,
              start_line=excluded.start_line,
              end_line=excluded.end_line,
              symbol=excluded.symbol,
              language=excluded.language,
              module=excluded.module,
              content_hash=excluded.content_hash,
              file_hash=excluded.file_hash,
              embedding=excluded.embedding,
              provider=excluded.provider,
              dim=excluded.dim
            """,
            (
                chunk_id,
                path,
                start_line,
                end_line,
                symbol,
                language,
                module,
                content_hash,
                file_hash,
                blob,
                provider,
                len(embedding),
            ),
        )
        self._conn.execute("DELETE FROM chunks_fts WHERE chunk_id = ?", (chunk_id,))
        self._conn.execute(
            "INSERT INTO chunks_fts (chunk_id, path, symbol, module, body) VALUES (?, ?, ?, ?, ?)",
            (chunk_id, path, symbol, module, body),
        )

    def delete_ids(self, chunk_ids: Iterable[str]) -> None:
        """Remove chunks and FTS rows by id."""
        for cid in chunk_ids:
            self._conn.execute("DELETE FROM chunks WHERE chunk_id = ?", (cid,))
            self._conn.execute("DELETE FROM chunks_fts WHERE chunk_id = ?", (cid,))

    def commit(self) -> None:
        """Commit the current transaction."""
        self._conn.commit()

    def keyword_search(self, query: str, *, limit: int = 20) -> list[dict[str, Any]]:
        """BM25-ish FTS5 search; returns chunk metadata + rank."""
        q = query.strip()
        if not q:
            return []
        # Quote tokens for FTS5 prefix safety
        tokens = [t for t in q.replace('"', " ").split() if t]
        if not tokens:
            return []
        match = " ".join(f'"{t}"' for t in tokens)
        rows = self._conn.execute(
            """
            SELECT c.chunk_id, c.path, c.start_line, c.end_line, c.symbol, c.module,
                   c.embedding, c.dim, bm25(chunks_fts) AS rank
            FROM chunks_fts
            JOIN chunks c ON c.chunk_id = chunks_fts.chunk_id
            WHERE chunks_fts MATCH ?
            ORDER BY rank
            LIMIT ?
            """,
            (match, limit),
        ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            out.append(
                {
                    "chunk_id": str(r["chunk_id"]),
                    "path": str(r["path"]),
                    "start_line": int(r["start_line"]),
                    "end_line": int(r["end_line"]),
                    "symbol": str(r["symbol"]),
                    "module": str(r["module"]),
                    "score": -float(r["rank"]),  # bm25: lower is better → flip
                    "source": "keyword",
                    "embedding": blob_to_floats(bytes(r["embedding"])),
                }
            )
        return out

    def all_chunks(self) -> list[dict[str, Any]]:
        """Return every chunk row (for small indexes / cosine scan)."""
        rows = self._conn.execute(
            """
            SELECT chunk_id, path, start_line, end_line, symbol, module, embedding, dim
            FROM chunks
            """
        ).fetchall()
        return [
            {
                "chunk_id": str(r["chunk_id"]),
                "path": str(r["path"]),
                "start_line": int(r["start_line"]),
                "end_line": int(r["end_line"]),
                "symbol": str(r["symbol"]),
                "module": str(r["module"]),
                "embedding": blob_to_floats(bytes(r["embedding"])),
                "dim": int(r["dim"]),
            }
            for r in rows
        ]

    def count(self) -> int:
        """Number of stored chunks."""
        row = self._conn.execute("SELECT COUNT(*) AS n FROM chunks").fetchone()
        return int(row["n"]) if row else 0
