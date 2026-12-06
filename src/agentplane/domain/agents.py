"""Agent registration vocabulary.

``PLANE_TIERS`` comes from ``demon:scripts/mcp_server.py``.
"""

from __future__ import annotations

from typing import Final

PLANE_TIERS: Final[tuple[str, ...]] = ("master", "lead", "worker", "human", "qa", "reviewer")
