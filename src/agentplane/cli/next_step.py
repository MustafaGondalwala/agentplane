"""The ``next:`` lines: the exact command that comes next, and who runs it.

A line is worked out from the current task or thread state, not from the event that
woke a chat, so a late wake never names a step that is already done.
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

from agentplane.services import talk
from agentplane.services.roles import is_moderator, qa_agent
from agentplane.storage.db import database_file, read_connection
from agentplane.storage.repositories import agents as agents_repo
from agentplane.storage.repositories import events
from agentplane.storage.repositories import talk as talk_repo
from agentplane.storage.repositories import workflow as repo

__all__ = ["for_result", "render"]

Line = tuple[str, str]
"""``(agent who acts, what to do)``."""

_TASK_ID = re.compile(r"task_[0-9a-f]+")
_TASK_VERBS = frozenset(
    {"create", "assign", "submit-plan", "submit-work", "submit-review", "submit-qa"}
)


def _cmd(agent: str, rest: str) -> str:
    return f"`agentplane --as {agent} {rest}`"


def plan_command(agent: str, task_id: str) -> str:
    """A complete ``submit-plan`` command; only the ``<...>`` words need filling."""
    return _cmd(
        agent,
        f'task submit-plan --id {task_id} --summary "<summary>" --files <file> '
        "--steps-json '[\"<step>\"]' --inputs-json '[\"<file>\"]' "
        "--outputs-json '[\"<file>\"]' --test-plan-json '[\"<check>\"]'",
    )


def work_command(agent: str, task_id: str) -> str:
    """A complete ``submit-work`` command, knowledge report included."""
    return _cmd(
        agent,
        f'task submit-work --id {task_id} --summary "<summary>" --files <file> '
        '--tests "<tests>" --knowledge-json '
        '\'{"candidates": [], "none_reason": "<reason>", "used": []}\'',
    )


def _verdict_command(agent: str, verb: str, task_id: str) -> str:
    return _cmd(agent, f'task {verb} --id {task_id} --verdict pass --summary "<summary>"')


def _master_id(conn: sqlite3.Connection, me: str) -> str:
    if is_moderator(conn, me) and me != "human":
        return me
    for row in agents_repo.list_agents(conn):
        if row["tier"] == "master":
            return str(row["agent_id"])
    return "master-1"


def _missing_verdicts(conn: sqlite3.Connection, task_id: str) -> list[str]:
    seq = repo.ready_for_review_seq(conn, task_id)
    done = {json.loads(raw).get("kind") for raw in repo.review_payloads_after(conn, task_id, seq)}
    return [kind for kind in ("code_review", "qa_test") if kind not in done]


def _task_lines(conn: sqlite3.Connection, task_id: str, me: str) -> list[Line]:
    """What each agent does for ``task_id`` in its current state."""
    task = repo.get_task(conn, task_id)
    if task is None:
        return []
    master = _master_id(conn, me)
    worker = str(task["assignee"] or "")
    state = task["state"]
    show = _cmd(worker or master, f"task show --id {task_id}")
    if state == "intake":
        assign = f"task assign --id {task_id} --assignee <agent> --reviewer {master} --qa {master}"
        return [(master, f"give {task_id} to a worker: {_cmd(master, assign)}")]
    if state in ("assigned", "planning") and worker:
        return [
            (
                worker,
                f"read the task: {show} then send your plan (write no code yet): "
                f"{plan_command(worker, task_id)}",
            )
        ]
    if state == "plan_review":
        return [
            (
                master,
                f"check the plan: {_cmd(master, f'task show --id {task_id}')} then tell the "
                f"human: approve Gate 1 for {task_id} in the dashboard. You cannot approve it.",
            ),
            (worker, f"write no code yet. Wait for Gate 1: {_cmd(worker, 'listen')}"),
        ]
    if state == "in_progress":
        return [
            (
                worker,
                f"Gate 1 is approved. Read the plan and any findings: {show} Do each step and "
                f"run its check, then: {work_command(worker, task_id)}",
            )
        ]
    if state == "in_review":
        lines: list[Line] = []
        for kind in _missing_verdicts(conn, task_id):
            if kind == "code_review":
                who, verb = str(task["reviewer"] or master), "submit-review"
            else:
                who, verb = str(task["qa_agent"] or qa_agent(conn) or master), "submit-qa"
            lines.append(
                (
                    who,
                    "read the diff (git status, git diff), run the checks, do not edit any "
                    f"file, then (--verdict fail if wrong): {_verdict_command(who, verb, task_id)}",
                )
            )
        return lines
    if state == "final_gate":
        return [
            (
                master,
                f"tell the human: approve Gate 2 for {task_id} in the dashboard. "
                "You cannot approve it.",
            )
        ]
    if state == "done":
        return [(master, f"{task_id} is done. Tell the human what changed.")]
    return []


def _open_line(kind: str, tid: str, who: str) -> Line:
    """First reply to a new thread: a question is answered, an order is acknowledged."""
    if kind == "ask":
        answer = f'reply --thread {tid} --status answered --body "<answer>"'
        return (who, f"answer the question {tid}: {_cmd(who, answer)}")
    ack = f'reply --thread {tid} --status working --eta <minutes> --body "<plan>"'
    return (who, f"acknowledge {tid} at once: {_cmd(who, ack)}")


def _thread_lines(thread: dict[str, Any], me: str) -> list[Line]:
    """What ``me`` does about a thread after sending in it."""
    tid = str(thread["thread_id"])
    asker, receiver = str(thread["from_agent"]), str(thread["to_agent"])
    answer = f'reply --thread {tid} --status answered --body "<answer>"'
    close = f"thread close --id {tid}"
    if thread["status"] == "answered":
        lines = [(asker, f"read the answer, then: {_cmd(asker, close)}")]
        if me == receiver:
            lines.append((me, f"nothing more here: {_cmd(me, 'listen')}"))
        return lines
    if thread["status"] != "open":
        return []
    if int(thread["rounds"]) == 0:
        return [
            _open_line(str(thread["kind"]), tid, receiver),
            (asker, f"wait for the reply: {_cmd(asker, 'listen')}"),
        ]
    if me == receiver:
        return [(me, f"do the work. When it is finished: {_cmd(me, answer)}")]
    return [(receiver, f"answer: {_cmd(receiver, answer)}")]


def _inbox_lines(conn: sqlite3.Connection, me: str) -> list[Line]:
    lines: list[Line] = []
    for item in talk.inbox_items(conn, me):
        tid = item["id"]
        if item["action"] == "reply":
            lines.append(_open_line(item["kind"], tid, me))
        elif item["action"] == "close":
            lines.append(
                (me, f"{tid} is answered. Close it: {_cmd(me, f'thread close --id {tid}')}")
            )
    return lines


def _report_lines(conn: sqlite3.Connection, task_id: str, me: str) -> list[Line]:
    """The order about ``task_id`` that ``me`` still has to report back on."""
    for thread in talk_repo.waiting_threads(conn, me):
        if thread["to_agent"] == me and task_id in str(thread["subject"]):
            tid = thread["thread_id"]
            answer = f'reply --thread {tid} --status answered --body "<answer>"'
            return [(me, f"report back: {_cmd(me, answer)}")]
    return []


def _wake(conn: sqlite3.Connection, me: str, task_ids: Iterable[str]) -> list[Line]:
    lines = _inbox_lines(conn, me)
    for task_id in dict.fromkeys(task_ids):
        lines += [line for line in _task_lines(conn, task_id, me) if line[0] == me]
    return lines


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
    if cmd == "sync":
        woken = [e.get("task_id") for e in result.get("events", [])]
        tasks = [t.get("task_id") for t in result.get("actionable_tasks", [])]
        gated = [g.get("task_id") for g in result.get("pending_gates", [])]
        lines = _wake(conn, me, [str(t) for t in (*woken, *tasks, *gated) if t])
        return lines or [(me, f"nothing to do now: {_cmd(me, 'listen')}")]
    if cmd in ("ask", "reply") and {"thread_id", "from_agent", "status"} <= result.keys():
        lines = _thread_lines(result, me)
        if cmd == "reply" and me == result["to_agent"] and result["status"] == "open":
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
            f"ask --to {task['assignee']} --order --question "
            f'"Do {task_id}: run task show, send a plan, wait for Gate 1"'
        )
        lines.insert(0, (me, f"order the worker: {_cmd(me, order)}"))
    if args.ts_cmd == "submit-work":
        lines += _report_lines(conn, task_id, me)
    return lines


def for_result(args: argparse.Namespace, result: Any, *, me: str, state_dir: Path) -> list[str]:
    """``next:`` lines for the outcome of one command; empty when there is no next step."""
    if not me or not database_file(state_dir).exists():
        return []
    with read_connection(state_dir) as conn:
        return render(_lines(conn, args, result, me), me)
