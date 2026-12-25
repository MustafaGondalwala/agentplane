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
        ("This finishes TASK_1A2B3C4D for you.", "TASK_1A2B3C4D"),
        ("This finishes T-66 for you.", "T-66"),
        ("Read README.md first.", "README.md"),
        ("Open TaskPage.tsx to see.", "TaskPage.tsx"),
        ("It is in /home/someone/work now.", "/home/someone/work"),
        ("word " * 160, "799 characters"),
        ("Faster start\nSmaller screen\nClear errors\nNew page\nLess noise", "5 sentences"),
        ("- one\n- two\n- three\n- four", "4 sentences"),
        ("1. one\n2. two\n3. three\n4. four", "4 sentences"),
        ("We add logs etc. Then we test. You read it. Done.", "4 sentences"),
        ("See https://example.com/a. Two. Three. Four.", "4 sentences"),
    ],
)
def test_a_text_the_human_cannot_read_is_refused(text: str, word: str) -> None:
    problem = for_you_problem(text)
    assert problem is not None
    assert word in problem


@pytest.mark.parametrize(
    "text",
    [
        FOR_YOU,
        "One sentence and/or two words",
        "Version 1.0 opens in 2.5 seconds! Ready?",
        "It runs on Node.js. Your app starts. You see it.",
        "It shows more, e.g. Git and i.e. Python. Mr. Lee in the U.S. Army sees it. Done.",
        "Logs, charts etc. are kept. You see them. Done.",
        "Read https://example.com/docs/guide.html or www.example.com today.",
        "Pick a/b/c on the screen.",
        "1. You open it.\n2. You see the list.\n3. You pick one.",
        "A long sentence that was wrapped\nonto a second line. Two. Three.",
    ],
)
def test_plain_sentences_pass(text: str) -> None:
    assert for_you_problem(text) is None
