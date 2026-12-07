"""Agent registration vocabulary.

``PLANE_TIERS`` is the origin plane tier list (provenance in docs/migration.md).
"""

from __future__ import annotations

from typing import Final

PLANE_TIERS: Final[tuple[str, ...]] = ("master", "lead", "worker", "human", "qa", "reviewer")
