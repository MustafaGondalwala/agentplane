"""Work-spec step and dispatch packet validators (domain/work_spec.py)."""

from __future__ import annotations

from agentplane.domain.work_spec import (
    MAX_CHANGED_LINES,
    validate_packet,
    validate_step,
    validate_steps,
)


def _step(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "file": "src/agentplane/services/tickets.py",
        "action": "modify",
        "where": "after TicketService.triage",
        "what": "Add resolve_module.",
        "how": "src/agentplane/services/talk.py:120-148",
        "check": "uv run pytest tests/domain/test_work_spec.py -q",
        "standards": ["docs/standards/python-style.md#typing"],
        "depends_on": [],
    }
    base.update(overrides)
    return base


def test_line_budget_constant_is_the_plan_default() -> None:
    assert MAX_CHANGED_LINES == 80


def test_two_steps_keep_order_and_earlier_dependencies() -> None:
    second = _step(file="tests/domain/test_work_spec.py", action="test", depends_on=[1])
    result = validate_steps([_step(sketch="def resolve_module(self) -> str:"), second])
    assert result.ok
    assert result.steps[0].sketch is not None
    assert "sketch" in result.steps[0].as_dict()
    assert "sketch" not in result.steps[1].as_dict()
    assert result.steps[1].depends_on == (1,)


def test_step_rejects_a_forward_dependency_a_glob_and_a_bad_action() -> None:
    assert any("earlier" in error for error in validate_steps([_step(depends_on=[1])]).errors)
    assert any("one file" in error for error in validate_step(_step(file="src/*.py")).errors)
    assert any("action" in error for error in validate_step(_step(action="edit")).errors)
    assert any("check" in error for error in validate_step(_step(check="  ")).errors)
    assert validate_steps([]).errors == ("steps must be a non-empty array",)


def test_packet_carries_one_step_and_an_opaque_pack() -> None:
    result = validate_packet(
        {
            "plane_id": "ap-core-sub-1",
            "objective": "Resolve the ticket module.",
            "files": ["src/agentplane/services/tickets.py"],
            "output_format": "diff plus check output",
            "stop_rules": ["Run the step check.", "Send a knowledge report."],
            "context_pack": {"budget": 4000},
            "standards": [{"ref": "docs/standards/python-style.md#typing", "text": ""}],
            "step": _step(),
        }
    )
    assert result.ok
    assert result.packet is not None
    body = result.packet.as_dict()
    assert body["context_pack"] == {"budget": 4000}
    assert body["step"]["file"] == "src/agentplane/services/tickets.py"
    assert body["standards"][0]["text"] == ""


def test_packet_rejects_a_step_file_outside_files_and_a_bad_pack() -> None:
    packet = {
        "plane_id": "ap-core-sub-1",
        "objective": "Resolve the ticket module.",
        "files": ["src/agentplane/services/tickets.py"],
        "output_format": "diff",
        "stop_rules": ["Stop after the check."],
        "step": _step(file="src/other.py"),
    }
    assert any("step.file" in error for error in validate_packet(packet).errors)
    packet["context_pack"] = ["not-an-object"]
    packet["step"] = _step()
    assert any("context_pack" in error for error in validate_packet(packet).errors)
    assert validate_packet([]).errors == ("packet must be an object",)  # type: ignore[arg-type]
