"""Link pull requests to a task and record a QA verdict per head commit (M13).

The plane does not call GitHub: whoever links a pull request reports its title,
head, state and CI.
"""

from __future__ import annotations

import logging
import sqlite3
from pathlib import Path
from typing import Any

from agentplane.domain.pulls import (
    CI_STATUSES,
    PR_STATES,
    QA_VERDICTS,
    gate2_blockers,
    is_stale,
    resolve_head_sha,
)
from agentplane.services import bus
from agentplane.services.clock import Clock, iso, utc_now
from agentplane.services.roles import master_address, qa_agent
from agentplane.storage.db import read_connection, write_connection
from agentplane.storage.repositories import pulls as pulls_repo
from agentplane.storage.repositories import workflow as tasks_repo

__all__ = ["PullService"]

log = logging.getLogger(__name__)


class PullService:
    """Pull request records of one project."""

    def __init__(self, state_dir: Path, *, clock: Clock | None = None) -> None:
        self.state_dir = state_dir
        self._clock = clock or utc_now

    def records(self, task_id: str) -> dict[str, Any]:
        """Return ``{prs, gate2_ready, gate2_blockers}`` as the dashboard reads them."""
        with read_connection(self.state_dir) as conn:
            _task(conn, task_id)
            rows = pulls_repo.list_for_task(conn, task_id)
        blockers = gate2_blockers(rows)
        return {
            "prs": [_view(row) for row in rows],
            "gate2_ready": not blockers,
            "gate2_blockers": blockers,
        }

    def link(
        self,
        task_id: str,
        number: int,
        *,
        by: str,
        title: str | None = None,
        head_sha: str | None = None,
        state: str | None = None,
        ci: str | None = None,
    ) -> dict[str, Any]:
        """Link a pull request, or update one. A field left out keeps its value.

        A new link without a state is a draft, so it cannot pass Gate 2 by omission.
        A new head has not been built yet: its CI is ``pending`` unless ``ci`` is given.
        """
        _check_number(number)
        if state and state not in PR_STATES:
            raise ValueError(f"invalid pull request state: {state!r}; expected {PR_STATES}")
        if ci and ci not in CI_STATUSES:
            raise ValueError(f"invalid CI result: {ci!r}; expected {CI_STATUSES}")
        now = iso(self._clock())
        with write_connection(self.state_dir) as conn:
            task = _task(conn, task_id)
            old = pulls_repo.get_pull(conn, task_id, number) or {}
            head = (head_sha or "").strip() or old.get("head_sha") or ""
            kept_ci = old.get("ci_status") if head == old.get("head_sha") else None
            pulls_repo.upsert_pull(
                conn,
                task_id=task_id,
                number=number,
                title=title or old.get("title") or f"PR #{number}",
                head_sha=head,
                state=state or old.get("state") or "draft",
                ci_status=ci or kept_ci or "pending",
                linked_by=by,
                now=now,
            )
            bus.publish(
                conn,
                channel="review",
                from_agent=by,
                to_agent=master_address(conn),
                kind="pr.linked",
                summary=f"PR #{number} linked to {task_id}",
                now=now,
                task_id=task_id,
                payload={"number": number},
            )
            if task["state"] == "in_review":
                from agentplane.services.workflow import maybe_open_gate2

                maybe_open_gate2(conn, task, requested_by=by, last_review_id=None, now=now)
        return self.records(task_id)

    def verdict(
        self, task_id: str, number: int, *, verdict: str, head_sha: str, by: str
    ) -> dict[str, Any]:
        """Record the QA agent's verdict on the pull request's current head."""
        if verdict not in QA_VERDICTS:
            raise ValueError(f"invalid QA verdict: {verdict!r}; expected {QA_VERDICTS}")
        _check_number(number)
        now = iso(self._clock())
        with write_connection(self.state_dir) as conn:
            task = _task(conn, task_id)
            expected = task.get("qa_agent") or qa_agent(conn)
            if not expected or by != expected or by == task.get("assignee"):
                raise PermissionError(
                    f"only the task's QA agent ({expected or 'not set'}) may give a verdict, "
                    "and never on its own task"
                )
            row = pulls_repo.get_pull(conn, task_id, number)
            if row is None:
                raise KeyError(f"PR #{number} is not linked to {task_id}")
            matched = resolve_head_sha(head_sha, str(row["head_sha"] or ""))
            if matched is None:
                raise ValueError(
                    f"verdict is for head {head_sha!r} but PR #{number} is linked at "
                    f"{row['head_sha']!r}; link the current head first"
                )
            if head_sha.strip() != matched:
                ambiguous = [
                    f"#{other['number']}@{other['head_sha']}"
                    for other in pulls_repo.list_for_task(conn, task_id)
                    if int(other["number"]) != number
                    and other.get("state") != "closed"
                    and (resolved := resolve_head_sha(head_sha, str(other.get("head_sha") or "")))
                    is not None
                    and resolved != matched
                ]
                if ambiguous:
                    raise ValueError(
                        f"head {head_sha.strip()!r} is ambiguous across linked PRs "
                        f"(#{number}@{matched}, {', '.join(ambiguous)}); pass the full head SHA"
                    )
            pulls_repo.set_verdict(
                conn, task_id, number, verdict=verdict, head_sha=matched, by=by, now=now
            )
            bus.publish(
                conn,
                channel="qa",
                from_agent=by,
                to_agent=master_address(conn),
                kind="qa.verdict",
                summary=f"QA {verdict} on PR #{number} at {matched} for {task_id}",
                now=now,
                task_id=task_id,
                payload={"number": number, "verdict": verdict, "head_sha": matched},
            )
            if task["state"] == "in_review":
                from agentplane.services.workflow import maybe_open_gate2

                maybe_open_gate2(conn, task, requested_by=by, last_review_id=None, now=now)
        log.debug("QA %s on #%s of %s", verdict, number, task_id)
        return self.records(task_id)


def _check_number(number: int) -> None:
    """Refuse a number no pull request can have, including one SQLite cannot store."""
    if not 0 < number < 2**63:
        raise ValueError("pull request number must be a positive 64-bit integer")


def _task(conn: sqlite3.Connection, task_id: str) -> dict[str, Any]:
    task = tasks_repo.get_task(conn, task_id)
    if task is None:
        raise KeyError(f"unknown task: {task_id}")
    return task


def _view(row: dict[str, Any]) -> dict[str, Any]:
    qa = None
    if row["qa_verdict"]:
        qa = {"verdict": row["qa_verdict"], "head_sha": row["qa_head_sha"], "at": row["qa_at"]}
    return {
        "number": row["number"],
        "title": row["title"],
        "state": row["state"],
        "head_sha": row["head_sha"],
        "ci": {"status": row["ci_status"], "checks": []},
        "reviews": [],
        "qa": qa,
        "stale": is_stale(row),
    }
