"""What a kept lesson must look like, the rules an action names, and what touches the rules.

Pure functions: no files, no database. ``services/lesson_queue.py`` applies them.
"""

from __future__ import annotations

import fnmatch
import re
from collections.abc import Sequence
from typing import Final

from agentplane.domain.knowledge import KnowledgeError, parse_lesson
from agentplane.domain.protected import protected_reason

__all__ = [
    "MAX_WORDS",
    "REASON_MAX",
    "RULES",
    "check_form",
    "check_reason",
    "check_rule",
    "touches_rules",
]

MAX_WORDS: Final = 45
REASON_MAX: Final = 200
RULES: Final[dict[str, tuple[str, ...]]] = {
    "keep": ("useful",),
    "merge": ("duplicate",),
    "drop": ("automatic", "no-evidence", "one-task", "outdated", "no-use", "contradicts"),
    "retire": ("evidence-gone", "outdated", "contradicts"),
}

# A second sentence starts with a capital after ".", "!" or "?"; "e.g. this" does not.
_SECOND_SENTENCE = re.compile(r"[.!?]\s+[A-Z]")

# What a lesson adds to ``domain/protected.py``: matched against every folder and file name of
# a path, in lower case. A lesson is stricter than work size, so tests count here too.
_LESSON_ONLY_NAMES: Final[tuple[str, ...]] = (
    "skill.md",
    ".claude",
    ".cursor",
    ".agentplane",
    ".github",
    ".circleci",
    "*secret*",
    "*credential*",
    "*token*",
    "*auth*",
    "storage",
    "*migration*",
    "standards",
    "roles.*",
    "workflow.py",
    "*gate*",
)
_PROTECTED_SCOPES: Final[frozenset[str]] = frozenset(
    {"storage", "security", "auth", "roles", "gates", "secrets"}
)


def check_rule(action: str, rule: str) -> str:
    """``rule`` when ``action`` can name it, else ``KnowledgeError``."""
    if rule not in RULES[action]:
        raise KnowledgeError(f"--rule for {action} is one of: {', '.join(RULES[action])}")
    return rule


def check_reason(reason: str) -> str:
    """One sentence on one line, else ``KnowledgeError``."""
    text = str(reason or "").strip()
    if not text:
        raise KnowledgeError("--reason is one sentence saying why")
    if "\n" in text or _SECOND_SENTENCE.search(text):
        raise KnowledgeError("--reason is one sentence")
    if len(text) > REASON_MAX:
        raise KnowledgeError(f"--reason is at most {REASON_MAX} characters")
    return text


def check_form(title: str, summary: str) -> tuple[str, str]:
    """``(title, summary)`` of a short ``WHEN ... DO ... BECAUSE ...``, else ``KnowledgeError``."""
    text = f"{title} {summary}"
    parsed = parse_lesson(text)
    words = len(text.split())
    if words > MAX_WORDS:
        raise KnowledgeError(f"a lesson is at most {MAX_WORDS} words; this one has {words}")
    return parsed


def touches_rules(paths: Sequence[str], scopes: Sequence[str], extra: Sequence[str] = ()) -> bool:
    """Whether a lesson with this evidence and scope is only the human's to decide.

    ``extra`` is the project's own protected list.
    """
    if any(scope.strip().lower() in _PROTECTED_SCOPES for scope in scopes):
        return True
    return any(_protected_path(path, extra) for path in paths)


def _protected_path(path: str, extra: Sequence[str]) -> bool:
    parts = path.replace("\\", "/").split("/")
    if any(
        fnmatch.fnmatchcase(part.lower(), pattern)
        for part in parts
        for pattern in _LESSON_ONLY_NAMES
    ):
        return True
    # A folder above the file counts as well, so everything inside ``.envs/`` is protected.
    return any(protected_reason("/".join(parts[:end]), extra) for end in range(1, len(parts) + 1))
