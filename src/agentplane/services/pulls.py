"""Link pull requests to a task and record a QA verdict per head commit (M13).

The plane does not call GitHub: whoever links a pull request reports its title,
head, state and CI. Whether the approved work is in the main branch is read from git
here, without fetching, and nothing about it is recorded.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import subprocess
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any, NamedTuple

from agentplane.domain.pulls import (
    CI_STATUSES,
    PR_STATES,
    QA_VERDICTS,
    UNKNOWN,
    approved_head,
    ci_is_required,
    gate2_blockers,
    is_stale,
    landing,
    resolve_head_sha,
    web_address,
)
from agentplane.services import bus, scope
from agentplane.services.clock import Clock, iso, new_id, utc_now
from agentplane.services.roles import master_address, qa_agent
from agentplane.storage.db import read_connection, write_connection
from agentplane.storage.repositories import pulls as pulls_repo
from agentplane.storage.repositories import settings as settings_repo
from agentplane.storage.repositories import workflow as tasks_repo

__all__ = ["Landed", "PullService", "landing_of"]

log = logging.getLogger(__name__)

_SHA = re.compile(r"[0-9a-f]{7,64}")
# The names a main branch goes by here. Those of the remote come first.
_MAIN_REFS = ("origin/main", "origin/master", "origin/HEAD", "main", "master")
_GIT_TIMEOUT_S = 30


class Landed(NamedTuple):
    """Whether one approved commit of a task is in the main branch."""

    number: int | None
    """The pull request, or None for work handed in without one."""
    commit: str
    state: str
    why: str
    """The branch that holds it, or why it is not seen or cannot be told."""
    merged: bool
    """Whether its record says merged."""


def landing_of(conn: sqlite3.Connection, task_id: str) -> list[Landed]:
    """What git in the project shows for each approved commit of a task.

    One entry for each linked pull request that is not closed; without one, one entry for
    the commit of the last submit-work.
    """
    root = _project_folder(conn)
    rows = [row for row in pulls_repo.list_for_task(conn, task_id) if row["state"] != "closed"]
    if not rows:
        return [_handed_in(conn, task_id, root)]
    approval = _gate2_record(conn, task_id)
    found = []
    for row in rows:
        number, head = int(row["number"]), str(row["head_sha"] or "").strip()
        approved = approved_head(approval, number) or head
        merged = row["state"] == "merged"
        seen, why = _seen(root, approved)
        other = bool(not seen and head != approved and _seen(root, head)[0])
        state = landing(seen, recorded_merged=merged, other_head=other)
        if other:
            why = f"the main branch holds commit {head[:40]}, not the approved commit"
        elif state == UNKNOWN and seen is False:
            why = why or "no main branch here holds the approved commit"
        found.append(Landed(number, approved, state, why, merged))
    return found


def _handed_in(conn: sqlite3.Connection, task_id: str, root: Path | None) -> Landed:
    work = tasks_repo.latest_ready_for_review(conn, task_id)
    handed = json.loads(work["payload_json"]) if work else {}
    commit = str(handed.get("commit") or "")
    if not _SHA.fullmatch(commit):
        return Landed(None, "", UNKNOWN, "no commit was recorded", False)
    seen, why = _seen(root, commit)
    if seen and root is not None:
        baseline = tasks_repo.first_approval(conn, task_id)[1]
        doubt = _not_the_work(root, commit, handed.get("changed_files") or [], baseline)
        if doubt:
            seen, why = None, doubt
    return Landed(None, commit, landing(seen, recorded_merged=False), why, False)


def _not_the_work(root: Path, commit: str, files: Sequence[str], baseline: dict[str, Any]) -> str:
    """Why ``commit`` may not hold the handed-in work; empty when it does.

    A hand-in records the commit of the checkout. With nothing committed that is the one
    the work started from, which main holds whether the work is in or not.
    """
    if not baseline:
        return "the board did not record where the work started"
    checkouts = baseline.get("checkouts", {}).values()
    starts = [str(one["head"]) for one in checkouts if one.get("head")]
    if any(_git(root, "merge-base", "--is-ancestor", commit, start)[0] == 0 for start in starts):
        return "the commit handed in was there before the work started"
    for name in files:
        before = [_git(root, "rev-parse", "--verify", "--quiet", f"{s}:./{name}") for s in starts]
        after = _git(root, "rev-parse", "--verify", "--quiet", f"{commit}:./{name}")
        if before and after in before:
            return "the commit handed in does not hold every file handed in"
    return ""


def _gate2_record(conn: sqlite3.Connection, task_id: str) -> dict[str, Any]:
    """What the last approval of Gate 2 kept; empty without one."""
    approved = [
        gate.get("payload") or {}
        for gate in tasks_repo.gates_for_task(conn, task_id)
        if gate["gate_type"] == "final_go_ahead" and gate["status"] == "approved"
    ]
    return approved[-1] if approved else {}


def _project_folder(conn: sqlite3.Connection) -> Path | None:
    row = conn.execute("PRAGMA database_list").fetchone()
    return Path(str(row["file"])).parent.parent if row and row["file"] else None


def _git(root: Path, *args: str, more: dict[str, str] | None = None) -> tuple[int, str]:
    """``(exit code, output)`` of one git command; code -1 when git did not run."""
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    # A partial clone would otherwise fetch what it lacks.
    env |= {"GIT_NO_LAZY_FETCH": "1", **(more or {})}
    fixed = ["git", "-C", str(root), "--no-optional-locks", "-c", "core.fsmonitor=false"]
    try:
        # Fixed argv, no shell.
        proc = subprocess.run(  # noqa: S603
            [*fixed, *args], check=False, capture_output=True, timeout=_GIT_TIMEOUT_S, env=env
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        log.warning("git did not run in %s: %s", root, exc)
        return -1, ""
    return proc.returncode, proc.stdout.decode("utf-8", errors="replace").strip()


def _merged_tree(root: Path, tip: str, commit: str) -> tuple[int, str]:
    """``git merge-tree`` of ``commit`` into ``tip``, apart from the settings of ``root``.

    Git settings and attributes can name programs that merge files, or a rule that keeps
    one side: they would run while a line is read and decide what it says. So the merge
    happens in an empty repository that only borrows the objects, and writes its own.
    """
    code, objects = _git(root, "rev-parse", "--path-format=absolute", "--git-path", "objects")
    if code != 0:
        return code, ""
    kind = _git(root, "rev-parse", "--show-object-format")[1]
    alone = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GIT_ATTR_NOSYSTEM": "1"}
    try:
        with tempfile.TemporaryDirectory(prefix="agentplane-merge-") as scratch:
            bare = Path(scratch)
            code = _git(bare, "init", "-q", "--bare", "--template=",
                        f"--object-format={kind}", more=alone)[0]  # fmt: skip
            if code != 0:
                return code, ""
            (bare / "objects" / "info" / "alternates").write_text(f"{objects}\n", encoding="utf-8")
            no_attributes = f"core.attributesFile={os.devnull}"
            merge = ("merge-tree", "--write-tree", tip, commit)
            return _git(bare, "-c", no_attributes, *merge, more=alone)
    except OSError as exc:
        log.warning("no scratch repository for a trial merge: %s", exc)
        return -1, ""


def _seen(root: Path | None, sha: str) -> tuple[bool | None, str]:
    """Whether a main branch of the checkout at ``root`` holds ``sha``, and which or why not.

    A squash merge leaves the commit out of main. It is seen when merging the commit now
    would change nothing. Nothing is fetched and no ref, index or file changes.
    """
    if not _SHA.fullmatch(sha):
        return None, "no commit was recorded"
    if root is None or _git(root, "rev-parse", "--git-dir")[0] != 0:
        return None, "this folder has no git to look in"
    code, commit = _git(root, "rev-parse", "--verify", "--quiet", f"{sha}^{{commit}}")
    if code != 0:
        return None, f"this computer does not have commit {sha}"
    mains: dict[str, str] = {}
    for ref in _MAIN_REFS:
        code, tip = _git(root, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
        if code == 0 and tip not in mains:
            mains[tip] = ref
    if not mains:
        return None, "no main branch was found here"
    for tip, name in mains.items():
        if _git(root, "merge-base", "--is-ancestor", commit, tip)[0] == 0:
            return True, _as_known(name)
    if _git(root, "rev-parse", "--is-shallow-repository")[1] != "false":
        return None, "this copy holds only part of the history"
    conflict = failed = ""
    for tip, name in mains.items():
        code, merged = _merged_tree(root, tip, commit)
        if code == 1:
            conflict = conflict or name
        elif code != 0:
            failed = failed or name
        elif merged.splitlines()[:1] == [_git(root, "rev-parse", f"{tip}^{{tree}}")[1]]:
            return True, _as_known(name)
    if failed:
        return None, f"git could not compare it with {failed}"
    if conflict:
        squashed = "which also happens after a squash merge and later changes to the same lines"
        return False, f"merging it into {conflict} now conflicts, {squashed}"
    return False, ""


def _as_known(ref: str) -> str:
    """``ref`` as said of work found there: a branch of the remote may have moved on."""
    return f"{ref} as last fetched" if ref.startswith("origin/") else ref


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
            require_ci = ci_is_required(settings_repo.get_setting(conn, "ci.enabled"))
        blockers = gate2_blockers(rows, ci_required=require_ci)
        remote = scope.origin_address(self.state_dir.absolute().parent) if rows else ""
        return {
            "prs": [_view(row, remote) for row in rows],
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

        When QA already passed and named this head, the verdict is applied to it. When it
        named no head or another one, the tester is told and the result has a ``notice``.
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
                # Who recorded the CI result; a link that gives none keeps the name.
                linked_by=by if ci else old.get("linked_by") or by,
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
            notice = None
            if task["state"] in ("in_review", "final_gate"):
                new_head = head != old.get("head_sha")
                notice = _settle_qa(conn, task, number, by=by, tell=new_head, now=now)
            if task["state"] == "in_review":
                from agentplane.services.workflow import maybe_open_gate2

                maybe_open_gate2(conn, task, requested_by=by, last_review_id=None, now=now)
        result = self.records(task_id)
        return {**result, "notice": notice} if notice else result

    def mark_merged(self, task_id: str, number: int, *, by: str) -> dict[str, Any]:
        """Record the pull request as merged after the approved head is in main."""
        _check_number(number)
        now = iso(self._clock())
        with write_connection(self.state_dir) as conn:
            _task(conn, task_id)
            row = pulls_repo.get_pull(conn, task_id, number)
            if row is None:
                raise KeyError(f"PR #{number} is not linked to {task_id}")
            pulls_repo.upsert_pull(
                conn,
                task_id=task_id,
                number=number,
                title=str(row["title"]),
                head_sha=str(row["head_sha"]),
                state="merged",
                ci_status=str(row["ci_status"]),
                linked_by=by,
                now=now,
            )
            bus.publish(
                conn,
                channel=f"task:{task_id}",
                from_agent=by,
                to_agent="all",
                kind="task.pr_merged",
                summary=f"PR #{number} merged for {task_id}",
                now=now,
                task_id=task_id,
                payload={"number": number, "head_sha": row["head_sha"]},
            )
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
            ambiguous = _other_heads(conn, task_id, number, head_sha, matched)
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
            # The result waits for the human: a fail takes it back, as submit-qa does.
            elif task["state"] == "final_gate" and verdict == "FAIL" and row["state"] != "closed":
                from agentplane.services.workflow import record_verdict

                record_verdict(
                    conn,
                    self.state_dir,
                    task,
                    review_id=new_id("rev"),
                    reviewer=by,
                    kind="qa_test",
                    verdict="fail",
                    summary=f"PR #{number} failed the test at {matched}.",
                    head_sha=matched,
                    now=now,
                )
        log.debug("QA %s on #%s of %s", verdict, number, task_id)
        return self.records(task_id)


def _other_heads(
    conn: sqlite3.Connection, task_id: str, number: int, given: str, matched: str
) -> list[str]:
    """Open pull requests whose different head a short ``given`` sha also names."""
    if given.strip() == matched:
        return []
    return [
        f"#{other['number']}@{other['head_sha']}"
        for other in pulls_repo.list_for_task(conn, task_id)
        if int(other["number"]) != number
        and other.get("state") != "closed"
        and resolve_head_sha(given, str(other.get("head_sha") or "")) not in (None, matched)
    ]


def _settle_qa(
    conn: sqlite3.Connection,
    task: dict[str, Any],
    number: int,
    *,
    by: str,
    tell: bool,
    now: str,
) -> str | None:
    """Give a linked head the QA pass that named it, or report that it has no verdict.

    Returns the report, and with ``tell`` also sends it to the tester. A verdict for
    another head is never applied.
    """
    from agentplane.services.workflow import latest_qa_test, required_reviewer

    task_id = str(task["task_id"])
    row = pulls_repo.get_pull(conn, task_id, number)
    if row is None or row["state"] == "closed" or not row["head_sha"]:
        return None
    if row["qa_verdict"] and not is_stale(row):
        return None
    passed = latest_qa_test(conn, task_id)
    if passed.get("verdict") != "pass":
        return None
    head = str(row["head_sha"])
    named = str(passed.get("head_sha") or "")
    matched = resolve_head_sha(named, head)
    if matched and not _other_heads(conn, task_id, number, named, matched):
        pulls_repo.set_verdict(
            conn,
            task_id,
            number,
            verdict="PASS",
            head_sha=matched,
            by=str(passed["reviewer"]),
            now=now,
        )
        return None
    tester = required_reviewer(conn, task, "qa_test")
    if tester:
        todo = (
            f"{tester} must test it and run: agentplane --as {tester} task pr-verdict "
            f"--id {task_id} --number {number} --head {head} --verdict <PASS|FAIL>"
        )
    else:
        todo = f"name a tester first: agentplane task reassign --id {task_id} --qa <agent>"
    notice = f"PR #{number} at {head} has no QA verdict; {todo}"
    if tell:
        bus.publish(
            conn,
            channel="qa",
            from_agent=by,
            to_agent=tester or master_address(conn),
            kind="qa.verdict_missing",
            summary=notice,
            now=now,
            task_id=task_id,
            payload={"number": number, "head_sha": head, "wake": True},
        )
    return notice


def _check_number(number: int) -> None:
    """Refuse a number no pull request can have, including one SQLite cannot store."""
    if not 0 < number < 2**63:
        raise ValueError("pull request number must be a positive 64-bit integer")


def _task(conn: sqlite3.Connection, task_id: str) -> dict[str, Any]:
    task = tasks_repo.get_task(conn, task_id)
    if task is None:
        raise KeyError(f"unknown task: {task_id}")
    return task


def _view(row: dict[str, Any], remote: str) -> dict[str, Any]:
    qa = None
    if row["qa_verdict"]:
        qa = {"verdict": row["qa_verdict"], "head_sha": row["qa_head_sha"], "at": row["qa_at"]}
    url = web_address(remote, row["number"])
    return {
        **({"url": url} if url else {}),
        "number": row["number"],
        "title": row["title"],
        "state": row["state"],
        "head_sha": row["head_sha"],
        "ci": {"status": row["ci_status"], "checks": []},
        "reviews": [],
        "qa": qa,
        "stale": is_stale(row),
    }
