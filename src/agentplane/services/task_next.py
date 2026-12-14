"""Who acts next on a task, and what that actor does, by the task's state.

One rule set for the board and the task page (``next_action``) and for the ``next:`` lines
the CLI prints. It names the actor, not "you": a board is read by every agent.
"""

from __future__ import annotations

_ACTION = {
    "intake": "assigns an owner",
    "assigned": "writes the plan",
    "planning": "writes the plan",
    "plan_review": "checks the plan and asks the human to approve Gate 1",
    "in_review": "reviews the work",
    "final_gate": "asks the human to approve Gate 2",
    "blocked": "unblocks the task",
}


def actor_for(
    state: str, *, worker: str, master: str, reviewer: str = "", review_actor: str = ""
) -> str:
    """The agent who acts next in ``state``; empty when nobody does (done, cancelled).

    In review, ``review_actor`` is the agent the review still waits for (the same one the
    next: lines name), so the board and the next: lines agree.
    """
    if state == "intake" or state == "plan_review" or state == "final_gate":
        return master
    if state == "blocked":
        return master
    if state in ("assigned", "planning", "in_progress"):
        return worker
    if state == "in_review":
        return review_actor or reviewer or master
    return ""


def next_action_for(
    state: str, *, worker: str, master: str, reviewer: str = "", review_actor: str = ""
) -> str:
    """One short sentence for the board, such as ``a worker does the work``; empty when none."""
    actor = actor_for(
        state, worker=worker, master=master, reviewer=reviewer, review_actor=review_actor
    )
    if not actor:
        return ""
    if state in ("assigned", "planning", "in_progress") and not worker:
        return ""
    if state == "in_progress":
        return f"approved; {actor} can start"
    if state not in _ACTION:
        return ""
    return f"{actor} {_ACTION[state]}"
