"""The text of a task that is written for the human (pure, no I/O)."""

from __future__ import annotations

import re

__all__ = ["MAX_CHARS", "MAX_SENTENCES", "for_you_problem"]

MAX_SENTENCES = 3
MAX_CHARS = 400
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
# A full stop after one of these does not end a sentence; etc. only before a small letter.
_SHORT_FORM = re.compile(r"\b(?:(?i:e\.g|i\.e|vs)|Mrs?|Ms|Dr|U\.S|U\.K)\.|\betc\.(?=\s+[a-z0-9(])")
# A new line starts a new item when it has a list mark or a capital, or follows a blank one.
_NEW_ITEM = re.compile(r"\n\s*\n|\n(?=\s*(?:[-*•]\s|\d+[.)]\s|[A-Z]))")
_LIST_MARK = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+")
# The last mark of a web address stays: it may end the sentence.
_WEB_ADDRESS = re.compile(r"\b(?:https?://|www\.)\S*[^\s.!?,;:)]")
_FILE = re.compile(
    r"[\w./-]*\w\.(?:py|ts|tsx|js|jsx|md|json|toml|ya?ml|css|html|sql|sh|txt|lock|cfg|ini)\b"
    r"|(?<![\w./-])(?:src|tests|ui|docs|changes|scripts|\.agentplane|\.github)/[\w./-]*"
    r"|(?<![\w./~-])~?/(?:[\w.-]+/)+[\w.-]*"
)
# Node.js and its like are names of tools.
_TOOL_NAME = re.compile(r"[A-Z][A-Za-z0-9]*\.js")
_ID = re.compile(
    r"\b(?:(?:task|tkt|plan|gate|order|ask|goal|know|rev)_[0-9a-f]{6,}|T-\d+)\b", re.IGNORECASE
)
# The word of the printed create command that is still to be written.
_UNFILLED = "<for you>"


def _sentences(said: str) -> int:
    plain = _SHORT_FORM.sub(lambda found: found.group().replace(".", ""), said)
    return sum(
        1
        for item in _NEW_ITEM.split(plain)
        for part in _SENTENCE_END.split(_LIST_MARK.sub("", item.strip()))
        if part
    )


def for_you_problem(text: str) -> str | None:
    """Why ``text`` cannot open a task, or None when it can.

    It is read by the human: short, at most three sentences, no file names and no ids.
    """
    said = text.strip()
    if not said or _UNFILLED in said:
        return (
            "a task needs For you (--for-you): at most three sentences on what it gives you, "
            "why it matters and how you will know it works"
        )
    if len(said) > MAX_CHARS:
        return f"For you has {len(said)} characters; keep it to {MAX_CHARS}"
    said = _WEB_ADDRESS.sub("a web address", said)
    count = _sentences(said)
    if count > MAX_SENTENCES:
        return f"For you has {count} sentences; keep it to {MAX_SENTENCES}"
    for name in _FILE.finditer(said):
        if not _TOOL_NAME.fullmatch(name.group()):
            return f"For you names a file ({name.group()}); put it in the agent's text"
    ident = _ID.search(said)
    if ident:
        return f"For you names an id ({ident.group()}); say it in words"
    return None
