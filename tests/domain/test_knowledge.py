"""Pure knowledge helpers: contract-path roots and glob matching (domain/knowledge.py)."""

from __future__ import annotations

from agentplane.domain.knowledge import CHANNEL, SUMMARY_MAX, match_contract, rel_path


def test_rel_path_strips_the_first_matching_root() -> None:
    assert rel_path("/repo/src/x.py", ["/repo"]) == "src/x.py"
    assert rel_path("./src/x.py") == "src/x.py"
    assert rel_path("src/x.py", ["/elsewhere"]) == "src/x.py"


def test_match_contract_keeps_input_order_and_drops_duplicates() -> None:
    files = ["docs/a.md", "src/x.py", "docs/a.md", "docs/b.md"]
    assert match_contract(files, ["docs/*.md"]) == ["docs/a.md", "docs/b.md"]
    assert match_contract(files, []) == []


def test_knowledge_constants() -> None:
    assert CHANNEL == "knowledge"
    assert SUMMARY_MAX == 600
