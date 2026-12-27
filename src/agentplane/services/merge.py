"""Merge a finished pull request: lock, trial merge, check, then push to main.

Git and the check run outside the database lock. The pull request is recorded as
merged only after the approved head is in origin's main.
"""

from __future__ import annotations

import fcntl
import json
import logging
import os
import shlex
import shutil
import signal
import sqlite3
import subprocess
import tempfile
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any, Final

from agentplane.domain.merge import Facts, refusals
from agentplane.domain.pulls import ci_is_required
from agentplane.domain.talk import HUMAN
from agentplane.services import bus
from agentplane.services import work_size as sizes
from agentplane.services.clock import iso, utc_now
from agentplane.services.pulls import PullService
from agentplane.services.roles import is_moderator, switch_permission_off
from agentplane.services.talk import Talk
from agentplane.services.workflow import WorkflowEngine
from agentplane.storage.db import read_connection, write_connection
from agentplane.storage.repositories import agents as agents_repo
from agentplane.storage.repositories import pulls as pulls_repo
from agentplane.storage.repositories import settings
from agentplane.storage.repositories import talk as talk_repo
from agentplane.storage.repositories import workflow as tasks_repo

__all__ = ["CHECK_TIMEOUT_S", "MergeService"]

log = logging.getLogger(__name__)

CHECK_TIMEOUT_S: Final = 45 * 60
_GIT_TIMEOUT_S: Final = 120
_LOCK_NAME: Final = "merge.lock"
_MAIN: Final = "main"


