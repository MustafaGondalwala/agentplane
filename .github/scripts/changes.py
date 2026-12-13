#!/usr/bin/env python3
"""Change notes: check them in a pull request, and build CHANGELOG.md from them at release.

Every pull request adds ``changes/<name>.md`` instead of editing CHANGELOG.md, so two pull
requests no longer conflict on the same lines. The first line is ``kind: <kind>``; the rest is
the text of the entry. Standard library only.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path

HEADINGS = {"added": "Added", "changed": "Changed", "fixed": "Fixed", "removed": "Removed"}
KINDS = (*HEADINGS, "none")
NOTES_DIR = "changes"
CHANGELOG = "CHANGELOG.md"
_UNRELEASED = re.compile(r"^## .*\bUnreleased\b")
_HOW = (
    f"Add {NOTES_DIR}/<name>.md: the first line is 'kind: <{'|'.join(KINDS)}>', then one or "
    "more sentences. With 'kind: none', say why no entry is needed."
)


class NoteError(Exception):
    """A change note or the changelog is not usable; the message says what to do."""


def note_paths(root: Path) -> list[Path]:
    """Every change note in the repository, in file name order."""
    return sorted(p for p in (root / NOTES_DIR).glob("*.md") if p.name != "README.md")


def parse_note(path: Path) -> tuple[str, str]:
    """Return ``(kind, text)`` of one note, with the text joined into one line."""
    name = f"{NOTES_DIR}/{path.name}"
    # A link could copy a file from outside the repository into the changelog.
    if path.is_symlink() or path.parent.is_symlink() or not path.is_file():
        raise NoteError(f"{name}: a note must be a regular file, not a link")
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except (OSError, UnicodeDecodeError) as exc:
        raise NoteError(f"{name}: cannot be read as UTF-8 text ({exc})") from exc
    first = lines[0].strip() if lines else ""
    key, sep, value = first.partition(":")
    kind = value.strip().lower()
    if not sep or key.strip().lower() != "kind" or kind not in KINDS:
        raise NoteError(f"{name}: the first line must be 'kind: <{'|'.join(KINDS)}>'")
    text = " ".join(line.strip() for line in lines[1:] if line.strip())
    text = text.removeprefix("- ")
    if not text:
        what = "say why no entry is needed" if kind == "none" else "write the entry text"
        raise NoteError(f"{name}: {what} under the first line")
    return kind, text


def _git_diff(root: Path, base: str) -> list[tuple[str, str]]:
    command = ["git", "diff", "--name-status", "--no-renames", "-z", f"{base}...HEAD", "--"]
    done = subprocess.run(  # noqa: S603 - argument list, no shell
        command,
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    if done.returncode != 0:
        raise NoteError(f"cannot compare with {base}: {done.stderr.strip()}")
    fields = done.stdout.split("\0")[:-1]
    return list(zip(fields[::2], fields[1::2], strict=True))


def _is_note(path: str) -> bool:
    parts = path.split("/")
    return (
        len(parts) == 2
        and parts[0] == NOTES_DIR
        and parts[1].endswith(".md")
        and parts[1] != "README.md"
    )


def check(root: Path, base: str) -> str:
    """Fail unless the change since ``base`` brings a note and every note is well formed."""
    changed = _git_diff(root, base)
    for path in note_paths(root):
        parse_note(path)
    if any(status != "D" and _is_note(path) for status, path in changed):
        return "change note found"
    removed = any(status == "D" and _is_note(path) for status, path in changed)
    if removed and any(path == CHANGELOG for _, path in changed):
        return "release build: notes moved into CHANGELOG.md"
    hint = (
        " A note counts once it is committed: run git add and commit." if note_paths(root) else ""
    )
    raise NoteError(f"this pull request has no change note. {_HOW}{hint}")


def _insert(lines: list[str], heading: str, entries: list[str]) -> list[str]:
    """Put ``entries`` at the top of ``### heading`` in the Unreleased section."""
    start = next((i for i, line in enumerate(lines) if _UNRELEASED.match(line)), None)
    if start is None:
        raise NoteError(f"{CHANGELOG} has no '## ... Unreleased' heading")
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
    title = f"### {heading}"
    for i in range(start + 1, end):
        if lines[i].rstrip() == title:
            return [*lines[: i + 1], *entries, *lines[i + 1 :]]
    head = lines[:end]
    while head and not head[-1].strip():
        head.pop()
    tail = ["", *lines[end:]] if end < len(lines) else []
    return [*head, "", title, *entries, *tail]


def _write_and_remove(changelog: Path, text: str, notes: list[Path]) -> None:
    """Replace the changelog and delete the notes, or leave both as they were.

    The notes go first and the changelog is swapped in last, so a failure can never leave an
    entry in the changelog next to its note, which a second build would add again.
    """
    removed: list[tuple[Path, bytes]] = []
    draft: Path | None = None
    try:
        handle, name = tempfile.mkstemp(dir=changelog.parent, prefix=".changelog-")
        draft = Path(name)
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            out.write(text)
        shutil.copymode(changelog, draft)
        for path in notes:
            content = path.read_bytes()
            path.unlink()
            removed.append((path, content))
        draft.replace(changelog)
    except OSError as exc:
        for path, content in removed:
            path.write_bytes(content)
        if draft is not None:
            draft.unlink(missing_ok=True)
        raise NoteError(f"nothing was built: {exc}") from exc


def build(root: Path) -> str:
    """Move every note into CHANGELOG.md. Nothing changes when any note is bad."""
    paths = note_paths(root)
    notes = [parse_note(path) for path in paths]
    if not paths:
        return "no change notes to build"
    changelog = root / CHANGELOG
    lines = changelog.read_text(encoding="utf-8").splitlines()
    for kind, heading in HEADINGS.items():
        entries = [f"- {text}" for note_kind, text in notes if note_kind == kind]
        if entries:
            lines = _insert(lines, heading, entries)
    _write_and_remove(changelog, "\n".join(lines) + "\n", paths)
    return f"built {len(paths)} change note(s) into {CHANGELOG}"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check or build change notes.")
    parser.add_argument("--root", type=Path, default=Path("."))
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check").add_argument("--base", required=True)
    commands.add_parser("build")
    args = parser.parse_args(argv)
    try:
        message = check(args.root, args.base) if args.command == "check" else build(args.root)
    except NoteError as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 1
    sys.stdout.write(f"{message}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
