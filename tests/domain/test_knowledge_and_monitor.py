"""Pure helpers for knowledge contract paths and the inbox filter for the monitor."""

from __future__ import annotations

from typing import Any

from agentplane.domain.knowledge import match_contract, rel_path
from agentplane.domain.monitor import INBOX_RULES, RULES, STATE_FOR, personal_items


def test_rel_path_strips_the_first_matching_root() -> None:
    assert rel_path("/repo/src/x.py", ["/repo"]) == "src/x.py"
    assert rel_path("./src/x.py") == "src/x.py"
    assert rel_path("src/x.py", ["/elsewhere"]) == "src/x.py"


def test_match_contract_keeps_input_order_and_drops_duplicates() -> None:
    files = ["docs/a.md", "src/x.py", "docs/a.md", "docs/b.md"]
    assert match_contract(files, ["docs/*.md"]) == ["docs/a.md", "docs/b.md"]
    assert match_contract(files, []) == []


def test_personal_items_drops_shared_master_work() -> None:
    items: list[dict[str, Any]] = [
        {"kind": "ask", "action": "reply"},
        {"kind": "ask", "action": "moderate"},
        {"kind": "ticket", "action": "triage"},
        {"kind": "ticket", "action": "close"},
        {"kind": "ticket", "action": "start"},
    ]
    kept = personal_items(items)
    assert kept == [{"kind": "ask", "action": "reply"}, {"kind": "ticket", "action": "start"}]


def test_monitor_vocabulary_is_consistent() -> None:
    assert set(INBOX_RULES) <= set(RULES)
    assert STATE_FOR["session_end"] == "offline"
    assert set(STATE_FOR.values()) <= {"idle", "busy", "in_tool", "offline"}
