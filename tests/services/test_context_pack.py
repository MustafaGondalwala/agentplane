"""context.pack stays inside its token budget on a fixture and on this repo."""

from __future__ import annotations

from pathlib import Path

import pytest

from agentplane.services.checkpoints import write_checkpoint
from agentplane.services.context import (
    ContextError,
    est_tokens,
    for_registration,
    for_session_start,
    pack,
)
from agentplane.storage.db import write_connection
from agentplane.storage.repositories import agents, sessions, talk, tickets, workflow

_REPO = Path(__file__).resolve().parents[2]
_NOW = "2026-12-12T06:00:00Z"
_MODULES = """
[modules.cards]
title = "Cards"
role = "coding"
lead = "ada"
summary = "Card rules."
paths = ["src/cards.py"]
docs = ["docs/cards.md"]
entry = ["src/cards.py"]
tests = ["tests/test_cards.py"]
outputs = ["src/cards.py"]
scopes = ["api"]

[modules.other]
title = "Other"
role = "qa"
lead = "bea"
summary = "Other work."
paths = ["src/other.py"]
tests = ["tests/test_other.py"]
scopes = ["qa"]
"""


def _repo(root: Path, *, rules: str) -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / "AGENTS.md").write_text(rules, encoding="utf-8")
    modules = root / ".agentplane"
    modules.mkdir()
    (modules / "modules.toml").write_text(_MODULES, encoding="utf-8")


def _board(state_dir: Path) -> None:
    with write_connection(state_dir) as conn:
        workflow.insert_task(
            conn,
            task_id="task_cards",
            goal_id=None,
            title="Fix the card rule",
            description="d",
            role="coding",
            module="cards",
            priority=1,
            owned_paths_json="[]",
            artifacts_dir="a",
            created_by="human",
            now=_NOW,
        )
        workflow.insert_task(
            conn,
            task_id="task_other",
            goal_id=None,
            title="Other task",
            description="d",
            role="qa",
            module="other",
            priority=2,
            owned_paths_json="[]",
            artifacts_dir="a",
            created_by="human",
            now=_NOW,
        )
        workflow.insert_task(
            conn,
            task_id="task_bare",
            goal_id=None,
            title="Unscoped task",
            description="d",
            role="coding",
            module=None,
            priority=3,
            owned_paths_json="[]",
            artifacts_dir="a",
            created_by="human",
            now=_NOW,
        )
        for task_id in ("task_cards", "task_other", "task_bare"):
            workflow.assign_task(
                conn,
                task_id,
                assignee="worker-1",
                reviewer=None,
                qa_agent=None,
                state="in_progress",
                now=_NOW,
            )
        tickets.insert_ticket(
            conn,
            ticket_id="tkt_1",
            title="A ticket",
            body="b",
            severity="minor",
            module="other",
            evidence_json="[]",
            reporter="worker-1",
            origin_concern_id=None,
            now=_NOW,
        )
        conn.execute(
            "UPDATE tickets SET owner = ?, state = 'fixing' WHERE ticket_id = ?",
            ("worker-1", "tkt_1"),
        )
        talk.insert_thread(
            conn,
            thread_id="ask_1",
            kind="ask",
            from_agent="worker-2",
            to_agent="worker-1",
            subject="Need a decision",
            options_json="[]",
            max_rounds=20,
            deadline_at=None,
            ref_id=None,
            now=_NOW,
        )


def _within(text: str, tokens: int, budget: int) -> None:
    assert tokens == est_tokens(text)
    assert tokens <= budget
    assert len(text) <= budget * 4


