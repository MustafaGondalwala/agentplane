"""Turn an approved plan into work items, list the ready ones and close them.

This service stores and lists. A proposal is not an assignment. Only
``confirm`` sends one talk order, and nothing here starts a process (N1).
``packet`` returns JSON for a chat to paste into its client's subagent tool.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from agentplane.domain.assignment import Candidate, propose_owner
from agentplane.domain.knowledge import closing_report
from agentplane.domain.modules import ModuleMap, parse_modules
from agentplane.domain.talk import HUMAN
from agentplane.domain.work_items import WorkItem, items_from_steps, statuses_after
from agentplane.domain.work_spec import CitedStandard, validate_packet, validate_step
from agentplane.services import bus
from agentplane.services.clock import Clock, iso, new_id, utc_now
from agentplane.services.monitor import status as monitor_status
from agentplane.services.ports import KnowledgeSink, ListenerHealth
from agentplane.services.roles import is_moderator, master_address
from agentplane.services.talk import Talk
from agentplane.storage.db import read_connection, write_connection
from agentplane.storage.repositories import agents as agent_repo
from agentplane.storage.repositories import settings as settings_repo
from agentplane.storage.repositories import work_items as items_repo
from agentplane.storage.repositories import workflow as plans_repo

__all__ = ["DEFAULT_STOP_RULES", "DispatchService"]

log = logging.getLogger(__name__)

DEFAULT_STOP_RULES: tuple[str, ...] = (
    "Run the step check.",
    "Send a knowledge report.",
    "Ask the planner when the anchor is missing or the check fails twice.",
    "Edit only the step's file.",
)


class DispatchService:
    """Materialize plan steps and answer ``ready`` from stored dependencies.

    ``modules_toml`` is the text of a module map. When it is omitted, items
    are stored with ``module`` unset. The caller reads the file.
    ``knowledge`` receives the closing report of ``complete``.
    """

    def __init__(
        self,
        state_dir: Path,
        *,
        clock: Clock | None = None,
        modules_toml: str | None = None,
        listener_health: ListenerHealth | None = None,
        knowledge: KnowledgeSink | None = None,
    ) -> None:
        self.state_dir = state_dir
        self._clock = clock or utc_now
        self._modules_toml = modules_toml
        self._listener = listener_health
        self._knowledge = knowledge

    def materialize(self, task_id: str) -> list[dict[str, Any]]:
        """Create one item per step of the approved plan. A second call returns the same rows.

        Free-text steps and a task with no approved plan raise ``ValueError``.
        """
        now = iso(self._clock())
        with write_connection(self.state_dir) as conn:
            plan = _approved_plan(conn, task_id)
            existing = items_repo.list_for_plan(conn, plan["plan_id"])
            if existing:
                return existing
            drafted = items_from_steps(plan["steps"], module_of=self._module_of())
            for item in drafted:
                items_repo.insert_item(
                    conn,
                    item_id=new_id("item"),
                    task_id=task_id,
                    plan_id=plan["plan_id"],
                    step_index=item.step_index,
                    file=item.file,
                    module=item.module,
                    acceptance=item.acceptance,
                    depends_on=list(item.depends_on),
                    status=item.status,
                    created_at=now,
                )
            stored = items_repo.list_for_plan(conn, plan["plan_id"])
            log.debug("materialized %s work items for %s", len(stored), task_id)
            return stored

    def ready(self, module: str | None = None) -> list[dict[str, Any]]:
        """Items whose dependencies are done, optionally for one module."""
        with read_connection(self.state_dir) as conn:
            return items_repo.list_by_status(conn, "ready", module=module)

    def propose(self, item_id: str) -> dict[str, Any]:
        """Name an owner for a ready item. Does not store the owner or send an order."""
        report = monitor_status(
            state_dir=self.state_dir,
            clock=self._clock,
            listener_health=self._listener,
        )
        listeners = {
            str(row["agent_id"]): str(row.get("listener") or "down") for row in report["agents"]
        }
        with read_connection(self.state_dir) as conn:
            item = _ready_item(conn, item_id)
            if item["module"] is None:
                return {"item_id": item_id, "owner": None, "reason": "work item has no module"}
            module_map = self._map()
            if module_map is None:
                return {"item_id": item_id, "owner": None, "reason": "no module map"}
            module = module_map.get(str(item["module"]))
            if module is None:
                return {
                    "item_id": item_id,
                    "owner": None,
                    "reason": f"unknown module {item['module']}",
                }
            candidates = [
                Candidate(
                    agent_id=str(agent["agent_id"]),
                    role=str(agent["role"]),
                    tier=str(agent["tier"]),
                    listener=listeners.get(str(agent["agent_id"]), "down"),
                    load=_load(conn, str(agent["agent_id"])),
                )
                for agent in agent_repo.list_agents(conn)
            ]
        proposal = propose_owner(
            module_lead=module.lead,
            module_role=module.role,
            candidates=candidates,
        )
        return {"item_id": item_id, "owner": proposal.owner, "reason": proposal.reason}

    def confirm(self, item_id: str, owner: str, *, by: str) -> dict[str, Any]:
        """Store ``owner`` and send one order. A second call does not send another.

        ``by`` must be the assignee's parent, a master, or a human. ``owner`` may
        differ from the proposal. This does not start a process.
        """
        owner = (owner or "").strip()
        by = (by or "").strip()
        if not owner or not by:
            raise ValueError("owner and by are required")
        with read_connection(self.state_dir) as conn:
            item = _ready_item(conn, item_id)
            _may_order(conn, by, str(item["owner"] or owner))
            if _ordered(item):
                return item
        if not self._claim(item_id):
            adopted = self._adopt_order(item_id, owner)
            if adopted is not None:
                return adopted
            raise ValueError(f"work item {item_id} assignment is already in progress")
        body = (
            f"Work item {item_id}: edit {item['file']}. "
            f"Acceptance: {item['acceptance']}. "
            "Acknowledge with status working and an ETA."
        )
        try:
            thread = Talk(self.state_dir, knowledge=_NoKnowledge(), clock=self._clock).ask(
                by,
                owner,
                body,
                kind="order",
                ref_id=item_id,
            )
        except Exception:
            self._clear_claim(item_id)
            raise
        stored = self._store_order(item_id, owner, str(thread["thread_id"]))
        log.debug("ordered %s to %s on %s", item_id, owner, thread["thread_id"])
        return stored

    def _claim(self, item_id: str) -> bool:
        with write_connection(self.state_dir) as conn:
            current = _ready_item(conn, item_id)
            if _ordered(current) or current["order_thread_id"] == items_repo.ORDER_CLAIM:
                return False
            return items_repo.claim_order(conn, item_id, items_repo.ORDER_CLAIM)

    def _clear_claim(self, item_id: str) -> None:
        with write_connection(self.state_dir) as conn:
            items_repo.clear_order_claim(conn, item_id, items_repo.ORDER_CLAIM)

    def _adopt_order(self, item_id: str, owner: str) -> dict[str, Any] | None:
        """Store an order that was already sent, or return one that is already stored."""
        thread_id = self._order_thread(item_id)
        with write_connection(self.state_dir) as conn:
            current = items_repo.get_item(conn, item_id)
            if current is None:
                raise KeyError(f"unknown work item: {item_id}")
            if _ordered(current):
                return current
            if thread_id is None:
                return None
            items_repo.set_owner(conn, item_id, owner=owner, order_thread_id=thread_id)
            stored = items_repo.get_item(conn, item_id)
        return stored

    def _store_order(self, item_id: str, owner: str, thread_id: str) -> dict[str, Any]:
        with write_connection(self.state_dir) as conn:
            current = items_repo.get_item(conn, item_id)
            if current is None:
                raise KeyError(f"unknown work item: {item_id}")
            if _ordered(current):
                return current
            items_repo.set_owner(conn, item_id, owner=owner, order_thread_id=thread_id)
            stored = items_repo.get_item(conn, item_id)
        if stored is None:
            raise KeyError(f"unknown work item: {item_id}")
        return stored

    def _order_thread(self, item_id: str) -> str | None:
        talk = Talk(self.state_dir, knowledge=_NoKnowledge(), clock=self._clock)
        for row in talk.list(kind="order", limit=100):
            if row.get("ref_id") == item_id:
                return str(row["thread_id"])
        return None

    def packet(
        self,
        item_id: str,
        *,
        plane_id: str,
        objective: str | None = None,
        context_pack: Mapping[str, Any] | None = None,
        standards: Sequence[Mapping[str, str]] | None = None,
        stop_rules: Sequence[str] | None = None,
        output_format: str = "diff plus check output",
    ) -> dict[str, Any]:
        """Build one dispatch packet for a ready work item. Does not start a process.

        ``plane_id`` is the subagent id the chat's hooks register. ``context_pack`` is
        opaque here (the context lane owns its shape). The caller pastes the JSON into
        the client's subagent tool.
        """
        plane_id = (plane_id or "").strip()
        if not plane_id:
            raise ValueError("plane_id is required")
        with read_connection(self.state_dir) as conn:
            item = _ready_item(conn, item_id)
            plan = plans_repo.get_plan(conn, str(item["plan_id"]))
            if plan is None:
                raise ValueError(f"work item {item_id} has no plan")
            step_raw = _plan_step(plan, int(item["step_index"]))
        step = validate_step(step_raw)
        if not step.ok or step.step is None:
            raise ValueError(
                f"work item {item_id} step is not a work spec: {'; '.join(step.errors)}"
            )
        cited = _cited_standards(standards if standards is not None else step.step.standards)
        body = {
            "plane_id": plane_id,
            "objective": (objective or "").strip() or f"Do work item {item_id}: {step.step.what}",
            "files": [step.step.file],
            "output_format": output_format,
            "stop_rules": list(stop_rules) if stop_rules is not None else list(DEFAULT_STOP_RULES),
            "context_pack": None if context_pack is None else dict(context_pack),
            "standards": cited,
            "step": step.step.as_dict(),
        }
        checked = validate_packet(body)
        if not checked.ok or checked.packet is None:
            raise ValueError("; ".join(checked.errors))
        packet = checked.packet.as_dict()
        log.debug("built dispatch packet for %s as %s", item_id, plane_id)
        return packet

    def block(
        self,
        item_id: str,
        *,
        by: str,
        reason: str,
        planner: str | None = None,
    ) -> dict[str, Any]:
        """Ask the planner when a step cannot be followed. Does not start a process.

        The work item stays ready so a new packet can be issued after the planner
        answers. ``by`` is the executor. ``planner`` defaults to the plan author.
        """
        by = (by or "").strip()
        reason = (reason or "").strip()
        if not by or not reason:
            raise ValueError("by and reason are required")
        with read_connection(self.state_dir) as conn:
            item = _ready_item(conn, item_id)
            plan = plans_repo.get_plan(conn, str(item["plan_id"]))
            if plan is None:
                raise ValueError(f"work item {item_id} has no plan")
            target = (planner or "").strip() or str(plan.get("author") or "").strip()
            if not target:
                raise ValueError("planner is required when the plan has no author")
            if by == target:
                raise ValueError("an executor cannot ask itself as the planner")
        body = (
            f"Blocked on work item {item_id} (step {item['step_index']}, "
            f"file {item['file']}). Reason: {reason}. "
            "Reply with status blocked until you revise the step, or done with the fix."
        )
        thread = Talk(self.state_dir, knowledge=_NoKnowledge(), clock=self._clock).ask(
            by,
            target,
            body,
            kind="ask",
            ref_id=item_id,
        )
        log.debug("blocked %s: asked %s on %s", item_id, target, thread["thread_id"])
        return {
            "item_id": item_id,
            "planner": target,
            "thread_id": thread["thread_id"],
            "thread": thread,
        }

    def complete(
        self,
        item_id: str,
        *,
        by: str,
        knowledge: Mapping[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """Close one ready item with its knowledge report and recompute its task.

        ``by`` must be the owner, the owner's parent, a master or a human. A
        missing report is handled by ``knowledge.require_report``. The report is
        recorded with source ``work``; if that fails, the item stays open.
        """
        by = (by or "").strip()
        if not by:
            raise ValueError("by is required")
        now = iso(self._clock())
        with write_connection(self.state_dir) as conn:
            target = _ready_item(conn, item_id)
            _may_close(conn, by, target["owner"])
            mode = settings_repo.get_setting(conn, "knowledge.require_report")
            report, warning = closing_report(knowledge, require=mode)
            rows = items_repo.list_for_task(conn, str(target["task_id"]))
            done = {int(row["step_index"]) for row in rows if row["status"] == "done"}
            done.add(int(target["step_index"]))
            updated = statuses_after(_as_domain(rows), done)
            by_index = {item.step_index: item.status for item in updated}
            for row in rows:
                items_repo.set_status(conn, str(row["item_id"]), by_index[int(row["step_index"])])
            if warning:
                bus.publish(
                    conn,
                    channel="alert",
                    from_agent="agent_plane",
                    to_agent=master_address(conn),
                    kind="knowledge.report.missing",
                    summary=f"{by} closed {item_id} without a knowledge report",
                    now=now,
                    task_id=str(target["task_id"]),
                    payload={"warning": warning, "source": "work", "ref_id": item_id},
                )
            if report is not None:
                if self._knowledge is None:
                    raise ValueError("no knowledge sink: the report cannot be recorded")
                closer = agent_repo.get_agent(conn, by)
                self._knowledge.accept_report(
                    conn,
                    actor=by,
                    source="work",
                    ref_id=item_id,
                    report=report.as_dict(),
                    parent_agent=None if closer is None else closer.get("parent_agent"),
                    now=now,
                )
            log.debug("closed %s by %s", item_id, by)
            return items_repo.list_for_task(conn, str(target["task_id"]))

    def _module_of(self) -> Callable[[str], str | None] | None:
        module_map = self._map()
        if module_map is None:
            return None
        return module_map.primary

    def _map(self) -> ModuleMap | None:
        if not self._modules_toml:
            return None
        return parse_modules(self._modules_toml)


class _NoKnowledge:
    """Talk requires a knowledge sink. Assignment does not record one."""

    def note_changed(self, conn: Any, **kwargs: Any) -> None:
        """Ignore file-change notes."""

    def propose(self, conn: Any, **kwargs: Any) -> None:
        """Ignore knowledge proposals."""

    def accept_report(self, conn: Any, **kwargs: Any) -> None:
        """Ignore closing knowledge reports."""


def _ordered(item: dict[str, Any]) -> bool:
    thread_id = item.get("order_thread_id")
    return bool(thread_id) and thread_id != items_repo.ORDER_CLAIM


def _ready_item(conn: Any, item_id: str) -> dict[str, Any]:
    item = items_repo.get_item(conn, item_id)
    if item is None:
        raise KeyError(f"unknown work item: {item_id}")
    if item["status"] != "ready":
        raise ValueError(f"work item {item_id} is {item['status']}, not ready")
    return item


def _load(conn: Any, agent_id: str) -> int:
    tasks = plans_repo.list_tasks(
        conn,
        state="in_progress",
        assignee=agent_id,
        goal_id=None,
        limit=1000,
    )
    return items_repo.open_load(conn, agent_id) + len(tasks)


def _may_order(conn: Any, by: str, owner: str) -> None:
    target = agent_repo.get_agent(conn, owner)
    if target is None:
        raise PermissionError(f"orders go only to registered agents; {owner!r} is not registered")
    parent = target.get("parent_agent")
    if by == HUMAN or (parent and by == parent) or is_moderator(conn, by):
        return
    raise PermissionError(
        f"{by!r} may not order {owner!r}: only its parent, a master, or a human can"
    )


def _may_close(conn: Any, by: str, owner: str | None) -> None:
    if by == owner or is_moderator(conn, by):
        return
    target = None if owner is None else agent_repo.get_agent(conn, owner)
    if target is not None and by == target.get("parent_agent"):
        return
    raise PermissionError(f"{by!r} may not close an item owned by {owner or 'nobody'}")


def _approved_plan(conn: Any, task_id: str) -> dict[str, Any]:
    plans = plans_repo.plans_for_task(conn, task_id)
    approved = [plan for plan in plans if plan["status"] == "approved"]
    if not approved:
        raise ValueError(f"task {task_id} has no approved plan")
    return max(approved, key=lambda plan: int(plan["version"]))


def _plan_step(plan: Mapping[str, Any], step_index: int) -> Mapping[str, Any]:
    steps = plan.get("steps")
    if not isinstance(steps, list) or step_index < 1 or step_index > len(steps):
        raise ValueError(f"plan {plan.get('plan_id')} has no step {step_index}")
    raw = steps[step_index - 1]
    if not isinstance(raw, Mapping):
        raise ValueError(f"plan step {step_index} is not a work-spec object")
    return raw


def _cited_standards(raw: Sequence[object]) -> list[dict[str, str]]:
    cited: list[dict[str, str]] = []
    for item in raw:
        if isinstance(item, Mapping):
            ref = str(item.get("ref") or "").strip()
            text = item.get("text")
            if ref and isinstance(text, str):
                cited.append({"ref": ref, "text": text})
            elif ref:
                cited.append({"ref": ref, "text": ""})
        elif isinstance(item, str) and item.strip():
            cited.append({"ref": item.strip(), "text": ""})
        elif isinstance(item, CitedStandard):
            cited.append(item.as_dict())
    return cited


def _as_domain(rows: list[dict[str, Any]]) -> tuple[WorkItem, ...]:
    return tuple(
        WorkItem(
            step_index=int(row["step_index"]),
            file=str(row["file"]),
            acceptance=str(row["acceptance"]),
            depends_on=tuple(int(dep) for dep in row["depends_on"]),
            module=None if row["module"] is None else str(row["module"]),
            status=str(row["status"]),
        )
        for row in rows
    )
