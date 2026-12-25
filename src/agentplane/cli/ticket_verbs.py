"""``agentplane ticket`` lifecycle verbs over ``TicketDesk`` (docs/design/cli.md).

``TicketDesk`` decides who may do each step (QA agent, master, owner, human).
"""

from __future__ import annotations

import argparse
from typing import Any

from agentplane.cli.verbs import AddParser, json_object, minutes_value
from agentplane.domain.tickets import CONCERN_STATUSES, SEVERITIES
from agentplane.services.tickets import TicketDesk
from agentplane.services.workflow import WorkflowEngine

__all__ = ["add_parsers", "run"]

_PRIORITY = {"blocker": 0, "major": 1}


def add_parsers(add: AddParser, sub: Any) -> None:
    """Register the lifecycle verbs on the ``ticket`` subparsers."""

    def verb(name: str, help_text: str, *, ident: bool = True) -> argparse.ArgumentParser:
        parser = add(sub, name, help=help_text)
        if ident:
            parser.add_argument("--id", required=True)
        return parser

    sp = verb("concerns", "List concerns", ident=False)
    sp.add_argument("--status", default="open", choices=(*CONCERN_STATUSES, "all"))

    sp = verb("accept-concern", "QA or master: turn a concern into a ticket")
    sp.add_argument("--severity", required=True, choices=SEVERITIES)
    sp.add_argument("--title", default=None)
    sp.add_argument("--body", default=None)
    sp.add_argument("--evidence", nargs="*", default=[])
    sp.add_argument("--note", default="")

    sp = verb("decline-concern", "QA: decline a concern")
    sp.add_argument("--reason", required=True)

    sp = verb("report", "QA or master: file a ticket", ident=False)
    sp.add_argument("--title", required=True)
    sp.add_argument("--severity", required=True, choices=SEVERITIES)
    sp.add_argument("--body", default="")
    sp.add_argument("--module", default=None)
    sp.add_argument("--evidence", nargs="*", default=[])

    sp = verb("triage", "Master: record root cause and acceptance")
    sp.add_argument("--root-cause", required=True)
    sp.add_argument("--acceptance", nargs="+", required=True)
    sp.add_argument("--severity", default=None, choices=SEVERITIES)
    sp.add_argument("--module", default=None)
    sp.add_argument("--owner", default=None)
    sp.add_argument("--note", default="")

    sp = verb("assign", "Master: assign an owner")
    sp.add_argument("--owner", required=True)
    sp.add_argument("--note", default="")

    sp = verb("unassign", "Master: return the ticket to triaged with no owner")
    sp.add_argument("--note", default="")

    sp = verb("defer", "Master: park the ticket until a later release")
    sp.add_argument("--reason", required=True)

    for name, help_text in (("start", "Owner: start fixing"), ("eta", "Owner: post a new ETA")):
        sp = verb(name, help_text)
        sp.add_argument(
            "--eta", type=minutes_value, required=True, help="Minutes until fixed (5 or 5m)"
        )
        sp.add_argument("--note", default="")

    sp = verb("fixed", "Owner: hand the fix to QA")
    sp.add_argument("--note", required=True)
    sp.add_argument("--files", nargs="*", default=[])
    sp.add_argument("--knowledge-json", type=json_object, default=None)

    sp = verb("verify", "QA: record whether the fix passed")
    result = sp.add_mutually_exclusive_group(required=True)
    result.add_argument("--passed", action="store_true")
    result.add_argument("--failed", action="store_true")
    sp.add_argument("--note", required=True)

    sp = verb("close", "Master: close a verified ticket")
    sp.add_argument("--note", default="")

    sp = verb("reject", "Reject a ticket")
    sp.add_argument("--reason", required=True)

    sp = verb("duplicate", "Mark a ticket as a duplicate")
    sp.add_argument("--of", required=True)

    sp = verb("promote", "Master: open an SDLC task for a ticket")
    sp.add_argument("--role", default="coding")
    sp.add_argument("--paths", nargs="*", default=[])
    sp.add_argument("--for-you", default="", help="For the human, at most 3 sentences")


def _promote(args: argparse.Namespace, desk: TicketDesk, wf: WorkflowEngine, actor: str) -> Any:
    ticket = desk.check_promotable(args.id, actor)
    task = wf.create_task(
        f"[{args.id}] {ticket['title']}",
        f"{ticket.get('body') or ''}\n\nRoot cause: {ticket.get('root_cause') or '-'}\n"
        f"Acceptance: {'; '.join(ticket.get('acceptance') or [])}",
        for_you=args.for_you,
        role=args.role,
        module=ticket.get("module"),
        owned_paths=list(args.paths),
        priority=_PRIORITY.get(ticket["severity"], 2),
        created_by=actor,
    )
    return {"task": task, "ticket": desk.link_task(args.id, actor, task["task_id"])}


def run(args: argparse.Namespace, desk: TicketDesk, wf: WorkflowEngine, *, actor: str) -> Any:
    """Run one lifecycle verb. ``actor`` is empty only for ``concerns``."""
    verb = args.tk_cmd
    if verb == "concerns":
        return desk.list_concerns(status=None if args.status == "all" else args.status)

    if verb == "accept-concern":
        return desk.accept_concern(
            args.id,
            actor,
            severity=args.severity,
            evidence=list(args.evidence),
            title=args.title,
            body=args.body,
            note=args.note,
        )
    if verb == "decline-concern":
        return desk.decline_concern(args.id, actor, reason=args.reason)
    if verb == "report":
        return desk.report(
            actor,
            args.title,
            body=args.body,
            severity=args.severity,
            module=args.module,
            evidence=list(args.evidence),
        )
    if verb == "triage":
        return desk.triage(
            args.id,
            actor,
            root_cause=args.root_cause,
            acceptance=list(args.acceptance),
            severity=args.severity,
            module=args.module,
            owner=args.owner,
            note=args.note,
        )
    if verb == "assign":
        return desk.assign(args.id, actor, args.owner, note=args.note)
    if verb == "unassign":
        return desk.unassign(args.id, actor, note=args.note)
    if verb == "defer":
        return desk.defer(args.id, actor, reason=args.reason)
    if verb == "start":
        return desk.start(args.id, actor, eta_minutes=args.eta, note=args.note)
    if verb == "eta":
        return desk.update_eta(args.id, actor, eta_minutes=args.eta, note=args.note)
    if verb == "fixed":
        return desk.mark_fixed(
            args.id,
            actor,
            note=args.note,
            changed_files=list(args.files),
            knowledge=args.knowledge_json,
        )
    if verb == "verify":
        return desk.verify(args.id, actor, passed=args.passed, note=args.note)
    if verb == "close":
        return desk.close(args.id, actor, note=args.note)
    if verb == "reject":
        return desk.reject(args.id, actor, reason=args.reason)
    if verb == "duplicate":
        return desk.mark_duplicate(args.id, actor, of_ticket=args.of)
    return _promote(args, desk, wf, actor)
