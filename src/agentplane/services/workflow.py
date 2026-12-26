"""Workflow service: transactional 9-stage SDLC, goals, tasks, reviews, and HITL gates.

Ported from the origin ``WorkflowEngine`` (provenance in ``docs/migration.md``). All SQL lives
in ``storage/repositories/workflow.py``; ``KnowledgeSink`` is optional so the workflow service
does not import the knowledge service.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shlex
import sqlite3
import subprocess
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict
from datetime import timedelta
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from agentplane.domain.gates import (
    NON_BUILDING_ROLES,
    heading_slugs,
    render_plan_markdown,
    render_review_markdown,
    step_paths,
    validate_plan,
)
from agentplane.domain.knowledge import closing_report
from agentplane.domain.pulls import (
    ci_is_required,
    gate2_blockers,
    head_moved,
    is_stale,
    resolve_head_sha,
)
from agentplane.domain.talk import HUMAN
from agentplane.domain.task_text import for_you_problem
from agentplane.domain.workflow import (
    GATE_DECISIONS,
    REVIEW_KINDS,
    REVIEW_VERDICTS,
    TASK_STATES,
    evidence_refusal,
)
from agentplane.services import bus, git_coordination, signoff, talk, tickets, work_size
from agentplane.services.clock import Clock, iso, new_id, parse_iso, utc_now
from agentplane.services.lessons_shown import lesson_lines
from agentplane.services.ports import KnowledgeSink
from agentplane.services.roles import is_moderator, master_address, qa_agent
from agentplane.services.scan import file_symbols
from agentplane.services.scope import (
    agent_folder,
    approval_baseline,
    check_submission,
    commit_line,
    head_of,
    submitted_head,
    uncommitted,
    worktrees,
)
from agentplane.services.task_next import held_action, next_action_for
from agentplane.storage.db import (
    DatabaseNotFoundError,
    database_file,
    read_connection,
    write_connection,
)
from agentplane.storage.repo_paths import is_inside, require_inside
from agentplane.storage.repositories import agents as agents_repo
from agentplane.storage.repositories import events as events_repo
from agentplane.storage.repositories import pulls as pulls_repo
from agentplane.storage.repositories import settings as settings_repo
from agentplane.storage.repositories import workflow as repo

__all__ = ["WorkflowEngine", "pending_reviews"]

log = logging.getLogger(__name__)


@runtime_checkable
class _LessonSink(Protocol):
    """A knowledge sink that can take a reviewer's lesson as a proposal."""

    def prepare_lesson(
        self, text: str, at: str, *, author: str, task_id: str, commit: str | None = None
    ) -> Mapping[str, Any]:
        """The proposal. Writes nothing."""

    def propose_lesson(self, proposal: Mapping[str, Any]) -> str | None:
        """Add it and return its id; ``None`` when this lesson is already there."""


class _NullKnowledge:
    """No-op knowledge sink used when no knowledge service is wired."""

    def note_changed(
        self,
        conn: sqlite3.Connection,
        *,
        actor: str,
        files: Any,
        source: str,
        ref_id: str,
        now: str,
    ) -> None:
        return None

    def accept_report(
        self,
        conn: sqlite3.Connection,
        *,
        actor: str,
        source: str,
        ref_id: str,
        report: Any,
        parent_agent: str | None,
        now: str,
    ) -> None:
        return None


def _write_artifact(state_dir: Path, directory: Path, filename: str, content: str) -> Path:
    path = require_inside(state_dir, directory / filename)
    directory.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def _standards_catalog(root: Path) -> dict[str, list[str]]:
    """Heading anchors of each ``docs/standards/*.md`` file under ``root``."""
    return {
        f"docs/standards/{path.name}": heading_slugs(path.read_text(encoding="utf-8"))
        for path in (root / "docs" / "standards").glob("*.md")
        if is_inside(root, path)
    }


def _read_anchors(root: Path, steps: Sequence[Any]) -> dict[str, Any]:
    """What ``validate_plan`` needs to check the anchors of ``steps`` under ``root``.

    A path that resolves outside ``root`` is reported and never opened.
    """
    root = root.resolve()
    symbols: list[dict[str, Any]] = []
    file_lines: dict[str, int] = {}
    existing: set[str] = set()
    mapped: set[str] = set()
    outside: set[str] = set()
    pairs = [step_paths(raw) for raw in steps if isinstance(raw, Mapping)]
    targets = {target for target, _ in pairs if target is not None}
    patterns = {pattern for _, pattern in pairs if pattern is not None}
    for name in sorted(targets | patterns):
        try:
            path = (root / name).resolve()
            if not path.is_relative_to(root):
                outside.add(name)
                continue
            if not path.is_file():
                continue
            if name in patterns:
                file_lines[name] = len(path.read_text("utf-8", errors="replace").splitlines())
        except (OSError, ValueError) as exc:
            log.warning("cannot read the plan anchor %r: %s", name, exc)
            continue
        if name not in targets:
            continue
        existing.add(name)
        records = file_symbols(root, name) if name.endswith(".py") else None
        if records is not None:
            mapped.add(name)
            symbols.extend(asdict(record) for record in records)
    return {
        "symbols": symbols,
        "file_lines": file_lines,
        "mapped_files": sorted(mapped),
        "existing_files": sorted(existing),
        "outside_root": sorted(outside),
    }


_EXTENSION = re.compile(r"[^/.]\.[A-Za-z0-9]{1,8}$")


def _joined_entries(root: Path, entries: Sequence[Any]) -> list[str]:
    """File entries that are several paths in one string, which no changed file matches.

    Spaces and commas separate them. An entry that exists is a real name. One that does
    not is joined when every part has a file extension, or every part has a slash, or
    every part has either and one of them exists.
    """
    joined: list[str] = []
    for entry in entries:
        text = str(entry).strip()
        parts = [part for part in re.split(r"[\s,]+", text) if part]
        if len(parts) < 2 or os.path.exists(root / text):
            continue
        if (
            all(_EXTENSION.search(part) for part in parts)
            or all("/" in part for part in parts)
            or (
                all("/" in part or "." in part or os.path.isdir(root / part) for part in parts)
                and any(os.path.exists(root / part) for part in parts)
            )
        ):
            joined.append(text)
    return joined


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def _approved_heads(
    conn: sqlite3.Connection, task_id: str, expected_head_sha: str | None
) -> dict[str, Any]:
    """Heads to keep on a Gate 2 approval. Empty when the task has no linked pull request."""
    heads: dict[str, str] = {}
    for pull in pulls_repo.list_for_task(conn, task_id):
        if pull["state"] == "closed":
            continue
        head = str(pull.get("head_sha") or "").strip()
        if head:
            heads[str(int(pull["number"]))] = head
    if not heads:
        return {}
    wanted = (expected_head_sha or "").strip()
    if wanted:
        for number, head in list(heads.items()):
            matched = resolve_head_sha(wanted, head)
            if matched:
                heads[number] = matched
        if len(heads) == 1:
            only = next(iter(heads))
            heads[only] = resolve_head_sha(wanted, heads[only]) or wanted
    stored: dict[str, Any] = {"heads": heads}
    if len(heads) == 1:
        stored["head_sha"] = next(iter(heads.values()))
    elif wanted:
        stored["head_sha"] = wanted
    return stored


# The plan and verdict files the plane writes itself; a card counts the others.
_WRITTEN_HERE = re.compile(r"^(plan_v\d+|(code_review|qa_test)_rev_\w+)\.md$")


