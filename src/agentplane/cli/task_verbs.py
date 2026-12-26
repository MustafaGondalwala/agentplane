"""``agentplane task`` write verbs over the task services (docs/design/cli.md).

Gate decisions are deliberately not here: the CLI cannot prove who runs it.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

from agentplane.cli.verbs import AddParser, json_list, json_object, require_human_terminal
from agentplane.domain.pulls import CI_STATUSES, PR_STATES, QA_VERDICTS, resolve_head_sha
from agentplane.domain.talk import HUMAN
from agentplane.domain.workflow import REVIEW_VERDICTS
from agentplane.services import master_gate
from agentplane.services.merge import MergeService
from agentplane.services.pulls import PullService
from agentplane.services.workflow import WorkflowEngine

__all__ = ["ADMIN_VERBS", "add_parsers", "admin_fields", "plan_fields", "refusal", "run"]

_REVIEW_KIND = {"submit-review": "code_review", "submit-qa": "qa_test"}
_GH_FAIL_CONCLUSIONS = frozenset(
    {
        "FAILURE",
        "ERROR",
        "TIMED_OUT",
        "CANCELLED",
        "ACTION_REQUIRED",
        "STARTUP_FAILURE",
        "STALE",
    }
)
_GH_PASS_CONCLUSIONS = frozenset({"SUCCESS", "SKIPPED", "NEUTRAL"})


def _newest_runs(rollup: list[Any]) -> list[dict[str, Any]]:
    """The newest item of each check in a ``statusCheckRollup``.

    GitHub keeps every run of a check, so an old failure stays next to a newer pass. A check
    is its workflow and name (a status context: its context; an unnamed item stands alone).
    Newest is the latest start, then the latest end; a run that has not started yet is newer
    than any run that has.
    """
    newest: dict[tuple[str, str], tuple[tuple[int, str, str], dict[str, Any]]] = {}
    for index, item in enumerate(rollup):
        if not isinstance(item, dict):
            continue
        check = str(item.get("name") or item.get("context") or f"#{index}")
        key = (str(item.get("workflowName") or ""), check)
        started = str(item.get("startedAt") or "")
        unstarted = 1 if not started or started.startswith("0001-") else 0
        order = (unstarted, started, str(item.get("completedAt") or ""))
        if key not in newest or order >= newest[key][0]:
            newest[key] = (order, item)
    return [item for _, item in newest.values()]


def _gh_field(number: int, field: str, *, cwd: Path | None) -> Any:
    """Read one field of PR ``number`` with ``gh`` when installed; None if unavailable."""
    gh = shutil.which("gh")
    if not gh:
        return None
    try:
        proc = subprocess.run(  # noqa: S603
            [gh, "pr", "view", str(number), "--json", field],
            capture_output=True,
            text=True,
            timeout=5,
            cwd=str(cwd) if cwd else None,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    try:
        data = json.loads(proc.stdout)
    except ValueError:
        return None
    return data.get(field) if isinstance(data, dict) else None


def _require_github_head(numbers: list[int], given: str, *, cwd: Path | None) -> None:
    """Refuse a pass for a head the pull request no longer has on GitHub.

    The linked head can be old, or set back to an old one. Without ``gh`` nothing is checked.
    """
    for number in numbers:
        head = _gh_field(number, "headRefOid", cwd=cwd)
        if head and resolve_head_sha(given, str(head)) is None:
            raise ValueError(
                f"QA pass is for head {given.strip()!r} but PR #{number} is at {head!r} on GitHub; "
                "test that head, link it with task link-pr, then record the pass again"
            )


def _gh_ci_status(number: int, *, cwd: Path | None) -> str | None:
    """Read CI status for PR ``number`` with ``gh``; None if unavailable."""
    rollup = _gh_field(number, "statusCheckRollup", cwd=cwd)
    if not isinstance(rollup, list) or not rollup:
        return None
    saw_pending = False
    saw_pass = False
    for item in _newest_runs(rollup):
        state = str(item.get("state") or "").upper()
        conclusion = str(item.get("conclusion") or "").upper()
        status = str(item.get("status") or "").upper()
        if state in ("FAILURE", "ERROR") or conclusion in _GH_FAIL_CONCLUSIONS:
            return "fail"
        if state in ("PENDING", "EXPECTED") or (status and status != "COMPLETED"):
            saw_pending = True
        elif state == "SUCCESS" or conclusion in _GH_PASS_CONCLUSIONS:
            saw_pass = True
        elif not state and not conclusion:
            saw_pending = True
    if saw_pending:
        return "pending"
    return "pass" if saw_pass else None


def evidence_lines(values: list[str]) -> str:
    """The ``--tests`` values as one line each, so a value that holds line breaks stays one item."""
    return "\n".join(" ".join(value.split()) for value in values)


def add_parsers(add: AddParser, sub: Any) -> None:
    """Register the write verbs on the ``task`` subparsers."""
    sp = add(sub, "create", help="Create a task")
    sp.add_argument("--title", required=True)
    sp.add_argument(
        "--for-you",
        default="",
        help="For the human, at most 3 sentences: what it gives, why, how to know it works",
    )
    sp.add_argument("--description", default="", help="For the agent")
    sp.add_argument("--role", default="coding")
    sp.add_argument("--goal", default=None)
    sp.add_argument("--module", default=None)
    sp.add_argument("--paths", nargs="*", default=[])
    sp.add_argument("--priority", type=int, default=2)

    sp = add(sub, "assign", help="Assign a task and start planning")
    sp.add_argument("--id", required=True)
    sp.add_argument("--assignee", required=True)
    sp.add_argument("--reviewer", default=None)
    sp.add_argument("--qa", default=None)

    sp = add(sub, "submit-plan", help="Submit a plan; a valid plan opens Gate 1")
    sp.add_argument("--id", required=True)
    sp.add_argument("--summary", required=True)
    for flag in ("--steps-json", "--inputs-json", "--outputs-json", "--test-plan-json"):
        sp.add_argument(flag, type=json_list, default=[])
    sp.add_argument("--risks-json", type=json_list, default=[])
    sp.add_argument(
        "--parts-json",
        type=json_object,
        default={},
        help="The five plain parts: for_you, notice, risk_and_undo, proof, not_included",
    )
    sp.add_argument("--files", nargs="*", action="extend", default=[])
    sp.add_argument("--require-spec", action="store_true")
    sp.add_argument("--no-code-changes", action="store_true")

    sp = add(sub, "submit-work", help="Hand finished work to review and QA")
    sp.add_argument("--id", required=True)
    sp.add_argument("--summary", required=True)
    sp.add_argument("--files", nargs="*", action="extend", default=[])
    sp.add_argument(
        "--tests",
        nargs="*",
        action="extend",
        default=[],
        help="One value per test plan item: the command and what it showed",
    )
    sp.add_argument("--knowledge-json", type=json_object, default=None)

    for name in _REVIEW_KIND:
        sp = add(sub, name, help=f"Record a {_REVIEW_KIND[name]} verdict")
        sp.add_argument("--id", required=True)
        sp.add_argument("--verdict", required=True, choices=REVIEW_VERDICTS)
        sp.add_argument("--summary", required=True)
        sp.add_argument("--findings-json", type=json_list, default=[])
        sp.add_argument("--tests-json", type=json_list, default=[])
        if name == "submit-review":
            sp.add_argument(
                "--lesson",
                default=None,
                help='With a pass: propose one lesson, "WHEN ... DO ... BECAUSE ..."',
            )
            sp.add_argument("--at", default=None, help="With --lesson: file:line it is about")
        sp.add_argument(
            "--head",
            default=None,
            help="Tested head commit SHA (required when a PR with head_sha is linked)"
            if name == "submit-qa"
            else "Reviewed head commit SHA (the master cannot approve without it)",
        )

    sp = add(sub, "master-approve", help="Master: approve a small plan or result, if allowed")
    sp.add_argument("--id", required=True)

    sp = add(
        sub,
        "merge",
        help="Merge the approved pull request, check main, or print every refusal",
    )
    sp.add_argument("--id", required=True)

    sp = add(sub, "reassign", help="Master or human: change the assignee, reviewer or tester")
    sp.add_argument("--id", required=True)
    sp.add_argument("--assignee", default=None)
    sp.add_argument("--reviewer", default=None)
    sp.add_argument("--qa", default=None, help="The tester (QA agent) for this task")
    sp.add_argument("--note", default="")
    sp = add(sub, "cancel", help="Master or human: cancel a task")
    sp.add_argument("--id", required=True)
    sp.add_argument("--reason", required=True)
    sp = add(sub, "block", help="Master or human: block a task until it is unblocked")
    sp.add_argument("--id", required=True)
    sp.add_argument("--reason", required=True)
    sp = add(sub, "unblock", help="Master or human: return a blocked task to its state")
    sp.add_argument("--id", required=True)
    sp.add_argument("--target-state", default=None)

    sp = add(sub, "link-pr", help="Link a pull request to a task, or update it")
    sp.add_argument("--id", required=True)
    sp.add_argument("--number", type=int, required=True)
    sp.add_argument("--title", default=None)
    sp.add_argument("--head", default=None, help="Head commit SHA")
    sp.add_argument("--state", choices=PR_STATES, default=None)
    sp.add_argument("--ci", choices=CI_STATUSES, default=None)
    sp = add(sub, "pr-verdict", help="QA agent: verdict on a linked PR's head")
    sp.add_argument("--id", required=True)
    sp.add_argument("--number", type=int, required=True)
    sp.add_argument("--verdict", choices=QA_VERDICTS, required=True)
    sp.add_argument("--head", required=True)


def plan_fields(args: argparse.Namespace) -> dict[str, Any]:
    """The ``submit-plan`` flags, named as ``submit_plan`` and the REST body name them."""
    return {
        "summary": args.summary,
        "steps": args.steps_json,
        "inputs": args.inputs_json,
        "outputs": args.outputs_json,
        "test_plan": args.test_plan_json,
        "files_to_touch": list(args.files),
        "risks": args.risks_json,
        "parts": args.parts_json,
        "require_spec": args.require_spec,
        "no_code_changes": args.no_code_changes,
    }


ADMIN_VERBS = ("reassign", "cancel", "block", "unblock")


def admin_fields(args: argparse.Namespace, actor: str) -> dict[str, Any]:
    """The body of a master or human admin verb, as the daemon route reads it."""
    if args.ts_cmd == "reassign":
        return {
            "actor": actor,
            "assignee": args.assignee,
            "reviewer": args.reviewer,
            "qa_agent": args.qa,
            "note": args.note,
        }
    if args.ts_cmd == "unblock":
        return {"actor": actor, "target_state": args.target_state}
    return {"actor": actor, "reason": args.reason}


def refusal(result: dict[str, Any]) -> str | None:
    """Why a ``submit-plan`` result opened no gate, or ``None`` when it did."""
    if result.get("gate") is not None:
        return None
    errors = result.get("validation", {}).get("errors", [])
    return "plan refused: " + "; ".join(errors)


def run(
    args: argparse.Namespace,
    wf: WorkflowEngine,
    pulls: PullService,
    *,
    actor: str,
    folder: Path | None = None,
) -> Any:
    """Run one write verb as ``actor``."""
    verb = args.ts_cmd
    if verb == "link-pr":
        ci = args.ci if args.ci is not None else _gh_ci_status(args.number, cwd=folder)
        return pulls.link(
            args.id,
            args.number,
            by=actor,
            title=args.title,
            head_sha=args.head,
            state=args.state,
            ci=ci,
        )
    if verb == "master-approve":
        return master_gate.approve(wf, args.id, actor)
    if verb == "merge":
        require_human_terminal(actor)
        return MergeService(wf.state_dir).merge(
            args.id,
            actor,
            folder=wf.state_dir.parent,
            human_at_terminal=actor == HUMAN,
        )
    if verb == "pr-verdict":
        if args.verdict == "PASS":
            _require_github_head([args.number], args.head, cwd=folder)
        return pulls.verdict(
            args.id, args.number, verdict=args.verdict, head_sha=args.head, by=actor
        )
    if verb == "create":
        return wf.create_task(
            args.title,
            args.description,
            for_you=args.for_you,
            role=args.role,
            goal_id=args.goal,
            module=args.module,
            owned_paths=list(args.paths),
            priority=args.priority,
            created_by=actor,
        )
    if verb == "assign":
        return wf.assign_task(
            args.id, args.assignee, reviewer=args.reviewer, qa_agent=args.qa, assigned_by=actor
        )
    if verb == "reassign":
        return wf.reassign_task(
            args.id,
            actor,
            assignee=args.assignee,
            reviewer=args.reviewer,
            qa_agent=args.qa,
            note=args.note,
        )
    if verb == "cancel":
        return wf.cancel_task(args.id, args.reason, actor=actor)
    if verb == "block":
        return wf.block_task(args.id, args.reason, actor=actor)
    if verb == "unblock":
        return wf.unblock_task(args.id, actor=actor, target_state=args.target_state)
    if verb == "submit-plan":
        return wf.submit_plan(args.id, actor, **plan_fields(args))
    if verb == "submit-work":
        return wf.submit_work(
            args.id,
            actor,
            summary=args.summary,
            changed_files=list(args.files),
            test_summary=evidence_lines(args.tests),
            knowledge=args.knowledge_json,
            folder=folder,
        )
    if verb == "submit-qa" and args.verdict == "pass" and args.head:
        linked = pulls.records(args.id)["prs"]
        open_prs = [pr for pr in linked if pr["state"] != "closed"]
        numbers = [
            pr["number"]
            for pr in open_prs
            if resolve_head_sha(args.head, str(pr.get("head_sha") or "")) is not None
        ]
        if not numbers:
            numbers = [pr["number"] for pr in open_prs]
        _require_github_head(numbers, args.head, cwd=folder)
    return wf.submit_review(
        args.id,
        actor,
        kind=_REVIEW_KIND[verb],
        verdict=args.verdict,
        summary=args.summary,
        findings=args.findings_json,
        test_results=args.tests_json,
        head_sha=getattr(args, "head", None),
        lesson=getattr(args, "lesson", None),
        at=getattr(args, "at", None),
    )
