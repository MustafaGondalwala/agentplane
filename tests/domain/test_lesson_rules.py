from __future__ import annotations

import pytest

from agentplane.domain.knowledge import KnowledgeError
from agentplane.domain.lesson_rules import check_form, check_reason, check_rule, touches_rules


def test_a_rule_belongs_to_its_action() -> None:
    assert check_rule("drop", "one-task") == "one-task"
    with pytest.raises(KnowledgeError, match="--rule for keep is one of: useful"):
        check_rule("keep", "duplicate")


@pytest.mark.parametrize("reason", ["It repeats a kept one.", "Same as e.g. the first"])
def test_one_sentence_is_a_reason(reason: str) -> None:
    assert check_reason(f"  {reason} ") == reason


@pytest.mark.parametrize("reason", ["", "  ", "One. Two.", "one\ntwo", "x" * 201])
def test_anything_else_is_not(reason: str) -> None:
    with pytest.raises(KnowledgeError):
        check_reason(reason)


def test_a_lesson_is_short_and_in_its_form() -> None:
    assert check_form("WHEN a DO b", "BECAUSE c") == ("WHEN a DO b", "BECAUSE c")
    for title, summary in (("a DO b", "BECAUSE c"), ("WHEN a DO b", "since c")):
        with pytest.raises(KnowledgeError, match="WHEN"):
            check_form(title, summary)
    with pytest.raises(KnowledgeError, match="at most 45 words"):
        check_form("WHEN a DO b", "BECAUSE " + "word " * 45)


@pytest.mark.parametrize(
    "path",
    [
        "AGENTS.md",
        ".agentplane/modules.toml",
        ".github/workflows/ci.yml",
        "deploy/.env.local",
        "certs/server.pem",
        "src/agentplane/storage/db.py",
        "src/agentplane/services/roles.py",
        "src/agentplane/services/workflow.py",
        "docs/standards/git-workflow.md",
        "src/agentplane/api/auth.py",
    ],
)
def test_protected_evidence_touches_the_rules(path: str) -> None:
    assert touches_rules([path], [])


def test_ordinary_code_does_not_and_a_protected_scope_does() -> None:
    assert not touches_rules(["src/app.py", "docs/guide/knowledge.md"], ["interfaces"])
    assert touches_rules(["src/app.py"], ["storage"])
