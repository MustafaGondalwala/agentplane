"""Rules for a file or link attached to a task: names, types, size and a check for keys."""

from __future__ import annotations

import re
from typing import Final

__all__ = [
    "IMAGE_TYPES",
    "MAX_BYTES",
    "TEXT_TYPES",
    "check_file",
    "check_link",
    "file_kind",
]

MAX_BYTES: Final = 5 * 1024 * 1024
TEXT_TYPES: Final = ("md", "txt", "csv", "json")
IMAGE_TYPES: Final = ("png", "jpg")
_TYPES: Final = (*TEXT_TYPES, *IMAGE_TYPES, "pdf")

# One plain file name: no folder, no leading dot, nothing a URL or a shell would change.
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,120}")

# The common shapes only; this catches a mistake, not someone who wants to hide a key.
_KEYS: Final = (
    ("a private key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("an AWS access key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("a GitHub token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{40,})")),
    ("an API key", re.compile(r"\bsk-(?:[A-Za-z0-9]+-)*[A-Za-z0-9_-]{32,}")),
    ("a Slack token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}")),
)


def file_kind(name: str) -> str:
    """``text``, ``image`` or ``other``, by the name's ending."""
    ending = name.rsplit(".", 1)[-1].lower()
    if ending in TEXT_TYPES:
        return "text"
    return "image" if ending in IMAGE_TYPES else "other"


def _secret(text: str) -> str | None:
    return next((what for what, pattern in _KEYS if pattern.search(text)), None)


def check_file(name: str, data: bytes) -> None:
    """Raise ``ValueError`` when this file may not be attached."""
    if not _NAME.fullmatch(name):
        raise ValueError(
            f"file name not allowed: {name!r}. next: use letters, digits, '.', '_' and '-' only"
        )
    ending = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if ending not in _TYPES:
        raise ValueError(f"file type not allowed: {name!r}. next: use {', '.join(_TYPES)}")
    if len(data) > MAX_BYTES:
        raise ValueError(f"{name} is larger than {MAX_BYTES // (1024 * 1024)} MB")
    if file_kind(name) == "text":
        found = _secret(data.decode("utf-8", errors="replace"))
        if found:
            raise ValueError(f"{name} seems to hold {found}. next: remove it, then attach again")


def check_link(url: str, title: str) -> None:
    """Raise ``ValueError`` when this link may not be attached."""
    if not re.fullmatch(r"https?://[^\s]{1,2000}", url):
        raise ValueError("a link starts with http:// or https:// and holds no space")
    if not title.strip() or len(title) > 200 or not title.isprintable():
        raise ValueError("a link needs a title of one line, at most 200 characters")
    found = _secret(f"{url} {title}")
    if found:
        raise ValueError(f"the link seems to hold {found}")