class MergeService:
    """One project's merge command."""

    def __init__(self, state_dir: Path) -> None:
        self.state_dir = state_dir

    def merge(
        self,
        task_id: str,
        actor: str,
        *,
        folder: Path | None = None,
        human_at_terminal: bool = False,
    ) -> str:
        """Merge the approved head, or raise every refusal in one error."""
        root = self._root(folder)
        facts = self._facts(task_id, actor, root, human_at_terminal=human_at_terminal)
        facts = self._with_size(task_id, self._known_approval(root, facts))
        landed = self._landed(task_id, actor, root, facts)
        if landed is not None:
            return landed
        found = refusals(facts)
        if found:
            self._after_refusal(task_id, actor, facts, found)
            raise ValueError(" ".join(found))
        with self._lock():
            previous = _catch_stop_signals()
            try:
                facts = self._facts(
                    task_id, actor, root, human_at_terminal=human_at_terminal, lock_held=False
                )
                facts = self._with_size(task_id, self._known_approval(root, facts))
                landed = self._landed(task_id, actor, root, facts)
                if landed is not None:
                    return landed
                found = refusals(facts)
                if found:
                    self._after_refusal(task_id, actor, facts, found)
                    raise ValueError(" ".join(found))
                return self._run(task_id, actor, root, facts)
            finally:
                _restore_signals(previous)

    def _root(self, folder: Path | None) -> Path:
        start = (folder or self.state_dir.parent).resolve()
        for candidate in (start, *start.parents):
            git_dir = candidate / ".git"
            if git_dir.exists():
                return candidate
        return start

    def _known_approval(self, root: Path, facts: Facts) -> Facts:
        if facts.approved_head or not facts.pull_head or not facts.has_git:
            return facts
        try:
            _git(root, "fetch", "-q", "origin")
        except ValueError:
            return facts
        if _already_in_main(root, facts.pull_head, facts.pull_number):
            return replace(facts, approved_head=facts.pull_head)
        return facts

    def _with_size(self, task_id: str, facts: Facts) -> Facts:
        if not facts.caller_is_master or not facts.approved_head or facts.work_size is not None:
            return facts
        measured = sizes.of_commit(self.state_dir, task_id, facts.approved_head)
        if measured is None:
            return facts
        return replace(
            facts,
            work_size=str(measured.get("size") or "") or None,
            work_size_reason=str(measured.get("reason") or "") or None,
        )

    def _landed(self, task_id: str, actor: str, root: Path, facts: Facts) -> str | None:
        caller = [
            line
            for line in refusals(replace(facts, already_merged=True, has_pull=True))
            if line != "This pull request is merged already."
        ]
        if facts.already_merged:
            if caller:
                raise ValueError(" ".join(caller))
            return "merged already"
        head = facts.approved_head or facts.pull_head
        if not head or not facts.has_git or not facts.pull_number:
            return None
        try:
            _git(root, "fetch", "-q", "origin")
        except ValueError:
            return None
        if not _already_in_main(root, head, facts.pull_number):
            return None
        if caller:
            raise ValueError(" ".join(caller))
        PullService(self.state_dir).mark_merged(task_id, int(facts.pull_number), by=actor)
        self._record_merge(task_id, actor, root, facts)
        self._check_main(task_id, actor, root, facts)
        return "merged"

    def _facts(
        self,
        task_id: str,
        actor: str,
        root: Path,
        *,
        human_at_terminal: bool,
        lock_held: bool | None = None,
    ) -> Facts:
        has_git = (root / ".git").exists() or (root / ".git").is_file()
        with read_connection(self.state_dir) as conn:
            task = tasks_repo.get_task(conn, task_id)
            if task is None:
                raise KeyError(f"unknown task: {task_id}")
            pulls = [
                row for row in pulls_repo.list_for_task(conn, task_id) if row["state"] != "closed"
            ]
            open_pulls = [row for row in pulls if row["state"] != "merged"]
            merged_pulls = [row for row in pulls if row["state"] == "merged"]
            already_merged = not open_pulls and bool(merged_pulls)
            record = (
                open_pulls[0]
                if len(open_pulls) == 1
                else (merged_pulls[0] if already_merged and len(merged_pulls) == 1 else None)
            )
            agent = agents_repo.get_agent(conn, actor)
            permission = settings.get_setting(conn, "master.permission")
            merge_check = settings.get_setting(conn, "merge.check")
            ci_required = ci_is_required(settings.get_setting(conn, "ci.enabled"))
            named = _named_tasks(conn, int(record["number"])) if record else [task]
            tasks_done = all(item.get("state") == "done" for item in named) if named else None
            number = int(record["number"]) if record else None
            approved = _approved_head(conn, task_id, number)
            plans = tasks_repo.plans_for_task(conn, task_id)
            authors = [str(plan.get("author") or "") for plan in plans]
            own_work = actor in (str(task.get("assignee") or ""), *authors)
        caller_is_human = actor == HUMAN and human_at_terminal
        caller_is_master = bool(agent and agent["tier"] == "master") or (
            actor != HUMAN and is_moderator_safe(self.state_dir, actor)
        )
        remote_head = None
        targets_main = None
        if has_git and record is not None and not already_merged:
            remote_head = _remote_head(root, int(record["number"]))
            targets_main = _targets_main(root, int(record["number"]))
        held = lock_held if lock_held is not None else _lock_held(self.state_dir)
        size = None
        size_reason = None
        if caller_is_master and approved:
            measured = sizes.of_commit(self.state_dir, task_id, approved)
            if measured is not None:
                size = str(measured.get("size") or "") or None
                size_reason = str(measured.get("reason") or "") or None
        return Facts(
            caller=actor or None,
            caller_is_human=caller_is_human,
            caller_is_master=caller_is_master if actor else None,
            permission=permission,
            has_git=has_git,
            has_pull=bool(open_pulls) or already_merged,
            pull_number=int(record["number"]) if record else None,
            pull_state=str(record["state"]) if record else None,
            pull_head=str(record["head_sha"] or "") or None if record else None,
            targets_main=targets_main,
            approved_head=approved,
            remote_head=remote_head,
            qa_verdict=str(record["qa_verdict"]) if record and record.get("qa_verdict") else None,
            qa_head_sha=(
                str(record["qa_head_sha"]) if record and record.get("qa_head_sha") else None
            ),
            qa_by=str(record["qa_by"]) if record and record.get("qa_by") else None,
            ci_status=str(record["ci_status"]) if record else None,
            ci_required=ci_required,
            tasks_done=tasks_done,
            merge_check=merge_check,
            lock_held=held,
            open_pull_count=len(open_pulls),
            already_merged=already_merged,
            master_own_work=own_work if caller_is_master else False,
            work_size=size if caller_is_master else "small",
            work_size_reason=size_reason,
        )

    def _run(self, task_id: str, actor: str, root: Path, facts: Facts) -> str:
        head = str(facts.approved_head)
        number = int(facts.pull_number or 0)
        _git(root, "fetch", "-q", "origin")
        if _already_in_main(root, head, number):
            PullService(self.state_dir).mark_merged(task_id, number, by=actor)
            self._record_merge(task_id, actor, root, facts)
            self._check_main(task_id, actor, root, facts)
            return "merged"
        remote_head = _remote_head(root, number)
        if remote_head is None:
            raise ValueError(f"The remote head of pull request #{number} could not be read.")
        if remote_head != head:
            reason = f"The head of pull request #{number} moved. Fix it."
            self._reopen(task_id, actor, head, reason)
            self._order_fix(task_id, actor, reason)
            raise ValueError(
                f"The head of pull request #{number} moved. "
                "The task goes back to its worker. The worker must fix it."
            )
        tested_main = _git(root, "rev-parse", "origin/main")
        trial = Path(tempfile.mkdtemp(prefix="agentplane-merge-"))
        merge_commit = ""
        try:
            _git(root, "clone", "-q", str(root / ".git"), str(trial))
            _git(trial, "remote", "set-url", "origin", _origin_url(root))
            _git(trial, "fetch", "-q", "origin")
            _git(trial, "checkout", "-q", "--detach", tested_main)
            trial_result = _trial_merge(trial, head)
            if trial_result == "conflict":
                reason = f"The trial merge of pull request #{number} conflicted. Fix it."
                self._reopen(task_id, actor, head, reason)
                self._order_fix(task_id, actor, reason)
                raise ValueError(
                    f"The trial merge of pull request #{number} conflicted. "
                    "The task goes back to its worker. The worker must fix it."
                )
            if trial_result != "ok":
                raise ValueError(
                    f"The trial merge of pull request #{number} failed. Nothing was pushed."
                )
            merge_commit = _git(trial, "rev-parse", "HEAD")
            _run_check(trial, str(facts.merge_check or ""))
            if _git(trial, "rev-parse", "HEAD") != merge_commit:
                raise ValueError("The check changed the trial merge. Nothing was pushed.")
            _git(root, "fetch", "-q", "origin")
            now_main = _git(root, "rev-parse", "origin/main")
            if now_main != tested_main:
                raise ValueError("Main moved during the combined check: run again.")
            pushed = _push_main(trial, merge_commit)
            if pushed != "ok":
                _git(root, "fetch", "-q", "origin")
                if not _commit_in_main(root, merge_commit) and not _already_in_main(
                    root, head, number
                ):
                    if pushed == "refused":
                        raise ValueError(
                            f"main refused the push. Merge pull request {number} on the host at "
                            f"{head}, then run this command again."
                        )
                    raise ValueError(
                        "The push to main did not finish, and the merge commit is not in main."
                    )
        except BaseException:
            _stop_active_check()
            raise
        finally:
            shutil.rmtree(trial, ignore_errors=True)
        _git(root, "fetch", "-q", "origin")
        if not _already_in_main(root, head, number):
            raise ValueError("The approved head is not in main after the merge.")
        PullService(self.state_dir).mark_merged(task_id, number, by=actor)
        self._record_merge(task_id, actor, root, facts, commit=merge_commit)
        self._check_main(task_id, actor, root, facts)
        return "merged"

    def _after_refusal(self, task_id: str, actor: str, facts: Facts, found: list[str]) -> None:
        if not _caller_may_merge(facts):
            return
        self._maybe_order(task_id, actor, facts, found)
        self._maybe_reopen(task_id, actor, facts, found)

    def _maybe_order(self, task_id: str, actor: str, facts: Facts, found: list[str]) -> None:
        text = " ".join(found)
        if "moved" in text or "not the commit approved" in text:
            self._order_fix(task_id, actor, text)

    def _maybe_reopen(self, task_id: str, actor: str, facts: Facts, found: list[str]) -> None:
        text = " ".join(found)
        if "moved" in text or "not the commit approved" in text:
            self._reopen(task_id, actor, str(facts.approved_head or ""), text)

    def _reopen(self, task_id: str, actor: str, approved_head: str, reason: str) -> None:
        WorkflowEngine(self.state_dir).reopen_after_merge(
            task_id, actor=actor, reason=reason, approved_head=approved_head
        )

    def _record_merge(
        self,
        task_id: str,
        actor: str,
        root: Path,
        facts: Facts,
        *,
        commit: str | None = None,
    ) -> None:
        now = _now()
        head = str(facts.approved_head or facts.pull_head or "")
        number = int(facts.pull_number or 0)
        commit = commit or _commit_to_revert(root, head, number, recorded=None)
        with write_connection(self.state_dir) as conn:
            for gate in tasks_repo.gates_for_task(conn, task_id):
                if gate["gate_type"] != "final_go_ahead" or gate["status"] != "approved":
                    continue
                payload = dict(gate["payload"] or {})
                payload["merged"] = {"at": now, "by": actor, "commit": commit or "", "head": head}
                tasks_repo.set_gate_payload(conn, gate["gate_id"], _dumps(payload))

    def _check_main(self, task_id: str, actor: str, root: Path, facts: Facts) -> None:
        command = str(facts.merge_check or "")
        trial = Path(tempfile.mkdtemp(prefix="agentplane-main-"))
        try:
            _git(root, "fetch", "-q", "origin")
            _git(root, "clone", "-q", str(root / ".git"), str(trial))
            _git(trial, "remote", "set-url", "origin", _origin_url(root))
            _git(trial, "fetch", "-q", "origin")
            _git(trial, "checkout", "-q", "--detach", "origin/main")
            try:
                _run_check(trial, command, on_main=True)
            except ValueError as exc:
                self._on_main_failed(task_id, actor, facts, str(exc))
                raise ValueError(
                    "Main failed its check after the merge. A worker will open a revert "
                    "pull request, and the master's permission is off."
                ) from exc
        finally:
            shutil.rmtree(trial, ignore_errors=True)

    def _on_main_failed(self, task_id: str, actor: str, facts: Facts, detail: str) -> None:
        number = int(facts.pull_number or 0)
        sentence = (
            "Main failed its check after the merge. A worker will open a revert "
            "pull request, and the master's permission is off."
        )
        self._order_fix(
            task_id,
            actor,
            f"Open a revert pull request for pull request #{number}. Do not rewrite main. {detail}",
            reopen=False,
        )
        self._tell_human(actor, sentence)
        now = _now()
        with write_connection(self.state_dir) as conn:
            switch_permission_off(conn, by=actor or HUMAN, now=now)
            for gate in tasks_repo.gates_for_task(conn, task_id):
                if gate["gate_type"] != "final_go_ahead" or gate["status"] != "approved":
                    continue
                payload = dict(gate["payload"] or {})
                payload["revert_ordered"] = True
                tasks_repo.set_gate_payload(conn, gate["gate_id"], _dumps(payload))

    def _tell_human(self, actor: str, sentence: str) -> None:
        now = _now()
        with write_connection(self.state_dir) as conn:
            bus.publish(
                conn,
                channel="alert",
                from_agent=actor or HUMAN,
                to_agent=HUMAN,
                kind="merge.main_failed",
                summary=sentence,
                now=now,
            )

    def merge_status(self, task_id: str, *, folder: Path | None = None) -> str:
        """``merged``, ``open``, or ``unknown`` after a fetch and a host check."""
        root = self._root(folder)
        with read_connection(self.state_dir) as conn:
            linked = [
                row
                for row in pulls_repo.list_for_task(conn, task_id)
                if row["state"] not in ("closed",)
            ]
            approved = {
                int(row["number"]): _approved_head(conn, task_id, int(row["number"])) or ""
                for row in linked
                if row.get("number") is not None
            }
        try:
            _git(root, "fetch", "-q", "origin")
        except ValueError:
            # A recorded merge stays merged when the remote cannot be read.
            return "merged" if any(row["state"] == "merged" for row in linked) else "unknown"
        unknown = False
        for row in linked:
            number = int(row["number"]) if row.get("number") is not None else None
            landed = _pull_landed_or_unknown(root, row, approved.get(number or 0, ""))
            if landed == "merged":
                return "merged"
            if landed == "unknown":
                unknown = True
        return "unknown" if unknown else "open"

    def open_revert(
        self, task_id: str, actor: str, *, folder: Path | None = None
    ) -> dict[str, Any]:
        """Open a revert pull request for merged work. Main is not rewritten."""
        root = self._root(folder)
        with read_connection(self.state_dir) as conn:
            task = tasks_repo.get_task(conn, task_id) or {}
            linked = [
                row
                for row in pulls_repo.list_for_task(conn, task_id)
                if row["state"] not in ("closed",)
            ]
            approved = {
                int(row["number"]): _approved_head(conn, task_id, int(row["number"])) or ""
                for row in linked
                if row.get("number") is not None
            }
        _git(root, "fetch", "-q", "origin")
        pulls = [
            row
            for row in linked
            if _pull_landed(
                root,
                row,
                approved.get(int(row["number"]), "") if row.get("number") is not None else "",
            )
        ]
        if not pulls:
            raise ValueError("This task has no merged pull request to revert.")
        number = int(pulls[0]["number"])
        approved_head = approved.get(number, "")
        head = approved_head or str(pulls[0]["head_sha"] or "")
        title = str(task.get("title") or task_id)
        recorded = _recorded_merge_commit(self.state_dir, task_id)
        target = _commit_to_revert(root, head, number, recorded=recorded)
        if not target:
            raise ValueError(
                "The merge commit of this task could not be found with certainty. "
                "Nothing was reverted."
            )
        name, email = _repo_identity(root)
        branch = f"revert-{task_id}-{number}"
        work = Path(tempfile.mkdtemp(prefix="agentplane-revert-"))
        try:
            _git(root, "clone", "-q", str(root / ".git"), str(work))
            _git(work, "remote", "set-url", "origin", _origin_url(root))
            _git(work, "fetch", "-q", "origin")
            # A revert branch that is on the remote may hold commits of others by now, so
            # it is never pushed to again: only its pull request is asked for.
            if _git(work, "ls-remote", "--heads", "origin", branch, allow=(1,)):
                left = f"The branch {branch} was there already and was not changed"
            else:
                left = f"Pushed branch: {branch}"
                _git(work, "checkout", "-q", "-B", branch, "origin/main")
                targets = _revert_targets(work, target, head, number)
                if not targets:
                    raise ValueError(
                        "The merge commit of this task could not be found with certainty. "
                        "Nothing was reverted."
                    )
                for commit in targets:
                    _revert_commit(work, commit, name, email)
                _git(
                    work,
                    "-c",
                    f"user.name={name}",
                    "-c",
                    f"user.email={email}",
                    "-c",
                    "commit.gpgsign=false",
                    "commit",
                    "-m",
                    f"Revert {title}",
                )
                _git(work, "push", "-q", "-u", "origin", branch)
            try:
                url = _gh_create(work, branch, f"Revert {title}", f"Revert pull request #{number}.")
            except ValueError as exc:
                raise ValueError(f"{exc} {left}") from exc
        finally:
            shutil.rmtree(work, ignore_errors=True)
        return {"branch": branch, "url": url, "number": number, "by": actor, "commit": target}

    def _order_fix(self, task_id: str, actor: str, body: str, *, reopen: bool = True) -> None:
        with read_connection(self.state_dir) as conn:
            task = tasks_repo.get_task(conn, task_id) or {}
        worker = str(task.get("assignee") or "")
        if not worker or worker == actor:
            return
        extra = " The task goes back to its worker." if reopen else ""
        text = body if extra.strip() in body or not extra else f"{body}{extra}"
        with read_connection(self.state_dir) as conn:
            for thread in talk_repo.list_threads(
                conn, agent_id=worker, status="open", kind="order", limit=200
            ):
                if thread.get("ref_id") == task_id and body in str(thread.get("subject") or ""):
                    return
        try:
            Talk(self.state_dir, knowledge=_NoKnowledge()).ask(
                actor if actor else HUMAN,
                worker,
                text,
                kind="order",
                ref_id=task_id,
            )
        except (KeyError, PermissionError, ValueError) as exc:
            log.info("could not order the worker of %s: %s", task_id, exc)

    @contextmanager
    def _lock(self) -> Iterator[None]:
        path = self.state_dir / _LOCK_NAME
        path.parent.mkdir(parents=True, exist_ok=True)
        handle = path.open("a+")
        try:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise ValueError("Another merge is running in this project.") from exc
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            handle.close()


