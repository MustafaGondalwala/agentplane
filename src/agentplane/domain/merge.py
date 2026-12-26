"""When a finished pull request may be merged. Pure rules over measured facts.

Every rule that fails, and every fact that could not be measured, gives one sentence.
The merge runs only when there is none.
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = ["Facts", "refusals"]


@dataclass(frozen=True)
class Facts:
    """What was read about one merge. ``None`` means it could not be measured."""

    caller: str | None
    caller_is_human: bool | None
    caller_is_master: bool | None
    permission: str | None
    has_git: bool | None
    has_pull: bool | None
    pull_number: int | None = None
    pull_state: str | None = None
    pull_head: str | None = None
    targets_main: bool | None = None
    approved_head: str | None = None
    remote_head: str | None = None
    qa_verdict: str | None = None
    qa_head_sha: str | None = None
    qa_by: str | None = None
    ci_status: str | None = None
    ci_required: bool | None = None
    tasks_done: bool | None = None
    merge_check: str | None = None
    lock_held: bool | None = None
    open_pull_count: int | None = None
    already_merged: bool | None = None
    master_own_work: bool | None = None
    work_size: str | None = None
    work_size_reason: str | None = None


def refusals(facts: Facts) -> list[str]:
    """Why this merge may not run, each in one sentence. Empty means it may."""
    found: list[str] = []
    found.extend(_caller(facts))
    found.extend(_place(facts))
    if facts.already_merged:
        return found
    found.extend(_pull(facts))
    found.extend(_ready(facts))
    if facts.merge_check is None:
        found.append("The merge check command could not be read.")
    elif not facts.merge_check.strip():
        found.append("Set merge.check before merging: the setting is empty.")
    if facts.lock_held is None:
        found.append("The merge lock could not be read.")
    elif facts.lock_held:
        found.append("Another merge is running in this project.")
    return found


def _caller(facts: Facts) -> list[str]:
    found: list[str] = []
    if facts.caller is None or facts.caller_is_human is None or facts.caller_is_master is None:
        found.append("The caller could not be read.")
        return found
    if not facts.caller_is_human and not facts.caller_is_master:
        found.append(f"{facts.caller} may not merge: only the human or the master may.")
        return found
    if facts.caller_is_master:
        if facts.permission is None:
            found.append("The master permission could not be read.")
        elif facts.permission != "approve_and_merge":
            found.append("The master may not merge: the permission is not approve and merge.")
        if not facts.already_merged:
            if facts.master_own_work:
                found.append(
                    "The master may not merge its own work: the merge stays with the human."
                )
            if facts.work_size is None:
                found.append(
                    "The size of the work could not be measured: the merge stays with the human."
                )
            elif facts.work_size != "small":
                found.append(
                    facts.work_size_reason
                    or "The master may not merge big work: the merge stays with the human."
                )
    return found


def _place(facts: Facts) -> list[str]:
    found: list[str] = []
    if facts.has_git is None:
        found.append("Whether this project has git could not be read.")
    elif not facts.has_git:
        found.append("This project has no git: the merge stays with the human.")
    if facts.has_pull is None:
        found.append("The pull request records could not be read.")
    elif facts.already_merged:
        found.append("This pull request is merged already.")
    elif facts.open_pull_count is not None and facts.open_pull_count > 1:
        found.append(
            f"This task has {facts.open_pull_count} open pull requests: "
            "merge stays with the human until only one is open."
        )
    elif not facts.has_pull:
        found.append("This task has no pull request: the merge stays with the human.")
    if facts.tasks_done is None:
        found.append("Whether every named task is done could not be read.")
    elif not facts.tasks_done:
        found.append("A task this pull request names is not done after Gate 2.")
    return found


def _pull_name(facts: Facts, *, start: bool) -> str:
    if not facts.pull_number:
        return "The pull request" if start else "the pull request"
    label = f"pull request #{facts.pull_number}"
    return f"Pull request #{facts.pull_number}" if start else label


def _pull(facts: Facts) -> list[str]:
    if facts.has_pull is False:
        return []
    found: list[str] = []
    name = _pull_name(facts, start=False)
    start = _pull_name(facts, start=True)
    if facts.already_merged or (facts.open_pull_count or 0) > 1:
        return []
    if facts.pull_state is None:
        found.append(f"{start} has no stored state.")
    elif facts.pull_state == "draft":
        found.append(f"{start} is still a draft.")
    elif facts.pull_state != "ready":
        found.append(f"{start} is not marked ready.")
    if facts.targets_main is None:
        found.append(
            f"Whether {name} targets main could not be read. "
            "Merge it on the host if it targets main, then run this command again "
            "so it is recorded."
        )
    elif not facts.targets_main:
        found.append(f"{start} does not target main.")
    if not facts.pull_head:
        found.append(f"{start} has no head commit recorded.")
    if not facts.approved_head:
        found.append(
            "The commit approved at Gate 2 could not be read. "
            "Merge this pull request on the host, then run this command again "
            "so it is recorded."
        )
    elif facts.pull_head and facts.pull_head != facts.approved_head:
        found.append(
            f"The head of {name} is not the commit approved at Gate 2. {_goes_back(facts)}"
        )
    if facts.remote_head is None:
        found.append(f"The remote head of {name} could not be read.")
    elif facts.approved_head and facts.remote_head != facts.approved_head:
        found.append(f"The head of {name} moved. {_goes_back(facts)}")
    return found


def _goes_back(facts: Facts) -> str:
    if facts.caller_is_human or (
        facts.caller_is_master and facts.permission == "approve_and_merge"
    ):
        return "The task goes back to its worker. The worker must fix it."
    return "The merge stays with the human."


def _ready(facts: Facts) -> list[str]:
    if facts.has_pull is False:
        return []
    found: list[str] = []
    if facts.already_merged or (facts.open_pull_count or 0) > 1:
        return []
    start = _pull_name(facts, start=True)
    head = facts.approved_head or facts.pull_head
    if facts.qa_verdict is None or facts.qa_head_sha is None or facts.qa_by is None:
        found.append(f"{start} has no stored test pass.")
    elif facts.qa_verdict != "PASS" or (head and facts.qa_head_sha != head) or not facts.qa_by:
        found.append(f"{start} has no test pass on the approved head.")
    if facts.ci_required is None:
        found.append("Whether CI is required could not be read.")
    elif facts.ci_required:
        if facts.ci_status is None:
            found.append(f"{start} has no stored CI result.")
        elif facts.ci_status != "pass":
            found.append(f"{start} does not have green CI.")
    elif facts.ci_status == "fail":
        found.append(f"{start} has failing CI.")
    return found
