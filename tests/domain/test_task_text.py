"""What a task may say to the human."""

from __future__ import annotations

import pytest
from tests.task_text import FOR_YOU

from agentplane.domain.task_text import for_you_problem


@pytest.mark.parametrize(
    ("text", "word"),
    [
        ("", "needs For you"),
        ("   ", "needs For you"),
        ("<for you>", "needs For you"),
        ("One. Two. Three. Four.", "4 sentences"),
        ("It changes serve.py for you.", "serve.py"),
        ("Look under src/agentplane for it.", "src/agentplane"),
        ("This finishes task_1a2b3c4d5e for you.", "task_1a2b3c4d5e"),
    ],
)
def test_a_text_the_human_cannot_read_is_refused(text: str, word: str) -> None:
    problem = for_you_problem(text)
    assert problem is not None
    assert word in problem


@pytest.mark.parametrize(
    "text",
    [FOR_YOU, "One sentence and/or two words", "Version 1.0 opens in 2.5 seconds! Ready?"],
)
def test_plain_sentences_pass(text: str) -> None:
    assert for_you_problem(text) is None