def test_module_pack_names_the_brief_and_open_work(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _repo(root, rules="Follow the rules.\n")
    state = tmp_path / "state"
    _board(state)
    packed = pack("worker-1", module="cards", budget=4000, root=root, state_dir=state)
    _within(packed.text, packed.tokens, 4000)
    assert packed.omitted == ()
    assert "lead: ada" in packed.text
    assert "paths: src/cards.py" in packed.text
    assert "docs: docs/cards.md" in packed.text
    assert "tests: tests/test_cards.py" in packed.text
    assert "symbols: lane D" in packed.text
    assert "task_cards" in packed.text
    assert "task_bare" in packed.text
    assert "task_other" not in packed.text
    assert "tkt_1" in packed.text
    assert "ask_1" in packed.text


def test_budget_drops_rules_before_later_sections(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _repo(root, rules="RULE-MARKER\n" + ("rule line\n" * 400))
    state = tmp_path / "state"
    _board(state)
    wide = pack("worker-1", module="cards", budget=4000, root=root, state_dir=state)
    tight = pack("worker-1", module="cards", budget=50, root=root, state_dir=state)
    _within(wide.text, wide.tokens, 4000)
    _within(tight.text, tight.tokens, 50)
    assert "RULE-MARKER" in wide.text
    assert "RULE-MARKER" not in tight.text
    assert "rules" in tight.omitted
    assert "context --section rules" in tight.text


def test_role_and_task_selectors(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _repo(root, rules="rules")
    state = tmp_path / "state"
    _board(state)
    by_role = pack("worker-1", role="qa", budget=4000, root=root, state_dir=state)
    by_task = pack("worker-1", task="task_cards", budget=4000, root=root, state_dir=state)
    missing = pack("worker-1", task="task_missing", budget=4000, root=root, state_dir=state)
    assert "lead: bea" in by_role.text
    assert "task_other" in by_role.text
    assert "task_cards" not in by_role.text
    assert "lead: ada" in by_task.text
    assert "task_cards" in by_task.text
    assert "task_other" not in by_task.text
    assert "task_missing is not in this agent's open work" in missing.text
    assert "task_missing has no module brief" in missing.text


def test_missing_map_and_database_are_reference_lines(tmp_path: Path) -> None:
    root = tmp_path / "bare"
    root.mkdir()
    packed = pack("worker-1", module="cards", budget=4000, root=root, state_dir=tmp_path / "state")
    _within(packed.text, packed.tokens, 4000)
    assert "modules.toml is not in this repo" in packed.text
    assert "plane.db is not in this state dir" in packed.text


def test_this_repo_and_an_outside_repo_stay_within_budget(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "AGENTS.md").write_text("OUTSIDE-MARKER\n" + ("outside\n" * 400), encoding="utf-8")
    state = tmp_path / "state"
    for budget in (4000, 50):
        here = pack("worker-1", module="context", budget=budget, root=_REPO, state_dir=state)
        there = pack("worker-1", module="context", budget=budget, root=outside, state_dir=state)
        _within(here.text, here.tokens, budget)
        _within(there.text, there.tokens, budget)
    wide = pack("worker-1", module="context", budget=4000, root=outside, state_dir=state)
    tight = pack("worker-1", module="context", budget=50, root=outside, state_dir=state)
    assert "OUTSIDE-MARKER" in wide.text
    assert "OUTSIDE-MARKER" not in tight.text
    assert "rules" in tight.omitted
    assert "task_cards" not in wide.text


def test_tiny_budget_never_exceeds(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _repo(root, rules="x" * 500)
    packed = pack("worker-1", module="cards", budget=1, root=root, state_dir=tmp_path / "empty")
    _within(packed.text, packed.tokens, 1)
    assert len(packed.text) <= 4


def test_unknown_names_bad_map_and_zero_budget(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _repo(root, rules="rules")
    state = tmp_path / "state"
    _board(state)
    unknown = pack("worker-1", module="missing", budget=4000, root=root, state_dir=state)
    nobody = pack("nobody", module="cards", budget=4000, root=root, state_dir=state)
    no_role = pack("worker-1", role="docs", budget=4000, root=root, state_dir=state)
    assert "modules.toml has no module missing" in unknown.text
    assert "\nnone\n" in f"\n{nobody.text}"
    assert "modules.toml has no module for role docs" in no_role.text
    bad = tmp_path / "bad"
    (bad / ".agentplane").mkdir(parents=True)
    (bad / ".agentplane" / "modules.toml").write_text("modules = 1\n", encoding="utf-8")
    broken = pack("worker-1", module="cards", budget=4000, root=bad, state_dir=state)
    assert "modules.toml could not be read" in broken.text
    zero = pack("worker-1", module="cards", budget=0, root=root, state_dir=state)
    assert zero.text == ""
    assert zero.tokens == 0
    with pytest.raises(ContextError):
        pack("worker-1", module=1, root=root, state_dir=state)  # type: ignore[arg-type]


def test_module_pack_lists_latest_handoffs(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _repo(root, rules="rules")
    state = tmp_path / "state"
    _board(state)
    write_checkpoint(
        root=root,
        agent="ada",
        module="cards",
        done=["Pack handoff for cards"],
        next_steps=["Resume here"],
    )
    write_checkpoint(
        root=root,
        agent="bea",
        module="other",
        done=["Other module only"],
    )
    packed = pack("worker-1", module="cards", budget=4000, root=root, state_dir=state)
    assert "## handoffs" in packed.text
    assert "Pack handoff for cards" in packed.text
    assert "Other module only" not in packed.text
    by_role = pack("worker-1", role="qa", budget=4000, root=root, state_dir=state)
    assert "none" in by_role.text


def test_registration_and_session_start_packs(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _repo(root, rules="rules")
    state = tmp_path / "state"
    _board(state)
    with write_connection(state) as conn:
        agents.upsert_agent(
            conn,
            agent_id="worker-1",
            role="qa",
            tier="worker",
            parent_agent=None,
            runtime="cli",
            session_ref=None,
            status="idle",
            owned_paths=[],
            metadata={},
            now=_NOW,
        )
        sessions.bind_session(conn, "sess-1", "worker-1", runtime="cli", now=_NOW)
    by_module = for_registration("worker-1", module="cards", role="qa", root=root, state_dir=state)
    by_role = for_registration("worker-1", role="qa", root=root, state_dir=state)
    started = for_session_start("sess-1", root=root, state_dir=state)
    missing = for_session_start("sess-missing", root=root, state_dir=state)
    assert started is not None
    assert "lead: ada" in by_module.text
    assert "docs: docs/cards.md" in by_module.text
    assert "lead: bea" in by_role.text
    assert "lead: bea" in started.text
    assert started.tokens <= 4000
    assert missing is None
    assert for_session_start("sess-1", root=root, state_dir=tmp_path / "empty") is None


def test_selectors_and_paths_are_checked(tmp_path: Path) -> None:
    with pytest.raises(ContextError):
        pack("worker-1", root=tmp_path, state_dir=tmp_path)
    with pytest.raises(ContextError):
        pack("worker-1", module="cards", role="qa", root=tmp_path, state_dir=tmp_path)
    with pytest.raises(ContextError):
        pack("", module="cards", root=tmp_path, state_dir=tmp_path)
    with pytest.raises(ContextError):
        pack("worker-1", module="cards", budget=-1, root=tmp_path, state_dir=tmp_path)
    with pytest.raises(TypeError):
        pack("worker-1", module="cards", root="nope", state_dir=tmp_path)  # type: ignore[arg-type]
