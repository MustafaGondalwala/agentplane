"""Ticket desk: concerns, tickets, the fix lifecycle, nudges and the inbox views.

Ported from the origin ``tickets.TicketDesk``. Three deliberate changes:

- ``qa_agent`` has no built-in default (see ``roles.qa_agent``).
- Services take the state directory explicitly and the knowledge port by injection.
- Every SQL statement is in ``storage/repositories/tickets.py``.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Sequence
from datetime import timedelta
from pathlib import Path
from typing import Any

from agentplane.domain.knowledge import closing_report
from agentplane.domain.modules import (
    ModuleMap,
    ModuleMapError,
    parse_modules,
    strip_line_suffix,
)
from agentplane.domain.talk import HUMAN
from agentplane.domain.tickets import SEVERITIES, TERMINAL_STATES, TICKET_STATES
from agentplane.services import bus
from agentplane.services.clock import Clock, clip, hhmm, iso, new_id, parse_iso, utc_now
from agentplane.services.ports import KnowledgeSink
from agentplane.services.roles import is_moderator, master_address, qa_agent
from agentplane.storage.db import database_file, read_connection, write_connection
from agentplane.storage.repo_paths import is_inside
from agentplane.storage.repositories import agents as repo_agents
from agentplane.storage.repositories import tickets as repo
from agentplane.storage.repositories import workflow as workflow_repo
from agentplane.storage.repositories.settings import get_setting

__all__ = ["TicketDesk", "follow_task", "inbox_items", "waiting_items"]

_OPEN_STATES: tuple[str, ...] = tuple(s for s in TICKET_STATES if s not in TERMINAL_STATES)
# What an owner leaves behind: no owner, no ETA, no pending nudge.
_NO_OWNER: dict[str, Any] = {
    "owner": None,
    "assigned_at": None,
    "eta_at": None,
    "nudged_ack": 0,
    "nudged_eta": 0,
}
_ENDED_TASK_STATES: tuple[str, ...] = ("done", "cancelled")
_WORKING_TASK_STATES: tuple[str, ...] = ("in_progress", "in_review", "final_gate")
_PLANNING_TASK_STATES: tuple[str, ...] = ("assigned", "planning", "plan_review")
_LINK_NOTE = "promoted to task {}"
_SHORT_ID = re.compile(r"^T-(\d+)$", re.IGNORECASE)


def _norm_list(items: Sequence[Any] | None) -> list[str]:
    return [str(x).strip() for x in (items or []) if str(x).strip()]


def _require_path(state_dir: Path) -> Path:
    if not isinstance(state_dir, Path):
        raise TypeError(
            f"state_dir must be an explicit pathlib.Path, got {type(state_dir).__name__}"
        )
    return state_dir


def _who_was_told(qa: str | None, raised_by: str) -> dict[str, str | None]:
    if qa is None:
        notice = (
            "No QA agent is set, so nobody was told. "
            "Set one with: agentplane settings set qa_agent <id>"
        )
    elif qa == raised_by:
        notice = "You are the QA agent, so no message was sent."
    else:
        return {"notified": qa, "notice": f"Told the QA agent {qa!r}."}
    return {"notified": None, "notice": notice}


class TicketDesk:
    """Ticket and concern lifecycle over one plane database."""

    def __init__(
        self,
        state_dir: Path,
        *,
        knowledge: KnowledgeSink,
        clock: Clock = utc_now,
        repo_path: Path | None = None,
    ) -> None:
        self.state_dir = _require_path(state_dir)
        self.repo_path = repo_path
        self._knowledge = knowledge
        self._clock = clock

    # -- helpers --------------------------------------------------------------------------------

    def _now(self) -> str:
        return iso(self._clock())

    def _require_qa(self, conn: sqlite3.Connection, actor: str, what: str) -> None:
        qa = qa_agent(conn)
        allowed = {HUMAN} | ({qa} if qa else set())
        if actor not in allowed:
            raise PermissionError(f"only the QA agent ({qa or 'not set'}) or a human can {what}")

    @staticmethod
    def _require_filer(conn: sqlite3.Connection, actor: str, what: str) -> None:
        """Filing is open to every role-qa agent and master, not only the ``qa_agent`` one."""
        qa = qa_agent(conn)
        agent = repo_agents.get_agent(conn, actor)
        if is_moderator(conn, actor) or actor == qa or (agent and agent["role"] == "qa"):
            return
        raise PermissionError(
            f"only an agent with role qa, a master, the QA agent ({qa or 'not set'}) "
            f"or a human can {what}"
        )

    @staticmethod
    def _require_moderator(conn: sqlite3.Connection, actor: str, what: str) -> None:
        if not is_moderator(conn, actor):
            raise PermissionError(f"only a master or a human can {what}")

    @staticmethod
    def _ticket(conn: sqlite3.Connection, ticket_id: str) -> dict[str, Any]:
        """Find a ticket by its long id (tkt_...) or its short id (T-12, any case)."""
        key = str(ticket_id).strip()
        short = _SHORT_ID.match(key)
        if short:
            digits = short.group(1)
            # Longer numbers do not fit the database, so no ticket can have them.
            row = repo.get_ticket_by_short_n(conn, int(digits)) if len(digits) <= 18 else None
            if row is None:
                raise KeyError(f"unknown ticket: {key} (no ticket has that short id)")
            return row
        row = repo.get_ticket(conn, key)
        if row is None:
            raise KeyError(f"unknown ticket: {ticket_id}")
        return row

    @staticmethod
    def _concern(conn: sqlite3.Connection, concern_id: str) -> dict[str, Any]:
        row = repo.get_concern(conn, concern_id)
        if row is None:
            raise KeyError(f"unknown concern: {concern_id}")
        return row

    @staticmethod
    def _refuse_while_task_open(conn: sqlite3.Connection, tk: dict[str, Any], what: str) -> None:
        """A linked ticket moves with its task, so no verb may step around the task's gates."""
        task_id = tk.get("task_id")
        task = workflow_repo.get_task(conn, task_id) if task_id else None
        if task is not None and task["state"] not in _ENDED_TASK_STATES:
            raise ValueError(
                f"cannot {what} {tk['ticket_id']}: it follows task {task_id}, which is "
                f"{task['state']}. Work on the task instead"
            )

    def _eta_iso(self, eta_minutes: float | None) -> str:
        if eta_minutes is None or str(eta_minutes).strip() == "" or float(eta_minutes) <= 0:
            raise ValueError("eta_minutes (> 0) is required: say when the fix will be ready")
        return iso(self._clock() + timedelta(minutes=float(eta_minutes)))

    def _move(
        self,
        conn: sqlite3.Connection,
        tk: dict[str, Any],
        actor: str,
        to_state: str,
        note: str,
        *,
        allowed_from: tuple[str, ...],
        sets: dict[str, Any] | None = None,
    ) -> None:
        if tk["state"] not in allowed_from:
            raise ValueError(
                f"{tk['ticket_id']} is {tk['state']!r}; {to_state!r} needs one of {allowed_from}"
            )
        now = self._now()
        fields: dict[str, Any] = {"state": to_state, "updated_at": now, **(sets or {})}
        repo.update_ticket_fields(conn, tk["ticket_id"], fields)
        repo.insert_ticket_event(
            conn,
            ticket_id=tk["ticket_id"],
            actor=actor,
            from_state=tk["state"],
            to_state=to_state,
            note=note or "",
            created_at=now,
        )
        tk.update(fields)

    def _notify(
        self,
        conn: sqlite3.Connection,
        actor: str,
        to_agent: str | None,
        tk: dict[str, Any],
        kind: str,
        text: str,
        *,
        wake: bool,
    ) -> None:
        if not to_agent or to_agent == actor:
            return
        bus.publish(
            conn,
            channel="ticket" if wake else "chat",
            from_agent=actor,
            to_agent=to_agent,
            kind=kind,
            summary=f"[{tk['ticket_id']}|{tk['severity']}] {clip(text)}",
            payload={
                "ticket_id": tk["ticket_id"],
                "state": tk["state"],
                "module": tk.get("module"),
            },
            now=self._now(),
        )

    def _module_map_paths(self) -> tuple[Path, ...]:
        paths: list[Path] = []
        if self.repo_path is not None:
            paths.append(self.repo_path / ".agentplane" / "modules.toml")
        paths.append(self.state_dir / "modules.toml")
        return tuple(paths)

    def _load_module_map(self) -> ModuleMap | None:
        for path in self._module_map_paths():
            if not path.is_file() or not is_inside(path.parent, path):
                continue
            try:
                return parse_modules(path.read_text(encoding="utf-8"))
            except ModuleMapError as exc:
                raise ValueError(
                    f"{path} is invalid ({exc}). next: fix {path.name} and file the ticket again"
                ) from exc
        return None

    def _resolve_module(self, module: str | None, evidence: list[str]) -> str:
        """Every ticket stores a module. A missing map keeps an explicit name."""
        explicit = str(module).strip() if module else ""
        module_map = self._load_module_map()
        if module_map is None:
            return explicit or "general"
        if explicit:
            if explicit == "general" or module_map.get(explicit) is not None:
                return explicit
            raise ValueError(
                f"module {explicit!r} is not in modules.toml. "
                "next: use a name from that file, or general"
            )
        for path in evidence:
            found = module_map.primary(strip_line_suffix(path))
            if found:
                return found
        return "general"

    def _insert_ticket(
        self,
        conn: sqlite3.Connection,
        *,
        reporter: str,
        title: str,
        body: str,
        severity: str,
        evidence: list[str],
        module: str | None,
        origin_concern_id: str | None = None,
    ) -> dict[str, Any]:
        if severity not in SEVERITIES:
            raise ValueError(f"severity must be one of {SEVERITIES}")
        if not title.strip():
            raise ValueError("title is required")
        if not evidence:
            raise ValueError("a ticket needs evidence (file paths, ids, log lines, measurements)")
        module = self._resolve_module(module, evidence)
        ticket_id = new_id("tkt")
        now = self._now()
        repo.insert_ticket(
            conn,
            ticket_id=ticket_id,
            title=title.strip(),
            body=body.strip(),
            severity=severity,
            module=module,
            evidence_json=json.dumps(evidence),
            reporter=reporter,
            origin_concern_id=origin_concern_id,
            now=now,
        )
        repo.insert_ticket_event(
            conn,
            ticket_id=ticket_id,
            actor=reporter,
            from_state=None,
            to_state="reported",
            note="filed" + (f" from concern {origin_concern_id}" if origin_concern_id else ""),
            created_at=now,
        )
        tk = self._ticket(conn, ticket_id)
        self._notify(
            conn,
            reporter,
            master_address(conn),
            tk,
            "ticket.reported",
            f"needs triage: {title}",
            wake=True,
        )
        return tk

    def _assign_in_conn(
        self, conn: sqlite3.Connection, tk: dict[str, Any], actor: str, owner: str, note: str
    ) -> None:
        owner = owner.strip()
        if not owner:
            raise ValueError("owner is required")
        self._refuse_while_task_open(conn, tk, "assign")
        self._move(
            conn,
            tk,
            actor,
            "assigned",
            note or f"assigned to {owner}",
            allowed_from=("triaged", "assigned", "fixing"),
            sets={
                "owner": owner,
                "assigned_at": self._now(),
                "eta_at": None,
                "nudged_ack": 0,
                "nudged_eta": 0,
            },
        )
        acceptance = "; ".join(tk.get("acceptance") or [])
        self._notify(
            conn,
            actor,
            owner,
            tk,
            "ticket.assigned",
            f"fix: {tk['title']} | root cause: {tk.get('root_cause') or '-'} | "
            f"done when: {acceptance} | acknowledge: start with eta_minutes",
            wake=True,
        )

    # -- concerns -------------------------------------------------------------------------------

    def concerns(self, *, status: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        """Return concerns, newest first, optionally with one status.

        A project with no database yet has no concerns, so this answers an empty list.
        """
        if not database_file(self.state_dir).is_file():
            return []
        with read_connection(self.state_dir) as conn:
            return repo.concerns_by_status(conn, status=status, limit=limit)

    def raise_concern(
        self,
        raised_by: str,
        title: str,
        body: str = "",
        *,
        evidence: list[str] | None = None,
        module: str | None = None,
        severity_hint: str | None = None,
    ) -> dict[str, Any]:
        """Record a concern for QA.

        The result adds ``notified`` (the agent told, or None) and ``notice``, a sentence
        that says who was told or what to do so that someone is.
        """
        raised_by = (raised_by or "").strip()
        if not raised_by or not (title or "").strip():
            raise ValueError("raised_by and title are required")
        if severity_hint and severity_hint not in SEVERITIES:
            raise ValueError(f"severity_hint must be one of {SEVERITIES}")
        if module:
            # Refuse an unknown module now, the same way triage does, not when QA accepts it.
            module = self._resolve_module(module, [])
        concern_id = new_id("cnc")
        with write_connection(self.state_dir) as conn:
            repo.insert_concern(
                conn,
                concern_id=concern_id,
                raised_by=raised_by,
                title=title.strip(),
                body=(body or "").strip(),
                module=module,
                severity_hint=severity_hint,
                evidence_json=json.dumps(_norm_list(evidence)),
                now=self._now(),
            )
            qa = qa_agent(conn)
            if qa and qa != raised_by:
                bus.publish(
                    conn,
                    channel="ticket",
                    from_agent=raised_by,
                    to_agent=qa,
                    kind="concern.raised",
                    summary=f"[{concern_id}] {clip(title)} — accept (file ticket) or decline",
                    payload={
                        "concern_id": concern_id,
                        "module": module,
                        "severity_hint": severity_hint,
                    },
                    now=self._now(),
                )
            concern = self._concern(conn, concern_id)
        return {**concern, **_who_was_told(qa, raised_by)}

    def accept_concern(
        self,
        concern_id: str,
        actor: str,
        *,
        severity: str,
        evidence: list[str] | None = None,
        title: str | None = None,
        body: str | None = None,
        note: str = "",
    ) -> dict[str, Any]:
        with write_connection(self.state_dir) as conn:
            self._require_filer(conn, actor, "accept a concern")
            concern = self._concern(conn, concern_id)
            if concern["status"] != "open":
                raise ValueError(f"{concern_id} is already {concern['status']}")
            merged = _norm_list(concern["evidence"]) + [
                e for e in _norm_list(evidence) if e not in concern["evidence"]
            ]
            ticket = self._insert_ticket(
                conn,
                reporter=actor,
                title=title or concern["title"],
                body=body
                if body is not None
                else (concern["body"] + (f"\n\nQA note: {note}" if note else "")),
                severity=severity,
                evidence=merged,
                module=concern["module"],
                origin_concern_id=concern_id,
            )
            repo.set_concern_accepted(
                conn,
                concern_id,
                decided_by=actor,
                decision_note=note,
                ticket_id=ticket["ticket_id"],
                now=self._now(),
            )
            self._notify(
                conn,
                actor,
                concern["raised_by"],
                ticket,
                "concern.accepted",
                f"your concern {concern_id} is now ticket {ticket['ticket_id']}",
                wake=False,
            )
            return {"concern": self._concern(conn, concern_id), "ticket": ticket}

    def decline_concern(self, concern_id: str, actor: str, *, reason: str) -> dict[str, Any]:
        if not (reason or "").strip():
            raise ValueError("reason is required to decline a concern")
        with write_connection(self.state_dir) as conn:
            self._require_qa(conn, actor, "decline a concern")
            concern = self._concern(conn, concern_id)
            if concern["status"] != "open":
                raise ValueError(f"{concern_id} is already {concern['status']}")
            repo.set_concern_declined(
                conn,
                concern_id,
                decided_by=actor,
                decision_note=reason.strip(),
                now=self._now(),
            )
            if concern["raised_by"] != actor:
                bus.publish(
                    conn,
                    channel="chat",
                    from_agent=actor,
                    to_agent=concern["raised_by"],
                    kind="concern.declined",
                    summary=f"[{concern_id}] declined: {clip(reason)}",
                    payload={"concern_id": concern_id},
                    now=self._now(),
                )
            return self._concern(conn, concern_id)

    def list_concerns(
        self, *, status: str | None = "open", limit: int = 50
    ) -> list[dict[str, Any]]:
        if not database_file(self.state_dir).is_file():
            return []
        with read_connection(self.state_dir) as conn:
            return repo.concerns_by_status(conn, status=status or None, limit=limit)

    # -- ticket lifecycle -----------------------------------------------------------------------

    def report(
        self,
        actor: str,
        title: str,
        body: str = "",
        *,
        severity: str,
        evidence: list[str] | None = None,
        module: str | None = None,
    ) -> dict[str, Any]:
        with write_connection(self.state_dir) as conn:
            self._require_filer(conn, actor, "file a ticket (others: raise a concern to QA)")
            return self._insert_ticket(
                conn,
                reporter=actor,
                title=title,
                body=body or "",
                severity=severity,
                evidence=_norm_list(evidence),
                module=module,
            )

    def triage(
        self,
        ticket_id: str,
        actor: str,
        *,
        root_cause: str,
        acceptance: list[str] | None = None,
        severity: str | None = None,
        module: str | None = None,
        owner: str | None = None,
        note: str = "",
    ) -> dict[str, Any]:
        if not (root_cause or "").strip():
            raise ValueError("root_cause analysis is required to triage")
        acc = _norm_list(acceptance)
        if not acc:
            raise ValueError("acceptance criteria are required to triage")
        if severity and severity not in SEVERITIES:
            raise ValueError(f"severity must be one of {SEVERITIES}")
        with write_connection(self.state_dir) as conn:
            self._require_moderator(conn, actor, "triage a ticket")
            tk = self._ticket(conn, ticket_id)
            ticket_id = tk["ticket_id"]
            sets: dict[str, Any] = {
                "root_cause": root_cause.strip(),
                "acceptance_json": json.dumps(acc),
            }
            if severity:
                sets["severity"] = severity
            if module:
                sets["module"] = self._resolve_module(module, [])
            self._move(
                conn,
                tk,
                actor,
                "triaged",
                note or "triaged",
                allowed_from=("reported", "triaged", "deferred"),
                sets=sets,
            )
            if owner:
                self._assign_in_conn(conn, tk, actor, owner, note)
            return self._ticket(conn, ticket_id)

    def assign(self, ticket_id: str, actor: str, owner: str, *, note: str = "") -> dict[str, Any]:
        with write_connection(self.state_dir) as conn:
            self._require_moderator(conn, actor, "assign a ticket")
            tk = self._ticket(conn, ticket_id)
            ticket_id = tk["ticket_id"]
            self._assign_in_conn(conn, tk, actor, owner, note)
            return self._ticket(conn, ticket_id)

    def unassign(self, ticket_id: str, actor: str, *, note: str = "") -> dict[str, Any]:
        """Return an assigned or fixing ticket to triaged with no owner (its owner has left)."""
        with write_connection(self.state_dir) as conn:
            self._require_moderator(conn, actor, "unassign a ticket")
            tk = self._ticket(conn, ticket_id)
            ticket_id = tk["ticket_id"]
            self._refuse_while_task_open(conn, tk, "unassign")
            self._move(
                conn,
                tk,
                actor,
                "triaged",
                note or "unassigned",
                allowed_from=("assigned", "fixing"),
                sets=dict(_NO_OWNER),
            )
            return self._ticket(conn, ticket_id)

    def defer(self, ticket_id: str, actor: str, *, reason: str) -> dict[str, Any]:
        """Park a ticket until a later release, with no owner; the reason stays in its history."""
        if not (reason or "").strip():
            raise ValueError("reason is required: say why the ticket waits")
        with write_connection(self.state_dir) as conn:
            self._require_moderator(conn, actor, "defer a ticket")
            tk = self._ticket(conn, ticket_id)
            ticket_id = tk["ticket_id"]
            self._refuse_while_task_open(conn, tk, "defer")
            self._move(
                conn,
                tk,
                actor,
                "deferred",
                reason.strip(),
                allowed_from=("reported", "triaged", "assigned", "fixing"),
                sets=dict(_NO_OWNER),
            )
            return self._ticket(conn, ticket_id)

    def start(
        self, ticket_id: str, actor: str, *, eta_minutes: float | None = None, note: str = ""
    ) -> dict[str, Any]:
        eta_at = self._eta_iso(eta_minutes)
        with write_connection(self.state_dir) as conn:
            tk = self._ticket(conn, ticket_id)
            ticket_id = tk["ticket_id"]
            if actor != tk["owner"]:
                raise PermissionError(f"only the owner ({tk['owner']}) can start {ticket_id}")
            self._refuse_while_task_open(conn, tk, "start")
            self._move(
                conn,
                tk,
                actor,
                "fixing",
                (note or "started") + f" (ETA {hhmm(eta_at)})",
                allowed_from=("assigned",),
                sets={"eta_at": eta_at, "nudged_eta": 0},
            )
            message = f"{actor} started, ETA {hhmm(eta_at)}: {tk['title']}"
            self._notify(
                conn, actor, master_address(conn), tk, "ticket.fixing", message, wake=False
            )
            self._notify(conn, actor, tk["reporter"], tk, "ticket.fixing", message, wake=False)
            return self._ticket(conn, ticket_id)

    def update_eta(
        self, ticket_id: str, actor: str, *, eta_minutes: float | None, note: str = ""
    ) -> dict[str, Any]:
        """The owner posts an ETA: a queued acknowledgement, or a new ETA while fixing."""
        eta_at = self._eta_iso(eta_minutes)
        with write_connection(self.state_dir) as conn:
            tk = self._ticket(conn, ticket_id)
            ticket_id = tk["ticket_id"]
            if actor != tk["owner"]:
                raise PermissionError(
                    f"only the owner ({tk['owner']}) can update the ETA of {ticket_id}"
                )
            self._refuse_while_task_open(conn, tk, "set an ETA on")
            if tk["state"] not in ("assigned", "fixing"):
                raise ValueError(
                    f"{ticket_id} is {tk['state']!r}; ETAs apply while assigned (queued) or fixing"
                )
            now = self._now()
            # On an assigned ticket this IS the acknowledgement: no ack nudge, the ETA applies.
            repo.update_eta(conn, ticket_id, eta_at=eta_at, now=now)
            label = "queued, ETA" if tk["state"] == "assigned" else "new ETA"
            repo.insert_ticket_event(
                conn,
                ticket_id=ticket_id,
                actor=actor,
                from_state=tk["state"],
                to_state=tk["state"],
                note=f"{label} {hhmm(eta_at)}" + (f": {note}" if note else ""),
                created_at=now,
            )
            tk["eta_at"] = eta_at
            message = f"{actor} new ETA {hhmm(eta_at)}{': ' + note if note else ''}"
            self._notify(conn, actor, master_address(conn), tk, "ticket.eta", message, wake=False)
            self._notify(conn, actor, tk["reporter"], tk, "ticket.eta", message, wake=False)
            return self._ticket(conn, ticket_id)

    def mark_fixed(
        self,
        ticket_id: str,
        actor: str,
        *,
        note: str,
        changed_files: list[str] | None = None,
        knowledge: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if not (note or "").strip():
            raise ValueError("note is required: say what changed and how it was checked")
        with write_connection(self.state_dir) as conn:
            tk = self._ticket(conn, ticket_id)
            ticket_id = tk["ticket_id"]
            if actor != tk["owner"]:
                raise PermissionError(f"only the owner ({tk['owner']}) can mark {ticket_id} fixed")
            self._refuse_while_task_open(conn, tk, "mark fixed")
            mode = get_setting(conn, "knowledge.require_report")
            report, warn = closing_report(knowledge, require=mode)
            if warn:
                bus.publish(
                    conn,
                    channel="alert",
                    from_agent="agent_plane",
                    to_agent=master_address(conn),
                    kind="knowledge.report.missing",
                    summary=f"{actor} fixed {ticket_id} without a knowledge report",
                    now=self._now(),
                    payload={
                        "warning": warn,
                        "source": "ticket",
                        "ref_id": ticket_id,
                        "ticket_id": ticket_id,
                    },
                )
            files = _norm_list(changed_files)
            full_note = note.strip() + (f" | files: {', '.join(files)}" if files else "")
            self._move(
                conn,
                tk,
                actor,
                "fixed",
                full_note,
                allowed_from=("assigned", "fixing"),
                sets={"eta_at": None},
            )
            self._notify(
                conn,
                actor,
                qa_agent(conn) or master_address(conn),
                tk,
                "ticket.fixed",
                f"verify fix: {tk['title']} — {note}",
                wake=True,
            )
            self._knowledge.note_changed(
                conn, actor=actor, files=files, source="ticket", ref_id=ticket_id, now=self._now()
            )
            if report is not None:
                self._knowledge.accept_report(
                    conn,
                    actor=actor,
                    source="ticket",
                    ref_id=ticket_id,
                    report=report.as_dict(),
                    parent_agent=None,
                    now=self._now(),
                )
            return self._ticket(conn, ticket_id)

    def verify(self, ticket_id: str, actor: str, *, passed: bool, note: str) -> dict[str, Any]:
        if not (note or "").strip():
            raise ValueError("note is required: what was re-checked and the result")
        with write_connection(self.state_dir) as conn:
            self._require_qa(conn, actor, "verify a fix")
            tk = self._ticket(conn, ticket_id)
            ticket_id = tk["ticket_id"]
            if passed:
                self._move(conn, tk, actor, "verified", note, allowed_from=("fixed",))
                self._notify(
                    conn,
                    actor,
                    master_address(conn),
                    tk,
                    "ticket.verified",
                    f"verified, close it: {tk['title']}",
                    wake=True,
                )
            else:
                self._move(
                    conn,
                    tk,
                    actor,
                    "assigned",
                    f"verification failed: {note}",
                    allowed_from=("fixed",),
                )
                self._notify(
                    conn,
                    actor,
                    tk["owner"],
                    tk,
                    "ticket.reopened",
                    f"fix failed QA: {note}",
                    wake=True,
                )
            return self._ticket(conn, ticket_id)

    def close(self, ticket_id: str, actor: str, *, note: str = "") -> dict[str, Any]:
        with write_connection(self.state_dir) as conn:
            self._require_moderator(conn, actor, "close a ticket")
            tk = self._ticket(conn, ticket_id)
            ticket_id = tk["ticket_id"]
            self._move(conn, tk, actor, "closed", note or "closed", allowed_from=("verified",))
            for who in {tk["reporter"], tk["owner"]}:
                self._notify(
                    conn, actor, who, tk, "ticket.closed", f"closed: {tk['title']}", wake=False
                )
            return self._ticket(conn, ticket_id)

    def reject(self, ticket_id: str, actor: str, *, reason: str) -> dict[str, Any]:
        if not (reason or "").strip():
            raise ValueError("reason is required")
        with write_connection(self.state_dir) as conn:
            qa = qa_agent(conn)
            if not (is_moderator(conn, actor) or (qa is not None and actor == qa)):
                raise PermissionError("only a master, the QA agent, or a human can reject a ticket")
            tk = self._ticket(conn, ticket_id)
            ticket_id = tk["ticket_id"]
            self._move(conn, tk, actor, "rejected", reason, allowed_from=_OPEN_STATES)
            for who in {tk["reporter"], tk["owner"]}:
                self._notify(
                    conn, actor, who, tk, "ticket.rejected", f"rejected: {reason}", wake=False
                )
            return self._ticket(conn, ticket_id)

    def mark_duplicate(self, ticket_id: str, actor: str, *, of_ticket: str) -> dict[str, Any]:
        with write_connection(self.state_dir) as conn:
            qa = qa_agent(conn)
            if not (is_moderator(conn, actor) or (qa is not None and actor == qa)):
                raise PermissionError("only a master, the QA agent, or a human can mark duplicates")
            of_ticket = self._ticket(conn, of_ticket)["ticket_id"]
            tk = self._ticket(conn, ticket_id)
            ticket_id = tk["ticket_id"]
            if of_ticket == ticket_id:
                raise ValueError("a ticket cannot duplicate itself")
            self._move(
                conn,
                tk,
                actor,
                "duplicate",
                f"duplicate of {of_ticket}",
                allowed_from=_OPEN_STATES,
                sets={"duplicate_of": of_ticket},
            )
            return self._ticket(conn, ticket_id)

    def _promotable(self, conn: sqlite3.Connection, ticket_id: str, actor: str) -> dict[str, Any]:
        self._require_moderator(conn, actor, "promote a ticket to a task")
        tk = self._ticket(conn, ticket_id)
        ticket_id = tk["ticket_id"]
        if tk["state"] in TERMINAL_STATES:
            raise ValueError(f"ticket {ticket_id} is {tk['state']}; it cannot be promoted")
        if tk["task_id"]:
            raise ValueError(f"ticket {ticket_id} was already promoted to task {tk['task_id']}")
        return tk

    def check_promotable(self, ticket_id: str, actor: str) -> dict[str, Any]:
        """Return the ticket if ``actor`` may promote it now, else raise.

        Call this before creating the task, so a refusal leaves no orphan task.
        """
        with write_connection(self.state_dir) as conn:
            return self._promotable(conn, ticket_id, actor)

    def link_task(self, ticket_id: str, actor: str, task_id: str) -> dict[str, Any]:
        """Record that a ticket was promoted to a full SDLC task (with its own human gates)."""
        with write_connection(self.state_dir) as conn:
            tk = self._promotable(conn, ticket_id, actor)
            ticket_id = tk["ticket_id"]
            now = self._now()
            repo.update_ticket_fields(conn, ticket_id, {"task_id": task_id, "updated_at": now})
            repo.insert_ticket_event(
                conn,
                ticket_id=ticket_id,
                actor=actor,
                from_state=tk["state"],
                to_state=tk["state"],
                note=_LINK_NOTE.format(task_id),
                created_at=now,
            )
            follow_task(conn, task_id, now=now)
            return self._ticket(conn, ticket_id)

    def sweep_nudges(self) -> dict[str, list[str]]:
        """An owner who did not start within ack_minutes, or whose ETA passed, is woken once."""
        out: dict[str, list[str]] = {"ack_missed": [], "eta_missed": []}
        if not database_file(self.state_dir).is_file():
            return out
        now = self._clock()
        with write_connection(self.state_dir) as conn:
            # Catches up links made before tickets followed their task.
            for task_id in sorted({tk["task_id"] for tk in repo.following(conn)}):
                follow_task(conn, task_id, now=iso(now))
            ack_minutes = float(get_setting(conn, "ack_minutes") or 10)
            master = master_address(conn)
            for tk in repo.assigned_without_ack(conn):
                assigned_at = parse_iso(tk["assigned_at"])
                if assigned_at is None or now - assigned_at < timedelta(minutes=ack_minutes):
                    continue
                repo.set_nudged_ack(conn, tk["ticket_id"])
                self._notify(
                    conn,
                    "agent_plane",
                    tk["owner"],
                    tk,
                    "ticket.ack_missed",
                    f"not started after {int(ack_minutes)} min — start it with eta_minutes "
                    f"(or ask the master to reassign): {tk['title']}",
                    wake=True,
                )
                self._notify(
                    conn,
                    "agent_plane",
                    master,
                    tk,
                    "ticket.ack_missed",
                    f"{tk['owner']} has not started {tk['ticket_id']} (nudged)",
                    wake=False,
                )
                out["ack_missed"].append(tk["ticket_id"])
            for tk in repo.tickets_eta_pending(conn):
                eta = parse_iso(tk["eta_at"])
                if eta is None or now < eta:
                    continue
                repo.set_nudged_eta(conn, tk["ticket_id"])
                self._notify(
                    conn,
                    "agent_plane",
                    tk["owner"],
                    tk,
                    "ticket.eta_missed",
                    f"ETA {hhmm(tk['eta_at'])} passed — start/mark fixed, or post a new ETA",
                    wake=True,
                )
                for who in {master, tk["reporter"]}:
                    self._notify(
                        conn,
                        "agent_plane",
                        who,
                        tk,
                        "ticket.eta_missed",
                        f"{tk['owner']} missed ETA {hhmm(tk['eta_at'])} on {tk['ticket_id']}",
                        wake=False,
                    )
                out["eta_missed"].append(tk["ticket_id"])
        return out

    # -- read -----------------------------------------------------------------------------------

    def show(self, ticket_id: str) -> dict[str, Any]:
        with read_connection(self.state_dir) as conn:
            tk = self._ticket(conn, ticket_id)
            tk["history"] = repo.ticket_events(conn, tk["ticket_id"])
            task_id = tk.get("task_id")
            task = workflow_repo.get_task(conn, task_id) if task_id else None
            tk["task_state"] = task["state"] if task is not None else None
            return tk

    def list(
        self,
        *,
        state: str | None = None,
        owner: str | None = None,
        module: str | None = None,
        include_closed: bool = False,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        if not database_file(self.state_dir).is_file():
            return []
        with read_connection(self.state_dir) as conn:
            return repo.list_tickets(
                conn,
                state=state,
                owner=owner,
                module=module,
                include_closed=include_closed,
                limit=limit,
            )

    def counts(self) -> dict[str, int]:
        if not database_file(self.state_dir).is_file():
            return {}
        with read_connection(self.state_dir) as conn:
            by_state, open_concerns = repo.ticket_counts(conn)
        out = dict(by_state)
        out["open_concerns"] = open_concerns
        return out


def follow_task(conn: sqlite3.Connection, task_id: str, *, now: str) -> None:
    """Bring every ticket linked to a task in line with it. Safe to repeat.

    The task's assignee owns the ticket; planning is ``assigned`` and work up to Gate 2 is
    ``fixing``. A done task hands the ticket to QA as ``fixed``, once; a cancelled task
    returns it to ``triaged`` and drops the link. QA still verifies and the master closes.
    """
    task = workflow_repo.get_task(conn, task_id)
    if task is None:
        return
    for tk in repo.following(conn, task_id):
        state, assignee = task["state"], task["assignee"]
        if state == "blocked":
            state = task["prev_state"] or "planning"
        if state == "cancelled":
            _cancel_link(conn, tk, task_id, now)
        elif state == "done":
            _hand_to_qa(conn, tk, task_id, assignee, now)
        elif assignee and state in (*_PLANNING_TASK_STATES, *_WORKING_TASK_STATES):
            target = "fixing" if state in _WORKING_TASK_STATES else "assigned"
            # A wider plan sends a task back to Gate 1; the work on the ticket goes on.
            if tk["state"] == "fixing" and tk["owner"] == assignee:
                target = "fixing"
            if (tk["state"], tk["owner"]) != (target, assignee) or tk["eta_at"] is not None:
                _follow(
                    conn,
                    tk,
                    target,
                    f"follows task {task_id} ({task['state']})",
                    now,
                    owner=assignee,
                    eta_at=None,
                )
        elif tk["eta_at"] is not None:
            # An ETA from before the link would be chased, and nobody may answer while linked.
            _follow(conn, tk, tk["state"], f"follows task {task_id}", now, eta_at=None)


def _follow(
    conn: sqlite3.Connection,
    tk: dict[str, Any],
    to_state: str,
    note: str,
    now: str,
    **fields: Any,
) -> None:
    repo.update_ticket_fields(
        conn, tk["ticket_id"], {"state": to_state, "updated_at": now, **fields}
    )
    repo.insert_ticket_event(
        conn,
        ticket_id=tk["ticket_id"],
        actor="agent_plane",
        from_state=tk["state"],
        to_state=to_state,
        note=note,
        created_at=now,
    )


def _cancel_link(conn: sqlite3.Connection, tk: dict[str, Any], task_id: str, now: str) -> None:
    _follow(
        conn,
        tk,
        "reported" if tk["state"] == "reported" else "triaged",
        f"task {task_id} was cancelled",
        now,
        task_id=None,
        owner=None,
        assigned_at=None,
        eta_at=None,
    )


def _hand_to_qa(
    conn: sqlite3.Connection,
    tk: dict[str, Any],
    task_id: str,
    assignee: str | None,
    now: str,
) -> None:
    events = repo.ticket_events(conn, tk["ticket_id"])
    link = _LINK_NOTE.format(task_id)
    since = next((i for i, e in enumerate(events) if e["note"] == link), 0)
    if any(e["to_state"] == "fixed" for e in events[since:]):
        return  # QA sent it back: the owner fixes it on the ticket from here.
    _follow(
        conn,
        tk,
        "fixed",
        f"task {task_id} passed Gate 2",
        now,
        owner=assignee or tk["owner"],
        eta_at=None,
    )
    to_agent = qa_agent(conn) or master_address(conn)
    if to_agent:
        text = f"verify fix on main: {tk['title']} (task {task_id} passed Gate 2)"
        bus.publish(
            conn,
            channel="ticket",
            from_agent="agent_plane",
            to_agent=to_agent,
            kind="ticket.fixed",
            summary=f"[{tk['ticket_id']}|{tk['severity']}] {clip(text)}",
            payload={"ticket_id": tk["ticket_id"], "state": "fixed", "module": tk.get("module")},
            now=now,
        )


def _needs_owner(conn: sqlite3.Connection, row: dict[str, Any], agent_id: str, now: str) -> bool:
    """True until the owner acts, when the ETA has passed, or after someone else's event."""
    events = repo.ticket_events(conn, str(row["ticket_id"]))
    if not any(event["actor"] == agent_id for event in events):
        return True
    if events[-1]["actor"] != agent_id:
        return True
    eta = row.get("eta_at")
    due, current = parse_iso(str(eta or "")), parse_iso(now)
    return due is not None and current is not None and due <= current


def _check_stamp(conn: sqlite3.Connection, item: dict[str, Any]) -> str:
    """The updated time of a verify or decide item, or empty when the row is gone."""
    if item.get("kind") == "concern":
        row = repo.get_concern(conn, str(item["id"]))
    else:
        row = repo.get_ticket(conn, str(item["id"]))
    return str((row or {}).get("updated_at") or "")


def wake_items(conn: sqlite3.Connection, agent_id: str, now: str) -> list[dict[str, Any]]:
    """``inbox_items`` that should end a ``listen``: owned fixes, QA verify/decide."""
    quiet = {
        row["ticket_id"]
        for row in repo.inbox_tickets(conn, agent_id)
        if not _needs_owner(conn, row, agent_id, now)
    }
    shown = repo_agents.shown_marks(conn, agent_id)
    woken: list[dict[str, Any]] = []
    for item in inbox_items(conn, agent_id):
        action = item["action"]
        if action not in ("fix", "verify", "decide"):
            continue
        if action == "fix" and item["id"] in quiet:
            continue
        if action in ("verify", "decide") and shown.get(str(item["id"])) == _check_stamp(
            conn, item
        ):
            continue
        woken.append(item)
    return woken


def record_shown(conn: sqlite3.Connection, agent_id: str, items: Sequence[dict[str, Any]]) -> None:
    """Remember verify and decide items listen named. Drop a mark when its item is gone."""
    live = {
        str(item["id"]): _check_stamp(conn, item)
        for item in inbox_items(conn, agent_id)
        if item["action"] in ("verify", "decide")
    }
    marks = {
        item_id: stamp
        for item_id, stamp in repo_agents.shown_marks(conn, agent_id).items()
        if item_id in live
    }
    for item in items:
        if item.get("action") in ("verify", "decide"):
            item_id = str(item["id"])
            if item_id in live:
                marks[item_id] = live[item_id]
    repo_agents.set_shown_marks(conn, agent_id, marks)


def inbox_items(conn: sqlite3.Connection, agent_id: str) -> list[dict[str, Any]]:
    """Ticket and concern items that need ``agent_id`` now, for sync banners and wake reports."""
    items: list[dict[str, Any]] = []
    qa = qa_agent(conn)
    for row in repo.inbox_tickets(conn, agent_id):
        if row["state"] == "assigned" and row.get("eta_at"):
            todo = f"queued, your ETA {hhmm(row.get('eta_at'))}"
        elif row["state"] == "assigned":
            todo = "assigned: acknowledge with start + eta_minutes, or eta if queued"
        else:
            todo = f"fixing, your ETA {hhmm(row.get('eta_at'))}"
        items.append(
            {
                "kind": "ticket",
                "id": row["ticket_id"],
                "action": "fix",
                "summary": f"[{row['severity']}] {row['title']} ({todo})",
            }
        )
    if qa is not None and agent_id == qa:
        for row in repo.fixed_tickets(conn):
            items.append(
                {
                    "kind": "ticket",
                    "id": row["ticket_id"],
                    "action": "verify",
                    "summary": f"[{row['severity']}] {row['title']} (fixed: verify it)",
                }
            )
        for concern in repo.open_concerns(conn):
            items.append(
                {
                    "kind": "concern",
                    "id": concern["concern_id"],
                    "action": "decide",
                    "summary": f"from {concern['raised_by']}: {concern['title']} "
                    "(accept or decline)",
                }
            )
    if is_moderator(conn, agent_id):
        for row in repo.unassigned_reports(conn):
            action = "triage" if row["state"] == "reported" else "close"
            items.append(
                {
                    "kind": "ticket",
                    "id": row["ticket_id"],
                    "action": action,
                    "summary": f"[{row['severity']}] {row['title']} ({row['state']}: {action} it)",
                }
            )
    return items


def waiting_items(conn: sqlite3.Connection, agent_id: str) -> list[dict[str, Any]]:
    """Tickets this agent reported (or, for a master, can triage) that someone else is fixing."""
    out: list[dict[str, Any]] = []
    for row in repo.waiting_tickets(conn, agent_id):
        if row["state"] == "fixing":
            state = f"{row['owner']} fixing, ETA {hhmm(row.get('eta_at'))}"
        elif row.get("eta_at"):
            state = f"queued with {row['owner']}, ETA {hhmm(row.get('eta_at'))}"
        else:
            state = f"assigned to {row['owner']}, not acknowledged yet"
        out.append(
            {"kind": "ticket", "id": row["ticket_id"], "summary": f"{row['title'][:80]} — {state}"}
        )
    return out
