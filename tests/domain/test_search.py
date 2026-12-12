"""Search hit validator (domain/search.py)."""

from __future__ import annotations

from agentplane.domain.search import validate_hit


def test_hit_keeps_the_adr_shape() -> None:
    result = validate_hit(
        {
            "path": "./src/agentplane/domain/search.py",
            "start_line": 1,
            "end_line": 12,
            "symbol": "validate_hit",
            "module": "domain",
            "score": 1,
            "source": "both",
        }
    )
    assert result.ok
    assert result.hit is not None
    assert result.hit.as_dict() == {
        "path": "src/agentplane/domain/search.py",
        "start_line": 1,
        "end_line": 12,
        "symbol": "validate_hit",
        "module": "domain",
        "score": 1.0,
        "source": "both",
    }


def test_symbol_and_module_may_be_absent() -> None:
    result = validate_hit(
        {
            "path": "docs/architecture.md",
            "start_line": 3,
            "end_line": 3,
            "score": 0.5,
            "source": "keyword",
        }
    )
    assert result.ok
    assert result.hit is not None
    assert result.hit.symbol is None
    assert result.hit.module is None
    assert result.hit.as_dict()["source"] == "keyword"


def test_hit_rejects_bad_spans_scores_and_sources() -> None:
    base = {"path": "src/a.py", "start_line": 2, "end_line": 4, "score": 0.2, "source": "vector"}
    assert any("end_line" in error for error in validate_hit({**base, "end_line": 1}).errors)
    assert any("start_line" in error for error in validate_hit({**base, "start_line": True}).errors)
    assert any("start_line" in error for error in validate_hit({**base, "start_line": 0}).errors)
    assert any("score" in error for error in validate_hit({**base, "score": float("nan")}).errors)
    assert any("source" in error for error in validate_hit({**base, "source": "bm25"}).errors)
    assert any("path" in error for error in validate_hit({**base, "path": "/abs/a.py"}).errors)
    assert any("symbol" in error for error in validate_hit({**base, "symbol": "  "}).errors)
    assert validate_hit([]).errors == ("hit must be an object",)  # type: ignore[arg-type]
