"""Keep file access inside a directory that came with a repository.

A repository can ship any of its names as a symbolic link, so a path is resolved
before it is read or written.
"""

from __future__ import annotations

from pathlib import Path

__all__ = ["OutsideRepositoryError", "is_inside", "require_inside"]


class OutsideRepositoryError(PermissionError):
    """A repository path resolves to somewhere outside its directory."""


def is_inside(root: Path, path: Path) -> bool:
    """True when ``path``, with every link followed, is ``root`` or under it."""
    try:
        return path.resolve().is_relative_to(root.resolve())
    except (OSError, RuntimeError):  # a link loop
        return False


def require_inside(root: Path, path: Path) -> Path:
    """Return ``path``, or raise ``OutsideRepositoryError`` when it leaves ``root``."""
    if not is_inside(root, path):
        raise OutsideRepositoryError(f"{path} is a link that leads outside {root}")
    return path
