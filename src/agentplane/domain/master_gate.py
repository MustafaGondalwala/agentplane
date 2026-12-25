"""When the master may approve a gate. Pure rules over facts the caller measured.

Every rule that fails, and every fact that could not be measured, gives one sentence.
The master approves only when there is none; otherwise the gate stays with the human.
Nothing here does I/O.
"""

from __future__ import annotations

import fnmatch
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from agentplane.domain.pulls import resolve_head_sha

__all__ = ["ALLOWING", "PLAN_CHECKS", "Facts", "Verdict", "refusals", "shared_files"]

PLAN_CHECKS: Final = 13
ALLOWING: Final = ("approve", "approve_and_merge")


@dataclass(frozen=True)
class Verdict:
    """The last verdict of one kind since the work was handed in."""

    by: str
    passed: bool
    head: str


@dataclass(frozen=True)
class Facts:
    """What was read about one pending gate. ``None`` means it could not be measured."""

    gate_type: str
    approver: str
    approver_is_master: bool
    permission: str | None
    assignee: str | None
    plan_authors: Sequence[str]
    size: Mapping[str, str] | None
    # Gate 1
    plan_checks: tuple[int, int] | None = None
    shared: Sequence[str] | None = None
    # Gate 2
    plan_waiting: bool = False
    review: Verdict | None = None
    test: Verdict | None = None
    pulls: Sequence[Mapping[str, object]] | None = None
    ci_required: bool = True
    remote_head: str | None = None
    ask_remote: bool = True


def _overlap(a: str, b: str) -> bool:
    one, two = a.strip().removeprefix("./").rstrip("/"), b.strip().removeprefix("./").rstrip("/")
    if not one or not two:
        return False
    return (
        one == two
        or one.startswith(f"{two}/")
        or two.startswith(f"{one}/")
        or fnmatch.fnmatch(one, two)
        or fnmatch.fnmatch(two, one)
    )


def shared_files(files: Sequence[str], others: Sequence[Mapping[str, object]]) -> list[str]:
    """One sentence for each other open plan that names a file of ``files``."""
    found = []
    for plan in others:
        theirs = [str(path) for path in plan.get("files") or []]  # type: ignore[attr-defined]
        both = [path for path in files if any(_overlap(path, other) for other in theirs)]
        if both:
            found.append(f"{both[0]} is also in the open plan of {plan.get('task_id')}")
    return found


def refusals(facts: Facts) -> list[str]:
    """Why the master may not approve, each in one sentence. Empty means it may."""
    found: list[str] = []
    if facts.permission not in ALLOWING:
        found.append("The master may not approve in this project: the permission is off.")
    if not facts.approver_is_master:
        found.append(f"{facts.approver or 'Nobody'} is not the master.")
    if not facts.assignee:
        found.append("Nobody is named as the worker of this task.")
    if facts.approver in (facts.assignee, *facts.plan_authors):
        found.append("This is the master's own work.")
    if facts.size is None:
        found.append("The size of the work could not be measured.")
    elif facts.size.get("size") != "small":
        found.append(facts.size.get("reason") or "Big: the reason is not known.")
    if facts.gate_type == "plan_approval":
        found.extend(_plan(facts))
    elif facts.gate_type == "final_go_ahead":
        found.extend(_result(facts))
    else:
        found.append(f"The master does not decide a gate of type {facts.gate_type}.")
    return found


def _plan(facts: Facts) -> list[str]:
    found = []
    checks = facts.plan_checks
    if checks is None or checks[1] < PLAN_CHECKS or checks[0] != checks[1]:
        passed, total = checks or (0, 0)
        found.append(f"The plan check did not pass in full ({passed} of {total or PLAN_CHECKS}).")
    if facts.shared is None:
        found.append("Other open plans could not be read.")
    else:
        found.extend(f"Plans overlap: {sentence}." for sentence in facts.shared)
    return found


def _result(facts: Facts) -> list[str]:
    found = []
    if facts.plan_waiting:
        found.append("A changed plan still waits at Gate 1.")
    if not facts.ci_required:
        found.append("CI is switched off in this project.")
    for name, verdict in (("code review", facts.review), ("test", facts.test)):
        if verdict is None or not verdict.passed:
            found.append(f"No {name} has passed since the work was handed in.")
        elif verdict.by == facts.assignee:
            found.append(f"The {name} is by the worker of this task.")
    if facts.review and facts.test and facts.review.by == facts.test.by:
        found.append("The code review and the test are by the same agent.")
    if facts.test and facts.test.by == facts.approver:
        found.append("The test is by the master.")
    found.extend(_pull(facts))
    return found


def _pull(facts: Facts) -> list[str]:
    if facts.pulls is None:
        return ["The pull request records could not be read."]
    open_ones = [record for record in facts.pulls if record.get("state") != "closed"]
    if len(open_ones) != 1:
        return [f"The task needs exactly one open pull request, not {len(open_ones)}."]
    record = open_ones[0]
    name = f"Pull request #{record.get('number')}"
    head = str(record.get("head_sha") or "")
    if not head:
        return [f"{name} has no head commit recorded."]
    found = []
    if record.get("state") != "ready":
        found.append(f"{name} is not marked ready.")
    if record.get("ci_status") != "pass":
        found.append(f"{name} has no passing CI on its head.")
    elif record.get("linked_by") in (facts.assignee, facts.approver):
        found.append(f"The CI pass of {name} was recorded by the worker or the master.")
    if record.get("qa_verdict") != "PASS" or record.get("qa_head_sha") != head:
        found.append(f"{name} has no test pass on its current head.")
    for label, verdict in (("code review", facts.review), ("test", facts.test)):
        if verdict is not None and verdict.passed and not resolve_head_sha(verdict.head, head):
            found.append(f"The {label} does not name the current head of {name}.")
    if facts.ask_remote and facts.remote_head != head:
        found.append(f"{name} could not be confirmed on the remote as the commit that was tested.")
    return found
