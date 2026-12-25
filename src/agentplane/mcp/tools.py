"""MCP tool catalogue: every action and argument a client needs, declared in the schema.

The schemas stay flat (no ``oneOf``) because clients differ in what they accept at the top level.
Which arguments belong to which action is written in the tool description.
"""

from __future__ import annotations

from typing import Any

from agentplane.domain.knowledge import KINDS
from agentplane.domain.talk import REPLY_STATUSES
from agentplane.domain.tickets import TICKET_STATES
from agentplane.domain.workflow import GOAL_STATUSES, TASK_STATES

__all__ = ["MCP_TOOLS"]


def _string(description: str, *, enum: tuple[str, ...] | None = None) -> dict[str, Any]:
    prop: dict[str, Any] = {"type": "string", "description": description}
    if enum:
        prop["enum"] = list(enum)
    return prop


def _strings(description: str) -> dict[str, Any]:
    return {"type": "array", "items": {"type": "string"}, "description": description}


_AGENT_ID = _string(
    "Your registered agent id. Required unless the session is already bound to an agent."
)


def _tool(
    name: str,
    description: str,
    *,
    actions: tuple[str, ...] = (),
    properties: dict[str, Any] | None = None,
    required: tuple[str, ...] = (),
) -> dict[str, Any]:
    props: dict[str, Any] = {}
    if actions:
        props["action"] = _string("What to do.", enum=actions)
    props.update(properties or {})
    props["agent_id"] = _AGENT_ID
    schema: dict[str, Any] = {"type": "object", "properties": props}
    if actions:
        schema["required"] = ["action"]
    if required:
        schema["required"] = list(required)
    return {"name": name, "description": description, "inputSchema": schema}


