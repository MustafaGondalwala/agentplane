"""Knowledge-capture vocabulary and the pure contract-path helpers.

Ported from the origin plane (provenance in docs/migration.md). Database reads and the sweep
stay in ``services/knowledge.py``.
"""

from __future__ import annotations

import fnmatch
from collections.abc import Sequence
from typing import Final

CHANNEL: Final = "knowledge"
SUMMARY_MAX: Final = 600

__all__ = ["CHANNEL", "SUMMARY_MAX", "match_contract", "rel_path"]


def rel_path(path: str, roots: Sequence[str] | None = None) -> str:
    """Strip the first matching root prefix (or a leading ``./``) from ``path``."""
    p = str(path or "").strip()
    for root in roots or []:
        prefix = str(root).rstrip("/") + "/"
        if p.startswith(prefix):
            return p[len(prefix) :]
    return p[2:] if p.startswith("./") else p


def match_contract(files: Sequence[str], patterns: Sequence[str]) -> list[str]:
    """Return the files that match any contract glob, in input order, without duplicates."""
    out: list[str] = []
    for f in files:
        if any(fnmatch.fnmatch(f, pat) for pat in patterns) and f not in out:
            out.append(f)
    return out
