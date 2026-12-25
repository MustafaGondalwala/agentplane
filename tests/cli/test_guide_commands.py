"""The commands a guide prints work when they are pasted."""

from __future__ import annotations

import json
import re
import shlex
from pathlib import Path
from typing import Any

from tests.task_text import FOR_YOU

from agentplane.cli.main import build_parser
from agentplane.services.workflow import WorkflowEngine

GUIDE = Path(__file__).resolve().parents[2] / "docs" / "guide" / "tasks-and-gates.md"


def _plan_command() -> list[str]:
    blocks = re.findall(r"```sh\n(.*?)```", GUIDE.read_text(encoding="utf-8"), re.DOTALL)
    [block] = [text for text in blocks if "task submit-plan" in text]
    return shlex.split(block.replace("\\\n", " "))


def _given(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value


def test_the_plan_command_of_the_guide_is_accepted(tmp_path: Path) -> None:
    wf = WorkflowEngine(tmp_path)
    tid = str(
        wf.create_task("Add CSV export", "Export the rows", role="core", for_you=FOR_YOU)["task_id"]
    )
    wf.assign_task(tid, "core-1", assigned_by="human")
    command = [tid if word == "<task_id>" else word for word in _plan_command()]
    args = build_parser().parse_args(command[1:])

    sent = wf.submit_plan(
        tid,
        "core-1",
        summary=args.summary,
        files_to_touch=args.files,
        steps=_given(args.steps_json),
        inputs=_given(args.inputs_json),
        outputs=_given(args.outputs_json),
        test_plan=_given(args.test_plan_json),
        risks=_given(args.risks_json),
        parts=_given(args.parts_json),
    )

    assert sent["validation"]["errors"] == []