MCP_TOOLS: tuple[dict[str, Any], ...] = (
    _tool(
        "plane_ask",
        "Ask or order an agent, and answer. Actions: ask (to_agent, question; optional options, "
        "order); reply (thread_id, status, body; eta_minutes when status is working; optional "
        "choice); list (optional target_agent); close (thread_id; optional note). Acknowledge "
        "anything addressed to you at once with reply.",
        actions=("ask", "reply", "list", "close"),
        properties={
            "to_agent": _string("ask: the agent to ask."),
            "question": _string("ask: the question or order."),
            "options": _strings("ask: choices the answer must be one of."),
            "order": {
                "type": "boolean",
                "description": "ask: true sends an order (parent, master or human only).",
            },
            "thread_id": _string("reply, close: the thread."),
            "status": _string("reply: where you are.", enum=REPLY_STATUSES),
            "body": _string("reply: the answer, or what you will do."),
            "eta_minutes": {
                "type": "number",
                "description": "reply: minutes until done. Required when status is working.",
            },
            "choice": _string("reply: one of the thread's options."),
            "target_agent": _string("list: threads of this agent. Default: you."),
            "note": _string("close: the decision."),
        },
    ),
    _tool(
        "plane_ticket",
        "List tickets, raise a concern to QA, or (master only) return a ticket to triaged or "
        "defer it. Actions: list (optional state, owner); raise_concern (title; optional body, "
        "module, evidence); unassign (ticket_id; optional note); defer (ticket_id, reason).",
        actions=("list", "raise_concern", "unassign", "defer"),
        properties={
            "state": _string("list: only this state.", enum=TICKET_STATES),
            "owner": _string("list: only this owner's tickets."),
            "title": _string("raise_concern: one-line summary."),
            "body": _string("raise_concern: what is wrong."),
            "module": _string("raise_concern: the affected module."),
            "evidence": _strings("raise_concern: path:line references."),
            "ticket_id": _string("unassign, defer: the ticket."),
            "note": _string("unassign: optional note."),
            "reason": _string("defer: why the ticket waits; required."),
        },
    ),
    _tool(
        "plane_task",
        "Read tasks, submit plans, create and list goals. Actions: list (optional state, "
        "assignee); board; submit_plan (task_id, summary, parts, steps, inputs, outputs, "
        "test_plan, "
        "files_to_touch; optional risks, no_code_changes, require_spec; the plan's author is "
        "you); create_goal (title; optional description, priority, acceptance, parent_id, "
        "owner); list_goals (optional status).",
        actions=("list", "board", "submit_plan", "create_goal", "list_goals"),
        properties={
            "title": _string("create_goal: the goal, one line."),
            "description": _string("create_goal: the detail."),
            "priority": {"type": "integer", "description": "create_goal: default 2."},
            "acceptance": _strings("create_goal: acceptance criteria."),
            "parent_id": _string("create_goal: id of the parent goal."),
            "owner": _string("create_goal: who the goal is for, not the caller. Default: human."),
            "status": _string("list_goals: only this status.", enum=GOAL_STATUSES),
            "state": _string("list: only this state.", enum=TASK_STATES),
            "assignee": _string("list: only this agent's tasks."),
            "task_id": _string("submit_plan: the task."),
            "summary": _string("submit_plan: what the plan does."),
            "steps": {
                "type": "array",
                "items": {},
                "description": "submit_plan: the steps. Objects when require_spec is true.",
            },
            "inputs": _strings("submit_plan: what the work reads."),
            "outputs": _strings("submit_plan: what the work produces."),
            "test_plan": _strings("submit_plan: how the work is checked."),
            "files_to_touch": _strings("submit_plan: paths the work changes."),
            "risks": _strings("submit_plan: what could go wrong."),
            "parts": {
                "type": "object",
                "description": (
                    "submit_plan: the five plain parts, one sentence each: for_you, notice, "
                    "risk_and_undo, proof, not_included."
                ),
            },
            "no_code_changes": {
                "type": "boolean",
                "description": "submit_plan: true when no file changes.",
            },
            "require_spec": {
                "type": "boolean",
                "description": "submit_plan: true checks every step as a work spec.",
            },
        },
    ),
    _tool(
        "plane_bus",
        "The project event bus. Actions: sync (your new events, tasks and gates; advance marks "
        "them read); publish (summary; optional to_agent, channel, kind).",
        actions=("sync", "publish"),
        properties={
            "advance": {"type": "boolean", "description": "sync: mark the events as read."},
            "summary": _string("publish: the message."),
            "to_agent": _string("publish: recipient. Default: all."),
            "channel": _string("publish: default chat."),
            "kind": _string("publish: event kind. Default chat.note."),
            "wake": {
                "type": "boolean",
                "description": (
                    "publish: wake waiting listeners (broadcasts require human or master)."
                ),
            },
        },
    ),
    _tool("plane_master", "Monitor view of the agents. Action: status.", actions=("status",)),
    _tool("plane_health", "Project health: the same object as the controller status."),
    _tool(
        "plane_knowledge",
        "Propose a knowledge entry. Action: propose. title, summary and evidence are required; "
        "kind is optional. The result says candidate: saved, known or not_saved.",
        actions=("propose",),
        properties={
            "title": _string("propose: what was learned, one line. Required."),
            "summary": _string("propose: the detail. Required."),
            "evidence": _strings(
                "propose: required. Repository files that show it, such as src/x.py "
                "or src/x.py:10-12."
            ),
            "kind": _string("propose: optional. Default gotcha.", enum=KINDS),
        },
    ),
    _tool(
        "plane_search",
        "Search this repository's index by words, and by meaning when a local model is ready. "
        "Use it before reading many files. Returns file paths and line ranges, not file text. "
        "indexed is false when there is no index yet.",
        properties={
            "query": _string("What to look for. Words the code uses work best. Required."),
            "module": _string("Rank this module's files higher."),
            "limit": {"type": "integer", "description": "Most hits, 1 to 50. Default 10."},
        },
        required=("query",),
    ),
    _tool(
        "plane_context",
        "Build a budgeted context pack for a module, role, or task.",
        properties={
            "module": _string("Module to build the pack for."),
            "role": _string("Role to build the pack for."),
            "task": _string("Task id to build the pack for."),
            "budget": {"type": "integer", "description": "Token budget. Default 4000."},
            "project_id": _string("Must match the bound project."),
        },
    ),
)
