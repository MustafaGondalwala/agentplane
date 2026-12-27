"""``agentplane handover``: the records of one task as short text for the next agent."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

__all__ = ["LIMIT", "render", "render_git"]

LIMIT = 4000
_NEXT = {
    "intake": "the master assigns it",
    "assigned": "the assignee sends a plan",
    "planning": "the assignee sends a plan",
    "plan_review": "the human decides Gate 1; write no code",
    "in_progress": "do the approved steps, then task submit-work",
    "in_review": "the reviewer and QA record their verdicts",
    "final_gate": "the human decides Gate 2",
    "blocked": "the block is cleared first; write no code",
    "done": "nothing, the task is done",
    "cancelled": "nothing, the task is cancelled",
}


def _quoted(value: object, limit: int = 160) -> str:
    """Typed text on one line, in quotes, so no part of it reads as an instruction."""
    text = "".join(c for c in str(value or "") if c.isprintable() or c.isspace())
    text = " ".join(text.split()).replace('"', "'").replace("`", "").replace("next:", "next -")
    if len(text) > limit:
        text = text[: limit - 3] + "..."
    return f'"{text}"'


def _known(value: object) -> str:
    return "unknown" if value is None or value == "" else _quoted(value, 200)


def _some(lines: Sequence[str], most: int) -> list[str]:
    if len(lines) <= most:
        return list(lines)
    return [*lines[:most], f"  and {len(lines) - most} more (--json shows all)"]


def _head(data: Mapping[str, Any]) -> list[str]:
    task, who = data["task"], data["assignee"]
    if not who["id"]:
        owner = "nobody"
    elif not who["registered"]:
        owner = f"{_quoted(who['id'])} (not registered)"
    else:
        seen = _known(who["last_seen"])
        owner = f"{_quoted(who['id'])} (status {_known(who['status'])}, last seen {seen})"
    return [
        f"Handover of {task['task_id']}: {_quoted(task['title'])}",
        f"State: {task['state']}. Assignee: {owner}",
        f"Next: {_NEXT.get(task['state'], 'unknown')}",
    ]


def _verdicts(data: Mapping[str, Any]) -> list[str]:
    out = ["Gates and verdicts:"]
    for gate in data["gates"]:
        number = 1 if gate["gate_type"] == "plan_approval" else 2
        note = f" {_quoted(gate['decision_note'])}" if gate.get("decision_note") else ""
        out.append(f"  Gate {number}: {gate['status']}{note}")
    for review in data["reviews"]:
        out.append(
            f"  {review['kind']} by {_quoted(review['reviewer'], 40)}: {review['verdict']} "
            f"{_quoted(review['summary'], 300)}"
        )
    if len(out) == 1:
        out.append("  none recorded")
    return out


def _previous_work(data: Mapping[str, Any]) -> list[str]:
    return [line for old in data.get("reassigned_from") or [] for line in _one_owner(old)]


def _one_owner(old: Mapping[str, Any]) -> list[str]:
    out = [
        f"Previous owner work (reassigned from {_quoted(old.get('agent'), 40)}; "
        "folder not moved or deleted):",
        f"  folder: {_known(old.get('folder'))}",
        f"  branch: {_known(old.get('branch'))}",
        f"  last commit: {_known(old.get('last_commit'))}",
    ]
    files = old.get("uncommitted")
    if files is None:
        out.append("  uncommitted files: unknown")
    else:
        names = ", ".join(_quoted(name, 60) for name in files[:5])
        more = f" and {len(files) - 5} more" if len(files) > 5 else ""
        out.append(f"  uncommitted files: {len(files)} {names}{more}".rstrip())
    return out


def _work(data: Mapping[str, Any]) -> list[str]:
    git = data["git"]
    out = ["Work, read from git:"]
    if not git["has_git"]:
        return [*out, "  no git here: branch, commit, folder and files are unknown"]
    out.append(f"  branch of this task: {_known(git['branch'])}")
    out.append(f"  commit handed in: {_known(git['submitted_commit'])}")
    out.append(f"  folder with that branch: {_known(git['folder'])}")
    own, on = git["assignee_folder"], git["assignee_folder_branch"]
    if own and (not git["branch"] or on != git["branch"]):
        note = "not recorded for this task" if not git["branch"] else "not the branch of this task"
        out.append(f"  folder of the assignee: {_quoted(own, 200)} is on {_known(on)} ({note})")
    elif not own:
        out.append("  folder of the assignee: unknown")
    where = "that folder" if git["folder"] else "the folder of the assignee"
    out.append(f"  last commit: {_known(git['last_commit'])}")
    files = git["uncommitted"]
    if files is None:
        out.append("  uncommitted files: unknown")
    else:
        names = ", ".join(_quoted(name, 60) for name in files[:5])
        more = f" and {len(files) - 5} more" if len(files) > 5 else ""
        out.append(f"  uncommitted files in {where}: {len(files)} {names}{more}".rstrip())
    count = git["unpushed"]
    out.append(f"  commits on no remote: {'unknown' if count is None else count}")
    if files or count:
        out.append("  WORK AT RISK: not safe to hand over until it is committed and pushed")
    elif files is None:
        out.append("  work at risk: unknown, do not treat it as safe")
    return out


def _evidence(data: Mapping[str, Any]) -> list[str]:
    lines = str((data.get("submitted") or {}).get("test_summary") or "").splitlines()
    rows = [f"  {i}. {_quoted(line, 200)}" for i, line in enumerate(lines, 1) if line.strip()]
    return ["Evidence handed in, not checked:", *_some(rows, 8)] if rows else []


def _pulls(data: Mapping[str, Any]) -> list[str]:
    rows = [
        f"  #{p['number']} {_quoted(p['title'], 80)} {p.get('state') or 'unknown'}, "
        f"CI {p.get('ci_status') or 'unknown'}, QA {p.get('qa_verdict') or 'none'}"
        for p in data["pulls"]
    ]
    return ["Pull request:", *(_some(rows, 3) or ["  none linked"])]


def _plan(data: Mapping[str, Any]) -> list[str]:
    plan = data["plan"]
    if not plan:
        return ["Plan: none sent"]
    steps = plan.get("steps") or []
    rows = [f"  {i}. {_quoted(step, 140)}" for i, step in enumerate(steps, 1)]
    return [f"Plan ({plan['status']}):", *_some(rows, 8)]


def _threads(data: Mapping[str, Any]) -> list[str]:
    rows = [
        f"  {t['thread_id']} {t['kind']} {_quoted(t['from_agent'], 40)} to "
        f"{_quoted(t['to_agent'], 40)}, {t['status']}: {_quoted(t['subject'], 100)}"
        for t in data["threads"]
    ]
    return ["Open threads that name the task:", *(_some(rows, 5) or ["  none"])]


def _claims(data: Mapping[str, Any]) -> list[str]:
    claims = data["claims"]
    if not claims:
        return []
    out = [
        "Claims of the assignee, not checked (latest checkpoint, may be about other work):",
        f"  at {_known(claims['at'])}: {_quoted(claims['summary'], 200)}",
    ]
    out += [f"  next step: {_quoted(item)}" for item in claims["next"][:3]]
    out += [f"  failed: {_quoted(item)}" for item in claims["failed"][:2]]
    return out


def render(data: Mapping[str, Any]) -> str:
    """At most ``LIMIT`` characters. The description is cut first, then the lists."""
    fixed = [*_head(data), *_verdicts(data)]
    rest = [
        *_previous_work(data),
        *_evidence(data),
        *_work(data),
        *_pulls(data),
        *_plan(data),
        *_threads(data),
        *_claims(data),
    ]
    used = sum(len(line) + 1 for line in fixed)
    kept: list[str] = []
    cut = "(cut to fit; --json shows everything)"
    for line in rest:
        if used + len(line) + 1 > LIMIT - len(cut) - 1:
            kept.append(cut)
            used += len(cut) + 1
            break
        kept.append(line)
        used += len(line) + 1
    room = LIMIT - used - len("Goal: \n")
    goal = [f"Goal: {_quoted(data['task']['description'], room - 2)}"] if room > 40 else []
    return "\n".join([*fixed[:3], *goal, *fixed[3:], *kept])[:LIMIT]


def render_git(folders: Sequence[Mapping[str, Any]]) -> str:
    """One block per work tree for ``agentplane git``."""
    if not folders:
        return "Nothing to show: no git here, or no commit yet."
    out = []
    for facts in folders:
        who = ", ".join(facts["agents"]) or "no agent"
        out.append(f"{_quoted(facts['folder'], 200)} ({who}) on {_known(facts['branch'])}")
        count = facts["unpushed"]
        only_here = "no remote" if count is None else f"{count} (as of the last fetch or push)"
        out.append(
            f"  changed: {len(facts['changed'])}, new: {len(facts['new'])}, "
            f"commits only on this machine: {only_here}"
        )
        if facts["stashed"]:
            names = ", ".join(facts["stashed"][:5])
            out.append(f"  set aside with git stash: {len(facts['stashed'])} ({names})")
        if facts["unknown"]:
            out.append(f"  unknown: {facts['unknown']}")
        out.append(f"  read at {facts['read_at']}")
    return "\n".join(out)
