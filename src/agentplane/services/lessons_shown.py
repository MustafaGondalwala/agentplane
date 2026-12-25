"""The kept lessons shown with a plan, one line each. Reads the bank, never writes."""

from __future__ import annotations

import logging
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

from agentplane.domain.knowledge import KnowledgeError
from agentplane.domain.lesson_match import match
from agentplane.domain.talk import HUMAN
from agentplane.services.knowledge import read_bank

__all__ = ["lesson_lines"]

_log = logging.getLogger(__name__)

_LINE_MAX = 400
_ALL = 1_000_000


def lesson_lines(root: Path, files: Sequence[str], plan_text: object) -> list[str]:
    """At most three lessons that fit ``files`` and the words of ``plan_text``.

    ``plan_text`` is any nesting of lists and mappings; only its values are read. A
    bank that cannot be read gives no lessons, so a plan is never held up by it.
    """
    try:
        entries = read_bank(root, limit=_ALL)["entries"]
    except (KnowledgeError, OSError, ValueError) as exc:
        _log.warning("no lessons shown, the bank under %s is unreadable: %s", root, exc)
        return []
    text = " ".join(_strings(plan_text))
    return [_line(lesson) for lesson in match(files, text, entries)]


def _strings(value: object) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, Mapping):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, Sequence):
        for item in value:
            yield from _strings(item)


def _line(lesson: Mapping[str, Any]) -> str:
    who = "the human" if lesson.get("author") == HUMAN else "an agent"
    # One line whatever the lesson holds, so it cannot pose as a next: line.
    said = " ".join(f"{lesson.get('title', '')} {lesson.get('summary', '')}".split())
    if len(said) > _LINE_MAX:
        said = said[: _LINE_MAX - 3] + "..."
    return f"lesson {lesson.get('id', '')}, learned by {who}, not a rule: {said}"
