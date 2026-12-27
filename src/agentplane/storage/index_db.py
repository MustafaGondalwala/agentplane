"""``.agentplane/index.db``: vectors and keywords, separate from ``plane.db`` (ADR-0006 §4).

Keywords go to SQLite FTS5 when this Python has it, else to a plain inverted index table.
"""

from __future__ import annotations

import heapq
import logging
import math
import re
import sqlite3
import struct
from collections import Counter
from collections.abc import Collection, Iterable, Sequence
from pathlib import Path
from typing import Any

from agentplane.storage.repo_paths import require_inside

__all__ = [
    "IndexStore",
    "blob_to_floats",
    "floats_to_blob",
    "index_database_file",
]

log = logging.getLogger(__name__)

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
"""

_FTS_SCHEMA = """
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
  chunk_id UNINDEXED,
  path,
  symbol,
  module,
  body
);
"""

# Terms come from the path, symbol name and body, which do not change while a chunk id lives.
_TERMS_SCHEMA = """
CREATE TABLE IF NOT EXISTS chunk_terms (
  term TEXT NOT NULL,
  chunk_id TEXT NOT NULL,
  tf INTEGER NOT NULL,
  PRIMARY KEY (term, chunk_id)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS idx_chunk_terms_chunk ON chunk_terms(chunk_id);
"""

_TERM = re.compile(r"[^\W_]+")
# Ids per delete statement, under the oldest SQLite limit on placeholders.
_DELETE_BATCH = 500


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


def _unit(values: Sequence[float]) -> list[float]:
    norm = math.hypot(*values) if values else 0.0
    return [float(v) / norm for v in values] if norm else [float(v) for v in values]


def _has_fts5(conn: sqlite3.Connection) -> bool:
    try:
        conn.execute("CREATE VIRTUAL TABLE temp.fts5_probe USING fts5(x)")
    except sqlite3.OperationalError:
        return False
    conn.execute("DROP TABLE temp.fts5_probe")
    return True


def _terms(text: str) -> list[str]:
    return _TERM.findall(text.lower())


class IndexStore:
    """SQLite store for chunk embeddings and keyword FTS."""

    def __init__(self, state_dir: Path) -> None:
        self.state_dir = state_dir
        self.path = require_inside(state_dir, index_database_file(state_dir))
        state_dir.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.path)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._fts = _has_fts5(self._conn)
        self._conn.executescript(_SCHEMA + (_FTS_SCHEMA if self._fts else _TERMS_SCHEMA))
        self._match_backend("fts5" if self._fts else "terms")
        self._normalize_stored()
        self._conn.commit()

    def _normalize_stored(self) -> None:
        """Scale vectors written before search existed to unit length, once."""
        if self._conn.execute("SELECT 1 FROM meta WHERE key = 'vectors'").fetchone():
            return
        rows = self._conn.execute("SELECT chunk_id, embedding FROM chunks WHERE dim > 0").fetchall()
        self._conn.executemany(
            "UPDATE chunks SET embedding = ? WHERE chunk_id = ?",
            [
                (floats_to_blob(_unit(blob_to_floats(bytes(r["embedding"])))), r["chunk_id"])
                for r in rows
            ],
        )
        self._conn.execute("INSERT INTO meta (key, value) VALUES ('vectors', 'unit')")

    def _match_backend(self, backend: str) -> None:
        """Empty an index whose keywords another SQLite build wrote; the next sync refills it."""
        row = self._conn.execute("SELECT value FROM meta WHERE key = 'keywords'").fetchone()
        # An index without the marker was written by the FTS5-only version.
        previous = str(row["value"]) if row else ("fts5" if self.count() else backend)
        if previous != backend:
            log.warning("keyword backend changed from %s to %s; clearing index", previous, backend)
            self._conn.execute("DELETE FROM chunks")
            # A virtual table cannot be touched without its module, so chunks_fts is only
            # emptied when FTS5 is present; the plain table is dropped or emptied.
            if self._fts:
                self._conn.execute("DELETE FROM chunks_fts")
                self._conn.execute("DROP TABLE IF EXISTS chunk_terms")
            else:
                self._conn.execute("DELETE FROM chunk_terms")
        self._conn.execute(
            "INSERT OR REPLACE INTO meta (key, value) VALUES ('keywords', ?)", (backend,)
        )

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

    def wanted_provider(self) -> str | None:
        """The provider the last model run asked for; None before any such run."""
        row = self._conn.execute("SELECT value FROM meta WHERE key = 'wanted'").fetchone()
        return str(row["value"]) if row else None

    def set_wanted_provider(self, name: str) -> None:
        """Remember what the chunks should be embedded with, finished or not."""
        self._conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('wanted', ?)", (name,))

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
        stored = self._keyword_key(chunk_id)
        self._conn.execute(
            """
            UPDATE chunks
            SET start_line = ?, end_line = ?, symbol = ?, module = ?, file_hash = ?
            WHERE chunk_id = ?
            """,
            (start_line, end_line, symbol, module, file_hash, chunk_id),
        )
        # A keyword row is found by scanning the whole table, so only a new label is written.
        if self._fts and stored is not None and stored[1:3] != (symbol, module):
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
        blob = floats_to_blob(_unit(embedding))
        stored = self._keyword_key(chunk_id)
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
        # ``content_hash`` stands for the body, so an equal key means an equal keyword row.
        if stored == (path, symbol, module, content_hash):
            return
        if stored is not None:
            self._delete_keywords([chunk_id])
        if self._fts:
            self._conn.execute(
                "INSERT INTO chunks_fts (chunk_id, path, symbol, module, body) "
                "VALUES (?, ?, ?, ?, ?)",
                (chunk_id, path, symbol, module, body),
            )
            return
        name = "" if symbol.startswith("lines:") else symbol
        counts = Counter(_terms(f"{path} {name} {body}"))
        self._conn.executemany(
            "INSERT INTO chunk_terms (term, chunk_id, tf) VALUES (?, ?, ?)",
            [(term, chunk_id, tf) for term, tf in counts.items()],
        )

    def _keyword_key(self, chunk_id: str) -> tuple[str, str, str, str] | None:
        """What the stored keyword row was made from; None for a chunk not stored yet."""
        row = self._conn.execute(
            "SELECT path, symbol, module, content_hash FROM chunks WHERE chunk_id = ?",
            (chunk_id,),
        ).fetchone()
        return None if row is None else (row[0], row[1], row[2], row[3])

    def _delete_keywords(self, chunk_ids: Sequence[str]) -> None:
        table = "chunks_fts" if self._fts else "chunk_terms"
        marks = ",".join("?" * len(chunk_ids))
        self._conn.execute(f"DELETE FROM {table} WHERE chunk_id IN ({marks})", chunk_ids)  # noqa: S608

    def delete_ids(self, chunk_ids: Iterable[str]) -> None:
        """Remove chunks and keyword rows by id, one table scan for each batch."""
        ids = list(chunk_ids)
        for offset in range(0, len(ids), _DELETE_BATCH):
            batch = ids[offset : offset + _DELETE_BATCH]
            marks = ",".join("?" * len(batch))
            self._conn.execute(f"DELETE FROM chunks WHERE chunk_id IN ({marks})", batch)  # noqa: S608
            self._delete_keywords(batch)

    def commit(self) -> None:
        """Commit the current transaction."""
        self._conn.commit()

    def keyword_ids(self, query: str, *, limit: int) -> list[str]:
        """Chunks holding any word of ``query``, best BM25 score first."""
        words = sorted(set(_terms(query)))
        if not words:
            return []
        if not self._fts:
            return self._term_ids(words, limit=limit)
        rows = self._conn.execute(
            "SELECT chunk_id FROM chunks_fts WHERE chunks_fts MATCH ? "
            "ORDER BY bm25(chunks_fts), chunk_id LIMIT ?",
            (" OR ".join(f'"{word}"' for word in words), limit),
        ).fetchall()
        return [str(r["chunk_id"]) for r in rows]

    def _term_ids(self, words: Sequence[str], *, limit: int) -> list[str]:
        """The same ranking without FTS5: BM25-style weights over the inverted index."""
        total = self.count()
        scores: dict[str, float] = {}
        for word in words:
            postings = self._conn.execute(
                "SELECT chunk_id, tf FROM chunk_terms WHERE term = ?", (word,)
            ).fetchall()
            idf = math.log(1 + (total - len(postings) + 0.5) / (len(postings) + 0.5))
            for row in postings:
                cid = str(row["chunk_id"])
                tf = int(row["tf"])
                scores[cid] = scores.get(cid, 0.0) + idf * tf / (tf + 1.2)
        return sorted(scores, key=lambda cid: (-scores[cid], cid))[:limit]

    def nearest_ids(
        self,
        vector: Sequence[float],
        *,
        provider: str,
        limit: int,
        among: Collection[str] | None = None,
    ) -> list[str]:
        """Chunks of ``provider`` closest to ``vector`` by cosine, closest first.

        ``among`` restricts the scan to those ids.
        """
        query = _unit(vector)
        # Stored vectors are unit length, so the smallest distance is the largest cosine.
        layout = f"<{len(query)}f"
        rows = self._conn.execute(
            "SELECT chunk_id, embedding FROM chunks WHERE provider = ? AND dim = ?",
            (provider, len(query)),
        )
        scored = (
            (math.dist(query, struct.unpack(layout, r["embedding"])), str(r["chunk_id"]))
            for r in rows
            if among is None or r["chunk_id"] in among
        )
        return [cid for _, cid in heapq.nsmallest(limit, scored)]

    def module_ids(self, module: str) -> set[str]:
        """Ids of the chunks that belong to ``module``."""
        rows = self._conn.execute("SELECT chunk_id FROM chunks WHERE module = ?", (module,))
        return {str(r["chunk_id"]) for r in rows}

    def span(self, chunk_id: str) -> dict[str, Any]:
        """Location and labels of one chunk."""
        row = self._conn.execute(
            "SELECT path, start_line, end_line, symbol, module FROM chunks WHERE chunk_id = ?",
            (chunk_id,),
        ).fetchone()
        return dict(row)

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
