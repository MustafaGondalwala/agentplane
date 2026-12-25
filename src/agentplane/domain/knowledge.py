"""Knowledge vocabulary, entry and report validators, and contract-path helpers.

Ported constants and path helpers come from the origin plane (provenance in
docs/migration.md). Validators check the ADR-0005 shapes. They do not read
files or store entries. Database reads and the sweep stay in
``services/knowledge.py``.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final, TypeGuard

CHANNEL: Final = "knowledge"
SUMMARY_MAX: Final = 600
KINDS: Final[tuple[str, ...]] = ("gotcha", "invariant", "decision", "contract", "benchmark")
STATUSES: Final[tuple[str, ...]] = ("proposed", "active", "needs_review", "superseded")
VERDICTS: Final[tuple[str, ...]] = ("held", "wrong", "outdated")
MAX_CANDIDATES: Final = 3
MAX_OPEN: Final = 10

__all__ = [
    "CHANNEL",
    "KINDS",
    "MAX_CANDIDATES",
    "MAX_OPEN",
    "STATUSES",
    "SUMMARY_MAX",
    "VERDICTS",
    "EntryValidation",
    "Evidence",
    "IndexedRecord",
    "KnowledgeCandidate",
    "KnowledgeEntry",
    "KnowledgeError",
    "KnowledgeReport",
    "ReportValidation",
    "StatusEvent",
    "StatusEventValidation",
    "UsedEntry",
    "automatic_candidate",
    "closing_report",
    "evidence_line_hash",
    "file_reference",
    "fold_jsonl",
    "match_contract",
    "parse_lesson",
    "parse_line_ref",
    "rel_path",
    "validate_entry",
    "validate_report",
    "validate_status_event",
]

REQUIRE_REPORT_MODES: Final[tuple[str, ...]] = ("on", "warn", "off")
DEFAULT_REQUIRE_REPORT: Final = "on"

_HASH_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_SUBJECT_RE = re.compile(r"^[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)+$")
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_REF_RE = re.compile(r"^(?P<path>.+):(?P<start>\d+)-(?P<end>\d+)$")
_RANGE_RE = re.compile(r":(?P<start>\d+)-(?P<end>\d+)$")
# A plane record id (``tkt_b91e3f608d``) or a bare commit hash cited as evidence.
_RECORD_ID_RE = re.compile(
    r"(?:(?:tkt|cnc|ask|ord|order|task|plan|gate|goal|msg|know)_)?[0-9a-f]{7,40}"
)
_TITLE_MAX: Final = 200
_LESSON_RE = re.compile(r"\s*(?P<title>WHEN .+? DO .+?) (?P<summary>BECAUSE .+?)\s*")
# The words of the printed template, or a part that is nothing but a "<...>".
_UNFILLED_RE = re.compile(r"<(?:what|why)>|(?:WHEN|DO|BECAUSE) <[^<>]*>(?= DO | BECAUSE |$)")
_AT_RE = re.compile(r"(?P<path>.+?):(?P<start>[1-9][0-9]{0,8})(?:-(?P<end>[1-9][0-9]{0,8}))?")


@dataclass(frozen=True, slots=True)
class Evidence:
    """A cited path, optional line range, and the hash of those lines when verified."""

    path: str
    start_line: int | None = None
    end_line: int | None = None
    line_hash: str | None = None

    def as_dict(self) -> dict[str, Any]:
        """JSON shape. Line range and hash are omitted until they are known."""
        body: dict[str, Any] = {"path": self.path}
        if self.start_line is not None and self.end_line is not None:
            body["start_line"] = self.start_line
            body["end_line"] = self.end_line
        if self.line_hash is not None:
            body["line_hash"] = self.line_hash
        return body


@dataclass(frozen=True, slots=True)
class KnowledgeEntry:
    """One knowledge entry. A change appends a new entry; this object is never edited."""

    kind: str
    scopes: tuple[str, ...]
    title: str
    summary: str
    evidence: tuple[Evidence, ...]
    author: str
    status: str
    verified_at: str | None = None
    subject: str | None = None
    id: str | None = None
    supersedes: str | None = None

    def as_dict(self) -> dict[str, Any]:
        """JSON shape. Optional fields are omitted when they are unset."""
        body: dict[str, Any] = {
            "kind": self.kind,
            "scopes": list(self.scopes),
            "title": self.title,
            "summary": self.summary,
            "evidence": [item.as_dict() for item in self.evidence],
            "author": self.author,
            "status": self.status,
        }
        if self.verified_at is not None:
            body["verified_at"] = self.verified_at
        if self.subject is not None:
            body["subject"] = self.subject
        if self.id is not None:
            body["id"] = self.id
        if self.supersedes is not None:
            body["supersedes"] = self.supersedes
        return body


@dataclass(frozen=True, slots=True)
class KnowledgeCandidate:
    """A proposed entry inside a knowledge report. The line hash may still be absent."""

    kind: str
    scopes: tuple[str, ...]
    title: str
    summary: str
    evidence: tuple[Evidence, ...]

    def as_dict(self) -> dict[str, Any]:
        """JSON shape of one candidate."""
        return {
            "kind": self.kind,
            "scopes": list(self.scopes),
            "title": self.title,
            "summary": self.summary,
            "evidence": [item.as_dict() for item in self.evidence],
        }


@dataclass(frozen=True, slots=True)
class UsedEntry:
    """An entry the agent relied on, and whether it held."""

    id: str
    verdict: str

    def as_dict(self) -> dict[str, str]:
        """JSON shape ``{id, verdict}``."""
        return {"id": self.id, "verdict": self.verdict}


@dataclass(frozen=True, slots=True)
class KnowledgeReport:
    """What a chat sends when work closes. At most three candidates."""

    candidates: tuple[KnowledgeCandidate, ...]
    none_reason: str | None
    used: tuple[UsedEntry, ...]
    open: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        """JSON shape from ADR-0005. ``none_reason`` is null when candidates were sent."""
        body: dict[str, Any] = {
            "candidates": [item.as_dict() for item in self.candidates],
            "none_reason": self.none_reason,
            "used": [item.as_dict() for item in self.used],
        }
        if self.open:
            body["open"] = list(self.open)
        return body


@dataclass(frozen=True, slots=True)
class StatusEvent:
    """An appended status line. The entry row itself is not rewritten."""

    id: str
    status: str
    at: str
    by: str
    reason: str
    type: str = "status"

    def as_dict(self) -> dict[str, str]:
        """JSON shape ``{type, id, status, at, by, reason}``."""
        return {
            "type": self.type,
            "id": self.id,
            "status": self.status,
            "at": self.at,
            "by": self.by,
            "reason": self.reason,
        }


@dataclass(frozen=True, slots=True)
class StatusEventValidation:
    """``event`` is set only when ``errors`` is empty."""

    event: StatusEvent | None
    errors: tuple[str, ...]

    @property
    def ok(self) -> bool:
        """True when the status line matches the schema."""
        return not self.errors and self.event is not None


@dataclass(frozen=True, slots=True)
class EntryValidation:
    """``entry`` is set only when ``errors`` is empty."""

    entry: KnowledgeEntry | None
    errors: tuple[str, ...]

    @property
    def ok(self) -> bool:
        """True when the entry matches the schema."""
        return not self.errors and self.entry is not None


@dataclass(frozen=True, slots=True)
class ReportValidation:
    """``report`` is set only when ``errors`` is empty."""

    report: KnowledgeReport | None
    errors: tuple[str, ...]

    @property
    def ok(self) -> bool:
        """True when the report matches the schema."""
        return not self.errors and self.report is not None


def validate_entry(raw: Mapping[str, Any]) -> EntryValidation:
    """Check one knowledge entry. Bad input returns errors and does not raise.

    ``summary`` is at most 600 characters. Evidence is at least one path, or
    ``path:start-end``, plus a sha256 of those lines. ``verified_at`` is
    required when ``status`` is ``active``. ``subject`` is a dotted key and is
    required when ``kind`` is ``contract``. ``supersedes`` is the id of the
    entry this one replaces. This check is for new writes. An import of older
    lines that lack hashes does not pass through here.
    """
    if not isinstance(raw, Mapping):
        return EntryValidation(None, ("entry must be an object",))
    errors: list[str] = []
    kind = _choice(raw.get("kind"), KINDS, "kind", errors)
    scopes = _scopes(raw.get("scopes"), errors)
    title = _line(raw.get("title"), "title", errors)
    summary = _summary(raw.get("summary"), errors)
    evidence = _evidence_list(raw.get("evidence"), errors, require_hash=True, label="evidence")
    author = _line(raw.get("author"), "author", errors)
    status = _choice(raw.get("status"), STATUSES, "status", errors)
    verified_at = _optional_time(raw, "verified_at", errors)
    subject = _optional_subject(raw, errors)
    entry_id = _optional_id(raw, "id", errors)
    supersedes = _optional_id(raw, "supersedes", errors)
    if entry_id is not None and supersedes == entry_id:
        errors.append("supersedes must name a different entry")
    if status == "active" and verified_at is None:
        errors.append("verified_at is required when status is active")
    if kind == "contract" and subject is None:
        errors.append("subject is required when kind is contract")
    if (
        errors
        or kind is None
        or status is None
        or title is None
        or summary is None
        or author is None
    ):
        return EntryValidation(None, tuple(errors))
    return EntryValidation(
        KnowledgeEntry(
            kind=kind,
            scopes=scopes,
            title=title,
            summary=summary,
            evidence=evidence,
            author=author,
            status=status,
            verified_at=verified_at,
            subject=subject,
            id=entry_id,
            supersedes=supersedes,
        ),
        (),
    )


def validate_status_event(raw: Mapping[str, Any]) -> StatusEventValidation:
    """Check one appended status line. Bad input returns errors and does not raise.

    The line is ``{type: status, id, status, at, by, reason}``. It records a
    move to ``needs_review`` or another status without editing the entry row.
    """
    if not isinstance(raw, Mapping):
        return StatusEventValidation(None, ("status event must be an object",))
    errors: list[str] = []
    event_type = raw.get("type", "status")
    if event_type != "status":
        errors.append("type must be status")
    entry_id = raw.get("id")
    if not isinstance(entry_id, str) or _ID_RE.fullmatch(entry_id) is None:
        errors.append("id must be an entry id")
        entry_id = None
    status = _choice(raw.get("status"), STATUSES, "status", errors)
    at = raw.get("at")
    if not isinstance(at, str) or not _is_iso(at.strip()):
        errors.append("at must be an ISO-8601 time")
        at = None
    else:
        at = at.strip()
    by = _line(raw.get("by"), "by", errors)
    reason = _line(raw.get("reason"), "reason", errors)
    if errors or entry_id is None or status is None or at is None or by is None or reason is None:
        return StatusEventValidation(None, tuple(errors))
    return StatusEventValidation(
        StatusEvent(id=entry_id, status=status, at=at, by=by, reason=reason),
        (),
    )


def validate_report(raw: Mapping[str, Any]) -> ReportValidation:
    """Check a knowledge report. Bad input returns errors and does not raise.

    ``open`` is optional: at most ten lines saying what is still to do.

    ``candidates`` holds at most three entries. When it is empty, ``none_reason``
    is a required one-line reason. ``used`` lists entries the agent relied on,
    each ``held``, ``wrong`` or ``outdated``. Candidate evidence may omit the
    line hash; verification fills it later.
    """
    if not isinstance(raw, Mapping):
        return ReportValidation(None, ("report must be an object",))
    errors: list[str] = []
    candidates = _candidates(raw.get("candidates"), errors)
    none_reason = _none_reason(raw, candidates, errors)
    used = _used(raw.get("used", []), errors)
    still_open = _open_items(raw.get("open"), errors)
    if errors:
        return ReportValidation(None, tuple(errors))
    return ReportValidation(
        KnowledgeReport(candidates=candidates, none_reason=none_reason, used=used, open=still_open),
        (),
    )


def closing_report(
    raw: Mapping[str, Any] | None,
    *,
    require: str = DEFAULT_REQUIRE_REPORT,
) -> tuple[KnowledgeReport | None, str | None]:
    """Resolve a closing knowledge report under ``knowledge.require_report``.

    Returns ``(report, warning)``. ``warning`` is set when the mode is ``warn``
    and the report is missing. Raises ``ValueError`` when the mode is ``on`` and
    the report is missing or invalid, or when a present report fails validation
    under any mode other than ``off`` (``off`` ignores a missing report; a
    present report is still validated).
    """
    mode = (require or DEFAULT_REQUIRE_REPORT).strip().lower()
    if mode not in REQUIRE_REPORT_MODES:
        mode = DEFAULT_REQUIRE_REPORT
    if raw is None:
        if mode == "off":
            return None, None
        if mode == "warn":
            return None, (
                "knowledge report missing (knowledge.require_report=warn); "
                "closing work without candidates or a none_reason"
            )
        raise ValueError(
            "knowledge report required (knowledge.require_report=on): "
            "pass knowledge={candidates, none_reason, used}"
        )
    checked = validate_report(raw)
    if not checked.ok or checked.report is None:
        raise ValueError("invalid knowledge report: " + "; ".join(checked.errors))
    return checked.report, None


def file_reference(ref: str) -> str | None:
    """The file named by a ``path[:symbol][:start-end]`` string, or ``None`` for other text."""
    if "://" in ref:
        return None
    path = ref.split(":", 1)[0].split("#", 1)[0]
    if not path or any(char.isspace() for char in path) or _RECORD_ID_RE.fullmatch(path):
        return None
    return path


def parse_lesson(text: str) -> tuple[str, str]:
    """``(title, summary)`` of ``WHEN ... DO ... BECAUSE ...``, else ``KnowledgeError``."""
    found = _LESSON_RE.fullmatch(" ".join(str(text or "").split()))
    if found is None:
        raise KnowledgeError('a lesson reads "WHEN <what> DO <what> BECAUSE <why>"')
    title, summary = found["title"], found["summary"]
    if any("\ud800" <= char <= "\udfff" for char in title + summary):
        # JSON over REST can carry one; it could not be written to the file.
        raise KnowledgeError("the lesson holds characters that are not valid text")
    if _UNFILLED_RE.search(f"{title} {summary}"):
        raise KnowledgeError("the lesson still holds a <...> of the template; write it out")
    if len(title) > _TITLE_MAX:
        raise KnowledgeError(f"WHEN and DO together must be at most {_TITLE_MAX} characters")
    if len(summary) > SUMMARY_MAX:
        raise KnowledgeError(f"BECAUSE must be at most {SUMMARY_MAX} characters")
    return title, summary


def parse_line_ref(ref: str) -> tuple[str, int, int]:
    """``(path, first, last)`` of ``file:line`` or ``file:first-last`` inside the repository."""
    found = _AT_RE.fullmatch(str(ref or "").strip())
    if found is None:
        raise KnowledgeError("--at is file:line or file:first-last")
    path, error = _repo_path(found["path"], "--at")
    if path is None or error:
        raise KnowledgeError(error or "--at names no file")
    start = int(found["start"])
    end = int(found["end"] or start)
    if end < start:
        raise KnowledgeError("--at ends before it starts")
    return path, start, end


def automatic_candidate(
    *, kind_hint: str, title: str, summary: str, evidence: Sequence[object]
) -> dict[str, Any] | None:
    """A candidate line for an event the plane recorded, or ``None`` with nothing to say.

    Evidence keeps only references to repository files; record ids belong in the
    caller's ``ref_id``. The caller adds scopes, author and source.
    """
    heading = " ".join(str(title or "").split())[:_TITLE_MAX]
    text = str(summary or "").strip()[:SUMMARY_MAX].rstrip()
    if not heading or not text:
        return None
    cited: dict[Evidence, None] = {}
    for item in evidence:
        if not isinstance(item, str):
            continue
        ref = item.strip()
        named = file_reference(ref)
        path, error = _repo_path(named, "evidence") if named else (None, None)
        if path is None or error:
            continue
        lines = _RANGE_RE.search(ref)
        start, end = (int(lines["start"]), int(lines["end"])) if lines else (None, None)
        if start is None or end is None or not 1 <= start <= end:
            start = end = None
        cited[Evidence(path=path, start_line=start, end_line=end)] = None
    return {
        "kind": kind_hint if kind_hint in KINDS else "gotcha",
        "title": heading,
        "summary": text,
        "evidence": [item.as_dict() for item in cited],
    }


def rel_path(path: str, roots: Sequence[str] | None = None) -> str:
    """Strip the first matching root prefix (or a leading ``./``) from ``path``."""
    text = str(path or "").strip()
    for root in roots or []:
        prefix = str(root).rstrip("/") + "/"
        if text.startswith(prefix):
            return text[len(prefix) :]
    return text[2:] if text.startswith("./") else text


def match_contract(files: Sequence[str], patterns: Sequence[str]) -> list[str]:
    """Return the files that match any contract glob, in input order, without duplicates."""
    out: list[str] = []
    for file_name in files:
        if any(fnmatch.fnmatch(file_name, pat) for pat in patterns) and file_name not in out:
            out.append(file_name)
    return out


def _choice(value: object, allowed: tuple[str, ...], field: str, errors: list[str]) -> str | None:
    if not isinstance(value, str) or value not in allowed:
        errors.append(f"{field} must be one of {', '.join(allowed)}")
        return None
    return value


_PLACEHOLDER_RE: Final = re.compile(r"<[^<>\n]+>")


def _is_placeholder(text: str) -> bool:
    """True when the whole text is an angle-bracket placeholder such as <reason>."""
    return _PLACEHOLDER_RE.fullmatch(text.strip()) is not None


def _line(value: object, field: str, errors: list[str]) -> str | None:
    if not isinstance(value, str) or not value.strip() or "\n" in value:
        errors.append(f"{field} must be a non-empty single line")
        return None
    return value.strip()


def _summary(value: object, errors: list[str]) -> str | None:
    if not isinstance(value, str) or not value.strip():
        errors.append("summary must be a non-empty string")
        return None
    text = value.strip()
    if len(text) > SUMMARY_MAX:
        errors.append(f"summary must be at most {SUMMARY_MAX} characters")
        return None
    return text


def _scopes(value: object, errors: list[str]) -> tuple[str, ...]:
    if (
        not isinstance(value, list)
        or not value
        or not all(isinstance(item, str) and item.strip() for item in value)
    ):
        errors.append("scopes must be a non-empty array of strings")
        return ()
    return tuple(item.strip() for item in value)


def _evidence_list(
    value: object,
    errors: list[str],
    *,
    require_hash: bool,
    label: str,
) -> tuple[Evidence, ...]:
    if not isinstance(value, list) or not value:
        errors.append(f"{label} must be a non-empty array")
        return ()
    found: list[Evidence] = []
    for index, item in enumerate(value, start=1):
        parsed, item_errors = _evidence_item(
            item, require_hash=require_hash, label=f"{label}[{index}]"
        )
        errors.extend(item_errors)
        if parsed is not None:
            found.append(parsed)
    return tuple(found)


def _evidence_item(
    item: object, *, require_hash: bool, label: str
) -> tuple[Evidence | None, list[str]]:
    if isinstance(item, str):
        return _evidence_from_ref(item, None, require_hash=require_hash, label=label)
    if not isinstance(item, Mapping):
        return None, [f"{label} must be a path string or an object"]
    ref = item.get("ref")
    path = item.get("path")
    if ref is not None and path is not None:
        return None, [f"{label} must use path or ref, not both"]
    line_hash = _hash(item.get("line_hash"))
    errors: list[str] = []
    if line_hash is None and (
        require_hash or ("line_hash" in item and item.get("line_hash") is not None)
    ):
        errors.append(f"{label}.line_hash must be a sha256 hex digest")
    if isinstance(ref, str):
        parsed, ref_errors = _evidence_from_ref(ref, line_hash, require_hash=False, label=label)
        return parsed, [*errors, *ref_errors]
    if not isinstance(path, str):
        errors.append(f"{label}.path must be a string")
        return None, errors
    start, end, line_errors = _line_range(item, label)
    errors.extend(line_errors)
    norm, path_error = _repo_path(path, f"{label}.path")
    if path_error:
        errors.append(path_error)
    if errors or norm is None or (line_hash is None and require_hash):
        return None, errors
    return Evidence(path=norm, start_line=start, end_line=end, line_hash=line_hash), errors


def _evidence_from_ref(
    ref: str,
    line_hash: str | None,
    *,
    require_hash: bool,
    label: str,
) -> tuple[Evidence | None, list[str]]:
    errors: list[str] = []
    if require_hash and line_hash is None:
        errors.append(f"{label}.line_hash must be a sha256 hex digest")
    match = _REF_RE.fullmatch(ref.strip())
    if match:
        path = match.group("path")
        start = int(match.group("start"))
        end = int(match.group("end"))
        if start < 1 or end < start:
            errors.append(f"{label} line range must satisfy 1 <= start <= end")
    else:
        path = ref.strip()
        start = None
        end = None
    norm, path_error = _repo_path(path, label)
    if path_error:
        errors.append(path_error)
    if errors or norm is None:
        return None, errors
    return Evidence(path=norm, start_line=start, end_line=end, line_hash=line_hash), []


def _line_range(item: Mapping[str, Any], label: str) -> tuple[int | None, int | None, list[str]]:
    start = item.get("start_line")
    end = item.get("end_line")
    if start is None and end is None:
        return None, None, []
    message = f"{label} line range must satisfy 1 <= start_line <= end_line"
    if _is_int(start) and _is_int(end) and 1 <= start <= end:
        return start, end, []
    return None, None, [message]


def _hash(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, str) and _HASH_RE.fullmatch(value):
        return value.lower()
    return None


def _optional_time(raw: Mapping[str, Any], field: str, errors: list[str]) -> str | None:
    if field not in raw or raw[field] is None:
        return None
    value = raw[field]
    if not isinstance(value, str) or not _is_iso(value.strip()):
        errors.append(f"{field} must be an ISO-8601 time")
        return None
    return value.strip()


def _optional_subject(raw: Mapping[str, Any], errors: list[str]) -> str | None:
    if "subject" not in raw or raw["subject"] is None:
        return None
    value = raw["subject"]
    if not isinstance(value, str) or _SUBJECT_RE.fullmatch(value) is None:
        errors.append("subject must be a dotted key")
        return None
    return value


def _optional_id(raw: Mapping[str, Any], field: str, errors: list[str]) -> str | None:
    if field not in raw or raw[field] is None:
        return None
    value = raw[field]
    if not isinstance(value, str) or _ID_RE.fullmatch(value) is None:
        errors.append(f"{field} must be a token of letters, digits, '.', '_' or '-'")
        return None
    return value


def _is_iso(value: str) -> bool:
    text = value[:-1] + "+00:00" if value.endswith(("Z", "z")) else value
    try:
        datetime.fromisoformat(text)
    except ValueError:
        return False
    return True


def _candidates(value: object, errors: list[str]) -> tuple[KnowledgeCandidate, ...]:
    if not isinstance(value, list):
        errors.append("candidates must be an array")
        return ()
    if len(value) > MAX_CANDIDATES:
        errors.append(f"candidates must hold at most {MAX_CANDIDATES} entries")
    found: list[KnowledgeCandidate] = []
    for index, item in enumerate(value, start=1):
        if not isinstance(item, Mapping):
            errors.append(f"candidates[{index}] must be an object")
            continue
        item_errors: list[str] = []
        kind = _choice(item.get("kind"), KINDS, f"candidates[{index}].kind", item_errors)
        scopes = _scopes(item.get("scopes"), item_errors)
        if item_errors and item_errors[-1] == "scopes must be a non-empty array of strings":
            item_errors[-1] = f"candidates[{index}].scopes must be a non-empty array of strings"
        title = _line(item.get("title"), f"candidates[{index}].title", item_errors)
        summary = _summary(item.get("summary"), item_errors)
        if item_errors and "summary" in item_errors[-1]:
            item_errors[-1] = f"candidates[{index}].{item_errors[-1]}"
        for field, text in (("title", title), ("summary", summary)):
            if text is not None and _is_placeholder(text):
                item_errors.append(
                    f"candidates[{index}].{field} is still the placeholder {text}; "
                    f"write the real {field}"
                )
        evidence = _evidence_list(
            item.get("evidence"),
            item_errors,
            require_hash=False,
            label=f"candidates[{index}].evidence",
        )
        errors.extend(item_errors)
        if item_errors or kind is None or title is None or summary is None:
            continue
        found.append(
            KnowledgeCandidate(
                kind=kind, scopes=scopes, title=title, summary=summary, evidence=evidence
            )
        )
    return tuple(found)


def _none_reason(
    raw: Mapping[str, Any],
    candidates: tuple[KnowledgeCandidate, ...],
    errors: list[str],
) -> str | None:
    present = "none_reason" in raw and raw["none_reason"] is not None
    if candidates:
        if present:
            errors.append("none_reason must be null when candidates is not empty")
        return None
    if not present:
        errors.append("none_reason is required when candidates is empty")
        return None
    reason = raw["none_reason"]
    if not isinstance(reason, str) or not reason.strip() or "\n" in reason:
        errors.append("none_reason must be a non-empty single line")
        return None
    text = reason.strip()
    if _is_placeholder(text):
        errors.append(
            f"none_reason is still the placeholder {text}; say in one line why there is no lesson"
        )
        return None
    if len(text) > SUMMARY_MAX:
        errors.append(f"none_reason must be at most {SUMMARY_MAX} characters")
        return None
    return text


def _open_items(value: object, errors: list[str]) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or len(value) > MAX_OPEN:
        errors.append(f"open must be an array of at most {MAX_OPEN} lines")
        return ()
    found: list[str] = []
    for index, item in enumerate(value, start=1):
        line = _line(item, f"open[{index}]", errors)
        if line is None:
            continue
        if any("\ud800" <= char <= "\udfff" for char in line):
            errors.append(f"open[{index}] holds characters that are not valid text")
        elif _is_placeholder(line):
            errors.append(f"open[{index}] is still the placeholder {line}")
        elif len(line) > SUMMARY_MAX:
            errors.append(f"open[{index}] must be at most {SUMMARY_MAX} characters")
        else:
            found.append(line)
    return tuple(found)


def _used(value: object, errors: list[str]) -> tuple[UsedEntry, ...]:
    if not isinstance(value, list):
        errors.append("used must be an array")
        return ()
    found: list[UsedEntry] = []
    seen: set[str] = set()
    for index, item in enumerate(value, start=1):
        if not isinstance(item, Mapping):
            errors.append(f"used[{index}] must be an object")
            continue
        entry_id = item.get("id")
        verdict = item.get("verdict")
        if not isinstance(entry_id, str) or _ID_RE.fullmatch(entry_id) is None:
            errors.append(f"used[{index}].id must be an entry id")
            continue
        if entry_id in seen:
            errors.append(f"used[{index}].id repeats {entry_id}")
        seen.add(entry_id)
        if not isinstance(verdict, str) or verdict not in VERDICTS:
            errors.append(f"used[{index}].verdict must be one of {', '.join(VERDICTS)}")
            continue
        found.append(UsedEntry(id=entry_id, verdict=verdict))
    return tuple(found)


def _repo_path(path: str, label: str) -> tuple[str | None, str | None]:
    text = path.strip().replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    if (
        not text
        or text.startswith("/")
        or text == ".."
        or text.startswith("../")
        or "/../" in text
        or text.endswith("/")
        or any(char in text for char in "*?[")
    ):
        return None, f"{label} must be a relative file path"
    return text, None


def _is_int(value: object) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool)


class KnowledgeError(ValueError):
    """A knowledge line or a new write breaks the store rules."""


@dataclass(frozen=True, slots=True)
class IndexedRecord:
    """One entry line after status events. The file line itself is not rewritten."""

    line_no: int
    record_id: str
    status: str
    kind: str | None
    subject: str | None
    scopes: tuple[str, ...]
    payload_sha256: str


def evidence_line_hash(
    text: str, start_line: int | None = None, end_line: int | None = None
) -> str:
    """Return the sha256 of the cited lines, joined by newlines.

    Lines are 1-based and inclusive. Both ends of the range hash the whole text.
    """
    lines = text.splitlines()
    if start_line is None and end_line is None:
        chosen = lines
    else:
        if start_line is None or end_line is None:
            raise KnowledgeError("line range needs both start_line and end_line")
        if start_line < 1 or end_line < start_line or end_line > len(lines):
            raise KnowledgeError("line range is outside the file")
        chosen = lines[start_line - 1 : end_line]
    return hashlib.sha256("\n".join(chosen).encode("utf-8")).hexdigest()


def fold_jsonl(text: str) -> tuple[IndexedRecord, ...]:
    """Fold entry lines and later status events into current index rows.

    A repeated entry id is an error. A status event for an unknown id is an
    error. Entry lines are not passed through :func:`validate_entry`, so an
    imported origin line keeps its own keys and status.
    """
    entries: dict[str, IndexedRecord] = {}
    order: list[str] = []
    events: list[tuple[str, str]] = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        raw = _object(line, line_no)
        if raw.get("type") == "status":
            checked = validate_status_event(raw)
            if not checked.ok or checked.event is None:
                detail = "; ".join(checked.errors)
                raise KnowledgeError(f"line {line_no}: {detail}")
            events.append((checked.event.id, checked.event.status))
            continue
        record_id = _record_id(raw, line_no)
        if record_id in entries:
            raise KnowledgeError(f"id {record_id} is repeated")
        entries[record_id] = IndexedRecord(
            line_no=line_no,
            record_id=record_id,
            status=_text(raw.get("status")) or "proposed",
            kind=_text(raw.get("kind")),
            subject=_text(raw.get("subject")),
            scopes=_scope_list(raw),
            payload_sha256=hashlib.sha256(line.strip().encode("utf-8")).hexdigest(),
        )
        order.append(record_id)
    for record_id, status in events:
        current = entries.get(record_id)
        if current is None:
            raise KnowledgeError(f"status event names unknown id {record_id}")
        entries[record_id] = IndexedRecord(
            line_no=current.line_no,
            record_id=current.record_id,
            status=status,
            kind=current.kind,
            subject=current.subject,
            scopes=current.scopes,
            payload_sha256=current.payload_sha256,
        )
    return tuple(entries[record_id] for record_id in order)


def _object(line: str, line_no: int) -> dict[str, Any]:
    try:
        parsed: Any = json.loads(line)
    except json.JSONDecodeError as exc:
        raise KnowledgeError(f"line {line_no} is not JSON") from exc
    if not isinstance(parsed, dict):
        raise KnowledgeError(f"line {line_no} must be an object")
    return {str(key): value for key, value in parsed.items()}


def _record_id(raw: Mapping[str, Any], line_no: int) -> str:
    value = raw.get("id")
    if isinstance(value, str) and value.strip():
        return value.strip()
    return f"line-{line_no}"


def _text(value: object) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _scope_list(raw: Mapping[str, Any]) -> tuple[str, ...]:
    value = raw.get("scopes", raw.get("scope"))
    if not isinstance(value, list):
        return ()
    return tuple(item.strip() for item in value if isinstance(item, str) and item.strip())
