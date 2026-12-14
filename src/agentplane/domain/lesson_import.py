"""Turn a lesson written by an earlier tool into the shape of a knowledge entry.

Only the shape changes here. Evidence files are read, and the finished entry is
validated, by ``services/lesson_import.py``.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from typing import Any, Final

__all__ = ["legacy_entry"]

_ONE_LINE_REF: Final = re.compile(r"(?P<path>[^:]+):(?P<line>[0-9]+)")
_RANGE_REF: Final = re.compile(r"(?P<path>.+):(?P<start>[0-9]+)-(?P<end>[0-9]+)")


def legacy_entry(raw: Mapping[str, Any], *, status: str, now: str) -> dict[str, Any]:
    """The entry ``raw`` stands for, with its evidence as ``{path, ...}`` objects.

    ``scope`` becomes ``scopes`` and ``owner`` stands in for a missing author. A
    lesson without an id gets one from its content, so a second import finds it.
    Other keys of the old tool are dropped. Nothing is checked here: a value that
    is wrong stays wrong and the entry validator names it.
    """
    scopes = raw.get("scopes") or raw.get("scope")
    entry: dict[str, Any] = {
        "kind": raw.get("kind"),
        "scopes": [scopes] if isinstance(scopes, str) else scopes,
        "title": raw.get("title"),
        "summary": raw.get("summary"),
        "author": raw.get("author") or raw.get("owner"),
        "status": status,
        "evidence": _evidence(raw.get("evidence")),
        "id": raw.get("id") or _content_id(raw),
    }
    for key in ("subject", "supersedes"):
        if raw.get(key) is not None:
            entry[key] = raw[key]
    verified = raw.get("verified_at") or raw.get("updated_at") or raw.get("at")
    if verified or status == "active":
        entry["verified_at"] = verified or now
    return entry


def _content_id(raw: Mapping[str, Any]) -> str:
    text = "\n".join(str(raw.get(key, "")) for key in ("kind", "title", "summary"))
    # A lone surrogate must reach the check that refuses it, not fail here.
    return "know_" + hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()[:10]


def _evidence(value: object) -> object:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return value
    return [_reference(item) for item in value]


def _reference(item: object) -> object:
    """One reference as ``{path, start_line, end_line, line_hash}``, keys only when known."""
    found: dict[str, Any] = {}
    if isinstance(item, Mapping):
        found = {str(key): value for key, value in item.items()}
        ref = found.pop("ref", None)
        if "path" in found or not isinstance(ref, str):
            return found
        item = ref
    if not isinstance(item, str):
        return item
    text = item.strip()
    if match := _RANGE_REF.fullmatch(text):
        lines = {"start_line": int(match["start"]), "end_line": int(match["end"])}
    elif match := _ONE_LINE_REF.fullmatch(text):
        lines = {"start_line": int(match["line"]), "end_line": int(match["line"])}
    else:
        return {**found, "path": text}
    return {**found, "path": match["path"], **lines}
