"""Short text for the commands an agent reads on every turn. ``--json`` gives everything."""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any

__all__ = ["agent_list", "hints", "sync", "task_board", "thread_show", "ticket_list"]

# Room for the next: lines that are printed above the list.
_BOARD_CHARS = 3400
_AGENTS_CHARS = 1700
_EVENTS_CHARS = 3000
_SECTION_ROWS = 20
# In front of every line of a message body, so that none can read as a next: line or a header.
_QUOTE = "  | "
# Work that holds its paths comes first.
_STATE_ORDER = ("in_progress", "in_review", "plan_review", "final_gate", "blocked", "planning")
_IN_USE = ("in_progress", "in_review")


def _clip(text: object, limit: int) -> str:
    one = " ".join(str(text or "").split())
    return one if len(one) <= limit else one[: limit - 3] + "..."


_START = "next: "
_NEXT = re.compile(r"(?i)next:")


def visible(text: str) -> str:
    """``text`` without control, format, surrogate and line or paragraph separator characters.

    Those can rewrite a terminal or start a line of their own (U+2028, U+2029).
    """
    return "".join(
        ch
        for ch in text
        if ch == "\t" or unicodedata.category(ch) not in {"Cc", "Cf", "Cs", "Zl", "Zp"}
    )


def safe(text: object) -> str:
    """``text`` as it may be printed: no control or format characters, no ``next:`` line start."""
    return _NEXT.sub("next -", visible(str(text)))


def _line(text: str, indent: str = "") -> str:
    """``text`` as one line in which nothing an agent wrote reads as a next: line.

    Compatibility forms, such as full-width letters and colon, are folded first.
    """
    plain = unicodedata.normalize("NFKC", text)
    return indent + _NEXT.sub("next -", visible(" ".join(plain.split())))


def hints(lines: Sequence[str]) -> list[str]:
    """The ``next:`` lines with only their own first word left as an instruction.

    Everything after it is cleaned, the name in the brackets too: an agent chose it.
    """
    return [
        _START + _line(line.removeprefix(_START)) if line.startswith(_START) else _line(line)
        for line in lines
    ]


def _paths(row: Mapping[str, Any], limit: int) -> str:
    return _clip(", ".join(str(p) for p in row.get("owned_paths") or []) or "no paths", limit)


def _fitting(lines: Sequence[str], budget: int) -> int:
    """How many of ``lines`` fit into ``budget`` characters."""
    used = 0
    for count, line in enumerate(lines):
        used += len(line) + 1
        if used > budget:
            return count
    return len(lines)


