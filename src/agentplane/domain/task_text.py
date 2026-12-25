"""The text of a task that is written for the human (pure, no I/O)."""

from __future__ import annotations

import re

__all__ = ["MAX_SENTENCES", "for_you_problem"]

MAX_SENTENCES = 3
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
_FILE = re.compile(
    r"[\w./-]*\w\.(?:py|ts|tsx|js|jsx|md|json|toml|ya?ml|css|html|sql|sh|txt|lock|cfg|ini)\b"
    r"|\b(?:src|tests|ui|docs)/[\w./-]*"
    r"|\b[\w.-]+/[\w.-]+/[\w./-]*"
)
_ID = re.compile(r"\b(?:task|tkt|plan|gate|order|ask|goal|know|rev)_[0-9a-f]{6,}\b")
# The word of the printed create command that is still to be written.
_UNFILLED = "<for you>"


def for_you_problem(text: str) -> str | None:
    """Why ``text`` cannot open a task, or None when it can.

    It is read by the human: at most three sentences, no file names and no ids.
    """
    said = text.strip()
    if not said or _UNFILLED in said:
        return (
            "a task needs For you (--for-you): at most three sentences on what it gives you, "
            "why it matters and how you will know it works"
        )
    count = len(_SENTENCE_END.split(said))
    if count > MAX_SENTENCES:
        return f"For you has {count} sentences; keep it to {MAX_SENTENCES}"
    name = _FILE.search(said)
    if name:
        return f"For you names a file ({name.group()}); put it in the agent's text"
    ident = _ID.search(said)
    if ident:
        return f"For you names an id ({ident.group()}); say it in words"
    return None