def _loads_dict(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        loaded = json.loads(str(raw))
    except ValueError:
        return {}
    return loaded if isinstance(loaded, dict) else {}


def _require_review_role(
    conn: sqlite3.Connection, task: Mapping[str, Any], reviewer: str, kind: str
) -> None:
    """Refuse a review from an agent that does not hold the task's role for ``kind``.

    ``qa_test`` needs the task's QA agent, or the project's ``qa_agent``. ``code_review``
    needs the task's reviewer when it has one. Either way the agent must be registered.
    The human may record both.
    """
    if reviewer == HUMAN:
        return
    expected = required_reviewer(conn, task, kind)
    if kind == "qa_test":
        if reviewer != expected:
            raise PermissionError(
                f"only the task's QA agent ({expected or 'not set'}) or the human may record "
                "a QA test"
            )
    elif expected and reviewer != expected:
        raise PermissionError(
            f"only the task's reviewer ({task['reviewer']}) or the human may record a code review"
        )
    if agents_repo.get_agent(conn, reviewer) is None:
        raise PermissionError(f"unknown agent: {reviewer!r}; register it before it reviews")


def required_reviewer(conn: sqlite3.Connection, task: Mapping[str, Any], kind: str) -> str | None:
    """The one agent named to record ``kind`` on ``task``; None when nobody is named.

    Without a name, ``qa_test`` is for the human only and ``code_review`` is open to any
    registered agent but the assignee.
    """
    if kind == "qa_test":
        return str(task["qa_agent"]) if task["qa_agent"] else qa_agent(conn)
    return str(task["reviewer"]) if task["reviewer"] else None


def may_review(conn: sqlite3.Connection, task: Mapping[str, Any], reviewer: str, kind: str) -> bool:
    """True when ``submit_review`` accepts ``reviewer`` for ``kind`` on ``task``."""
    if task["assignee"] and reviewer == task["assignee"]:
        return False
    try:
        _require_review_role(conn, task, reviewer, kind)
    except PermissionError:
        return False
    return True


def latest_verdicts(conn: sqlite3.Connection, task_id: str) -> dict[str, str]:
    """Latest verdict per review kind since the work was last submitted."""
    seq = repo.ready_for_review_seq(conn, task_id)
    latest: dict[str, str] = {}
    for raw in repo.review_payloads_after(conn, task_id, seq):
        payload = _loads_dict(raw)
        if payload.get("kind") and payload.get("verdict"):
            latest[str(payload["kind"])] = str(payload["verdict"])
    return latest


def review_records(conn: sqlite3.Connection, task_id: str) -> dict[str, dict[str, Any]]:
    """The last record of each review kind since the work was last submitted."""
    seq = repo.ready_for_review_seq(conn, task_id)
    latest: dict[str, dict[str, Any]] = {}
    for raw in repo.review_payloads_after(conn, task_id, seq):
        payload = _loads_dict(raw)
        if payload.get("kind"):
            latest[str(payload["kind"])] = payload
    return latest


def latest_qa_test(conn: sqlite3.Connection, task_id: str) -> dict[str, Any]:
    """The last ``qa_test`` record since the work was last submitted; empty when none."""
    seq = repo.ready_for_review_seq(conn, task_id)
    latest: dict[str, Any] = {}
    for raw in repo.review_payloads_after(conn, task_id, seq):
        payload = _loads_dict(raw)
        if payload.get("kind") == "qa_test":
            latest = payload
    return latest


def delivered(conn: sqlite3.Connection, task: Mapping[str, Any]) -> dict[str, Any]:
    """The newest hand-in, and the newest review and test of it, for the one who decides.

    A check is ``older`` when it passed work that changed afterwards: a new hand-in, or
    for the test a pull request head without a current pass.
    """
    task_id = str(task["task_id"])
    work = repo.latest_ready_for_review(conn, task_id)
    hand_in = None
    if work:
        payload = _loads_dict(work["payload_json"])
        hand_in = {
            "summary": str(work["summary"]).removeprefix(f"Work ready for review on {task_id}: "),
            "by": work["from_agent"],
            "at": work["ts"],
            "changed_files": payload.get("changed_files") or [],
            "test_summary": payload.get("test_summary") or "",
            "commit": payload.get("commit") or "",
        }
    seq = repo.ready_for_review_seq(conn, task_id)
    current = {
        _loads_dict(raw).get("review_id") for raw in repo.review_payloads_after(conn, task_id, seq)
    }
    newest = {str(row["kind"]): row for row in repo.reviews_for_task(conn, task_id)}
    result: dict[str, Any] = {"hand_in": hand_in}
    for name, kind in (("review", "code_review"), ("test", "qa_test")):
        row = newest.get(kind)
        check: dict[str, Any] = {"verdict": "", "by": "", "at": None, "note": "", "older": False}
        if row:
            check = {
                "verdict": row["verdict"],
                "by": row["reviewer"],
                "at": row["created_at"],
                "note": row["summary"],
                "older": row["review_id"] not in current,
            }
        if kind == "qa_test":
            check = _with_pull_verdicts(conn, task_id, check, str(work["ts"]) if work else "")
        # A fail of older work says nothing about this one: it is not checked yet.
        if check["older"] and check["verdict"] != "pass":
            check = {"verdict": "", "by": "", "at": None, "note": "", "older": False}
        result[name] = {**check, "who": required_reviewer(conn, task, kind) or ""}
    return result


def _with_pull_verdicts(
    conn: sqlite3.Connection, task_id: str, check: dict[str, Any], handed_in_at: str
) -> dict[str, Any]:
    """``check`` of the test, corrected by the verdicts on the linked pull requests."""
    pulls = [
        pr
        for pr in pulls_repo.list_for_task(conn, task_id)
        if pr["state"] != "closed" and pr["head_sha"]
    ]

    def given(pr: Mapping[str, Any]) -> dict[str, Any]:
        return {
            "verdict": "pass" if pr["qa_verdict"] == "PASS" else "fail",
            "by": pr["qa_by"],
            "at": pr["qa_at"],
            "note": "",
            "older": pr["qa_at"] < handed_in_at,
        }

    for pr in pulls:
        if pr["qa_verdict"] and (check["at"] is None or pr["qa_at"] > check["at"]):
            check = given(pr)
    if check["verdict"] != "pass":
        return check
    failed = [pr for pr in pulls if pr["qa_verdict"] == "FAIL" and not is_stale(pr)]
    if failed:
        return given(failed[-1])
    if any(pr["qa_verdict"] != "PASS" or is_stale(pr) for pr in pulls):
        return {**check, "older": True}
    return check


_REVIEW_VERBS = (("code_review", "submit-review"), ("qa_test", "submit-qa"))


def _with_next(conn: sqlite3.Connection, tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Add ``next_action`` (who acts next) and ``blocked_reason`` to each task row, in place."""
    master = master_address(conn)
    reasons = events_repo.latest_block_reasons(
        conn, [str(task["task_id"]) for task in tasks if task["state"] == "blocked"]
    )
    for task in tasks:
        review_actor, held = "", task["state"] == "final_gate"
        if task["state"] == "in_review":
            # The agent the next verdict waits for, as the next: lines name it.
            waiting = pending_reviews(conn, task, master)
            review_actor = (waiting[0][2] or "human") if waiting else ""
            held = not waiting
        task["next_action"] = next_action_for(
            str(task["state"]),
            worker=str(task.get("assignee") or ""),
            master=master,
            reviewer=str(task.get("reviewer") or ""),
            review_actor=review_actor,
        )
        if held:
            # Every verdict is in: what stands in the way is on the pull requests.
            require_ci = ci_is_required(settings_repo.get_setting(conn, "ci.enabled"))
            task["next_action"] = (
                held_action(
                    pulls_repo.list_for_task(conn, str(task["task_id"])),
                    worker=str(task.get("assignee") or "") or master,
                    tester=str(task.get("qa_agent") or "") or master,
                    ci_required=require_ci,
                )
                or task["next_action"]
            )
        task["blocked_reason"] = (
            reasons.get(str(task["task_id"]), "") or None if task["state"] == "blocked" else None
        )
    return tasks


def pending_reviews(
    conn: sqlite3.Connection, task: Mapping[str, Any], master: str
) -> list[tuple[str, str, str | None]]:
    """The verdicts a task in review still lacks: ``(kind, verb, who)``.

    ``who`` is the agent that may record it, or None when only the human can. Without a
    named code reviewer the master reviews. QA by the code reviewer waits for the review.
    """
    passed = latest_verdicts(conn, str(task["task_id"]))
    reviewer = required_reviewer(conn, task, "code_review") or master
    pending: list[tuple[str, str, str | None]] = []
    for kind, verb in _REVIEW_VERBS:
        if kind in passed:
            continue
        named = reviewer if kind == "code_review" else required_reviewer(conn, task, kind)
        who = named if named and may_review(conn, task, named, kind) else None
        if kind == "qa_test" and "code_review" not in passed and who in (None, reviewer):
            continue
        pending.append((kind, verb, who))
    return pending


class WorkflowEngine:
    """Transactional 9-stage SDLC + HITL gate engine."""

    def __init__(
        self,
        state_dir: Path | str,
        *,
        clock: Clock | None = None,
        knowledge: KnowledgeSink | None = None,
    ) -> None:
        self.state_dir = Path(state_dir)
        self._clock = clock or utc_now
        self._knowledge: KnowledgeSink = knowledge or _NullKnowledge()

    def _now(self) -> str:
        return iso(self._clock())

    def _owned_paths(self, task_id: str) -> list[str] | None:
        """Owned paths of the task, used as the executor scope when a spec is required."""
        try:
            with read_connection(self.state_dir) as conn:
                task = repo.get_task(conn, task_id)
        except DatabaseNotFoundError:
            return None
        # In progress, the owned paths are the approved plan: a wider plan is not held to them.
        if task is None or task["state"] == "in_progress":
            return None
        owned = [str(path) for path in task.get("owned_paths") or [] if str(path).strip()]
        return owned or None

    def _artifacts_dir_for(self, task_id: str) -> Path:
        return _artifacts_dir(self.state_dir, task_id)

    # ------------------------------------------------------------------
    # Goals
    # ------------------------------------------------------------------

    def create_goal(
        self,
        title: str,
        *,
        description: str = "",
        parent_id: str | None = None,
        owner: str = "human",
        priority: int = 2,
        acceptance: list[str] | None = None,
        created_by: str = "human",
    ) -> dict[str, Any]:
        if not title or not title.strip():
            raise ValueError("goal title is required")
        gid = new_id("goal")
        now = self._now()
        with write_connection(self.state_dir) as conn:
            repo.insert_goal(
                conn,
                goal_id=gid,
                title=title.strip(),
                description=description.strip(),
                parent_id=parent_id,
                owner=owner,
                priority=int(priority),
                acceptance_json=_dumps(acceptance or []),
                now=now,
            )
            bus.publish(
                conn,
                channel="goal",
                from_agent=created_by,
                to_agent="all",
                kind="goal.created",
                summary=f"Goal created: {title.strip()}",
                now=now,
                payload={"goal_id": gid, "priority": int(priority)},
            )
            goal = repo.get_goal(conn, gid)
            if goal is None:
                raise KeyError(f"unknown goal: {gid}")
            return self._goal_with_progress(conn, goal)

    def _goal_with_progress(self, conn: sqlite3.Connection, goal: dict[str, Any]) -> dict[str, Any]:
        total, done_count, cancelled = repo.goal_progress(conn, goal["goal_id"])
        active_total = max(0, total - cancelled)
        pct = (
            round((done_count / active_total) * 100.0, 1)
            if active_total > 0
            else (100.0 if goal["status"] == "done" else 0.0)
        )
        goal["tasks_total"] = total
        goal["tasks_done"] = done_count
        goal["progress_pct"] = pct
        return goal

    def list_goals(self, *, status: str | None = None) -> list[dict[str, Any]]:
        if not database_file(self.state_dir).exists():
            return []
        with read_connection(self.state_dir) as conn:
            return [self._goal_with_progress(conn, g) for g in repo.list_goals(conn, status=status)]

    def _recompute_goal_in_tx(
        self, conn: sqlite3.Connection, goal_id: str | None, actor: str, *, now: str
    ) -> None:
        if not goal_id:
            return
        goal = repo.get_goal(conn, goal_id)
        if goal is None:
            return
        total, done_count, cancelled = repo.goal_progress(conn, goal_id)
        active_total = total - cancelled
        new_status = goal["status"]
        if active_total > 0 and done_count == active_total:
            new_status = "done"
        elif (done_count > 0 or active_total > 0) and goal["status"] == "todo":
            new_status = "doing"
        if new_status != goal["status"]:
            repo.set_goal_status(conn, goal_id, new_status, now=now)
            bus.publish(
                conn,
                channel="goal",
                from_agent=actor,
                to_agent="all",
                kind="goal.progress",
                summary=(
                    f"Goal {goal_id} status -> {new_status} "
                    f"({done_count}/{active_total} tasks done)"
                ),
                now=now,
                payload={
                    "goal_id": goal_id,
                    "status": new_status,
                    "done": done_count,
                    "total": active_total,
                },
            )

    # ------------------------------------------------------------------
    # Tasks & 9-Stage SDLC
    # ------------------------------------------------------------------

    def create_task(
        self,
        title: str,
        description: str,
        role: str = "coding",
        *,
        goal_id: str | None = None,
        module: str | None = None,
        owned_paths: list[str] | None = None,
        priority: int = 2,
        created_by: str = "human",
        for_you: str = "",
    ) -> dict[str, Any]:
        """Create a task. ``for_you`` is read by the human, ``description`` by the agent."""
        if not title or not title.strip():
            raise ValueError("task title is required")
        problem = for_you_problem(for_you or "")
        if problem:
            raise ValueError(problem)
        tid = new_id("task")
        now = self._now()
        art_dir = str(self._artifacts_dir_for(tid))
        with write_connection(self.state_dir) as conn:
            if goal_id and repo.get_goal(conn, goal_id) is None:
                raise KeyError(f"unknown goal: {goal_id}")
            repo.insert_task(
                conn,
                task_id=tid,
                goal_id=goal_id,
                title=title.strip(),
                description=(description or "").strip(),
                for_you=for_you.strip(),
                role=role,
                module=module,
                priority=int(priority),
                owned_paths_json=_dumps(owned_paths or []),
                artifacts_dir=art_dir,
                created_by=created_by,
                now=now,
            )
            self._recompute_goal_in_tx(conn, goal_id, created_by, now=now)
            bus.publish(
                conn,
                channel="task",
                from_agent=created_by,
                to_agent=master_address(conn),
                kind="task.created",
                summary=f"New task [{role}]: {title.strip()}",
                now=now,
                task_id=tid,
                payload={"goal_id": goal_id, "role": role, "module": module},
            )
            task = repo.get_task(conn, tid)
            if task is None:
                raise KeyError(f"unknown task: {tid}")
            return task

    def assign_task(
        self,
        task_id: str,
        assignee: str,
        *,
        reviewer: str | None = None,
        qa_agent: str | None = None,
        assigned_by: str | None = None,
        start_planning: bool = True,
    ) -> dict[str, Any]:
        """Master/human: set the first assignee, reviewer and QA agent of a task."""
        if not assignee:
            raise ValueError("assignee is required")
        by = (assigned_by or "").strip()
        now = self._now()
        with write_connection(self.state_dir) as conn:
            if not is_moderator(conn, by):
                raise PermissionError(
                    "only a master or the human can assign a task. next: the human runs "
                    f"`agentplane agent grant {shlex.quote(by or '<agent>')} --tier master` "
                    "in their own terminal, or clicks Allow on the dashboard Home"
                )
            task = repo.get_task(conn, task_id)
            if task is None:
                raise KeyError(f"unknown task: {task_id}")
            if task["state"] not in ("intake", "assigned", "planning"):
                raise ValueError(f"cannot assign task in state {task['state']!r}")
            new_state = "planning" if start_planning else "assigned"
            repo.assign_task(
                conn,
                task_id,
                assignee=assignee,
                reviewer=reviewer,
                qa_agent=qa_agent,
                state=new_state,
                now=now,
            )
            tickets.follow_task(conn, task_id, now=now)
            bus.publish(
                conn,
                channel="task",
                from_agent=by,
                to_agent=assignee,
                kind="task.assigned",
                summary=f"Assigned {task_id} -> {assignee} (state={new_state}): {task['title']}",
                now=now,
                task_id=task_id,
                payload={
                    "assignee": assignee,
                    "reviewer": reviewer or task["reviewer"],
                    "qa_agent": qa_agent or task["qa_agent"],
                    "state": new_state,
                },
            )
            updated = repo.get_task(conn, task_id)
            if updated is None:
                raise KeyError(f"unknown task: {task_id}")
            return updated

    def reassign_task(
        self,
        task_id: str,
        by: str,
        *,
        assignee: str | None = None,
        reviewer: str | None = None,
        qa_agent: str | None = None,
        note: str = "",
    ) -> dict[str, Any]:
        """Master/human: change assignee, reviewer, or QA of an open task."""
        if not (assignee or reviewer or qa_agent):
            raise ValueError("give at least one of assignee, reviewer, qa_agent")
        now = self._now()
        with write_connection(self.state_dir) as conn:
            if not is_moderator(conn, by):
                raise PermissionError("only a master or the human can reassign a task")
            task = repo.get_task(conn, task_id)
            if task is None:
                raise KeyError(f"unknown task: {task_id}")
            if task["state"] in ("done", "cancelled"):
                raise ValueError(f"{task_id} is {task['state']!r}")
            old_assignee = task["assignee"]
            new_assignee = assignee or old_assignee
            if (reviewer or task["reviewer"]) == new_assignee:
                raise ValueError("reviewer must differ from the assignee")
            if qa_agent and qa_agent == new_assignee:
                raise ValueError("the tester must differ from the assignee")
            old_work: dict[str, Any] | None = None
            if assignee and old_assignee and assignee != old_assignee:
                repo_root = self.state_dir.absolute().parent
                old_agent = agents_repo.get_agent(conn, str(old_assignee))
                old_folder = agent_folder(repo_root, str(old_assignee), old_agent)
                trees = worktrees(repo_root)
                old_branch = trees.get(old_folder.resolve()) if old_folder else None
                old_work = {
                    "agent": str(old_assignee),
                    "folder": str(old_folder) if old_folder else None,
                    "branch": old_branch,
                    "last_commit": (
                        commit_line(old_folder, old_branch or "HEAD") if old_folder else None
                    ),
                    "uncommitted": uncommitted(old_folder) if old_folder else None,
                }
            repo.reassign_task(
                conn,
                task_id,
                assignee=new_assignee,
                reviewer=reviewer,
                qa_agent=qa_agent,
                lease_owner=assignee,
                now=now,
            )
            tickets.follow_task(conn, task_id, now=now)
            changes = {
                k: v
                for k, v in (("assignee", assignee), ("reviewer", reviewer), ("qa_agent", qa_agent))
                if v
            }
            payload: dict[str, Any] = {**changes, "note": note, "state": task["state"]}
            if old_work is not None:
                payload["old_work"] = old_work
            for who in sorted(set(changes.values())):
                bus.publish(
                    conn,
                    channel="task",
                    from_agent=by,
                    to_agent=who,
                    kind="task.reassigned",
                    summary=f"{task_id} reassigned by {by}: "
                    + ", ".join(f"{k}={v}" for k, v in changes.items())
                    + f" (state={task['state']}){': ' + note if note else ''}",
                    now=now,
                    task_id=task_id,
                    payload=payload,
                )
            updated = repo.get_task(conn, task_id)
            if updated is None:
                raise KeyError(f"unknown task: {task_id}")
        if old_work is not None:
            git_coordination.look(
                self.state_dir,
                str(old_assignee),
                moment="at reassignment",
                task_id=task_id,
                clock=self._clock,
            )
        return updated

    def acquire_lease(self, task_id: str, owner: str, *, ttl_sec: int = 1800) -> dict[str, Any]:
        now_dt = self._clock()
        now = now_dt.isoformat()
        exp = (now_dt + timedelta(seconds=max(1, int(ttl_sec)))).isoformat()
        with write_connection(self.state_dir) as conn:
            task = repo.get_task(conn, task_id)
            if task is None:
                raise KeyError(f"unknown task: {task_id}")
            cur_owner = task["lease_owner"]
            cur_exp = parse_iso(task["lease_expires_at"])
            if cur_owner and cur_owner != owner and cur_exp and cur_exp > now_dt:
                raise PermissionError(
                    f"task {task_id} lease held by {cur_owner} until {task['lease_expires_at']}"
                )
            repo.set_lease(conn, task_id, lease_owner=owner, lease_expires_at=exp, now=now)
            updated = repo.get_task(conn, task_id)
            if updated is None:
                raise KeyError(f"unknown task: {task_id}")
            return updated

    def release_lease(self, task_id: str, owner: str, *, force: bool = False) -> dict[str, Any]:
        now = self._now()
        with write_connection(self.state_dir) as conn:
            task = repo.get_task(conn, task_id)
            if task is None:
                raise KeyError(f"unknown task: {task_id}")
            cur_owner = task["lease_owner"]
            if cur_owner and cur_owner != owner and not force:
                raise PermissionError(f"cannot release lease held by {cur_owner}")
            repo.clear_lease(conn, task_id, now=now)
            updated = repo.get_task(conn, task_id)
            if updated is None:
                raise KeyError(f"unknown task: {task_id}")
            return updated

    def submit_plan(
        self,
        task_id: str,
        author: str,
        *,
        summary: str,
        steps: list[Any],
        inputs: list[Any],
        outputs: list[Any],
        test_plan: list[Any],
        files_to_touch: list[str],
        risks: list[Any] | None = None,
        parts: Mapping[str, Any] | None = None,
        locked_paths: list[str] | None = None,
        allowed_paths: list[str] | None = None,
        strict_scope: bool = False,
        no_code_changes: bool = False,
        require_spec: bool = False,
        executor_paths: list[str] | None = None,
        repo_root: Path | None = None,
    ) -> dict[str, Any]:
        """Validate and store a plan, and open Gate 1 when it is valid.

        ``parts`` holds the five plain parts (``PLAIN_PARTS`` in the domain); a plan
        without them is refused.

        With ``require_spec``, the repository under ``repo_root`` is read: standards
        refs must resolve under ``docs/standards``, ``how`` ranges must exist, and
        symbols named in ``where`` must be in the step's Python file. A file entry
        that is several paths joined by spaces is refused under the same root. The root
        defaults to the repository that holds the state directory.
        """
        parts_map: dict[str, Any] = dict(parts) if isinstance(parts, Mapping) else {}
        plan_input = {
            "summary": summary,
            "steps": steps,
            "inputs": inputs,
            "outputs": outputs,
            "test_plan": test_plan,
            "files_to_touch": files_to_touch,
            "risks": risks or [],
            "parts": parts_map,
            "no_code_changes": no_code_changes,
            "require_spec": require_spec,
        }
        paths = executor_paths
        if require_spec and paths is None:
            paths = self._owned_paths(task_id)
        anchors: dict[str, Any] = {}
        root = repo_root or self.state_dir.resolve().parent
        if require_spec:
            anchors = _read_anchors(root, steps)
            anchors["standards_sections"] = _standards_catalog(root)
        with read_connection(self.state_dir) as conn:
            open_plans = repo.open_plans_of_other_tasks(conn, task_id)
            known = repo.get_task(conn, task_id)
        validation = validate_plan(
            plan_input,
            locked_paths=locked_paths,
            allowed_paths=allowed_paths,
            strict_scope=strict_scope,
            require_spec=require_spec,
            executor_paths=paths,
            open_plans=open_plans,
            joined_entries=_joined_entries(root, files_to_touch),
            code_task=known is not None and known["role"] not in NON_BUILDING_ROLES,
            **anchors,
        )
        lessons = lesson_lines(
            self.state_dir.resolve().parent,
            files_to_touch,
            [summary, steps, test_plan, risks or [], parts_map],
        )
        if lessons:
            validation["lessons"] = lessons
        now = self._now()
        pid = new_id("plan")

        with write_connection(self.state_dir) as conn:
            task = repo.get_task(conn, task_id)
            if task is None:
                raise KeyError(f"unknown task: {task_id}")
            widening = (
                task["state"] == "in_progress"
                and task["assignee"] == author
                and any(p["status"] == "approved" for p in repo.plans_for_task(conn, task_id))
            )
            # The assignee may correct a plan that still waits at Gate 1.
            replacing = task["state"] == "plan_review" and task["assignee"] == author
            if task["state"] not in ("assigned", "planning") and not widening and not replacing:
                raise ValueError(f"cannot submit plan in state {task['state']!r}")
            version = repo.max_plan_version(conn, task_id) + 1
            # A refused plan leaves the waiting one and its gate as they are.
            if validation["valid"] and (replacing or widening):
                for waiting in repo.plans_for_task(conn, task_id):
                    if waiting["status"] == "pending_approval":
                        repo.set_plan_status(conn, waiting["plan_id"], "replaced")
                repo.close_pending_gates(
                    conn,
                    task_id,
                    status="replaced",
                    decided_by=author,
                    decision_note=f"replaced by plan v{version}",
                    decided_at=now,
                )
            plan_status = "pending_approval" if validation["valid"] else "validation_failed"
            repo.insert_plan(
                conn,
                plan_id=pid,
                task_id=task_id,
                version=version,
                author=author,
                summary=summary,
                steps_json=_dumps(steps),
                inputs_json=_dumps(inputs),
                outputs_json=_dumps(outputs),
                test_plan_json=_dumps(test_plan),
                files_to_touch_json=_dumps(files_to_touch),
                risks_json=_dumps(risks or []),
                validation_json=_dumps(validation),
                status=plan_status,
                now=now,
                require_spec=require_spec,
                parts_json=_dumps(parts_map),
            )
            plan_dict = repo.get_plan(conn, pid)
            if plan_dict is None:
                raise KeyError(f"unknown plan: {pid}")
            art_path = _write_artifact(
                self.state_dir,
                self._artifacts_dir_for(task_id),
                f"plan_v{version}.md",
                render_plan_markdown(task, plan_dict),
            )

            gate_dict: dict[str, Any] | None = None
            if validation["valid"]:
                repo.set_plan_review(conn, task_id, now=now)
                gid = new_id("gate")
                gate_payload = {
                    "plan_id": pid,
                    "plan_version": version,
                    "artifact_path": str(art_path),
                    "validation": validation,
                }
                repo.insert_gate(
                    conn,
                    gate_id=gid,
                    task_id=task_id,
                    gate_type="plan_approval",
                    requested_by=author,
                    payload_json=_dumps(gate_payload),
                    now=now,
                )
                gate_dict = repo.get_gate(conn, gid)
                bus.publish(
                    conn,
                    channel="gate",
                    from_agent=author,
                    to_agent="human",
                    kind="gate.requested",
                    summary=(
                        f"Gate 1 (Plan v{version}) awaiting approval for {task_id}: {task['title']}"
                    ),
                    now=now,
                    task_id=task_id,
                    payload={"gate_id": gid, "gate_type": "plan_approval", "plan_id": pid},
                )
                bus.publish(
                    conn,
                    channel="plan",
                    from_agent=author,
                    to_agent=master_address(conn),
                    kind="plan.submitted",
                    summary=(
                        f"Plan v{version} validated "
                        f"({validation['checks_passed']}/{validation['checks_total']}) "
                        f"for {task_id}"
                    ),
                    now=now,
                    task_id=task_id,
                    payload={"plan_id": pid, "gate_id": gid, "artifact": str(art_path)},
                )
            else:
                if not widening and not replacing:
                    repo.set_task_state(conn, task_id, "planning", now=now)
                bus.publish(
                    conn,
                    channel="plan",
                    from_agent=master_address(conn),
                    to_agent=author,
                    kind="plan.validation_failed",
                    summary=(
                        f"Plan v{version} failed validation for {task_id}: "
                        f"{'; '.join(validation['errors'])}"
                    ),
                    now=now,
                    task_id=task_id,
                    payload={"plan_id": pid, "errors": validation["errors"]},
                )

            updated_task = repo.get_task(conn, task_id)
            return {
                "task": updated_task,
                "plan": plan_dict,
                "validation": validation,
                "gate": gate_dict,
                "artifact_path": str(art_path),
            }

    def decide_gate(
        self,
        gate_id: str,
        *,
        decision: str,
        decided_by: str = "human",
        note: str = "",
        lease_ttl_sec: int = 1800,
        expected_head_sha: str | None = None,
        guard: Callable[[sqlite3.Connection], None] | None = None,
        record: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Record a decision on a pending gate: the human's, or the master's with a guard.

        ``guard`` runs inside the write lock and raises to leave the gate as it is.
        ``record`` is kept in the gate's payload.

        ``expected_head_sha`` is the pull request head the approver was shown. A Gate 2
        approval is refused when the linked head is no longer that commit.
        """
        if decision not in GATE_DECISIONS:
            raise ValueError(f"invalid gate decision: {decision!r}; expected {GATE_DECISIONS}")
        now_dt = self._clock()
        now = now_dt.isoformat()
        exp = (now_dt + timedelta(seconds=max(1, int(lease_ttl_sec)))).isoformat()
        # Git runs before the write lock is taken.
        baseline = approval_baseline(self.state_dir, gate_id) if decision == "approved" else None

        with write_connection(self.state_dir) as conn:
            gate = repo.get_gate(conn, gate_id)
            if gate is None:
                raise KeyError(f"unknown gate: {gate_id}")
            if gate["status"] != "pending":
                raise ValueError(f"gate {gate_id} already decided: {gate['status']}")

            task_id = gate["task_id"]
            task = repo.get_task(conn, task_id)
            if task is None:
                raise KeyError(f"missing task for gate {gate_id}: {task_id}")
            if guard is not None:
                guard(conn)
            gate_type = gate["gate_type"]
            payload = gate["payload"] if isinstance(gate["payload"], dict) else {}
            task_state = str(task["state"])
            if gate_type == "final_go_ahead":
                if task_state != "final_gate":
                    raise ValueError(
                        f"cannot decide Gate 2 for {task_id}: task is {task_state!r}, "
                        "expected 'final_gate'"
                    )
            elif gate_type == "plan_approval":
                widening = any(
                    p["status"] == "approved" and p["plan_id"] != payload.get("plan_id")
                    for p in repo.plans_for_task(conn, task_id)
                )
                allowed_states = (
                    ("plan_review", "in_progress", "in_review", "in_qa", "final_gate")
                    if widening
                    else ("plan_review",)
                )
                if task_state not in allowed_states:
                    raise ValueError(f"cannot decide Gate 1 for {task_id}: task is {task_state!r}")
            assignee = task["assignee"] or gate["requested_by"]

            repo.decide_gate_row(
                conn,
                gate_id,
                status=decision,
                decided_by=decided_by,
                decision_note=note,
                decided_at=now,
            )

            kept = {**(record or {}), **({"baseline": baseline} if baseline is not None else {})}
            if decision == "approved" and gate_type == "final_go_ahead":
                kept.update(_approved_heads(conn, task_id, expected_head_sha))
            if kept:
                repo.set_gate_payload(conn, gate_id, _dumps({**payload, **kept}))

            if gate_type == "plan_approval":
                self._apply_plan_gate_decision(
                    conn,
                    gate_id=gate_id,
                    task=task,
                    plan_id=payload.get("plan_id"),
                    decision=decision,
                    decided_by=decided_by,
                    assignee=assignee,
                    note=note,
                    exp=exp,
                    now=now,
                )
            elif gate_type == "final_go_ahead":
                self._apply_final_gate_decision(
                    conn,
                    gate_id=gate_id,
                    task=task,
                    decision=decision,
                    decided_by=decided_by,
                    assignee=assignee,
                    note=note,
                    now=now,
                    expected_head_sha=expected_head_sha,
                )
            else:
                raise ValueError(f"unsupported gate_type: {gate_type!r}")
            tickets.follow_task(conn, task_id, now=now)

            return {
                "gate": repo.get_gate(conn, gate_id),
                "task": repo.get_task(conn, task_id),
            }

    def send_back(
        self,
        gate_id: str,
        *,
        note: str,
        merged: bool,
        revert_note: str | None = None,
    ) -> dict[str, Any]:
        """Undo a master approval: a plan goes back to planning, a result back to work."""
        now = self._now()
        with write_connection(self.state_dir) as conn:
            gate = repo.get_gate(conn, gate_id)
            if gate is None:
                raise KeyError(f"unknown gate: {gate_id}")
            payload = dict(gate["payload"] or {})
            task_id = str(gate["task_id"])
            task = repo.get_task(conn, task_id)
            if task is None:
                raise KeyError(f"unknown task: {task_id}")
            pulls = pulls_repo.list_for_task(conn, task_id)
            already_merged = merged or any(p["state"] == "merged" for p in pulls)
            if payload.get("sent_back") or (not already_merged and not payload.get("by_master")):
                raise ValueError("only a master approval that still stands can be sent back")
            if already_merged:
                if gate["gate_type"] != "final_go_ahead":
                    raise ValueError("this work is already merged: it needs a revert pull request")
                recorded = {**payload, "sent_back": {"at": now, "note": note}}
                if revert_note:
                    recorded["revert_note"] = revert_note
                repo.set_gate_payload(conn, gate_id, _dumps(recorded))
                summary = f"Merged work of {task_id} sent back: {note or 'no note'}"
                event_payload: dict[str, Any] = {
                    "gate_id": gate_id,
                    "gate_type": gate["gate_type"],
                    "note": note,
                }
                if revert_note:
                    summary = f"{summary}. {revert_note}"
                    event_payload["revert_note"] = revert_note
                bus.publish(
                    conn,
                    channel="gate",
                    from_agent=HUMAN,
                    to_agent=task["assignee"] or master_address(conn),
                    kind="gate.changes_requested",
                    summary=summary,
                    now=now,
                    task_id=task_id,
                    payload=event_payload,
                )
                tickets.follow_task(conn, task_id, now=now)
                return {
                    "gate": repo.get_gate(conn, gate_id),
                    "task": repo.get_task(conn, task_id),
                    "merged": True,
                }
            if task["state"] == "cancelled":
                raise ValueError("the task is cancelled")
            if gate["gate_type"] == "plan_approval":
                if task["state"] == "done":
                    raise ValueError("the work is done: send the result back instead")
                repo.set_plan_status(conn, str(payload.get("plan_id")), "changes_requested")
                repo.close_pending_gates(
                    conn,
                    task_id,
                    status="replaced",
                    decided_by=HUMAN,
                    decision_note="the approved plan was sent back",
                    decided_at=now,
                )
                state = "planning"
            else:
                state = "in_progress"
            repo.set_task_state(conn, task_id, state, now=now)
            recorded = {**payload, "sent_back": {"at": now, "note": note}}
            if revert_note:
                recorded["revert_note"] = revert_note
            repo.set_gate_payload(conn, gate_id, _dumps(recorded))
            self._recompute_goal_in_tx(conn, task["goal_id"], HUMAN, now=now)
            what = "Plan" if state == "planning" else "Result"
            summary = f"{what} of {task_id} sent back: {note or 'no note'}"
            event_payload = {"gate_id": gate_id, "gate_type": gate["gate_type"], "note": note}
            if revert_note:
                summary = f"{summary}. {revert_note}"
                event_payload["revert_note"] = revert_note
            bus.publish(
                conn,
                channel="gate",
                from_agent=HUMAN,
                to_agent=task["assignee"] or master_address(conn),
                kind="gate.changes_requested",
                summary=summary,
                now=now,
                task_id=task_id,
                payload=event_payload,
            )
            tickets.follow_task(conn, task_id, now=now)
            return {"gate": repo.get_gate(conn, gate_id), "task": repo.get_task(conn, task_id)}

    def reopen_after_merge(
        self, task_id: str, *, actor: str, reason: str, approved_head: str
    ) -> None:
        """Put a done task back to work after a moved head or a trial-merge conflict."""
        now = self._now()
        with write_connection(self.state_dir) as conn:
            task = repo.get_task(conn, task_id)
            if task is None:
                raise KeyError(f"unknown task: {task_id}")
            if task["state"] != "done":
                return
            repo.set_task_state(conn, task_id, "in_progress", now=now)
            for gate in repo.gates_for_task(conn, task_id):
                if gate["gate_type"] != "final_go_ahead" or gate["status"] != "approved":
                    continue
                payload = dict(gate["payload"] or {})
                payload["reopened"] = {
                    "at": now,
                    "reason": reason,
                    "head_sha": approved_head or payload.get("head_sha") or "",
                }
                repo.set_gate_payload(conn, gate["gate_id"], _dumps(payload))
            bus.publish(
                conn,
                channel="gate",
                from_agent=actor or HUMAN,
                to_agent=task["assignee"] or master_address(conn),
                kind="task.reopened",
                summary=f"{task_id} goes back to its worker: {reason}",
                now=now,
                task_id=task_id,
                payload={"reason": reason, "head_sha": approved_head},
            )

    def _apply_plan_gate_decision(
        self,
        conn: sqlite3.Connection,
        *,
        gate_id: str,
        task: dict[str, Any],
        plan_id: str | None,
        decision: str,
        decided_by: str,
        assignee: str,
        note: str,
        exp: str,
        now: str,
    ) -> None:
        task_id = task["task_id"]
        widening = any(
            p["status"] == "approved" and p["plan_id"] != plan_id
            for p in repo.plans_for_task(conn, task_id)
        )
        if widening and decision != "approved":
            # The earlier approved plan and its owned paths stay in force.
            if plan_id:
                repo.set_plan_status(conn, plan_id, decision)
            repo.set_task_state_and_lease(
                conn,
                task_id,
                state="in_progress",
                lease_owner=assignee,
                lease_expires_at=exp,
                now=now,
            )
            outcome = "REJECTED" if decision == "rejected" else "changes requested"
            bus.publish(
                conn,
                channel="gate",
                from_agent=decided_by,
                to_agent=assignee,
                kind=f"gate.{decision}",
                summary=(
                    f"Gate 1 {outcome} for the wider plan of {task_id}; "
                    f"the earlier plan stays in force: {note or 'no note'}"
                ),
                now=now,
                task_id=task_id,
                payload={"gate_id": gate_id, "gate_type": "plan_approval", "note": note},
            )
        elif decision == "approved":
            if plan_id:
                repo.set_plan_status(conn, plan_id, "approved")
                # Only an approved plan narrows the assigned scope: a revised plan
                # must still be checked against the paths the task was given.
                repo.set_owned_paths(
                    conn,
                    task_id,
                    owned_paths_json=_dumps(repo.approved_files(conn, task_id)),
                    now=now,
                )
            repo.set_task_state_and_lease(
                conn,
                task_id,
                state="in_progress",
                lease_owner=assignee,
                lease_expires_at=exp,
                now=now,
            )
            bus.publish(
                conn,
                channel="gate",
                from_agent=decided_by,
                to_agent=assignee,
                kind="gate.approved",
                summary=f"Gate 1 APPROVED for {task_id} — cleared for implementation",
                now=now,
                task_id=task_id,
                payload={"gate_id": gate_id, "gate_type": "plan_approval", "note": note},
            )
        elif decision == "changes_requested":
            if plan_id:
                repo.set_plan_status(conn, plan_id, "changes_requested")
            repo.set_task_state(conn, task_id, "planning", now=now)
            bus.publish(
                conn,
                channel="gate",
                from_agent=decided_by,
                to_agent=assignee,
                kind="gate.changes_requested",
                summary=f"Gate 1 changes requested for {task_id}: {note or 'revise plan'}",
                now=now,
                task_id=task_id,
                payload={"gate_id": gate_id, "gate_type": "plan_approval", "note": note},
            )
        else:
            if plan_id:
                repo.set_plan_status(conn, plan_id, "rejected")
            repo.set_task_state(conn, task_id, "cancelled", now=now)
            self._recompute_goal_in_tx(conn, task["goal_id"], decided_by, now=now)
            bus.publish(
                conn,
                channel="gate",
                from_agent=decided_by,
                to_agent=assignee,
                kind="gate.rejected",
                summary=f"Gate 1 REJECTED for {task_id}: {note or 'cancelled'}",
                now=now,
                task_id=task_id,
                payload={"gate_id": gate_id, "gate_type": "plan_approval", "note": note},
            )

    def _apply_final_gate_decision(
        self,
        conn: sqlite3.Connection,
        *,
        gate_id: str,
        task: dict[str, Any],
        decision: str,
        decided_by: str,
        assignee: str,
        note: str,
        now: str,
        expected_head_sha: str | None,
    ) -> None:
        task_id = task["task_id"]
        if decision == "approved":
            # Linked pull requests must all be cleared; a task without one is allowed (M13).
            pulls = pulls_repo.list_for_task(conn, task_id)
            if expected_head_sha and head_moved(pulls, expected_head_sha):
                raise ValueError(
                    "Gate 2 cannot be approved: the pull request head changed after this "
                    "page was loaded. Reload the page and review the new commit."
                )
            require_ci = ci_is_required(settings_repo.get_setting(conn, "ci.enabled"))
            blockers = gate2_blockers(pulls, ci_required=require_ci)
            if blockers:
                raise ValueError(f"Gate 2 cannot be approved: {'; '.join(blockers)}")
            repo.set_task_state_and_lease(
                conn, task_id, state="done", lease_owner=None, lease_expires_at=None, now=now
            )
            self._recompute_goal_in_tx(conn, task["goal_id"], decided_by, now=now)
            bus.publish(
                conn,
                channel="gate",
                from_agent=decided_by,
                to_agent="all",
                kind="task.done",
                summary=f"Gate 2 APPROVED — task {task_id} DONE: {task['title']}",
                now=now,
                task_id=task_id,
                payload={"gate_id": gate_id, "gate_type": "final_go_ahead", "note": note},
            )
        elif decision == "changes_requested":
            repo.set_task_state(conn, task_id, "in_progress", now=now)
            bus.publish(
                conn,
                channel="gate",
                from_agent=decided_by,
                to_agent=assignee,
                kind="gate.changes_requested",
                summary=f"Gate 2 changes requested for {task_id}: {note or 'rework required'}",
                now=now,
                task_id=task_id,
                payload={"gate_id": gate_id, "gate_type": "final_go_ahead", "note": note},
            )
        else:
            repo.set_task_state_and_lease(
                conn, task_id, state="cancelled", lease_owner=None, lease_expires_at=None, now=now
            )
            self._recompute_goal_in_tx(conn, task["goal_id"], decided_by, now=now)
            bus.publish(
                conn,
                channel="gate",
                from_agent=decided_by,
                to_agent="all",
                kind="gate.rejected",
                summary=f"Gate 2 REJECTED — task {task_id} cancelled: {note}",
                now=now,
                task_id=task_id,
                payload={"gate_id": gate_id, "gate_type": "final_go_ahead", "note": note},
            )

    def submit_work(
        self,
        task_id: str,
        author: str,
        *,
        summary: str,
        changed_files: list[str] | None = None,
        test_summary: str = "",
        knowledge: dict[str, Any] | None = None,
        folder: Path | None = None,
    ) -> dict[str, Any]:
        if not summary or not summary.strip():
            raise ValueError("work summary is required")
        warning, checked = check_submission(
            self.state_dir, task_id, author, changed_files or [], folder=folder
        )
        # Recorded for the handover: the board otherwise knows no branch or commit of a task.
        branch, commit = head_of(checked) if checked else submitted_head(self.state_dir, author)
        handed_in: dict[str, Any] = {
            "changed_files": changed_files or [],
            "test_summary": test_summary,
            "branch": branch,
            "commit": commit,
        }
        size = work_size.of_change(self.state_dir, task_id, checked)
        handed_in["size"] = size
        now = self._now()
        with write_connection(self.state_dir) as conn:
            task = repo.get_task(conn, task_id)
            if task is None:
                raise KeyError(f"unknown task: {task_id}")
            if task["state"] != "in_progress":
                raise ValueError(
                    f"cannot submit work in state {task['state']!r}; "
                    "task must be 'in_progress' (Gate 1 approved)"
                )
            # A task that was handed in before and is in progress again was sent back.
            earlier = repo.latest_ready_for_review(conn, task_id)
            if earlier and commit and _loads_dict(earlier["payload_json"]).get("commit") == commit:
                raise ValueError(
                    "work refused: it was sent back and there is no new commit "
                    f"since {commit[:7]}. "
                    "next: commit the fix, then run submit-work again; if nothing needs to "
                    "change, make an empty commit that says why (git commit --allow-empty)"
                )
            approved = [p for p in repo.plans_for_task(conn, task_id) if p["status"] == "approved"]
            if approved:
                refusal = evidence_refusal(approved[-1]["test_plan"], test_summary)
                if refusal:
                    raise ValueError(refusal)
            mode = settings_repo.get_setting(conn, "knowledge.require_report")
            report, warn = closing_report(knowledge, require=mode)
            if warn:
                bus.publish(
                    conn,
                    channel="alert",
                    from_agent="agent_plane",
                    to_agent=master_address(conn),
                    kind="knowledge.report.missing",
                    summary=f"{author} closed {task_id} without a knowledge report",
                    now=now,
                    task_id=task_id,
                    payload={"warning": warn, "source": "task", "ref_id": task_id},
                )
            repo.set_task_state(conn, task_id, "in_review", now=now)
            reviewer_target = task["reviewer"] or "all"
            qa_target = task["qa_agent"] or "all"
            ev_rev = bus.publish(
                conn,
                channel="review",
                from_agent=author,
                to_agent=reviewer_target,
                kind="task.ready_for_review",
                summary=f"Work ready for review on {task_id}: {summary.strip()}",
                now=now,
                task_id=task_id,
                payload=handed_in,
            )
            if qa_target != reviewer_target:
                bus.publish(
                    conn,
                    channel="qa",
                    from_agent=author,
                    to_agent=qa_target,
                    kind="task.ready_for_qa",
                    summary=f"Work ready for QA on {task_id}: {summary.strip()}",
                    now=now,
                    task_id=task_id,
                    payload=handed_in,
                )
            self._knowledge.note_changed(
                conn,
                actor=author,
                files=changed_files or [],
                source="task",
                ref_id=task_id,
                now=now,
            )
            if report is not None:
                self._knowledge.accept_report(
                    conn,
                    actor=author,
                    source="task",
                    ref_id=task_id,
                    report=report.as_dict(),
                    parent_agent=None,
                    now=now,
                )
            result: dict[str, Any] = {
                "task": repo.get_task(conn, task_id),
                "event": ev_rev,
                "size": size,
            }
            if warning:
                result["warnings"] = [warning]
        signoff.after_task(
            self.state_dir,
            author,
            task_id,
            done=summary,
            tests=test_summary,
            open_items=report.open if report else (),
            files=changed_files or [],
            clock=self._clock,
        )
        git_coordination.look(
            self.state_dir,
            author,
            moment="at hand-in",
            task_id=task_id,
            folder=checked,
            clock=self._clock,
        )
        return result

    def submit_review(
        self,
        task_id: str,
        reviewer: str,
        *,
        kind: str,
        verdict: str,
        summary: str,
        findings: list[Any] | None = None,
        test_results: list[Any] | None = None,
        allow_self_review: bool = False,
        head_sha: str | None = None,
        lesson: str | None = None,
        at: str | None = None,
    ) -> dict[str, Any]:
        """Record a verdict. A passing code review may propose one lesson, citing ``at``."""
        if kind not in REVIEW_KINDS:
            raise ValueError(f"invalid review kind: {kind!r}; expected {REVIEW_KINDS}")
        if verdict not in REVIEW_VERDICTS:
            raise ValueError(f"invalid review verdict: {verdict!r}; expected {REVIEW_VERDICTS}")
        if not reviewer:
            raise ValueError("reviewer is required")
        now = self._now()
        rid = new_id("rev")
        # Checked before anything is recorded: a bad lesson must not cost the verdict.
        prepared = self._prepare_lesson(task_id, reviewer, kind, verdict, lesson, at)

        with write_connection(self.state_dir) as conn:
            task = repo.get_task(conn, task_id)
            if task is None:
                raise KeyError(f"unknown task: {task_id}")
            # A tester who finds a fault after the pass sends the result back from Gate 2.
            late_fail = task["state"] == "final_gate" and kind == "qa_test" and verdict != "pass"
            # A pull request FAIL sends it back with no note: the tester may still record one.
            adds_reason = (
                task["state"] == "in_progress"
                and kind == "qa_test"
                and verdict != "pass"
                and latest_verdicts(conn, task_id).get(kind) not in (None, "pass")
            )
            if task["state"] != "in_review" and not (late_fail or adds_reason):
                raise ValueError(
                    f"cannot submit review in state {task['state']!r}; task must be 'in_review'"
                )
            if not allow_self_review and task["assignee"] and reviewer == task["assignee"]:
                raise ValueError(
                    f"independent reviewer required: reviewer {reviewer!r} "
                    f"cannot equal task assignee {task['assignee']!r}"
                )
            _require_review_role(conn, task, reviewer, kind)
            matched_prs: list[tuple[int, str]] = []
            if kind == "qa_test":
                headed_prs = [
                    pr
                    for pr in pulls_repo.list_for_task(conn, task_id)
                    if pr.get("state") != "closed" and str(pr.get("head_sha") or "").strip()
                ]
                if headed_prs:
                    if not (head_sha and head_sha.strip()):
                        heads = ", ".join(f"#{pr['number']}@{pr['head_sha']}" for pr in headed_prs)
                        raise ValueError(
                            f"submit-qa requires --head <sha> matching the linked PR head ({heads})"
                        )
                    for pr in headed_prs:
                        matched = resolve_head_sha(head_sha, str(pr["head_sha"]))
                        if matched is None:
                            continue
                        matched_prs.append((int(pr["number"]), matched))
                    if not matched_prs:
                        heads = ", ".join(f"#{pr['number']}@{pr['head_sha']}" for pr in headed_prs)
                        raise ValueError(
                            f"QA verdict is for head {head_sha.strip()!r} but no linked PR "
                            f"matches ({heads}); re-test the current head or link it first"
                        )
                    if len({m for _, m in matched_prs}) > 1:
                        heads = ", ".join(f"#{pr['number']}@{pr['head_sha']}" for pr in headed_prs)
                        raise ValueError(
                            f"head {head_sha.strip()!r} is ambiguous across linked PRs ({heads}); "
                            "pass the full head SHA"
                        )

            if kind == "qa_test":
                pr_verdict = "PASS" if verdict == "pass" else "FAIL"
                for pr_num, pr_head in matched_prs:
                    pulls_repo.set_verdict(
                        conn,
                        task_id,
                        pr_num,
                        verdict=pr_verdict,
                        head_sha=pr_head,
                        by=reviewer,
                        now=now,
                    )
            rev_dict, art_path = record_verdict(
                conn,
                self.state_dir,
                task,
                review_id=rid,
                reviewer=reviewer,
                kind=kind,
                verdict=verdict,
                summary=summary,
                findings=findings,
                test_results=test_results,
                head_sha=head_sha,
                now=now,
            )

            gate_dict: dict[str, Any] | None = None
            blockers: list[str] = []
            if verdict == "pass":
                gate_dict, blockers = maybe_open_gate2(
                    conn,
                    task,
                    requested_by=reviewer,
                    last_review_id=rid,
                    now=now,
                    root=self.state_dir.parent,
                )

            result: dict[str, Any] = {
                "task": repo.get_task(conn, task_id),
                "review": rev_dict,
                "gate": gate_dict,
                "gate2_blockers": blockers,
                "artifact_path": str(art_path),
            }
        signoff.after_task(
            self.state_dir,
            reviewer,
            task_id,
            done=f"{kind} {verdict}: {summary}",
            clock=self._clock,
        )
        if kind == "code_review" and verdict == "pass" and task["assignee"]:
            git_coordination.look(
                self.state_dir,
                str(task["assignee"]),
                moment="before the test",
                task_id=task_id,
                clock=self._clock,
            )
        # Outside the transaction: the store opens its own.
        if prepared:
            result.update(self._propose_lesson(*prepared))
        return result

    def _prepare_lesson(
        self,
        task_id: str,
        reviewer: str,
        kind: str,
        verdict: str,
        lesson: str | None,
        at: str | None,
    ) -> tuple[_LessonSink, Mapping[str, Any]] | None:
        if lesson is None and at is None:
            return None
        if kind != "code_review" or verdict != "pass":
            raise ValueError("a lesson is proposed only with a passing submit-review")
        if not lesson or not at:
            raise ValueError("a lesson needs both --lesson and --at file:line")
        store = self._knowledge
        if not isinstance(store, _LessonSink):
            raise ValueError("this project has no knowledge store to propose a lesson to")
        with read_connection(self.state_dir) as conn:
            work = repo.latest_ready_for_review(conn, task_id)
        commit = _loads_dict(work["payload_json"]).get("commit") if work else None
        proposal = store.prepare_lesson(
            lesson, at, author=reviewer, task_id=task_id, commit=str(commit) if commit else None
        )
        return store, proposal

    def _propose_lesson(self, store: _LessonSink, proposal: Mapping[str, Any]) -> dict[str, Any]:
        try:
            proposed = store.propose_lesson(proposal)
        except (OSError, ValueError, sqlite3.Error) as exc:
            log.warning("the lesson was not proposed: %s", exc)
            return {"warnings": [f"the verdict is recorded, the lesson was not proposed: {exc}"]}
        if proposed is None:
            return {"warnings": ["a lesson with this WHEN and DO is already kept or proposed"]}
        # A proposal waits until the master keeps it after its checks (knowledge plan K6).
        return {"lesson_proposed": proposed}

    def block_task(self, task_id: str, reason: str, *, actor: str | None = None) -> dict[str, Any]:
        """Master/human: stop a task. Its state is remembered for unblock."""
        now = self._now()
        with write_connection(self.state_dir) as conn:
            if not is_moderator(conn, actor or ""):
                raise PermissionError("only a master or the human can block a task")
            task = repo.get_task(conn, task_id)
            if task is None:
                raise KeyError(f"unknown task: {task_id}")
            if task["state"] in ("done", "cancelled"):
                raise ValueError(f"cannot block terminal task in state {task['state']!r}")
            if task["state"] == "blocked":
                # A second block would overwrite the state unblock returns to.
                raise ValueError(f"task {task_id} is already blocked")
            repo.set_task_state(conn, task_id, "blocked", now=now)
            bus.publish(
                conn,
                channel="alert",
                from_agent=actor or master_address(conn),
                to_agent="all",
                kind="task.blocked",
                summary=f"Task {task_id} BLOCKED: {reason}",
                now=now,
                task_id=task_id,
                payload={"reason": reason, "prev_state": task["state"]},
            )
            updated = repo.get_task(conn, task_id)
            if updated is None:
                raise KeyError(f"unknown task: {task_id}")
            return updated

    def unblock_task(
        self, task_id: str, *, actor: str | None = None, target_state: str | None = None
    ) -> dict[str, Any]:
        """Return a blocked task to the state it was blocked in.

        ``target_state`` may only repeat that state: unblocking never moves a task
        past a gate.
        """
        now = self._now()
        with write_connection(self.state_dir) as conn:
            if not is_moderator(conn, actor or ""):
                raise PermissionError("only a master or the human can unblock a task")
            task = repo.get_task(conn, task_id)
            if task is None:
                raise KeyError(f"unknown task: {task_id}")
            if task["state"] != "blocked":
                raise ValueError(f"task {task_id} is not blocked (state={task['state']!r})")
            resume_state = task["prev_state"] or "planning"
            if resume_state not in TASK_STATES or resume_state == "blocked":
                raise ValueError(f"invalid resume state: {resume_state!r}")
            if target_state and target_state != resume_state:
                raise ValueError(f"task {task_id} can only be unblocked to {resume_state!r}")
            repo.unblock_task(conn, task_id, resume_state, now=now)
            master = master_address(conn)
            bus.publish(
                conn,
                channel="task",
                from_agent=actor or master,
                to_agent=task["assignee"] or master,
                kind="task.unblocked",
                summary=f"Task {task_id} unblocked -> {resume_state}",
                now=now,
                task_id=task_id,
                payload={"state": resume_state},
            )
            updated = repo.get_task(conn, task_id)
            if updated is None:
                raise KeyError(f"unknown task: {task_id}")
            return updated

    def cancel_task(self, task_id: str, reason: str, *, actor: str = "human") -> dict[str, Any]:
        """Master/human: cancel a task; it never returns to planning."""
        now = self._now()
        with write_connection(self.state_dir) as conn:
            if not is_moderator(conn, actor):
                raise PermissionError("only a master or the human can cancel a task")
            task = repo.get_task(conn, task_id)
            if task is None:
                raise KeyError(f"unknown task: {task_id}")
            if task["state"] in ("done", "cancelled"):
                raise ValueError(f"cannot cancel {task_id}: it is {task['state']!r}")
            repo.set_task_state_and_lease(
                conn, task_id, state="cancelled", lease_owner=None, lease_expires_at=None, now=now
            )
            repo.close_pending_gates(
                conn,
                task_id,
                status="cancelled",
                decided_by=actor,
                decision_note=f"task cancelled: {reason}",
                decided_at=now,
            )
            self._recompute_goal_in_tx(conn, task["goal_id"], actor, now=now)
            tickets.follow_task(conn, task_id, now=now)
            bus.publish(
                conn,
                channel="task",
                from_agent=actor,
                to_agent=task["assignee"] or "all",
                kind="task.cancelled",
                summary=f"Task {task_id} cancelled: {reason}",
                now=now,
                task_id=task_id,
                payload={"reason": reason},
            )
            updated = repo.get_task(conn, task_id)
            if updated is None:
                raise KeyError(f"unknown task: {task_id}")
            return updated

    # ------------------------------------------------------------------
    # Queries & Fast Sync
    # ------------------------------------------------------------------

    def get_task(self, task_id: str) -> dict[str, Any]:
        if not database_file(self.state_dir).exists():
            raise KeyError(f"unknown task: {task_id}")
        with read_connection(self.state_dir) as conn:
            task = repo.get_task(conn, task_id)
            if task is None:
                raise KeyError(f"unknown task: {task_id}")
            _with_next(conn, [task])
            # Worked out from the project: stored paths may name a folder that has moved.
            task["artifacts_dir"] = f"{self.state_dir.name}/artifacts/{task_id}"
            task["plans"] = repo.plans_for_task(conn, task_id)
            task["reviews"] = repo.reviews_for_task(conn, task_id)
            task["gates"] = repo.gates_for_task(conn, task_id)
            task["size"] = work_size.of_task(self.state_dir, conn, task)
            task["earlier_work"] = events_repo.previous_work(conn, task_id)
            task["delivered"] = delivered(conn, task)
            return task

    def list_tasks(
        self,
        *,
        state: str | None = None,
        assignee: str | None = None,
        goal_id: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        if not database_file(self.state_dir).exists():
            return []
        with read_connection(self.state_dir) as conn:
            tasks = _with_next(
                conn,
                repo.list_tasks(conn, state=state, assignee=assignee, goal_id=goal_id, limit=limit),
            )
            for task in tasks:
                self._add_card_fields(conn, task)
            return tasks

    def _add_card_fields(self, conn: sqlite3.Connection, task: dict[str, Any]) -> None:
        """What a card of the Tasks page shows beyond the task itself."""
        task_id = str(task["task_id"])
        task["size"] = work_size.of_plan(self.state_dir, conn, repo.plans_for_task(conn, task_id))
        pulls = pulls_repo.list_for_task(conn, task_id)
        newest = max(pulls, key=lambda pull: int(pull["number"]), default=None)
        task["pr"] = (
            {"number": newest["number"], "state": newest["state"]} if newest is not None else None
        )
        folder = self._artifacts_dir_for(task_id)
        task["files"] = (
            sum(1 for f in folder.iterdir() if f.is_file() and not _WRITTEN_HERE.match(f.name))
            if folder.is_dir()
            else 0
        )

    def pending_gates(self, *, gate_type: str | None = None) -> list[dict[str, Any]]:
        if not database_file(self.state_dir).exists():
            return []
        with read_connection(self.state_dir) as conn:
            gates = repo.pending_gates(conn, gate_type=gate_type)
            require_ci = ci_is_required(settings_repo.get_setting(conn, "ci.enabled"))
            for gate in gates:
                gate["blockers"] = (
                    gate2_blockers(
                        pulls_repo.list_for_task(conn, gate["task_id"]),
                        ci_required=require_ci,
                    )
                    if gate["gate_type"] == "final_go_ahead"
                    else []
                )
            return gates

    def board_snapshot(self) -> dict[str, Any]:
        if not database_file(self.state_dir).exists():
            return {
                "db_exists": False,
                "goals": [],
                "tasks": [],
                "by_state": {s: [] for s in TASK_STATES},
                "pending_gates": [],
                "agents": [],
                "latest_seq": 0,
            }
        with read_connection(self.state_dir) as conn:
            goals = [self._goal_with_progress(conn, g) for g in repo.list_goals(conn, status=None)]
            tasks = _with_next(
                conn, repo.list_tasks(conn, state=None, assignee=None, goal_id=None, limit=200)
            )
            by_state: dict[str, list[dict[str, Any]]] = {s: [] for s in TASK_STATES}
            for t in tasks:
                by_state.setdefault(t["state"], []).append(t)
            return {
                "db_exists": True,
                "goals": goals,
                "tasks": tasks,
                "by_state": by_state,
                "pending_gates": repo.pending_gates(conn, gate_type=None),
                "agents": agents_repo.list_agents(conn),
                "latest_seq": events_repo.latest_seq(conn),
            }

    def sync_agent(
        self,
        agent_id: str,
        *,
        advance_cursor: bool = False,
        limit: int = 20,
        extra_inbox: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Return compact delta feed (unread events, actionable tasks, pending gates)."""
        if not database_file(self.state_dir).exists():
            return {
                "agent_id": agent_id,
                "from_seq": 0,
                "cursor_seq": 0,
                "latest_seq": 0,
                "unread_count": 0,
                "events": [],
                "actionable_tasks": [],
                "pending_gates": [],
                "inbox": [],
                "waiting": [],
            }

        now = self._now()
        if advance_cursor:
            try:
                t = talk.Talk(self.state_dir, knowledge=self._knowledge, clock=self._clock)
                t.sweep_overdue()
                t.sweep_nudges()
            except (sqlite3.Error, ValueError, RuntimeError) as exc:
                log.warning("talk sweep during sync failed: %s", exc)
            with write_connection(self.state_dir) as conn:
                return self._collect_sync(
                    conn,
                    agent_id,
                    now=now,
                    limit=limit,
                    advance_cursor=True,
                    extra_inbox=extra_inbox,
                )

        with read_connection(self.state_dir) as conn:
            return self._collect_sync(
                conn, agent_id, now=now, limit=limit, advance_cursor=False, extra_inbox=extra_inbox
            )

    def _collect_sync(
        self,
        conn: sqlite3.Connection,
        agent_id: str,
        *,
        now: str,
        limit: int,
        advance_cursor: bool,
        extra_inbox: list[dict[str, Any]] | None,
    ) -> dict[str, Any]:
        aliases = agents_repo.addresses(conn, agent_id)[1:]
        delta = bus.poll(
            conn,
            agent_id,
            now=now,
            limit=limit,
            advance_cursor=advance_cursor,
            aliases=aliases,
        )
        actionable = repo.tasks_for_agent_sync(conn, agent_id)
        p_gates = (
            repo.pending_gates(conn, gate_type=None)
            if is_moderator(conn, agent_id)
            else repo.gates_for_agent_sync(conn, agent_id)
        )
        inbox = talk.inbox_items(conn, agent_id) + tickets.inbox_items(conn, agent_id)
        if extra_inbox:
            inbox.extend(extra_inbox)
        waiting = talk.waiting_items(conn, agent_id) + tickets.waiting_items(conn, agent_id)
        delta["actionable_tasks"] = actionable
        delta["pending_gates"] = p_gates
        delta["inbox"] = inbox
        delta["waiting"] = waiting
        return delta


def _artifacts_dir(state_dir: Path, task_id: str) -> Path:
    return state_dir / "artifacts" / task_id


def record_verdict(
    conn: sqlite3.Connection,
    state_dir: Path,
    task: Mapping[str, Any],
    *,
    review_id: str,
    reviewer: str,
    kind: str,
    verdict: str,
    summary: str,
    now: str,
    findings: list[Any] | None = None,
    test_results: list[Any] | None = None,
    head_sha: str | None = None,
) -> tuple[dict[str, Any], Path]:
    """File a verdict. A failed one withdraws a waiting Gate 2 and returns the work.

    ``submit-review``, ``submit-qa`` and a FAIL from ``pr-verdict`` all come through
    here; the caller has checked the task state and who may give the verdict.
    Returns the review record and its file.
    """
    task_id = str(task["task_id"])
    summary = summary.strip()
    repo.insert_review(
        conn,
        review_id=review_id,
        task_id=task_id,
        reviewer=reviewer,
        kind=kind,
        verdict=verdict,
        summary=summary,
        findings_json=_dumps(findings or []),
        test_results_json=_dumps(test_results or []),
        now=now,
    )
    record = repo.get_review(conn, review_id)
    if record is None:
        raise KeyError(f"unknown review: {review_id}")
    path = _write_artifact(
        state_dir,
        _artifacts_dir(state_dir, task_id),
        f"{kind}_{review_id}.md",
        render_review_markdown(task, record),
    )

    master = master_address(conn)
    channel = "qa" if kind == "qa_test" else "review"
    bus.publish(
        conn,
        channel=channel,
        from_agent=reviewer,
        to_agent=master,
        kind="review.recorded",
        summary=f"{kind} {verdict} on {task_id} by {reviewer}: {summary}",
        now=now,
        task_id=task_id,
        # The head is kept so that a pull request linked later can get the verdict.
        payload={
            "review_id": review_id,
            "kind": kind,
            "verdict": verdict,
            "reviewer": reviewer,
            "head_sha": (head_sha or "").strip(),
        },
    )
    if verdict == "pass":
        return record, path

    if task["state"] == "final_gate":
        repo.close_pending_gates(
            conn,
            task_id,
            status="changes_requested",
            decided_by=reviewer,
            decision_note=f"QA {verdict} by {reviewer}: {summary}",
            decided_at=now,
        )
    repo.set_task_state(conn, task_id, "in_progress", now=now)
    bus.publish(
        conn,
        channel=channel,
        from_agent=reviewer,
        to_agent=task["assignee"] or master,
        kind="review.failed",
        summary=f"{kind} {verdict} on {task_id} — returned to in_progress: {summary}",
        now=now,
        task_id=task_id,
        payload={
            "review_id": review_id,
            "kind": kind,
            "verdict": verdict,
            "findings": findings or [],
        },
    )
    return record, path


def maybe_open_gate2(
    conn: sqlite3.Connection,
    task: dict[str, Any],
    *,
    requested_by: str,
    last_review_id: str | None,
    now: str,
    root: Path | None = None,
) -> tuple[dict[str, Any] | None, list[str]]:
    """Open Gate 2 when both reviews passed and no PR blocker remains."""
    task_id = str(task["task_id"])
    latest_by_kind = latest_verdicts(conn, task_id)
    if latest_by_kind.get("code_review") != "pass" or latest_by_kind.get("qa_test") != "pass":
        return None, []
    require_ci = ci_is_required(settings_repo.get_setting(conn, "ci.enabled"))
    blockers = gate2_blockers(pulls_repo.list_for_task(conn, task_id), ci_required=require_ci)
    if blockers:
        return None, blockers
    gates = repo.gates_for_task(conn, task_id)
    if any(g["gate_type"] == "final_go_ahead" and g["status"] == "pending" for g in gates):
        return None, []
    previous = _reopened_approval(gates)
    current_head = _current_pull_head(conn, task_id)
    old_head = str((previous or {}).get("head_sha") or "")
    root = root or _repo_root(conn)
    if (
        previous
        and old_head
        and current_head
        and root is not None
        and _same_tree(root, old_head, current_head)
    ):
        repo.set_task_state_and_lease(
            conn, task_id, state="done", lease_owner=None, lease_expires_at=None, now=now
        )
        _keep_approval_head(conn, gates, current_head)
        bus.publish(
            conn,
            channel="gate",
            from_agent=requested_by,
            to_agent="all",
            kind="task.done",
            summary=f"Gate 2 still stands for {task_id}: the content did not change",
            now=now,
            task_id=task_id,
            payload={"head_sha": current_head, "since_head": old_head},
        )
        return None, []
    master = master_address(conn)
    repo.set_task_state(conn, task_id, "final_gate", now=now)
    gid = new_id("gate")
    payload: dict[str, Any] = {
        "code_review": "pass",
        "qa_test": "pass",
        "last_review_id": last_review_id,
    }
    if previous and old_head:
        payload["since_head"] = old_head
        if root is not None and current_head:
            payload["difference"] = _diff_files(root, old_head, current_head)
    repo.insert_gate(
        conn,
        gate_id=gid,
        task_id=task_id,
        gate_type="final_go_ahead",
        requested_by=requested_by,
        payload_json=_dumps(payload),
        now=now,
    )
    gate_dict = repo.get_gate(conn, gid)
    bus.publish(
        conn,
        channel="gate",
        from_agent=master,
        to_agent="human",
        kind="gate.requested",
        summary=f"Gate 2 (Final Go-Ahead) ready for {task_id} (Review+QA PASS): {task['title']}",
        now=now,
        task_id=task_id,
        payload={"gate_id": gid, "gate_type": "final_go_ahead"},
    )
    return gate_dict, []


def _repo_root(conn: sqlite3.Connection) -> Path | None:
    """The project folder that holds this database, when it can be read."""
    row = conn.execute("PRAGMA database_list").fetchone()
    path = Path(str(row["file"])) if row and row["file"] else None
    if path is None or not path.is_file():
        return None
    return path.parent.parent


def _keep_approval_head(
    conn: sqlite3.Connection, gates: list[dict[str, Any]], current_head: str
) -> None:
    """Point the standing Gate 2 approval at the new head when the content did not change."""
    approved = [
        gate
        for gate in gates
        if gate["gate_type"] == "final_go_ahead" and gate["status"] == "approved"
    ]
    if not approved:
        return
    gate = approved[-1]
    payload = dict(gate.get("payload") or {})
    payload["head_sha"] = current_head
    heads = payload.get("heads")
    if isinstance(heads, dict) and heads:
        payload["heads"] = {str(key): current_head for key in heads}
    repo.set_gate_payload(conn, gate["gate_id"], _dumps(payload))


def _reopened_approval(gates: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The reopen record on the last approved Gate 2, when that approval was sent back to work."""
    approved = [
        gate
        for gate in gates
        if gate["gate_type"] == "final_go_ahead" and gate["status"] == "approved"
    ]
    if not approved:
        return None
    reopened = (approved[-1].get("payload") or {}).get("reopened")
    return reopened if isinstance(reopened, dict) else None


def _current_pull_head(conn: sqlite3.Connection, task_id: str) -> str:
    heads = [
        str(pull.get("head_sha") or "")
        for pull in pulls_repo.list_for_task(conn, task_id)
        if pull["state"] != "closed" and pull.get("head_sha")
    ]
    return heads[0] if len(heads) == 1 else ""


def _same_tree(root: Path, old: str, new: str) -> bool:
    try:
        return _git_out(root, "rev-parse", f"{old}^{{tree}}") == _git_out(
            root, "rev-parse", f"{new}^{{tree}}"
        )
    except ValueError:
        return False


def _diff_files(root: Path, old: str, new: str) -> list[str]:
    try:
        text = _git_out(root, "diff", "--name-only", old, new)
    except ValueError:
        return []
    return [line for line in text.splitlines() if line]


def _git_out(root: Path, *args: str) -> str:
    proc = subprocess.run(  # noqa: S603
        ["git", "-C", str(root), "-c", "core.fsmonitor=false", *args],  # noqa: S607
        check=False,
        capture_output=True,
        timeout=120,
        text=True,
    )
    if proc.returncode != 0:
        raise ValueError((proc.stderr or proc.stdout).strip() or "git failed")
    return (proc.stdout or "").strip()
