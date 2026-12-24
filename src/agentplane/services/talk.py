"""Ask and order threads: create, reply, close, extend, sweeps and read views.

Ported from the origin ``talk.Talk``. Two deliberate changes:

- The settling fix (ticket ``tkt_9c8485d4b6``). When the asker posts a settling
  status (answered, done, declined) on an answered thread, the thread closes with
  that body as the decision. Before, it reopened and returned the turn to the receiver.
  "working" and "blocked" follow-ups still reopen the thread for the receiver.
- Blocking ``wait`` loops and worker listing are interface code and are not here.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import timedelta
from pathlib import Path
from typing import Any

from agentplane.domain.talk import (
    HUMAN,
    REPLY_STATUSES,
    SETTLING_STATUSES,
    THREAD_KINDS,
    turn_for,
)
from agentplane.services import bus
from agentplane.services.clock import Clock, clip, hhmm, iso, new_id, parse_iso, utc_now
from agentplane.services.ports import KnowledgeSink
from agentplane.services.roles import is_moderator, master_address
from agentplane.storage.db import database_file, read_connection, write_connection
from agentplane.storage.repositories import agents as agent_repo
from agentplane.storage.repositories import talk as repo
from agentplane.storage.repositories.settings import get_setting

__all__ = ["Talk", "as_receiver", "inbox_items", "waiting_items"]


def _require_path(state_dir: Path) -> Path:
    if not isinstance(state_dir, Path):
        raise TypeError(
            f"state_dir must be an explicit pathlib.Path, got {type(state_dir).__name__}"
        )
    return state_dir


_ALL_THREADS = 100_000


def as_receiver(conn: Any, th: dict[str, Any], agent_id: str) -> dict[str, Any]:
    """``th`` as ``agent_id`` sees it: sent to it when it was sent to an address it answers."""
    address = repo.receiving_as(conn, agent_id)
    if address != agent_id and th["to_agent"] == address and th["from_agent"] != agent_id:
        return {**th, "to_agent": agent_id}
    return th


class Talk:
    """Ask, answer and order threads over one plane database."""

    def __init__(
        self, state_dir: Path, *, knowledge: KnowledgeSink, clock: Clock = utc_now
    ) -> None:
        self.state_dir = _require_path(state_dir)
        self._knowledge = knowledge
        self._clock = clock

    def _now(self) -> str:
        return iso(self._clock())

    @staticmethod
    def _thread(conn: Any, thread_id: str) -> dict[str, Any]:
        row = repo.get_thread(conn, thread_id)
        if row is None:
            raise KeyError(f"unknown thread: {thread_id}")
        row["messages"] = repo.messages_after(conn, thread_id)
        return row

    # -- create ---------------------------------------------------------------------------------

    def ask(
        self,
        from_agent: str,
        to_agent: str,
        question: str,
        *,
        options: Sequence[str] | None = None,
        kind: str = "ask",
        deadline_minutes: float | None = 30,
        ref_id: str | None = None,
        max_rounds: int | None = None,
    ) -> dict[str, Any]:
        from_agent = (from_agent or "").strip()
        to_agent = (to_agent or "").strip()
        question = (question or "").strip()
        if not from_agent or not to_agent:
            raise ValueError("from_agent and to_agent are required")
        if from_agent == to_agent:
            raise ValueError("an agent cannot ask itself")
        if not question:
            raise ValueError("question is required")
        if kind not in THREAD_KINDS:
            raise ValueError(f"invalid kind {kind!r}; expected one of {THREAD_KINDS}")
        opts = [str(o).strip() for o in (options or []) if str(o).strip()]
        now_moment = self._clock()
        now = iso(now_moment)
        deadline = (
            iso(now_moment + timedelta(minutes=float(deadline_minutes)))
            if deadline_minutes
            else None
        )
        thread_id = new_id(kind)
        with write_connection(self.state_dir) as conn:
            if kind == "order":
                self._check_order_allowed(conn, from_agent, to_agent)
            self._check_registered(conn, from_agent, to_agent)
            rounds_cap = int(max_rounds or get_setting(conn, "max_rounds") or 20)
            repo.insert_thread(
                conn,
                thread_id=thread_id,
                kind=kind,
                from_agent=from_agent,
                to_agent=to_agent,
                subject=clip(question, 200),
                options_json=json.dumps(opts),
                max_rounds=rounds_cap,
                deadline_at=deadline,
                ref_id=ref_id,
                now=now,
            )
            repo.insert_question(
                conn,
                thread_id=thread_id,
                author=from_agent,
                status_line="asked" if kind == "ask" else "ordered",
                body=question,
                created_at=now,
            )
            opt_text = f" options={opts}" if opts else ""
            bus.publish(
                conn,
                channel=kind,
                from_agent=from_agent,
                to_agent=to_agent,
                kind=f"{kind}.new",
                summary=f"[{thread_id}] {clip(question)}{opt_text}",
                payload={
                    "thread_id": thread_id,
                    "options": opts,
                    "deadline_at": deadline,
                    "ref_id": ref_id,
                },
                now=now,
            )
            return self._thread(conn, thread_id)

    @staticmethod
    def _check_registered(conn: Any, *agent_ids: str) -> None:
        """Refuse an id nobody reads: a mistyped one would lose the message."""
        special = {HUMAN, get_setting(conn, "master_address")}
        unknown = [
            agent_id
            for agent_id in agent_ids
            if agent_id not in special and agent_repo.get_agent(conn, agent_id) is None
        ]
        if not unknown:
            return
        known = [str(row["agent_id"]) for row in agent_repo.list_agents(conn)]
        raise ValueError(
            f"unknown agent: {', '.join(map(repr, unknown))}. "
            f"Registered: {', '.join(sorted(known)) or 'none'}, and {HUMAN!r}. "
            "Register one with: agentplane agent register --id <id>"
        )

    def _check_order_allowed(self, conn: Any, from_agent: str, to_agent: str) -> None:
        target = agent_repo.get_agent(conn, to_agent)
        if target is None:
            raise PermissionError(
                f"orders go only to registered agents; {to_agent!r} is not registered"
            )
        parent = target.get("parent_agent")
        # Parent, human, or any master-tier agent (master ids drift across sessions).
        if (
            from_agent == HUMAN
            or (parent and from_agent == parent)
            or is_moderator(conn, from_agent)
        ):
            return
        raise PermissionError(
            f"{from_agent!r} may not order {to_agent!r}: only its parent ({parent or '-'}), "
            "a master, or a human can"
        )

    # -- reply ----------------------------------------------------------------------------------

    def reply(
        self,
        thread_id: str,
        author: str,
        *,
        status: str,
        body: str,
        choice: str | None = None,
        eta_minutes: float | None = None,
    ) -> dict[str, Any]:
        author = (author or "").strip()
        body = (body or "").strip()
        status = (status or "").strip()
        if status not in REPLY_STATUSES:
            raise ValueError(f"status must be one of {REPLY_STATUSES} (every round needs a status)")
        if not body:
            raise ValueError("body is required (every round needs a reply, not just a status)")
        eta_at: str | None = None
        if eta_minutes is not None and str(eta_minutes).strip() != "":
            if float(eta_minutes) <= 0:
                raise ValueError("eta_minutes must be > 0")
            eta_at = iso(self._clock() + timedelta(minutes=float(eta_minutes)))
        if status == "working" and eta_at is None:
            raise ValueError(
                "status='working' needs eta_minutes: acknowledge with what you will do "
                "and when it will be done"
            )
        with write_connection(self.state_dir) as conn:
            stored = self._thread(conn, thread_id)
            th = as_receiver(conn, stored, author)
            # An expired question waits for nobody else, so the human may answer it.
            rescue = th["status"] == "escalated" and author == HUMAN != th["from_agent"]
            if not rescue and author not in (th["from_agent"], th["to_agent"]):
                raise PermissionError(
                    f"{author!r} is not a party to {thread_id}; use close/extend to moderate"
                )
            if th["status"] == "closed":
                raise ValueError(f"{thread_id} is closed; open a new ask")
            if rescue and status not in SETTLING_STATUSES:
                raise ValueError(
                    f"{thread_id} expired: it takes an answer (status answered, done or declined)"
                )
            if th["status"] == "escalated" and not rescue:
                raise ValueError(
                    f"{thread_id} paused after {th['rounds']} rounds (safety stop); "
                    "a master or human must extend or close it"
                )
            opts = th["options"]
            if choice is not None and str(choice).strip():
                choice = str(choice).strip()
                if opts and choice not in opts:
                    raise ValueError(f"choice {choice!r} not in options {opts}")
            else:
                choice = None
            now = self._now()
            if th["to_agent"] != stored["to_agent"] and not rescue:
                # The first master to reply takes the thread over.
                repo.set_receiver(conn, thread_id, author)
            repo.insert_reply(
                conn,
                thread_id=thread_id,
                author=author,
                status_line=status,
                body=body,
                choice=choice,
                created_at=now,
                eta_at=eta_at,
            )
            rounds = int(th["rounds"]) + 1
            is_receiver = rescue or author == th["to_agent"]
            is_asker = author == th["from_agent"]
            # Settling fix (tkt_9c8485d4b6): the asker closes an answered thread by settling it.
            asker_settles = is_asker and th["status"] == "answered" and status in SETTLING_STATUSES
            new_status = "open"
            decision = th["decision"]
            if asker_settles:
                new_status = "closed"
                decision = clip(body, 200)
            elif is_receiver and (choice or status in SETTLING_STATUSES):
                new_status = "answered"
                decision = choice or clip(body, 200)
            other = th["from_agent"] if is_receiver else th["to_agent"]
            escalate = new_status == "open" and rounds >= int(th["max_rounds"])
            if escalate:
                new_status = "escalated"
            repo.update_thread_status(
                conn, thread_id, status=new_status, decision=decision, rounds=rounds, now=now
            )
            if new_status != "open":
                repo.clear_eta(conn, thread_id)
            elif eta_at:
                repo.set_eta(conn, thread_id, eta_at=eta_at, eta_by=author)
            channel_text = f" choice={choice}" if choice else ""
            if eta_at:
                channel_text += f" eta={hhmm(eta_at)}"
            bus.publish(
                conn,
                channel=th["kind"],
                from_agent=author,
                to_agent=other,
                kind=f"{th['kind']}.reply",
                summary=f"[{thread_id}] ({status}{channel_text}) {clip(body)}",
                payload={
                    "thread_id": thread_id,
                    "status": status,
                    "choice": choice,
                    "round": rounds,
                    "eta_at": eta_at,
                },
                now=now,
            )
            if escalate:
                self._publish_escalation(
                    conn, th, f"safety stop after {rounds} rounds without a decision", now
                )
            return self._thread(conn, thread_id)

    def _publish_escalation(self, conn: Any, th: dict[str, Any], reason: str, now: str) -> None:
        for target in (master_address(conn), HUMAN):
            bus.publish(
                conn,
                channel="ask",
                from_agent="agent_plane",
                to_agent=target,
                kind="ask.escalated",
                summary=(
                    f"[{th['thread_id']}] {th['from_agent']}->{th['to_agent']}: "
                    f"{reason}: {th['subject']}"
                ),
                payload={"thread_id": th["thread_id"], "reason": reason},
                now=now,
            )

    # -- moderate -------------------------------------------------------------------------------

    def close_answered(self, actor: str, *, note: str = "") -> list[str]:
        """Close every answered thread that ``actor`` asked, and return their ids.

        Only the caller's own, a master's too: an answer is for the one who asked to read.
        """
        with read_connection(self.state_dir) as conn:
            waiting = [
                str(th["thread_id"])
                for th in repo.list_threads(
                    conn, agent_id=actor, status="answered", kind=None, limit=_ALL_THREADS
                )
                if th["from_agent"] == actor
            ]
        for thread_id in waiting:
            self.close(thread_id, actor, note=note)
        return waiting

    def close(self, thread_id: str, actor: str, *, note: str = "") -> dict[str, Any]:
        with write_connection(self.state_dir) as conn:
            th = self._thread(conn, thread_id)
            if actor != th["from_agent"] and not is_moderator(conn, actor):
                raise PermissionError("only the asker, a master, or a human can close a thread")
            now = self._now()
            decision = (note or "").strip() or th["decision"]
            repo.close_thread(conn, thread_id, decision=decision, now=now)
            for target in {th["from_agent"], th["to_agent"]} - {actor}:
                bus.publish(
                    conn,
                    channel="chat",
                    from_agent=actor,
                    to_agent=target,
                    kind=f"{th['kind']}.closed",
                    summary=f"[{thread_id}] closed: {clip(decision or 'no decision recorded')}",
                    payload={"thread_id": thread_id, "decision": decision},
                    now=now,
                )
            if decision:
                self._knowledge.propose(
                    conn,
                    source="thread",
                    ref_id=thread_id,
                    author=actor,
                    title=th["subject"],
                    summary=decision,
                    kind_hint="decision",
                    evidence=[thread_id],
                    now=now,
                )
            return self._thread(conn, thread_id)

    def extend(
        self,
        thread_id: str,
        actor: str,
        *,
        extra_rounds: int = 20,
        extra_minutes: float = 30,
        note: str = "",
    ) -> dict[str, Any]:
        with write_connection(self.state_dir) as conn:
            th = self._thread(conn, thread_id)
            if not is_moderator(conn, actor):
                raise PermissionError("only a master or a human can extend a paused thread")
            if th["status"] == "closed":
                raise ValueError(f"{thread_id} is closed")
            new_max = int(th["max_rounds"]) + max(1, int(extra_rounds))
            now_moment = self._clock()
            deadline = parse_iso(th["deadline_at"])
            # An expired deadline would re-escalate the thread on the next sweep.
            new_deadline = (
                iso(now_moment + timedelta(minutes=max(1.0, float(extra_minutes))))
                if deadline is not None and deadline <= now_moment
                else th["deadline_at"]
            )
            repo.reopen_thread(
                conn, thread_id, max_rounds=new_max, deadline_at=new_deadline, now=iso(now_moment)
            )
            for target in (th["from_agent"], th["to_agent"]):
                bus.publish(
                    conn,
                    channel=th["kind"],
                    from_agent=actor,
                    to_agent=target,
                    kind=f"{th['kind']}.extended",
                    summary=(
                        f"[{thread_id}] resumed by {actor} (max_rounds={new_max}) {clip(note)}"
                    ).strip(),
                    payload={"thread_id": thread_id, "max_rounds": new_max},
                    now=iso(now_moment),
                )
            return self._thread(conn, thread_id)

    # -- sweeps ---------------------------------------------------------------------------------

    def sweep_overdue(self) -> list[str]:
        """Escalate open threads whose deadline passed while waiting on the receiver."""
        if not database_file(self.state_dir).is_file():
            return []
        now = self._now()
        with write_connection(self.state_dir) as conn:
            due = [
                th
                for th in repo.open_threads_past_deadline(conn, now)
                if repo.last_author(conn, th["thread_id"]) != th["to_agent"]
            ]
            escalated: list[str] = []
            for th in due:
                if repo.escalate_if_open(conn, th["thread_id"], now=now):
                    self._publish_escalation(
                        conn, th, f"no answer from {th['to_agent']} before deadline", now
                    )
                    escalated.append(th["thread_id"])
            return escalated

    def sweep_nudges(self) -> dict[str, list[str]]:
        """Nudge receivers that have not acknowledged in time, or whose ETA passed (once each)."""
        out: dict[str, list[str]] = {"ack_missed": [], "eta_missed": []}
        if not database_file(self.state_dir).is_file():
            return out
        now_moment = self._clock()
        now = iso(now_moment)
        with write_connection(self.state_dir) as conn:
            ack_minutes = float(get_setting(conn, "ack_minutes") or 10)
            for th in repo.open_threads(conn):
                tid = th["thread_id"]
                receiver_posted = repo.has_message_by(conn, tid, th["to_agent"])
                created = parse_iso(th["created_at"])
                if (
                    not receiver_posted
                    and not th.get("nudged_ack")
                    and created
                    and now_moment - created >= timedelta(minutes=ack_minutes)
                ):
                    repo.set_nudged_ack(conn, tid)
                    bus.publish(
                        conn,
                        channel=th["kind"],
                        from_agent="agent_plane",
                        to_agent=th["to_agent"],
                        kind=f"{th['kind']}.ack_missed",
                        summary=(
                            f"[{tid}] not acknowledged after {int(ack_minutes)} min — reply now: "
                            f"status=working + eta_minutes, or the answer: {th['subject']}"
                        ),
                        payload={"thread_id": tid},
                        now=now,
                    )
                    bus.publish(
                        conn,
                        channel="chat",
                        from_agent="agent_plane",
                        to_agent=th["from_agent"],
                        kind=f"{th['kind']}.ack_missed",
                        summary=(
                            f"[{tid}] {th['to_agent']} has not acknowledged yet "
                            "(nudged; is its listener running?)"
                        ),
                        payload={"thread_id": tid},
                        now=now,
                    )
                    out["ack_missed"].append(tid)
                eta = parse_iso(th.get("eta_at"))
                last = repo.last_message(conn, tid)
                if (
                    eta
                    and now_moment >= eta
                    and not th.get("nudged_eta")
                    and last
                    and last.get("author") == th.get("eta_by")
                    and last.get("status_line") == "working"
                ):
                    repo.set_nudged_eta(conn, tid)
                    who = th["eta_by"]
                    other = th["from_agent"] if who == th["to_agent"] else th["to_agent"]
                    bus.publish(
                        conn,
                        channel=th["kind"],
                        from_agent="agent_plane",
                        to_agent=who,
                        kind=f"{th['kind']}.eta_missed",
                        summary=(
                            f"[{tid}] your ETA {hhmm(th['eta_at'])} passed — post the result "
                            "or a new ETA (status=working + eta_minutes)"
                        ),
                        payload={"thread_id": tid},
                        now=now,
                    )
                    bus.publish(
                        conn,
                        channel="chat",
                        from_agent="agent_plane",
                        to_agent=other,
                        kind=f"{th['kind']}.eta_missed",
                        summary=f"[{tid}] {who} missed its ETA {hhmm(th['eta_at'])} (nudged)",
                        payload={"thread_id": tid},
                        now=now,
                    )
                    out["eta_missed"].append(tid)
        return out

    # -- read -----------------------------------------------------------------------------------

    def show(self, thread_id: str) -> dict[str, Any]:
        with read_connection(self.state_dir) as conn:
            return self._thread(conn, thread_id)

    def list(
        self,
        *,
        agent_id: str | None = None,
        status: str | None = None,
        kind: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        if not database_file(self.state_dir).is_file():
            return []
        with read_connection(self.state_dir) as conn:
            rows = repo.list_threads(conn, agent_id=agent_id, status=status, kind=kind, limit=limit)
            for th in rows:
                th["last_author"] = repo.last_author(conn, th["thread_id"])
            return rows

    def post_status(self, agent_id: str, status: str, note: str = "") -> dict[str, Any]:
        """Record a worker status line. It informs the parent or master and never wakes anyone."""
        status = (status or "").strip()
        if not status:
            raise ValueError("status is required")
        now = self._now()
        with write_connection(self.state_dir) as conn:
            agent = agent_repo.get_agent(conn, agent_id)
            if agent is None:
                raise KeyError(f"agent {agent_id!r} is not registered in the plane")
            meta = dict(agent.get("metadata") or {})
            meta["status_note"] = clip(note, 300)
            meta["status_at"] = now
            agent_repo.set_status_and_metadata(
                conn,
                agent_id,
                status=status,
                metadata_json=json.dumps(meta),
                now=now,
            )
            target = agent.get("parent_agent") or master_address(conn)
            bus.publish(
                conn,
                channel="chat",
                from_agent=agent_id,
                to_agent=target,
                kind="agent.status",
                summary=f"{agent_id}: {status}{' - ' + clip(note) if note else ''}",
                payload={"status": status, "note": note},
                now=now,
            )
            return agent_repo.get_agent(conn, agent_id) or {}


def inbox_items(conn: Any, agent_id: str) -> list[dict[str, Any]]:
    """Threads that need ``agent_id`` now: its turn to reply, answers to close, or escalations."""
    rows = repo.inbox_threads(conn, agent_id)
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in rows:
        th = as_receiver(conn, row, agent_id)
        action = turn_for(th, repo.last_message(conn, th["thread_id"]), agent_id)
        if action == "moderate" and not is_moderator(conn, agent_id):
            continue
        if not action:
            continue
        seen.add(th["thread_id"])
        note = {
            "reply": "your turn: acknowledge with ETA or answer",
            "close": f"answered: {clip(th['decision'] or '', 60)} - close it",
            "moderate": "paused - extend or close",
        }[action]
        items.append(
            {
                "kind": th["kind"],
                "id": th["thread_id"],
                "action": action,
                "summary": f"{th['from_agent']}->{th['to_agent']}: {th['subject']} ({note})",
            }
        )
    if is_moderator(conn, agent_id):
        for th in repo.escalated_threads(conn):
            if th["thread_id"] in seen:
                continue
            items.append(
                {
                    "kind": th["kind"],
                    "id": th["thread_id"],
                    "action": "moderate",
                    "summary": (
                        f"{th['from_agent']}->{th['to_agent']}: {th['subject']} "
                        "(paused - extend or close)"
                    ),
                }
            )
    return items


def _only_an_asker_note(conn: Any, thread_id: str, agent_id: str) -> bool:
    """The asker posted ``working`` on its own thread after ``agent_id`` had answered."""
    messages = repo.messages_after(conn, thread_id)
    thread = repo.get_thread(conn, thread_id)
    if thread is not None:
        thread = as_receiver(conn, thread, agent_id)
    if thread is None or thread["to_agent"] != agent_id or not messages:
        return False
    last = messages[-1]
    return (
        last["author"] == thread["from_agent"]
        and last["status_line"] == "working"
        and any(message["author"] == agent_id for message in messages)
    )


def wake_items(conn: Any, agent_id: str) -> list[dict[str, Any]]:
    """``inbox_items`` that should end a ``listen``."""
    return [
        item
        for item in inbox_items(conn, agent_id)
        if item["action"] != "reply" or not _only_an_asker_note(conn, item["id"], agent_id)
    ]


def waiting_items(conn: Any, agent_id: str) -> list[dict[str, Any]]:
    """Open threads where ``agent_id`` waits on someone else, with their status and ETA."""
    out: list[dict[str, Any]] = []
    for row in repo.waiting_threads(conn, agent_id):
        th = as_receiver(conn, row, agent_id)
        last = repo.last_message(conn, th["thread_id"])
        if turn_for(th, last, agent_id):
            continue
        other = th["to_agent"] if agent_id == th["from_agent"] else th["from_agent"]
        last_author = (last or {}).get("author")
        last_status = (last or {}).get("status_line")
        if last_author == other and last_status == "working":
            state = f"{other} working, ETA {hhmm(th.get('eta_at'))}"
        elif agent_id == th["from_agent"] and last_author == agent_id:
            state = (
                f"waiting for {other} to acknowledge (since {hhmm((last or {}).get('created_at'))})"
            )
        elif agent_id == th["to_agent"] and last_author == agent_id and last_status == "blocked":
            state = f"blocked: waiting for {other} to unblock you"
        else:
            continue
        out.append(
            {
                "kind": th["kind"],
                "id": th["thread_id"],
                "summary": f"{th['subject'][:80]} — {state}",
            }
        )
    return out
