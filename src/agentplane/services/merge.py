"""Merge a finished pull request: lock, trial merge, check, then push to main.

Git and the check run outside the database lock. The pull request is recorded as
merged only after the approved head is in origin's main.
"""

from __future__ import annotations

import fcntl
import logging
import os
import shlex
import shutil
import signal
import sqlite3
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any, Final

from agentplane.domain.merge import Facts, refusals
from agentplane.domain.pulls import ci_is_required
from agentplane.domain.talk import HUMAN
from agentplane.services.pulls import PullService
from agentplane.services.roles import is_moderator
from agentplane.services.talk import Talk
from agentplane.storage.db import read_connection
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
        facts = self._known_approval(root, facts)
        found = refusals(facts)
        if found:
            self._maybe_order(task_id, actor, facts, found)
            raise ValueError(" ".join(found))
        with self._lock():
            facts = self._facts(
                task_id, actor, root, human_at_terminal=human_at_terminal, lock_held=False
            )
            facts = self._known_approval(root, facts)
            found = refusals(facts)
            if found:
                self._maybe_order(task_id, actor, facts, found)
                raise ValueError(" ".join(found))
            return self._run(task_id, actor, root, facts)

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
        if _head_in_main(root, facts.pull_head):
            return replace(facts, approved_head=facts.pull_head)
        return facts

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
            record = open_pulls[0] if len(open_pulls) == 1 else None
            agent = agents_repo.get_agent(conn, actor)
            permission = settings.get_setting(conn, "master.permission")
            merge_check = settings.get_setting(conn, "merge.check")
            ci_required = ci_is_required(settings.get_setting(conn, "ci.enabled"))
            named = _named_tasks(conn, int(record["number"])) if record else [task]
            tasks_done = all(item.get("state") == "done" for item in named) if named else None
            number = int(record["number"]) if record else None
            approved = _approved_head(conn, task_id, number)
        caller_is_human = actor == HUMAN and human_at_terminal
        caller_is_master = bool(agent and agent["tier"] == "master") or (
            actor != HUMAN and is_moderator_safe(self.state_dir, actor)
        )
        remote_head = None
        targets_main = None
        if has_git and record is not None:
            remote_head = _remote_head(root, int(record["number"]))
            targets_main = _targets_main(root, int(record["number"]))
        held = lock_held if lock_held is not None else _lock_held(self.state_dir)
        return Facts(
            caller=actor or None,
            caller_is_human=caller_is_human,
            caller_is_master=caller_is_master if actor else None,
            permission=permission,
            has_git=has_git,
            has_pull=bool(open_pulls),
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
        )

    def _run(self, task_id: str, actor: str, root: Path, facts: Facts) -> str:
        head = str(facts.approved_head)
        number = int(facts.pull_number or 0)
        _git(root, "fetch", "-q", "origin")
        remote_head = _remote_head(root, number)
        if remote_head is None:
            raise ValueError(f"The remote head of pull request #{number} could not be read.")
        if remote_head != head:
            self._order_fix(task_id, actor, f"The head of pull request #{number} moved. Fix it.")
            raise ValueError(
                f"The head of pull request #{number} moved. The task stays done. "
                "The worker must fix it."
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
                self._order_fix(
                    task_id,
                    actor,
                    f"The trial merge of pull request #{number} conflicted. Fix it.",
                )
                raise ValueError(
                    f"The trial merge of pull request #{number} conflicted. "
                    "The task stays done. The worker must fix it."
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
                if not _commit_in_main(root, merge_commit):
                    if pushed == "refused":
                        raise ValueError(
                            f"main refused the push. Merge pull request {number} on the host at "
                            f"{head}, then run this command again."
                        )
                    raise ValueError(
                        "The push to main did not finish, and the merge commit is not in main."
                    )
        finally:
            shutil.rmtree(trial, ignore_errors=True)
        _git(root, "fetch", "-q", "origin")
        if not _head_in_main(root, head):
            raise ValueError("The approved head is not in main after the merge.")
        PullService(self.state_dir).mark_merged(task_id, number, by=actor)
        return "merged"

    def _maybe_order(self, task_id: str, actor: str, facts: Facts, found: list[str]) -> None:
        text = " ".join(found)
        if "moved" in text or "not the commit approved" in text:
            self._order_fix(task_id, actor, text)

    def _order_fix(self, task_id: str, actor: str, body: str) -> None:
        with read_connection(self.state_dir) as conn:
            task = tasks_repo.get_task(conn, task_id) or {}
        worker = str(task.get("assignee") or "")
        if not worker or worker == actor:
            return
        text = f"{body} The task stays done."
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
                "--no-edit",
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


def _run_check(trial: Path, command: str) -> None:
    args = shlex.split(command)
    if not args:
        raise ValueError("Set merge.check before merging: the setting is empty.")
    try:
        proc = subprocess.Popen(  # noqa: S603
            args,
            cwd=trial,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
    except FileNotFoundError as exc:
        raise ValueError(f"The merge check could not start: {exc}") from exc
    try:
        stdout, stderr = proc.communicate(timeout=CHECK_TIMEOUT_S)
    except subprocess.TimeoutExpired as exc:
        _stop_group(proc)
        raise ValueError("The check ran past the time limit.") from exc
    if proc.returncode != 0:
        why = _short_output(stdout, stderr)
        extra = f" {why}" if why else ""
        raise ValueError(f"The combined check on main plus the change failed.{extra}")


def _stop_group(proc: subprocess.Popen[str]) -> None:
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


def _head_in_main(root: Path, head: str) -> bool:
    return _commit_in_main(root, head)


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
