"""Chunk models for the semantic index (ADR-0006 §3).

Pure data: no I/O. Chunking logic lives in ``services.chunk``.
"""

from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass
from typing import Any

__all__ = ["Chunk", "EmbeddingRejectedError", "content_hash", "file_hash"]


class EmbeddingRejectedError(RuntimeError):
    """The model server answered but refused this input; other inputs may still work."""


def content_hash(text: str) -> str:
    """Stable sha256 of normalized UTF-8 text (LF newlines, no trailing NULs)."""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def file_hash(text: str) -> str:
    """Hash of a whole file body (same normalization as ``content_hash``)."""
    return content_hash(text)


@dataclass(frozen=True, slots=True)
class Chunk:
    """One indexable span of a file."""

    path: str
    start_line: int
    end_line: int
    symbol: str
    language: str
    module: str
    content_hash: str
    file_hash: str
    text: str

    def to_json_dict(self) -> dict[str, Any]:
        """JSON shape without the raw ``text`` body (stored separately when needed)."""
        body = asdict(self)
        body.pop("text", None)
        return body
