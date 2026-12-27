"""Is work small or big? Worked out by code from the plan, then from the real change.

No agent sets the answer. Whatever cannot be classified is big. The protected files are
those of ``domain/protected.py``. Nothing here does I/O.
"""

from __future__ import annotations

import posixpath
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from typing import Final

from agentplane.domain.modules import path_matches
from agentplane.domain.protected import is_test_path, protected_reason

__all__ = [
    "MAX_FILES",
    "MAX_LINES",
    "Change",
    "big",
    "change_size",
    "normal_path",
    "plan_size",
]

MAX_FILES: Final = 5
MAX_LINES: Final = 300

# Documentation is these files under these folders at the top of the repository, nothing else.
_DOC_FOLDERS: Final = frozenset({"docs", "changes"})
_DOC_SUFFIXES: Final = (".md", ".rst", ".txt")
_GLOB: Final = frozenset("*?[")
_TEST_ROOTS: Final = frozenset({"tests", "test"})


@dataclass(frozen=True)
class Change:
    """One file of the real change. ``lines`` is added plus removed, ``None`` if unknown."""

    path: str
    lines: int | None
    deleted: bool = False


def _small(reason: str) -> dict[str, str]:
    return {"size": "small", "reason": reason}


def big(reason: str) -> dict[str, str]:
    """The answer for work that is not small, with why in one sentence."""
    return {"size": "big", "reason": reason}


def normal_path(path: str) -> str:
    """One spelling per path: ``./src``, ``src/`` and ``src//`` are all ``src``."""
    text = str(path).strip().replace("\\", "/")
    return posixpath.normpath(text) if text else ""


def _is_doc(path: str) -> bool:
    top, _, rest = path.lower().partition("/")
    return bool(rest) and top in _DOC_FOLDERS and rest.endswith(_DOC_SUFFIXES)


def _is_built(path: str, built: Sequence[str]) -> bool:
    return any(path_matches(path, output) for output in built)


def _unknown(path: str, folders: Collection[str]) -> bool:
    """An entry that does not name one file: a folder, a glob or a remark in words."""
    return (
        path in ("", ".", "..")
        or bool(_GLOB & set(path))
        or any(char.isspace() for char in path)
        or path in folders
    )


def _many(count: int, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def _files_size(
    files: Sequence[str],
    extra: Sequence[str],
    is_test: Callable[[str], bool],
    max_files: int,
) -> dict[str, str]:
    """The rules that hold for a plan and for a real change: protected files and the count."""
    for path in files:
        reason = protected_reason(path, extra)
        if reason is not None:
            return big(f"Big: {path} is {reason}.")
    counted = [p for p in files if not (is_test(p) or _is_doc(p))]
    if len(counted) > max_files:
        return big(f"Big: {_many(len(counted), 'file')} outside tests and docs, over {max_files}.")
    return _small(f"Small: {_many(len(counted), 'file')} outside tests and docs, none protected.")


def plan_size(
    files: Sequence[str],
    *,
    extra: Sequence[str] = (),
    built: Sequence[str] = (),
    folders: Collection[str] = (),
    max_files: int = MAX_FILES,
) -> dict[str, str]:
    """The size a plan promises. ``folders`` are the entries that are folders on disk."""
    on_disk = {normal_path(f) for f in folders}
    # A trailing slash says "this folder", also for one that does not exist yet.
    on_disk |= {normal_path(f) for f in files if str(f).strip().endswith(("/", "\\"))}
    entries = list(dict.fromkeys(normal_path(f) for f in files))
    if not entries:
        return big("Big: the plan names no files.")
    named = []
    for entry in entries:
        if _is_built(entry.removesuffix("/**"), built) and protected_reason(entry, extra) is None:
            continue
        if _unknown(entry, on_disk):
            return big(f"Big: '{entry}' does not name one file.")
        named.append(entry)
    return _files_size(named, extra, is_test_path, max_files)


def change_size(
    changes: Sequence[Change],
    *,
    planned: Sequence[str],
    extra: Sequence[str] = (),
    built: Sequence[str] = (),
    max_files: int = MAX_FILES,
    max_lines: int = MAX_LINES,
) -> dict[str, str]:
    """The size of the real change, against the files the approved plan named.

    A file is a test only when it is named like one and the approved plan names that very
    file, or when it is under a test folder at the top of the repository. A folder in the
    plan does not make the files under it tests. A deleted test is big.
    """
    if not changes:
        return big("Big: no changed files were found to measure.")
    entries = [normal_path(p).removesuffix("/**") for p in planned]

    def in_plan(path: str) -> bool:
        return any(path == e or path.startswith(f"{e}/") for e in entries)

    def is_test(path: str) -> bool:
        top, _, rest = path.partition("/")
        return (bool(rest) and top in _TEST_ROOTS) or (is_test_path(path) and path in entries)

    mine = [
        c
        for c in changes
        # A built output the plan declared is not counted, read or held against the work.
        if not (
            _is_built(c.path, built) and in_plan(c.path) and protected_reason(c.path, extra) is None
        )
    ]
    answer = _files_size([c.path for c in mine], extra, is_test, max_files)
    if answer["size"] == "big":
        return answer
    lines = 0
    for change in mine:
        if is_test(change.path):
            if change.deleted:
                return big(f"Big: the test {change.path} is deleted.")
            continue
        if not in_plan(change.path):
            return big(f"Big: {change.path} is not in the approved plan.")
        if change.deleted:
            return big(f"Big: {change.path} is deleted.")
        if _is_doc(change.path):
            continue
        if change.lines is None:
            return big(f"Big: the changed lines of {change.path} cannot be counted.")
        lines += change.lines
    if lines > max_lines:
        return big(f"Big: {_many(lines, 'changed line')} outside tests and docs, over {max_lines}.")
    return _small(f"Small: {_many(lines, 'changed line')} outside tests and docs, none protected.")
