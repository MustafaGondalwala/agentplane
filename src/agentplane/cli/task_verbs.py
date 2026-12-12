"""``agentplane task`` write verbs over ``WorkflowEngine`` (docs/design/cli.md)."""

from __future__ import annotations

import argparse
from collections.abc import Mapping
from typing import Any

from agentplane.cli.verbs import (
    AddParser,
    confirm_human,
    json_list,
    json_object,
    require_human_terminal,
)
from agentplane.domain.talk import HUMAN
from agentplane.domain.workflow import GATE_DECISIONS, REVIEW_VERDICTS
from agentplane.services.workflow import WorkflowEngine

__all__ = ["add_parsers", "run"]

_REVIEW_KIND = {"submit-review": "code_review", "submit-qa": "qa_test"}


def add_parsers(add: AddParser, sub: Any) -> None:
    """Register the write verbs on the ``task`` subparsers."""
    sp = add(sub, "create", help="Create a task")
    sp.add_argument("--title", required=True)
    sp.add_argument("--description", default="")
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
    sp.add_argument("--files", nargs="*", default=[])
    sp.add_argument("--require-spec", action="store_true")
    sp.add_argument("--no-code-changes", action="store_true")

    sp = add(sub, "submit-work", help="Hand finished work to review and QA")
    sp.add_argument("--id", required=True)
    sp.add_argument("--summary", required=True)
    sp.add_argument("--files", nargs="*", default=[])
    sp.add_argument("--tests", default="", help="Test summary")
    sp.add_argument("--knowledge-json", type=json_object, default=None)

    for name in _REVIEW_KIND:
        sp = add(sub, name, help=f"Record a {_REVIEW_KIND[name]} verdict")
        sp.add_argument("--id", required=True)
        sp.add_argument("--verdict", required=True, choices=REVIEW_VERDICTS)
        sp.add_argument("--summary", required=True)
        sp.add_argument("--findings-json", type=json_list, default=[])
        sp.add_argument("--tests-json", type=json_list, default=[])

    sp = add(sub, "gate-decide", help="Decide a pending gate (human only, interactive)")
    sp.add_argument("--gate", required=True)
    sp.add_argument("--decision", required=True, choices=GATE_DECISIONS)
    sp.add_argument("--note", default="")


def run(
    args: argparse.Namespace,
    wf: WorkflowEngine,
    *,
    actor: str,
    env: Mapping[str, str],
) -> Any:
    """Run one write verb. ``actor`` is empty only for ``gate-decide``."""
    verb = args.ts_cmd
    if verb == "gate-decide":
        confirm_human(
            args.as_agent,
            env,
            confirm=args.gate,
            prompt=f"Record '{args.decision}' on gate {args.gate}.",
        )
        return wf.decide_gate(args.gate, decision=args.decision, decided_by=HUMAN, note=args.note)

    require_human_terminal(actor)
    if verb == "create":
        return wf.create_task(
            args.title,
            args.description,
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
    if verb == "submit-plan":
        return wf.submit_plan(
            args.id,
            actor,
            summary=args.summary,
            steps=args.steps_json,
            inputs=args.inputs_json,
            outputs=args.outputs_json,
            test_plan=args.test_plan_json,
            files_to_touch=list(args.files),
            risks=args.risks_json,
            require_spec=args.require_spec,
            no_code_changes=args.no_code_changes,
        )
    if verb == "submit-work":
        return wf.submit_work(
            args.id,
            actor,
            summary=args.summary,
            changed_files=list(args.files),
            test_summary=args.tests,
            knowledge=args.knowledge_json,
        )
    return wf.submit_review(
        args.id,
        actor,
        kind=_REVIEW_KIND[verb],
        verdict=args.verdict,
        summary=args.summary,
        findings=args.findings_json,
        test_results=args.tests_json,
    )
