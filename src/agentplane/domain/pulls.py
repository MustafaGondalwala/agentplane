"""Pull request records on a task and the Gate 2 rule over them (M13). Pure, no I/O."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

__all__ = [
    "CI_STATUSES",
    "PR_STATES",
    "QA_VERDICTS",
    "ci_is_required",
    "gate2_blockers",
    "head_moved",
    "is_stale",
    "resolve_head_sha",
    "web_address",
]

PR_STATES: tuple[str, ...] = ("draft", "ready", "merged", "closed")
CI_STATUSES: tuple[str, ...] = ("pending", "pass", "fail")
QA_VERDICTS: tuple[str, ...] = ("PASS", "FAIL")
_CI_DISABLED: frozenset[str] = frozenset({"false", "off", "no", "0"})
# The three ways a repository on github.com is written as a remote. A name or password
# before the host is matched so that it is left out.
_GITHUB = re.compile(
    r"(?:https://(?:[^/@\s]*@)?github\.com/"
    r"|ssh://(?:[^/@\s]*@)?github\.com(?::\d+)?/"
    r"|(?:[^/@\s:]+@)?github\.com:)"
    r"(?P<owner>[A-Za-z0-9-]+)/(?P<name>[A-Za-z0-9._-]+?)(?:\.git)?/?"
)


def ci_is_required(value: str | None) -> bool:
    """Return False only when the project explicitly disables CI (e.g. ``false``)."""
    return (value or "").strip().lower() not in _CI_DISABLED


def resolve_head_sha(given: str | None, expected: str | None) -> str | None:
    """Return ``expected`` when ``given`` is an exact match or >=7-char prefix, else None."""
    g = (given or "").strip()
    e = (expected or "").strip()
    if not g or not e:
        return None
    if g == e or (len(g) >= 7 and e.startswith(g)):
        return e
    return None


def web_address(remote: str, number: int) -> str | None:
    """Return the web page of pull request ``number``, or None when ``remote`` is not GitHub."""
    found = _GITHUB.fullmatch(remote.strip())
    if found is None or found["name"] in (".", ".."):
        return None
    return f"https://github.com/{found['owner']}/{found['name']}/pull/{int(number)}"


def is_stale(record: Mapping[str, Any]) -> bool:
    """Return True when the head moved after the QA verdict was given."""
    return bool(record.get("qa_verdict")) and record.get("qa_head_sha") != record.get("head_sha")


def head_moved(records: Sequence[Mapping[str, Any]], shown: str) -> bool:
    """Return True when the head an approver was shown is no longer the one to approve.

    Every open pull request must still be on ``shown``. With none open (it was
    merged or closed meanwhile), some pull request that is not closed must be on it.
    """
    heads = [record["head_sha"] for record in records if record["state"] in ("draft", "ready")]
    if heads:
        return any(head != shown for head in heads)
    return all(record["head_sha"] != shown for record in records if record["state"] != "closed")


def gate2_blockers(records: Sequence[Mapping[str, Any]], *, ci_required: bool = True) -> list[str]:
    """Return why Gate 2 cannot be approved; empty means nothing stands in the way.

    A task with no linked pull request is not blocked. Closed pull requests do not
    count, but when pull requests are linked at least one must be open or merged.
    Each of those needs a QA PASS on its current head, must not be a draft and
    must have passing CI (pending or unknown CI also blocks unless ``ci_required``
    is False; failing CI always blocks).
    """
    if not records:
        return []
    counted = [record for record in records if record["state"] != "closed"]
    if not counted:
        return ["every linked pull request is closed"]
    blockers: list[str] = []
    for record in counted:
        name = f"#{record['number']}"
        if record["state"] == "draft":
            blockers.append(f"{name} is a draft")
        if record["ci_status"] == "fail":
            blockers.append(f"{name} has failing CI")
        elif ci_required and record["ci_status"] != "pass":
            label = "pending" if record["ci_status"] == "pending" else "unknown"
            blockers.append(f"{name} has {label} CI")
        if not record.get("qa_verdict"):
            blockers.append(f"{name} has no QA verdict")
        elif is_stale(record):
            blockers.append(f"{name} has a stale QA verdict")
        elif record["qa_verdict"] != "PASS":
            blockers.append(f"{name} failed QA")
    return blockers
