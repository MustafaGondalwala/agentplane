"""Search hit shape from ADR-0006 section 5.

A hit names a span of a file and how it was found. Ranking and retrieval stay
in the index service. This module does no I/O.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final

SOURCES: Final[tuple[str, ...]] = ("vector", "keyword", "both")

__all__ = [
    "SOURCES",
    "HitValidation",
    "SearchHit",
    "validate_hit",
]


@dataclass(frozen=True, slots=True)
class SearchHit:
    """One hybrid-search result. A higher ``score`` ranks first."""

    path: str
    start_line: int
    end_line: int
    score: float
    source: str
    symbol: str | None = None
    module: str | None = None

    def as_dict(self) -> dict[str, Any]:
        """JSON shape ``{path, start_line, end_line, symbol, module, score, source}``."""
        return {
            "path": self.path,
            "start_line": self.start_line,
            "end_line": self.end_line,
            "symbol": self.symbol,
            "module": self.module,
            "score": self.score,
            "source": self.source,
        }


@dataclass(frozen=True, slots=True)
class HitValidation:
    """``hit`` is set only when ``errors`` is empty."""

    hit: SearchHit | None
    errors: tuple[str, ...]

    @property
    def ok(self) -> bool:
        """True when the hit matches the schema."""
        return not self.errors and self.hit is not None


def validate_hit(raw: Mapping[str, Any]) -> HitValidation:
    """Check one search hit. Bad input returns errors and does not raise.

    ``source`` is ``vector``, ``keyword``, or ``both``. ``start_line`` is at
    least 1 and ``end_line`` is at least ``start_line``. ``score`` is a finite
    number. ``symbol`` and ``module`` are optional.
    """
    if not isinstance(raw, Mapping):
        return HitValidation(None, ("hit must be an object",))
    errors: list[str] = []
    path = _path(raw.get("path"), errors)
    start = _line(raw.get("start_line"), "start_line", errors)
    end = _line(raw.get("end_line"), "end_line", errors)
    if start is not None and end is not None and end < start:
        errors.append("end_line must be greater than or equal to start_line")
    score = _score(raw.get("score"), errors)
    source = _source(raw.get("source"), errors)
    symbol = _optional_name(raw, "symbol", errors)
    module = _optional_name(raw, "module", errors)
    if errors or path is None or start is None or end is None or score is None or source is None:
        return HitValidation(None, tuple(errors))
    return HitValidation(
        SearchHit(
            path=path,
            start_line=start,
            end_line=end,
            score=score,
            source=source,
            symbol=symbol,
            module=module,
        ),
        (),
    )


def _path(value: object, errors: list[str]) -> str | None:
    if not isinstance(value, str):
        errors.append("path must be a relative file path")
        return None
    text = value.strip().replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    bad = (
        not text
        or text.startswith("/")
        or text == ".."
        or text.startswith("../")
        or "/../" in text
        or text.endswith("/")
    )
    if bad:
        errors.append("path must be a relative file path")
        return None
    return text


def _line(value: object, field: str, errors: list[str]) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        errors.append(f"{field} must be an integer >= 1")
        return None
    return value


def _score(value: object, errors: list[str]) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        errors.append("score must be a finite number")
        return None
    return float(value)


def _source(value: object, errors: list[str]) -> str | None:
    if not isinstance(value, str) or value not in SOURCES:
        errors.append(f"source must be one of {', '.join(SOURCES)}")
        return None
    return value


def _optional_name(raw: Mapping[str, Any], field: str, errors: list[str]) -> str | None:
    if field not in raw or raw[field] is None:
        return None
    value = raw[field]
    if not isinstance(value, str) or not value.strip():
        errors.append(f"{field} must be a non-empty string when set")
        return None
    return value.strip()