class _NoKnowledge:
    """Talk requires a knowledge sink. A merge order does not record one."""

    def note_changed(self, conn: Any, **kwargs: Any) -> None:
        """Ignore file-change notes."""

    def accept_report(self, conn: Any, **kwargs: Any) -> None:
        """Ignore closing knowledge reports."""


def is_moderator_safe(state_dir: Path, actor: str) -> bool:
    """True when ``actor`` is a registered master. Missing database is not a master."""
    try:
        with read_connection(state_dir) as conn:
            return is_moderator(conn, actor) and actor != HUMAN
    except (OSError, ValueError):
        return False


def _named_tasks(conn: sqlite3.Connection, number: int) -> list[dict[str, Any]]:
    named: list[dict[str, Any]] = []
    for task in tasks_repo.list_tasks(conn, state=None, assignee=None, goal_id=None, limit=10_000):
        for pull in pulls_repo.list_for_task(conn, str(task["task_id"])):
            if int(pull["number"]) == number and pull["state"] != "closed":
                named.append(task)
                break
    return named


def _approved_head(conn: sqlite3.Connection, task_id: str, number: int | None) -> str | None:
    gates = [
        gate
        for gate in tasks_repo.gates_for_task(conn, task_id)
        if gate["gate_type"] == "final_go_ahead" and gate["status"] == "approved"
    ]
    if not gates:
        return None
    payload = gates[-1].get("payload") or {}
    raw_heads = payload.get("heads")
    heads = raw_heads if isinstance(raw_heads, dict) else {}
    if number is not None:
        named = str(heads.get(str(number)) or "").strip()
        if named:
            return named
    head = str(payload.get("head_sha") or "").strip()
    return head or None