def _events(result: Mapping[str, Any], advanced: bool) -> list[str]:
    """The unread events, shortened to fit; when they cannot, the newest ones."""
    events = result.get("events") or []
    if not events:
        return []
    width = max(60, min(160, _EVENTS_CHARS // len(events) - 40))
    lines = [
        _line(f"{e['seq']} {e['from_agent']} {e['kind']}: {_clip(e['summary'], width)}", "  ")
        for e in events
    ]
    kept = _fitting(lines[::-1], _EVENTS_CHARS)
    left_out = len(lines) - kept
    out = [f"events ({len(events)} of {result.get('unread_count') or len(events)} unread):"]
    if left_out:
        # After --advance they are read: no sync shows them again, so say so.
        out.append(
            f"  {left_out} older events left out and now marked read: sync will not show them "
            "again. Open work is below and in thread show and task show."
            if advanced
            else f"  {left_out} older events left out. All: sync --json --limit {len(events)}, "
            "without --advance"
        )
    return out + lines[left_out:]


def sync(result: Mapping[str, Any], *, advanced: bool = False) -> str:
    """One line per unread event, task, gate, inbox item and awaited reply."""
    out = _events(result, advanced)
    sections: list[tuple[str, list[str]]] = [
        (
            "tasks",
            [
                f"{t['task_id']} {t['state']} {_clip(t['title'], 70)}"
                for t in result.get("actionable_tasks") or []
            ],
        ),
        (
            "pending gates",
            [
                f"{g['gate_id']} {g['gate_type']} {g['task_id']}"
                for g in result.get("pending_gates") or []
            ],
        ),
        (
            "inbox",
            [
                f"{i['id']} {i['kind']} {i['action']}: {_clip(i['summary'], 200)}"
                for i in result.get("inbox") or []
            ],
        ),
        (
            "waiting",
            [f"{w['id']}: {_clip(w['summary'], 160)}" for w in result.get("waiting") or []],
        ),
    ]
    for title, rows in sections:
        if rows:
            out.append(f"{title}:")
            out += [_line(row, "  ") for row in rows[:_SECTION_ROWS]]
        if len(rows) > _SECTION_ROWS:
            out.append(f"  {len(rows) - _SECTION_ROWS} more not shown. All: sync --json")
    return "\n".join(out) or "nothing new"


def task_board(result: Mapping[str, Any]) -> str:
    """Open tasks with the paths they hold; finished ones are only counted."""
    tasks = result.get("tasks") or []
    states = Counter(str(t["state"]) for t in tasks)
    open_tasks = sorted(
        (t for t in tasks if t["state"] not in ("done", "cancelled")),
        key=lambda t: (
            _STATE_ORDER.index(t["state"]) if t["state"] in _STATE_ORDER else len(_STATE_ORDER)
        ),
    )
    lines = [
        _line(
            f"{t['task_id']} {t['state']} {t.get('assignee') or '-'} "
            f"{_clip(t['title'], 44)} [{_paths(t, 70)}]"
        )
        for t in open_tasks
    ]
    kept = _fitting(lines, _BOARD_CHARS)
    out = [f"{len(open_tasks)} open tasks:", *lines[:kept]]
    hidden = open_tasks[kept:]
    if hidden:
        in_use = sum(1 for t in hidden if t["state"] in _IN_USE)
        out.append(
            f"{len(hidden)} more open tasks not shown ({in_use} of them in progress or in "
            "review). All: agentplane --json task board"
        )
    out.append(f"done: {states['done']}, cancelled: {states['cancelled']}")
    return "\n".join(out)


def _status_of(row: Mapping[str, Any], statuses: Mapping[str, str]) -> str:
    """The one status from activity; the declared one only when there is no other."""
    found = statuses.get(str(row["agent_id"])) or row.get("agent_status")
    return str(found or row.get("status") or row.get("declared_status") or "-")


def agent_list(
    result: Sequence[Mapping[str, Any]],
    live: set[str],
    statuses: Mapping[str, str] | None = None,
    *,
    show_all: bool = False,
) -> str:
    """The agents that work or listen, masters first; the others are counted.

    ``show_all`` lists every agent, however long that is.
    """
    rows = sorted(
        (r for r in result if show_all or r["agent_id"] in live),
        key=lambda r: (r["agent_id"] not in live, r.get("tier") != "master"),
    )
    # A row of the daemon answer has no role and no paths.
    lines = [
        _line(
            f"{r['agent_id']} {r.get('role') or ''} {r.get('tier') or '-'} "
            f"{_status_of(r, statuses or {})}"
            + (f": {_paths(r, 60)}" if "owned_paths" in r else "")
        )
        for r in rows
    ]
    kept = len(lines) if show_all else _fitting(lines, _AGENTS_CHARS)
    none = "no agents" if show_all else "no agent is listening or working"
    out = lines[:kept] or [none]
    hidden = len(result) - kept
    if hidden:
        out.append(f"{hidden} more not shown. All: agentplane agent list --all")
    return "\n".join(out)


def ticket_list(result: Sequence[Mapping[str, Any]]) -> str:
    """One line for each ticket."""
    lines = [
        _line(
            f"{t['ticket_id']} {t.get('severity') or '-'} {t.get('state') or '-'} "
            f"{t.get('owner') or 'no owner'}: {_clip(t.get('title'), 90)}"
        )
        for t in result
    ]
    return "\n".join(lines or ["no tickets"])


_LIST_ROWS = 50
# The daemon gives at most this many threads, and every list is asked for at most this many.
_THREAD_CAP = 200
ASKED_ROWS = 1000


def _listing(lines: Sequence[str], name: str, narrow: str) -> str:
    """The first lines of a list; a cut list says how many are shown of how many."""
    if not lines:
        return f"no {name}"
    out = list(lines[:_LIST_ROWS])
    total = len(lines)
    if total > _LIST_ROWS:
        # A list that filled what was asked for may hold more than was counted.
        least = "at least " if total >= ASKED_ROWS or total == _THREAD_CAP else ""
        out.append(f"{_LIST_ROWS} of {least}{total} {name} shown. {narrow}")
    return "\n".join(out)


def task_list(result: Sequence[Mapping[str, Any]]) -> str:
    """One line for each task."""
    lines = [
        _line(
            f"{t['task_id']} {t.get('state') or '-'} {t.get('assignee') or '-'}: "
            f"{_clip(t.get('title'), 80)}"
        )
        for t in result
    ]
    return _listing(lines, "tasks", "Narrow with --state or --assignee.")


def thread_list(result: Sequence[Mapping[str, Any]]) -> str:
    """One line for each thread."""
    lines = [
        _line(
            f"{t['thread_id']} {t.get('status') or '-'} {t.get('from_agent')} -> "
            f"{t.get('to_agent')}: {_clip(t.get('subject'), 80)}"
        )
        for t in result
    ]
    return _listing(lines, "threads", "Narrow with --status.")


def concern_list(result: Sequence[Mapping[str, Any]]) -> str:
    """One line for each concern."""
    lines = [
        _line(
            f"{c['concern_id']} {c.get('status') or '-'} {c.get('raised_by') or '-'}: "
            f"{_clip(c.get('title'), 90)}"
        )
        for c in result
    ]
    return _listing(lines, "concerns", "Narrow with --status.")


def lesson_queue(result: Sequence[Mapping[str, Any]]) -> str:
    """One line for each lesson that waits for a decision."""
    lines = [
        _line(
            f"{e['id']} {e.get('status') or '-'} {e.get('author') or '-'}: "
            f"{_clip(e.get('title'), 90)}" + (" [rules]" if e.get("touches_rules") else "")
        )
        for e in result
    ]
    out = _listing(lines, "lessons waiting", "All: agentplane --json knowledge queue")
    return out + "\nFull text: agentplane --json knowledge queue" if lines else out


def lesson_log(result: Sequence[Mapping[str, Any]]) -> str:
    """One line for each lesson action, newest first. The first word is the id undo takes."""
    lines = [
        _line(
            f"{a.get('id')} {str(a.get('at') or '')[:16]} {a.get('action')} "
            f"{a.get('target') or a.get('undoes') or '-'} by {a.get('by') or '-'}: "
            f"{_clip(a.get('reason'), 70)}"
        )
        for a in result
    ]
    return _listing(lines, "actions", "All: agentplane --json knowledge log")


def thread_show(result: Mapping[str, Any]) -> str:
    """Earlier messages on one line each, the last one in full and quoted."""
    out = [
        _line(
            f"{result['thread_id']} {result['kind']} {result['from_agent']} -> "
            f"{result['to_agent']} [{result['status']}]"
        )
    ]
    messages = result.get("messages") or []
    out += [
        _line(f"{m['author']} {m['status_line']}: {_clip(m['body'], 120)}", "  ")
        for m in messages[:-1]
    ]
    for last in messages[-1:]:
        out.append(_line(f"{last['author']} {last['status_line']}:"))
        out += [f"{_QUOTE}{visible(line)}" for line in str(last["body"]).splitlines()]
    decision = str(result.get("decision") or "")
    if result["status"] == "closed" and decision:
        out.append(_line(f"closed: {_clip(decision, 200)}"))
    return "\n".join(out)
