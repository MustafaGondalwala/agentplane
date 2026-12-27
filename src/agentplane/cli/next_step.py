"""The ``next:`` lines: the exact command that comes next, and who runs it.

A line is worked out from the current task or thread state, not from the event that
woke a chat, so a late wake never names a step that is already done.
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import shlex
import sqlite3
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

from agentplane.domain.gates import SHARED_FILES
from agentplane.domain.master_gate import ALLOWING as MAY_APPROVE
from agentplane.domain.pulls import (
    IN_MAIN,
    NOT_IN_MAIN,
    UNKNOWN,
    ci_is_required,
    gate2_blockers,
    is_stale,
)
from agentplane.domain.talk import HUMAN
from agentplane.services import talk
from agentplane.services.pulls import Landed, landing_of
from agentplane.services.roles import (
    is_moderator,
    master_address,
    qa_agent,
    registered_master,
)
from agentplane.services.task_next import actor_for
from agentplane.services.workflow import latest_verdicts, pending_reviews
from agentplane.storage.db import database_file, read_connection
from agentplane.storage.repositories import agents as agents_repo
from agentplane.storage.repositories import events
from agentplane.storage.repositories import pulls as pulls_repo
from agentplane.storage.repositories import settings as settings_repo
from agentplane.storage.repositories import talk as talk_repo
from agentplane.storage.repositories import workflow as repo

__all__ = ["for_result", "render"]

log = logging.getLogger(__name__)

Line = tuple[str, str]
"""``(agent who acts, what to do)``."""

_TASK_ID = re.compile(r"task_[0-9a-f]+")
_TASK_VERBS = frozenset(
    {"create", "assign", "submit-plan", "submit-work", "submit-review", "submit-qa"}
)


def _cmd(agent: str, rest: str) -> str:
    return f"`agentplane --as {shlex.quote(agent)} {rest}`"


def _clean(text: object) -> str:
    """Free text made safe to sit inside one printed command."""
    printable = "".join(c for c in str(text or "") if c.isprintable() or c.isspace())
    return _cut(" ".join(printable.split()).replace("`", ""), 200)


def _quoted(text: str) -> str:
    """Typed text in quotation marks, so no part of it reads as an instruction."""
    inner = text.replace('"', "'")
    return f'"{inner}"'


def _sentence(text: str) -> str:
    """``text`` without its final period, so one can follow; three dots stay."""
    return text if text.endswith("...") else text.rstrip(".")


def _cut(text: str, limit: int) -> str:
    """``text`` at most ``limit`` long; a cut one ends in three dots."""
    return text if len(text) <= limit else text[: limit - 3] + "..."


def plan_command(agent: str, task_id: str) -> str:
    """A complete ``submit-plan`` command; only the ``<...>`` words need filling."""
    return _cmd(
        agent,
        f'task submit-plan --id {task_id} --summary "<summary>" --files <file> '
        "--steps-json '[\"<step>\"]' --inputs-json '[\"<file>\"]' "
        "--outputs-json '[\"<file>\"]' --test-plan-json '[\"<check>\"]' "
        '--risks-json \'["<risk and undo>"]\' --parts-json \'{"for_you": "<for you>", '
        '"notice": "<notice>", "risk_and_undo": "<risk and undo>", "proof": "<proof>", '
        '"not_included": "<not included>"}\'',
    )


NO_LESSON = '{"candidates": [], "none_reason": "<why none>", "used": []}'
LESSON = (
    '{"candidates": [{"kind": "gotcha", "scopes": ["general"], '
    '"title": "WHEN <what you meet> DO <what>", "summary": "BECAUSE <why>", '
    '"evidence": ["<file>:<first line>-<last line>"]}], "used": []}'
)


def work_command(agent: str, task_id: str) -> str:
    """A ``submit-work`` command and what its knowledge report may be.

    Nothing is filled in for the report: a filled-in empty list gets copied.
    """
    command = _cmd(
        agent,
        f'task submit-work --id {task_id} --summary "<summary>" --files <file> '
        "--tests \"<line per plan item>\" --knowledge-json '<knowledge>'",
    )
    return (
        f"{command} (<knowledge>: your lesson (skill hand-over-knowledge) or {NO_LESSON}"
        '; "open": ["<left>"] if any)'
    )


def _master_may(conn: sqlite3.Connection) -> bool:
    return settings_repo.get_setting(conn, "master.permission") in MAY_APPROVE


def _gate_step(conn: sqlite3.Connection, task_id: str, master: str, number: int) -> str:
    """What the master does about a waiting gate."""
    human = f"tell the human: approve Gate {number} for {task_id} in the dashboard."
    if not _master_may(conn):
        return f"{human} You cannot approve it."
    command = _cmd(master, f"task master-approve --id {task_id}")
    return f"you may approve it if every check passes: {command}. If it refuses, {human}"


def _verdict_command(
    agent: str, verb: str, task_id: str, *, head_sha: str | None = None, reviewed: bool = False
) -> str:
    # No verdict is filled in: a ready one gets copied without anything being checked.
    named = verb == "submit-qa" or reviewed
    head = f" --head {shlex.quote(head_sha)}" if named and head_sha else ""
    return _cmd(
        agent,
        f"task {verb} --id {task_id} --verdict <pass|fail>{head} "
        '--summary "<commit, commands run and result>"',
    )


def _master_id(conn: sqlite3.Connection, me: str, created_by: str | None = None) -> str:
    return registered_master(conn, me, created_by=created_by) or "master-1"


def _last_gate(conn: sqlite3.Connection, task_id: str) -> dict[str, Any] | None:
    gates = repo.gates_for_task(conn, task_id)
    return gates[-1] if gates else None


def _rejection(conn: sqlite3.Connection, task_id: str) -> str:
    """One sentence saying why a cancelled task stopped."""
    gate = _last_gate(conn, task_id)
    if gate is None or gate["status"] != "rejected":
        return f"{task_id} was cancelled."
    number = 1 if gate["gate_type"] == "plan_approval" else 2
    note = _sentence(_clean(gate["decision_note"]))
    return f"{task_id} was rejected at Gate {number}" + (f": {_quoted(note)}." if note else ".")


def _sent_back(conn: sqlite3.Connection, task_id: str) -> tuple[str, str]:
    """``(when, "<who> at <stage>: <reason>")`` of the verdict that sent the work back.

    Both are "" when no verdict since the last submit failed. The reason is quoted:
    it is another agent's text.
    """
    failed = {kind for kind, verdict in latest_verdicts(conn, task_id).items() if verdict != "pass"}
    for review in reversed(repo.reviews_for_task(conn, task_id)):
        if review["kind"] in failed and review["verdict"] != "pass":
            stage = "QA" if review["kind"] == "qa_test" else "review"
            reason = _sentence(_clean(review["summary"])) or "no reason given"
            who = f"{_clean(review['reviewer'])} at {stage}: {_quoted(reason)}"
            return str(review["created_at"]), who
    return "", ""


def _start_of_work(conn: sqlite3.Connection, task_id: str) -> str:
    """Why the worker is working on the task now, the newest decision first."""
    reviewed_at, review = _sent_back(conn, task_id)
    gate = _last_gate(conn, task_id)
    human = ""
    # A gate the plane closed, after a late fail or a newer plan, is not the human's word.
    if gate and gate["status"] != "approved" and gate["decided_by"] == HUMAN:
        note = _sentence(_clean(gate["decision_note"]))
        if gate["gate_type"] != "plan_approval":
            human = f"The human asked for changes: {_quoted(note)}."
        else:
            human = (
                f"The human did not approve the wider plan: {_quoted(note)}. "
                "The earlier approved plan stays in force."
            )
    if not review:
        return human or "Gate 1 is approved."
    # A failed verdict stays open until the next submit-work, whatever the human decides.
    if gate and gate["decided_by"] == HUMAN and str(gate["decided_at"]) >= reviewed_at:
        return f"{human or 'Gate 1 is approved.'} Still open from {review}."
    return f"Sent back by {review}."


def _goal(conn: sqlite3.Connection, task: dict[str, Any]) -> str:
    """The task title and the check of the approved plan that proves it is done."""
    text = f"Goal: {_quoted(_sentence(_cut(_clean(task['title']), 100)))}."
    approved = [
        p for p in repo.plans_for_task(conn, str(task["task_id"])) if p["status"] == "approved"
    ]
    if approved:
        checks = approved[-1]["test_plan"]
        if isinstance(checks, list):
            checks = "; ".join(str(item) for item in checks)
        if done := _sentence(_clean(checks)):
            text += f" Done when: {_quoted(done)}."
    return text


def _tasks_in(conn: sqlite3.Connection, subject: object) -> list[dict[str, Any]]:
    found = (repo.get_task(conn, task_id) for task_id in _TASK_ID.findall(str(subject)))
    return [task for task in found if task is not None]


def _receiver_line(conn: sqlite3.Connection, thread: dict[str, Any]) -> Line | None:
    """What the receiver of an open thread does in it; None while its task is being done."""
    tid, me = str(thread["thread_id"]), str(thread["to_agent"])
    if me == master_address(conn) and agents_repo.get_agent(conn, me) is None:
        # No agent has this name: a master is the one who can run the command.
        me = registered_master(conn) or me
    ack = f'reply --thread {tid} --status working --eta <minutes> --body "<plan>"'
    answer = f'reply --thread {tid} --status answered --body "<answer>"'
    if thread["kind"] == "ask":
        return (me, f"answer the question {tid}: {_cmd(me, answer)}")
    tasks = _tasks_in(conn, thread["subject"])
    if tasks and tasks[0]["state"] == "cancelled":
        why = _rejection(conn, str(tasks[0]["task_id"]))
        refuse = f"reply --thread {tid} --status answered --body {shlex.quote(why)}"
        return (me, f"report the rejection: {_cmd(me, refuse)}")
    if tasks and tasks[0]["state"] in ("in_review", "final_gate", "done"):
        return (me, f"report back: {_cmd(me, answer)}")
    if int(thread["rounds"]) == 0:
        return (me, f"acknowledge {tid} at once: {_cmd(me, ack)}")
    if tasks:
        return None
    return (me, f"do the work. When it is finished: {_cmd(me, answer)}")


def _unblock_line(thread: dict[str, Any]) -> Line:
    asker = str(thread["from_agent"])
    answer = f'reply --thread {thread["thread_id"]} --status answered --body "<answer>"'
    return (asker, f"{thread['to_agent']} is blocked. Unblock it: {_cmd(asker, answer)}")


def _master_hears(
    conn: sqlite3.Connection, task_id: str, worker: str, master: str, since: str
) -> bool:
    """True when the master was told after ``since``, or an open order will tell it.

    A closed thread counts: the line must not come back once the master has read the
    news. A question asked before ``since`` does not count.
    """
    threads = talk_repo.list_threads(conn, agent_id=worker, status=None, kind=None, limit=1000)
    for thread in threads:
        if {thread["from_agent"], thread["to_agent"]} != {worker, master}:
            continue
        if task_id not in str(thread["subject"]):
            continue
        if thread["status"] == "open" and thread["to_agent"] == worker:
            return True
        messages = talk_repo.messages_after(conn, str(thread["thread_id"]))
        if any(m["author"] == worker and m["created_at"] >= since for m in messages):
            return True
    return False


def _lesson_offer(conn: sqlite3.Connection, task_id: str) -> str:
    """For work that was sent back before: why, and how the reviewer proposes the lesson."""
    failed = [r for r in repo.reviews_for_task(conn, task_id) if r["verdict"] != "pass"]
    if not failed:
        return ""
    reason = _sentence(_clean(failed[-1]["summary"])) or "no reason given"
    return (
        f" It was sent back before: {_quoted(reason)}. If another task should learn from "
        "that, add to a pass to propose a lesson (the master keeps it after checks): "
        '--lesson "WHEN <what> DO <what> BECAUSE <why>" --at <file:line>'
    )


def _shown_lessons(conn: sqlite3.Connection, task_id: str) -> str:
    """The lessons stored with the latest approved plan, as the assignee saw them."""
    approved = [p for p in repo.plans_for_task(conn, task_id) if p["status"] == "approved"]
    validation = approved[-1].get("validation") if approved else None
    lessons = validation.get("lessons") if isinstance(validation, dict) else None
    return "".join(f" | {line}" for line in lessons or [])


def _review_lines(conn: sqlite3.Connection, task: dict[str, Any], master: str) -> list[Line]:
    """Who records each verdict still missing; QA by the reviewer waits for the review."""
    task_id = str(task["task_id"])
    heads = [
        str(pr["head_sha"]).strip()
        for pr in pulls_repo.list_for_task(conn, task_id)
        if pr.get("state") != "closed" and str(pr.get("head_sha") or "").strip()
    ]
    qa_head = heads[0] if len(set(heads)) == 1 else ("<sha>" if heads else None)
    lines: list[Line] = []
    lessons = _shown_lessons(conn, task_id)
    for _kind, verb, who in pending_reviews(conn, task, master):
        if who is None:
            cmd = _verdict_command("human", verb, task_id, head_sha=qa_head)
            lines.append(
                (
                    master,
                    f"no agent may record {verb} for {task_id}. Tell the human to run this in "
                    f"their own terminal: {cmd}",
                )
            )
            continue
        lesson = _lesson_offer(conn, task_id) if verb == "submit-review" else ""
        reviewed = _master_may(conn) and verb == "submit-review"
        record_ci = (
            f" Then record CI yourself: {_cmd(who, f'task link-pr --id {task_id} --number <n>')}."
            if _master_may(conn) and verb == "submit-qa" and heads
            else ""
        )
        lines.append(
            (
                who,
                "read the work (in its worktree when there is one): git status, open every new "
                "file it lists, then git diff (a diff does not show new files). Run the checks, "
                "do not edit any file, rerun two evidence lines "
                f"({_cmd(who, f'handover --task {task_id}')}), then record pass or fail: "
                f"{_verdict_command(who, verb, task_id, head_sha=qa_head, reviewed=reviewed)}"
                f"{record_ci}{lesson}{lessons}",
            )
        )
    if not lines:
        return _gate2_blocker_lines(conn, task, master)
    return lines


def _gate2_blocker_lines(conn: sqlite3.Connection, task: dict[str, Any], master: str) -> list[Line]:
    """Who must run which command to clear Gate 2 blockers on linked pull requests."""
    task_id = str(task["task_id"])
    rows = pulls_repo.list_for_task(conn, task_id)
    require_ci = ci_is_required(settings_repo.get_setting(conn, "ci.enabled"))
    if not gate2_blockers(rows, ci_required=require_ci):
        return []
    worker = str(task.get("assignee") or master)
    qa = str(task.get("qa_agent") or qa_agent(conn) or master)
    counted = [row for row in rows if row.get("state") != "closed"]
    if not counted:
        cmd = f"task link-pr --id {task_id} --number <number> --head <sha> --state ready"
        return [
            (
                worker,
                "every linked pull request is closed; link an open or merged PR before Gate 2: "
                f"{_cmd(worker, cmd)}",
            )
        ]
    lines: list[Line] = []
    for pr in counted:
        num = int(pr["number"])
        sha = str(pr.get("head_sha") or "").strip() or "<sha>"
        if pr.get("state") == "draft":
            lines.append(
                (
                    worker,
                    f"PR #{num} is a draft; mark it ready before Gate 2: "
                    f"{_cmd(worker, f'task link-pr --id {task_id} --number {num} --state ready')}",
                )
            )
        if pr.get("ci_status") == "fail":
            lines.append(
                (
                    worker,
                    f"PR #{num} has failing CI; fix CI and update the link: "
                    f"{_cmd(worker, f'task link-pr --id {task_id} --number {num} --ci pass')}",
                )
            )
        elif require_ci and pr.get("ci_status") != "pass":
            status = "pending" if pr.get("ci_status") == "pending" else "unknown"
            lines.append(
                (
                    worker,
                    f"PR #{num} has {status} CI; wait for CI and update the link: "
                    f"{_cmd(worker, f'task link-pr --id {task_id} --number {num} --ci pass')}",
                )
            )
        if not pr.get("qa_verdict") or is_stale(pr) or pr.get("qa_verdict") != "PASS":
            cmd = f"task pr-verdict --id {task_id} --number {num} --verdict PASS --head {sha}"
            lines.append(
                (
                    qa,
                    f"PR #{num} needs a QA PASS verdict on head {sha}: {_cmd(qa, cmd)}",
                )
            )
    return lines


def _asked(conn: sqlite3.Connection, task_id: str, worker: str, master: str) -> bool:
    """True when the worker had to ask the master about this task."""
    threads = talk_repo.list_threads(conn, agent_id=worker, status=None, kind="ask", limit=1000)
    return any(
        thread["from_agent"] == worker
        and thread["to_agent"] == master
        and task_id in str(thread["subject"])
        for thread in threads
    )


def _lesson_request(
    conn: sqlite3.Connection, task_id: str, worker: str, master: str, start: str
) -> str:
    """Asks for a lesson when the work was sent back or the worker had to ask."""
    if start == "Gate 1 is approved." and not _asked(conn, task_id, worker, master):
        return ""
    return f" Write down what you learned here: {LESSON} (none, with a reason, is still fine)."


def _merge_note(conn: sqlite3.Connection, task_id: str) -> str:
    """Whether the work of a done task is in the main branch, and how to bring it in.

    agentplane merges nothing, so "done" does not mean the change is in the project. That
    is read from git here, so a merge nobody recorded counts and a reported one alone does
    not. A linked pull request counts before the commit of the last submit-work.
    """
    found = landing_of(conn, task_id)
    if found[0].number is not None:
        return _pulls_note(found)
    work = repo.latest_ready_for_review(conn, task_id)
    handed_in = json.loads(work["payload_json"]) if work else {}
    [item] = found
    if not item.commit:
        return (
            "No commit was recorded for it: tell the human where the work is, "
            "because agentplane merges nothing."
        )
    if item.state == IN_MAIN:
        return f"Its work, commit {item.commit}, is in {item.why}: there is nothing to merge."
    branch = _clean(handed_in.get("branch"))
    where = f"branch {_quoted(branch)}" if branch else "no branch"
    told = (
        "The main branch on this computer does not hold it"
        if item.state == NOT_IN_MAIN
        else "The board cannot tell whether that is done already"
    )
    return (
        f"agentplane merges nothing. The work was handed in on {where}, commit {item.commit}: "
        f"tell the human to run this on their main branch: `git merge {item.commit}`. "
        f"{told}{f': {item.why}' if item.why else ''}."
    )


def _pulls_note(found: Sequence[Landed]) -> str:
    """The note for linked pull requests. Each that is not seen in main is named."""
    out = [item for item in found if item.state == NOT_IN_MAIN]
    unsure = [item for item in found if item.state == UNKNOWN and not item.merged]
    claimed = [item for item in found if item.state == UNKNOWN and item.merged]
    notes = []
    if out:
        why = "".join(f" #{item.number}: {item.why}." for item in out if item.why)
        them = "them" if len(out) > 1 else "it"
        notes.append(
            f"agentplane merges nothing: tell the human to merge pull request {_pulls(out)}. "
            f"The main branch on this computer does not hold {them}.{why}"
        )
    for item in unsure:
        notes.append(
            f"agentplane merges nothing and cannot tell whether pull request #{item.number} is "
            f"in main: {item.why}. Tell the human to check, and to merge pull request "
            f"{_pulls([item])} if it is not in."
        )
    for item in claimed:
        notes.append(
            f"Pull request #{item.number} is recorded as merged, but the board cannot confirm "
            f"that its approved work is in main: {item.why}."
        )
    if notes:
        return " ".join(notes)
    branches = " and ".join(dict.fromkeys(item.why for item in found))
    return f"Its work is in {branches}: there is nothing to merge."


def _pulls(items: Sequence[Landed]) -> str:
    return " and ".join(
        f"#{item.number}" + (f" (commit {_clean(item.commit)})" if item.commit else "")
        for item in items
    )


def _previous_work_note(conn: sqlite3.Connection, task_id: str, worker: str) -> str:
    """When a task was reassigned, tell the new owner where the old work is."""
    earlier = events.previous_work(conn, task_id)
    if not earlier:
        return ""
    old = earlier[0]
    folder = _clean(old.get("folder") or "")
    branch = _clean(old.get("branch") or "")
    if not (folder or branch):
        return ""
    handover = _cmd(worker, f"handover --task {task_id}")
    more = f"; {len(earlier) - 1} more earlier owner(s) there" if len(earlier) > 1 else ""
    return (
        f" Continue from the previous owner work (folder {folder or 'unknown'}, "
        f"branch {branch or 'unknown'}; never deleted or moved); read {handover}{more}."
    )


def _shared_files(conn: sqlite3.Connection, task_id: str) -> str:
    """What to tell the human when the waiting plan names files of other open plans."""
    waiting = [p for p in repo.plans_for_task(conn, task_id) if p["status"] == "pending_approval"]
    warnings = waiting[-1]["validation"].get("warnings", []) if waiting else []
    shared = [_quoted(_clean(w)) for w in warnings if str(w).startswith(SHARED_FILES)]
    return f" Tell them too: {'; '.join(shared)}." if shared else ""


def _task_lines(conn: sqlite3.Connection, task_id: str, me: str) -> list[Line]:
    """What each agent does for ``task_id`` in its current state."""
    task = repo.get_task(conn, task_id)
    if task is None:
        return []
    master = _master_id(conn, me, str(task["created_by"] or ""))
    worker = str(task["assignee"] or "")
    state = task["state"]
    show = _cmd(worker or master, f"task show --id {task_id}")
    master_show = _cmd(master, f"task show --id {task_id}")
    if state == "intake":
        # A per-task QA agent beats the qa_agent setting, which only the human sets.
        assign = f"task assign --id {task_id} --assignee <agent> --reviewer {shlex.quote(master)}"
        if qa_agent(conn) is None:
            # A registered tester, so the master is not both reviewer and tester.
            testers = [str(a["agent_id"]) for a in agents_repo.list_agents(conn, role="qa")]
            assign += f" --qa {shlex.quote(testers[-1] if testers else master)}"
        return [
            (
                actor_for(state, worker=worker, master=master),
                f"give {task_id} to a worker: {_cmd(master, assign)}",
            )
        ]
    if state in ("assigned", "planning") and worker:
        note = _previous_work_note(conn, task_id, worker)
        return [
            (
                actor_for(state, worker=worker, master=master),
                f"read the task: {show} then send your plan (write no code yet): "
                f"{plan_command(worker, task_id)}{note}",
            )
        ]
    if state == "plan_review":
        return [
            (
                master,
                f"check the plan: {master_show} then {_gate_step(conn, task_id, master, 1)}"
                f"{_shared_files(conn, task_id)}",
            ),
            (
                worker,
                "write no code yet. A wrong plan? Send it again and it replaces this one. "
                f"Wait for Gate 1: {_cmd(worker, 'listen')}",
            ),
        ]
    if state == "in_progress":
        start = _start_of_work(conn, task_id)
        lesson = _lesson_request(conn, task_id, worker, master, start)
        note = _previous_work_note(conn, task_id, worker) if worker else ""
        return [
            (
                actor_for(state, worker=worker, master=master),
                f"{start} {_goal(conn, task)} Read the plan and any findings: {show} Do each step "
                f"and run its check, then: {work_command(worker, task_id)}{note}{lesson}",
            )
        ]
    if state == "in_review":
        return _review_lines(conn, task, master)
    if state == "final_gate":
        blocker_lines = _gate2_blocker_lines(conn, task, master)
        if blocker_lines:
            return blocker_lines
        return [
            (
                actor_for(state, worker=worker, master=master),
                _gate_step(conn, task_id, master, 2),
            )
        ]
    if state == "done":
        note = _merge_note(conn, task_id)
        if settings_repo.get_setting(conn, "master.permission") == "approve_and_merge" and (
            "merges nothing" in note or "merge pull request" in note
        ):
            command = _cmd(master, f"task merge --id {task_id}")
            return [(master, f"{task_id} is done. Merge it: {command}")]
        return [(master, f"{task_id} is done. Tell the human what changed. {note}")]
    if state == "blocked":
        return [
            (master, f"{task_id} is blocked. Read it: {master_show} then tell the human."),
            (worker, f"{task_id} is blocked. Write no code. Wait: {_cmd(worker, 'listen')}"),
        ]
    if state == "cancelled":
        return _cancelled_lines(conn, task_id, master, worker)
    return []


def _cancelled_lines(
    conn: sqlite3.Connection, task_id: str, master: str, worker: str
) -> list[Line]:
    why = _rejection(conn, task_id)
    lines = [(master, f"{why} Tell the human. Create a new task only if it is still wanted.")]
    if not worker:
        return lines
    gate = _last_gate(conn, task_id)
    stop = f"{why} Stop: write no more code for it."
    # Only the assignee hears of a Gate 1 rejection, so it has to wake the master.
    if (
        gate
        and gate["gate_type"] == "plan_approval"
        and not _master_hears(conn, task_id, worker, master, str(gate["decided_at"]))
    ):
        tell = f"ask --to {shlex.quote(master)} --question {shlex.quote(why)}"
        stop += f" Tell the master: {_cmd(worker, tell)}"
    return [*lines, (worker, stop)]


def _thread_lines(
    conn: sqlite3.Connection, thread: dict[str, Any], me: str, status: str | None
) -> list[Line]:
    """What comes next after ``me`` sent in a thread; ``status`` is the reply just sent."""
    tid = str(thread["thread_id"])
    asker, receiver = str(thread["from_agent"]), str(thread["to_agent"])
    if thread["status"] == "answered":
        close = f"thread close --id {tid}"
        lines = [(asker, f"read the answer, then: {_cmd(asker, close)}")]
        if me == receiver:
            lines.append((me, f"nothing more here: {_cmd(me, 'listen')}"))
        return lines
    if thread["status"] != "open":
        return []
    wait = (me, f"wait for the reply: {_cmd(me, 'listen')}")
    if status == "blocked" and me == receiver:
        return [_unblock_line(thread), wait]
    line = _receiver_line(conn, thread)
    if int(thread["rounds"]) == 0:
        return [*([line] if line else []), (asker, f"wait for the reply: {_cmd(asker, 'listen')}")]
    if me == receiver:
        return [line] if line else []
    return [line or wait]


def _inbox_lines(conn: sqlite3.Connection, me: str, items: list[dict[str, Any]]) -> list[Line]:
    lines: list[Line] = []
    for item in items:
        tid = item["id"]
        thread = talk_repo.get_thread(conn, tid)
        if item["action"] == "close":
            close = f"thread close --id {tid}"
            lines.append((me, f"{tid} is answered. Close it: {_cmd(me, close)}"))
        elif item["action"] == "reply" and thread is not None:
            thread = talk.as_receiver(conn, thread, me)
            if thread["to_agent"] != me:
                lines.append(_unblock_line(thread))
            elif line := _receiver_line(conn, thread):
                lines.append(line)
    return lines


def _owed_lines(conn: sqlite3.Connection, me: str, skip: set[str]) -> list[Line]:
    """Open threads ``me`` has replied in but still has to answer."""
    lines: list[Line] = []
    for row in talk_repo.waiting_threads(conn, me):
        thread = talk.as_receiver(conn, row, me)
        tid = str(thread["thread_id"])
        if thread["to_agent"] != me or tid in skip:
            continue
        last = talk_repo.last_message(conn, tid)
        if last and last["author"] == me and last["status_line"] == "blocked":
            continue
        if line := _receiver_line(conn, thread):
            lines.append(line)
    return lines


def _wake(conn: sqlite3.Connection, me: str, task_ids: Iterable[str]) -> list[Line]:
    items = [item for item in talk.inbox_items(conn, me) if item["kind"] in ("ask", "order")]
    lines = _inbox_lines(conn, me, items)
    lines += _owed_lines(conn, me, {str(item["id"]) for item in items})
    about = [found for item in items for found in _TASK_ID.findall(str(item["summary"]))]
    for task_id in dict.fromkeys([*task_ids, *about]):
        lines += [line for line in _task_lines(conn, task_id, me) if line[0] == me]
    return list(dict.fromkeys(lines))


def _unread_tasks(conn: sqlite3.Connection, me: str) -> list[str]:
    """Tasks named by the events that woke ``me``; its read cursor does not move."""
    _count, rows = events.poll_events(
        conn,
        from_seq=events.get_cursor(conn, me),
        addresses=[*agents_repo.addresses(conn, me), "all"],
        exclude_sender=me,
        channels=[],
        task_id=None,
        limit=50,
    )
    return [str(row["task_id"]) for row in rows if row["task_id"]]


def render(lines: Sequence[Line], me: str) -> list[str]:
    """``next:`` text lines, saying whether the reader or another agent acts."""
    return [f"next: [{'you, ' if who == me else ''}{who}] {what}" for who, what in lines]


def _lines(conn: sqlite3.Connection, args: argparse.Namespace, result: Any, me: str) -> list[Line]:
    cmd = args.cmd
    if cmd == "listen":
        head = f"first mark these as read: {_cmd(me, 'sync --advance')}"
        return [(me, head), *_wake(conn, me, _unread_tasks(conn, me))]
    if not isinstance(result, dict):
        return []
    if cmd == "agent" and args.ag_cmd == "register" and result.get("agent_id") == me:
        # A listen does not wake for what happened before the agent registered.
        tasks = repo.tasks_for_agent_sync(conn, me)
        return _wake(conn, me, [str(t["task_id"]) for t in tasks])
    if cmd == "sync":
        woken = [e.get("task_id") for e in result.get("events", [])]
        tasks = [t.get("task_id") for t in result.get("actionable_tasks", [])]
        gated = [g.get("task_id") for g in result.get("pending_gates", [])]
        lines = _wake(conn, me, [str(t) for t in (*woken, *tasks, *gated) if t])
        return lines or [(me, f"nothing to do now: {_cmd(me, 'listen')}")]
    if cmd in ("ask", "reply") and {"thread_id", "from_agent", "status"} <= result.keys():
        status = args.status if cmd == "reply" else None
        lines = _thread_lines(conn, result, me, status)
        if status == "working" and me == result["to_agent"]:
            for task_id in _TASK_ID.findall(str(result["subject"])):
                lines += [ln for ln in _task_lines(conn, task_id, me) if ln[0] == me]
        return lines
    if cmd != "task" or args.ts_cmd not in _TASK_VERBS:
        return []
    task = result.get("task", result)
    task_id = str(task.get("task_id") or "")
    lines = _task_lines(conn, task_id, me)
    if args.ts_cmd == "assign" and is_moderator(conn, me):
        order = (
            f"ask --to {shlex.quote(str(task['assignee']))} --order --question "
            f'"Do {task_id}: run task show, send a plan, wait for Gate 1"'
        )
        lines.insert(0, (me, f"order the worker: {_cmd(me, order)}"))
    if args.ts_cmd == "submit-work":
        lines += [ln for ln in _owed_lines(conn, me, set()) if ln not in lines]
    return lines


def for_result(args: argparse.Namespace, result: Any, *, me: str, state_dir: Path) -> list[str]:
    """``next:`` lines for the outcome of one command; empty when there is no next step."""
    if not me or not database_file(state_dir).exists():
        return []
    # The command has already committed: a failing hint must not report it as failed.
    try:
        with read_connection(state_dir) as conn:
            return render(_lines(conn, args, result, me), me)
    except (sqlite3.Error, KeyError, ValueError) as exc:
        log.warning("no next: lines: %s", exc)
        return []