def _lock_held(state_dir: Path) -> bool:
    path = state_dir / _LOCK_NAME
    if not path.exists():
        return False
    handle = path.open("a+")
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    else:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        return False
    finally:
        handle.close()


def _git_env() -> dict[str, str]:
    return {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}


def _git(root: Path, *args: str, allow: tuple[int, ...] = ()) -> str:
    try:
        proc = subprocess.run(  # noqa: S603
            ["git", "-C", str(root), "-c", "core.fsmonitor=false", *args],  # noqa: S607
            check=False,
            capture_output=True,
            timeout=_GIT_TIMEOUT_S,
            env=_git_env(),
            text=True,
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError("git timed out.") from exc
    if proc.returncode in allow:
        return ""
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        raise ValueError(f"git failed: {detail}")
    return (proc.stdout or "").strip()


def _origin_url(root: Path) -> str:
    return _git(root, "remote", "get-url", "origin")


def _remote_head(root: Path, number: int) -> str | None:
    try:
        _git(root, "fetch", "-q", "origin")
    except ValueError:
        return None
    listed = _git(root, "ls-remote", "origin", f"refs/pull/{number}/head", allow=(1, 2, 128))
    words = listed.split()
    if words:
        return words[0]
    return _gh_field(root, number, "headRefOid")


def _targets_main(root: Path, number: int) -> bool | None:
    base = _gh_field(root, number, "baseRefName")
    if not base:
        return None
    return base == _MAIN


def _gh_field(root: Path, number: int, field: str) -> str | None:
    gh = shutil.which("gh")
    if not gh:
        return None
    try:
        proc = subprocess.run(  # noqa: S603
            [gh, "pr", "view", str(number), "--json", field, "--jq", f".{field}"],
            check=False,
            capture_output=True,
            timeout=_GIT_TIMEOUT_S,
            cwd=root,
            text=True,
        )
    except subprocess.TimeoutExpired:
        return None
    value = (proc.stdout or "").strip()
    if proc.returncode == 0 and value:
        return value
    return None


def _trial_merge(trial: Path, head: str) -> str:
    try:
        proc = subprocess.run(  # noqa: S603
            [  # noqa: S607
                "git",
                "-C",
                str(trial),
                "-c",
                "user.name=merge",
                "-c",
                "user.email=merge@localhost",
                "-c",
                "commit.gpgsign=false",
                "merge",
                "--no-ff",
                "-m",
                "Merge the approved pull request into main",
                head,
            ],
            check=False,
            capture_output=True,
            timeout=_GIT_TIMEOUT_S,
            env=_git_env(),
            text=True,
        )
    except subprocess.TimeoutExpired:
        _git(trial, "merge", "--abort", allow=(1, 128))
        return "failed"
    if proc.returncode == 0:
        return "ok"
    text = f"{proc.stdout or ''}\n{proc.stderr or ''}"
    _git(trial, "merge", "--abort", allow=(1, 128))
    if "CONFLICT" in text or "Automatic merge failed" in text:
        return "conflict"
    return "failed"


_ACTIVE_CHECK: subprocess.Popen[bytes] | None = None


def _run_check(trial: Path, command: str, *, on_main: bool = False) -> None:
    global _ACTIVE_CHECK
    try:
        args = shlex.split(command)
    except ValueError as exc:
        raise ValueError(f"The merge check command could not be read: {exc}.") from exc
    if not args:
        raise ValueError("Set merge.check before merging: the setting is empty.")
    try:
        proc = subprocess.Popen(  # noqa: S603
            args,
            cwd=trial,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
    except FileNotFoundError as exc:
        raise ValueError(f"The merge check could not start: {exc}") from exc
    except PermissionError as exc:
        raise ValueError("The merge check could not start: permission denied.") from exc
    except OSError as exc:
        raise ValueError(f"The merge check could not start: {exc}") from exc
    _ACTIVE_CHECK = proc
    try:
        stdout_b, stderr_b = proc.communicate(timeout=CHECK_TIMEOUT_S)
    except subprocess.TimeoutExpired as exc:
        _stop_group(proc)
        raise ValueError("The check ran past the time limit.") from exc
    except BaseException:
        _stop_group(proc)
        raise
    finally:
        _ACTIVE_CHECK = None
    stdout = (stdout_b or b"").decode("utf-8", "replace")
    stderr = (stderr_b or b"").decode("utf-8", "replace")
    if proc.returncode != 0:
        why = _short_output(stdout, stderr)
        extra = f" {why}" if why else ""
        where = (
            "The check on main failed."
            if on_main
            else "The combined check on main plus the change failed."
        )
        raise ValueError(f"{where}{extra}")


def _stop_active_check() -> None:
    proc = _ACTIVE_CHECK
    if proc is not None and proc.poll() is None:
        _stop_group(proc)


def _catch_stop_signals() -> dict[int, Any]:
    previous: dict[int, Any] = {}
    if threading.current_thread() is not threading.main_thread():
        return previous

    def stop(signum: int, _frame: Any) -> None:
        _stop_active_check()
        raise KeyboardInterrupt

    for signum in (signal.SIGINT, signal.SIGTERM, getattr(signal, "SIGHUP", signal.SIGTERM)):
        previous[signum] = signal.getsignal(signum)
        signal.signal(signum, stop)
    return previous


def _restore_signals(previous: dict[int, Any]) -> None:
    for signum, handler in previous.items():
        signal.signal(signum, signal.SIG_DFL if handler is None else handler)


def _stop_group(proc: subprocess.Popen[bytes]) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except OSError:
        proc.kill()
    proc.communicate()


def _short_output(stdout: str | None, stderr: str | None) -> str:
    text = f"{stdout or ''}\n{stderr or ''}"
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return " ".join(lines[-5:])[:400]


def _push_main(trial: Path, merge_commit: str) -> str:
    try:
        proc = subprocess.run(  # noqa: S603
            [  # noqa: S607
                "git",
                "-C",
                str(trial),
                "push",
                "origin",
                f"{merge_commit}:refs/heads/{_MAIN}",
            ],
            check=False,
            capture_output=True,
            timeout=_GIT_TIMEOUT_S,
            env=_git_env(),
            text=True,
        )
    except subprocess.TimeoutExpired:
        return "unclear"
    return "ok" if proc.returncode == 0 else "refused"


def _caller_may_merge(facts: Facts) -> bool:
    if facts.caller_is_human:
        return True
    return bool(facts.caller_is_master) and facts.permission == "approve_and_merge"


def _pull_landed(root: Path, row: dict[str, Any], approved: str = "") -> bool:
    return _pull_landed_or_unknown(root, row, approved) == "merged"


def _pull_landed_or_unknown(root: Path, row: dict[str, Any], approved: str = "") -> str:
    if row["state"] == "merged":
        return "merged"
    head = str(row.get("head_sha") or "")
    number = int(row["number"]) if row.get("number") is not None else None
    if number is not None and _host_merge_answer(root, number) == "merged":
        return "merged"
    if (approved and _head_in_main(root, approved)) or (head and _head_in_main(root, head)):
        return "merged"
    if number is not None:
        host = _host_merge_answer(root, number)
        if host == "open":
            return "open"
        return "unknown"
    return "open"


def _host_merge_answer(root: Path, number: int) -> str:
    state = _gh_field(root, number, "state")
    if state is None:
        return "unknown"
    if state != "MERGED":
        return "open"
    base = _gh_field(root, number, "baseRefName")
    if base is None:
        return "unknown"
    if base != _MAIN:
        return "open"
    return "merged"


def _head_in_main(root: Path, head: str) -> bool:
    return _commit_in_main(root, head)


def _already_in_main(root: Path, head: str, number: int | None) -> bool:
    if head and _head_in_main(root, head):
        return True
    if number is None:
        return False
    host = _host_merge_answer(root, number)
    if host == "merged":
        remote = _remote_head(root, number)
        if remote is None or remote == head:
            return True
        landed = _landed_only_approved(root, head, remote, number)
        if landed is None:
            raise ValueError(
                f"Pull request #{number} was merged on the host with a head that is not the "
                "approved one, and main could not be shown to hold the approved commit and "
                "nothing else. Nothing was recorded."
            )
        return landed
    if host == "open":
        return False
    return _trial_changes_nothing(root, head)


def _landed_only_approved(root: Path, head: str, remote: str, number: int) -> bool | None:
    """Whether the host brought the approved change into main and nothing else.

    ``remote`` is the head the host merged; after Update branch it is the approved ``head``
    with main merged in. ``False`` when that head brought something else, ``None`` when
    neither answer can be shown.
    """
    commit = _gh_merge_commit(root, number)
    if not commit or not _commit_in_main(root, commit):
        return None
    try:
        # The branch may be deleted on the host; the pull request keeps its head.
        _git(root, "fetch", "-q", "origin", f"refs/pull/{number}/head")
        parent = _git(root, "rev-parse", f"{commit}^1")
        taken = _git(root, "merge-base", remote, parent)
        own = int(_git(root, "rev-list", "--count", "--no-merges", remote, f"^{parent}"))
        landed, merged = (_git(root, "rev-parse", f"{r}^{{tree}}") for r in (commit, remote))
    except ValueError:
        return None
    # The head the host merged must be the approved head brought up to date, no more.
    updated = _merge_tree(root, taken, head)
    if not updated:
        return None
    if updated != merged:
        return False
    # And main must be what it was before the merge plus that head. A squash or merge commit
    # is one step; a rebase merge is a step for each commit it replayed, and it drops some.
    steps = range(1, max(own, 1) + 1)
    if any(_merge_tree(root, f"{commit}~{back}", head) == landed for back in steps):
        return True
    return None


def _trial_changes_nothing(root: Path, head: str) -> bool:
    try:
        written = _git(root, "merge-tree", "--write-tree", "origin/main", head)
        main_tree = _git(root, "rev-parse", "origin/main^{tree}")
    except ValueError:
        return False
    tree = written.splitlines()[0] if written else ""
    return bool(tree) and tree == main_tree


def _now() -> str:
    return iso(utc_now())


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def _recorded_merge_commit(state_dir: Path, task_id: str) -> str | None:
    with read_connection(state_dir) as conn:
        for gate in tasks_repo.gates_for_task(conn, task_id):
            payload = gate.get("payload") or {}
            merged = payload.get("merged")
            if isinstance(merged, dict) and merged.get("commit"):
                return str(merged["commit"])
    return None


def _commit_to_revert(root: Path, head: str, number: int, *, recorded: str | None) -> str | None:
    """The commit on main that brought this task in, or None when that is not sure."""
    try:
        _git(root, "fetch", "-q", "origin")
    except ValueError:
        return None
    if recorded and _commit_in_main(root, recorded):
        return recorded
    found: list[str] = []
    if head:
        log = _git(root, "log", "origin/main", "--merges", "--format=%H %P", allow=(1,))
        for line in log.splitlines():
            parts = line.split()
            if head in parts[2:]:
                found.append(parts[0])
        if len(found) == 1:
            return found[0]
        if len(found) > 1:
            return None
    host = _gh_merge_commit(root, number) if number else None
    if host and _commit_in_main(root, host):
        return host
    squash = _squash_commit(root, head) if head else None
    if squash:
        return squash
    if head and _commit_in_main(root, head):
        return head
    return None


def _gh_merge_commit(root: Path, number: int) -> str | None:
    gh = shutil.which("gh")
    if not gh:
        return None
    try:
        proc = subprocess.run(  # noqa: S603
            [
                gh,
                "pr",
                "view",
                str(number),
                "--json",
                "mergeCommit",
                "--jq",
                ".mergeCommit.oid",
            ],
            check=False,
            capture_output=True,
            timeout=_GIT_TIMEOUT_S,
            cwd=root,
            text=True,
        )
    except subprocess.TimeoutExpired:
        return None
    value = (proc.stdout or "").strip()
    if proc.returncode == 0 and value and value != "null":
        return value
    return None


def _repo_identity(root: Path) -> tuple[str, str]:
    name = _git(root, "config", "--get", "user.name", allow=(1,))
    email = _git(root, "config", "--get", "user.email", allow=(1,))
    if not name or not email:
        raise ValueError("The revert commit needs the repository git user name and email.")
    return name, email


def _squash_commit(root: Path, head: str) -> str | None:
    """The unique first-parent commit on main whose tree is main-before plus ``head``."""
    try:
        lines = _git(root, "log", "origin/main", "--first-parent", "--format=%H %T %P").splitlines()
    except ValueError:
        return None
    found: list[str] = []
    for line in lines:
        parts = line.split()
        if len(parts) < 3:
            continue
        commit, tree, parent = parts[0], parts[1], parts[2]
        merged_tree = _merge_tree(root, parent, head)
        if merged_tree and merged_tree == tree:
            found.append(commit)
    if len(found) == 1:
        return found[0]
    return None


def _revert_targets(work: Path, target: str, head: str, number: int) -> list[str]:
    """The commits to revert, newest first. A merge commit is one target."""
    parents = _git(work, "rev-list", "--parents", "-n", "1", target).split()
    if len(parents) == 3:
        return [target]
    listed = _gh_pr_commits(work, number) if number else []
    on_main = [commit for commit in listed if _commit_in_main(work, commit)]
    if listed and len(on_main) == len(listed):
        return list(reversed(on_main)) if len(on_main) > 1 else [target]
    if listed and not on_main:
        replayed = _replayed_commits(work, target, listed)
        if replayed:
            return replayed
        if _is_squash_of(work, target, listed):
            return [target]
        return []
    if listed:
        return []
    return [target]


def _replayed_commits(work: Path, tip: str, listed: list[str]) -> list[str]:
    """The rebase of ``listed`` ending at ``tip``, newest first, or empty when unsure."""
    found: list[str] = []
    current = tip
    for original in reversed(listed):
        if not current or not _commit_in_main(work, current):
            return []
        parents = _git(work, "rev-list", "--parents", "-n", "1", current).split()
        if len(parents) != 2:
            return []
        if _patch_id(work, current) != _patch_id(work, original):
            return []
        found.append(current)
        current = parents[1]
    return found


def _is_squash_of(work: Path, target: str, listed: list[str]) -> bool:
    """True when ``target`` is one commit with the combined patch of ``listed``."""
    if len(listed) < 2:
        return False
    parents = _git(work, "rev-list", "--parents", "-n", "1", listed[0], allow=(1,)).split()
    if len(parents) != 2:
        return False
    combined = _patch_id_of_diff(work, parents[1], listed[-1])
    return bool(combined) and combined == _patch_id(work, target)


def _patch_id(root: Path, commit: str) -> str:
    try:
        shown = subprocess.run(  # noqa: S603
            ["git", "-C", str(root), "show", "--pretty=format:", commit],  # noqa: S607
            check=False,
            capture_output=True,
            timeout=_GIT_TIMEOUT_S,
            env=_git_env(),
            text=True,
        )
    except subprocess.TimeoutExpired:
        return ""
    if shown.returncode != 0:
        return ""
    return _patch_id_text(root, shown.stdout or "")


def _patch_id_of_diff(root: Path, left: str, right: str) -> str:
    try:
        diff = subprocess.run(  # noqa: S603
            ["git", "-C", str(root), "diff", left, right],  # noqa: S607
            check=False,
            capture_output=True,
            timeout=_GIT_TIMEOUT_S,
            env=_git_env(),
            text=True,
        )
    except subprocess.TimeoutExpired:
        return ""
    if diff.returncode != 0:
        return ""
    return _patch_id_text(root, diff.stdout or "")


def _patch_id_text(root: Path, diff: str) -> str:
    if not diff.strip():
        return ""
    try:
        proc = subprocess.run(  # noqa: S603
            ["git", "-C", str(root), "patch-id", "--stable"],  # noqa: S607
            check=False,
            capture_output=True,
            timeout=_GIT_TIMEOUT_S,
            env=_git_env(),
            text=True,
            input=diff,
        )
    except subprocess.TimeoutExpired:
        return ""
    if proc.returncode != 0:
        return ""
    parts = (proc.stdout or "").split()
    return parts[0] if parts else ""


def _gh_pr_commits(root: Path, number: int) -> list[str]:
    gh = shutil.which("gh")
    if not gh:
        return []
    try:
        proc = subprocess.run(  # noqa: S603
            [gh, "pr", "view", str(number), "--json", "commits", "--jq", ".commits[].oid"],
            check=False,
            capture_output=True,
            timeout=_GIT_TIMEOUT_S,
            cwd=root,
            text=True,
        )
    except subprocess.TimeoutExpired:
        return []
    if proc.returncode != 0:
        return []
    return [line.strip() for line in (proc.stdout or "").splitlines() if line.strip()]


def _revert_commit(work: Path, target: str, name: str, email: str) -> None:
    parents = _git(work, "rev-list", "--parents", "-n", "1", target).split()
    args = ["revert", "--no-edit", "--no-commit"]
    if len(parents) == 3:
        args.extend(["-m", "1", target])
    else:
        args.append(target)
    _git(
        work,
        "-c",
        f"user.name={name}",
        "-c",
        f"user.email={email}",
        "-c",
        "commit.gpgsign=false",
        *args,
    )


def _merge_tree(root: Path, left: str, right: str) -> str:
    try:
        proc = subprocess.run(  # noqa: S603
            ["git", "-C", str(root), "merge-tree", "--write-tree", left, right],  # noqa: S607
            check=False,
            capture_output=True,
            timeout=_GIT_TIMEOUT_S,
            env=_git_env(),
            text=True,
        )
    except subprocess.TimeoutExpired:
        return ""
    if proc.returncode != 0:
        return ""
    lines = (proc.stdout or "").splitlines()
    return lines[0] if lines else ""


def _gh_create(root: Path, branch: str, title: str, body: str) -> str:
    gh = shutil.which("gh")
    if not gh:
        raise ValueError("The revert pull request could not be opened: gh is not installed.")
    try:
        proc = subprocess.run(  # noqa: S603
            [
                gh,
                "pr",
                "create",
                "--draft",
                "--base",
                _MAIN,
                "--head",
                branch,
                "--title",
                title,
                "--body",
                body,
            ],
            check=False,
            capture_output=True,
            timeout=_GIT_TIMEOUT_S,
            cwd=root,
            text=True,
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError("The revert pull request could not be opened: gh timed out.") from exc
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        raise ValueError(f"The revert pull request could not be opened. {detail}".strip())
    return (proc.stdout or "").strip()


def _commit_in_main(root: Path, commit: str) -> bool:
    try:
        proc = subprocess.run(  # noqa: S603
            ["git", "-C", str(root), "merge-base", "--is-ancestor", commit, "origin/main"],  # noqa: S607
            check=False,
            capture_output=True,
            timeout=_GIT_TIMEOUT_S,
            env=_git_env(),
        )
    except subprocess.TimeoutExpired:
        return False
    return proc.returncode == 0
