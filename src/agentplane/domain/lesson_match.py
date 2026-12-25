"""Which kept lessons fit a plan: a planned file and two less common words.

Pure functions: no files, no database. ``services/lessons_shown.py`` applies them.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any, Final

__all__ = ["MAX_SHOWN", "match"]

MAX_SHOWN: Final = 3
_SHARED_NEEDED: Final = 2
_FEW: Final = 3

_WORD = re.compile(r"[a-z][a-z0-9_]{3,}")

# Words of four letters or more that say nothing about what the work is.
_EVERYDAY_TEXT: Final = """
about after again agent also because been before being both change changes check code does done
each every file files first from have here into keep line lines made make more must need needs
only other over plan same should some still such task test tests than that their them then there
these they this those under used uses using very were what when where which while will with
would your
"""
_EVERYDAY: Final = frozenset(_EVERYDAY_TEXT.split())


def match(
    files: Sequence[str], text: str, lessons: Sequence[Mapping[str, Any]]
) -> list[Mapping[str, Any]]:
    """At most three active lessons: most shared words first, then the newest.

    A lesson needs a ``status`` of ``active``, one ``evidence`` path among ``files``
    and two words shared with ``text``. A word counts only while few kept lessons
    use it: at most a quarter of them, or three when there are few.
    """
    kept = [lesson for lesson in lessons if lesson.get("status") == "active"]
    words = [_words(f"{lesson.get('title', '')} {lesson.get('summary', '')}") for lesson in kept]
    most = max(_FEW, len(kept) // 4)
    planned = {_path(item) for item in files}
    said = _words(text)
    found: list[tuple[int, str, Mapping[str, Any]]] = []
    for lesson, own in zip(kept, words, strict=True):
        if planned.isdisjoint(_cited(lesson.get("evidence"))):
            continue
        shared = [word for word in own & said if sum(word in other for other in words) <= most]
        if len(shared) >= _SHARED_NEEDED:
            found.append((len(shared), str(lesson.get("at", "")), lesson))
    found.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [lesson for _, _, lesson in found[:MAX_SHOWN]]


def _cited(evidence: object) -> set[str]:
    """The files the evidence names; what cannot be read names none."""
    if not isinstance(evidence, list):
        return set()
    paths = (row.get("path") for row in evidence if isinstance(row, Mapping))
    return {_path(path) for path in paths if isinstance(path, str)}


def _words(text: str) -> set[str]:
    return set(_WORD.findall(text.lower())) - _EVERYDAY


def _path(item: str) -> str:
    return item.split(":", 1)[0].strip().removeprefix("./")
