"""Search output is readable; snippets come only from inside the repository."""

from __future__ import annotations

from pathlib import Path

from agentplane.cli.search_format import empty_hints, snippet, text


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "tax.py").write_text("def tax(x):\n    return x * 0.2\n", encoding="utf-8")
    return repo


def test_a_hit_shows_its_location_and_a_barred_snippet(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    result = {
        "query": "tax",
        "hits": [
            {
                "path": "src/tax.py",
                "start_line": 1,
                "end_line": 2,
                "symbol": "tax",
                "module": "billing",
                "score": 0.9,
                "source": "keyword",
            }
        ],
    }
    out = text(result, repo)
    assert "src/tax.py:1-2" in out
    assert "symbol tax · module billing · keyword · score 0.90" in out
    assert "│    1 def tax(x):" in out
    assert "│    2     return x * 0.2" in out


def test_a_snippet_never_leaves_the_repository(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    (tmp_path / "secret.txt").write_text("token\n", encoding="utf-8")
    assert snippet(repo, "../secret.txt", 1, 1) == []
    assert snippet(repo, "src/missing.py", 1, 1) == []


def test_an_empty_result_says_what_to_do(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    unindexed = text({"query": "zzz", "hits": [], "indexed": False, "provider": "none"}, repo)
    assert "Nothing is indexed yet: run agentplane index." in unindexed
    keyword = text({"query": "zzz", "hits": [], "indexed": True, "provider": "none"}, repo)
    assert "nomic-embed-text" in keyword
    assert empty_hints(True, "ollama") == [
        "No match. Try broader terms, or run agentplane index to refresh it."
    ]
