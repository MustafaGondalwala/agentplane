"""Behaviour of the pure plan validator and Markdown renderers (domain/gates.py)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from tests.plan_parts import plain_parts

from agentplane.cli.next_step import plan_command
from agentplane.domain.gates import (
    _matches_any_glob,
    _paths_overlap,
    heading_slugs,
    render_plan_markdown,
    render_review_markdown,
    validate_plan,
)


def _plan(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "summary": "Port the talk service to the new layout",
        "steps": ["read source", "write domain rules"],
        "inputs": ["talk module source"],
        "outputs": ["src/agentplane/domain/talk.py"],
        "test_plan": ["pytest tests/domain"],
        "files_to_touch": ["src/agentplane/domain/talk.py"],
        "parts": plain_parts(),
        "risks": ["the talk service may drop a message; undo by reverting the commit"],
    }
    base.update(overrides)
    return base


def test_complete_plan_passes_every_check() -> None:
    result = validate_plan(_plan())
    assert result["valid"] is True
    assert result["errors"] == []
    assert result["checks_passed"] == 14
    assert result["checks_total"] == 14


def test_short_summary_is_an_error() -> None:
    result = validate_plan(_plan(summary="too short"))
    assert result["valid"] is False
    assert any("summary must be at least 10 characters" in e for e in result["errors"])


def test_missing_steps_inputs_outputs_and_tests_are_errors() -> None:
    result = validate_plan(_plan(steps=[], inputs=[], outputs=[], test_plan=[]))
    assert result["valid"] is False
    assert result["checks_passed"] == 10
    assert len(result["errors"]) == 4


def test_no_files_is_an_error_unless_no_code_changes() -> None:
    assert validate_plan(_plan(files_to_touch=[]))["valid"] is False
    assert validate_plan(_plan(files_to_touch=[], no_code_changes=True))["valid"] is True


def test_lock_overlap_is_reported_with_the_locked_path() -> None:
    result = validate_plan(_plan(), locked_paths=["src/agentplane/domain"])
    assert result["valid"] is False
    assert result["lock_conflicts"] == [
        {"file": "src/agentplane/domain/talk.py", "locked_path": "src/agentplane/domain"}
    ]
    assert any("path lock overlap" in e for e in result["errors"])


def test_scope_violation_is_a_warning_when_not_strict() -> None:
    result = validate_plan(_plan(), allowed_paths=["tests/**"])
    assert result["valid"] is True
    assert result["scope_violations"] == ["src/agentplane/domain/talk.py"]
    assert result["warnings"] and "outside allowed module scope" in result["warnings"][0]
    assert result["checks_total"] == 15


def test_scope_violation_is_an_error_when_strict() -> None:
    result = validate_plan(_plan(), allowed_paths=["tests/**"], strict_scope=True)
    assert result["valid"] is False
    assert any("outside allowed module scope" in e for e in result["errors"])


def test_scope_check_passes_inside_allowed_glob() -> None:
    result = validate_plan(_plan(), allowed_paths=["src/agentplane/**"], strict_scope=True)
    assert result["valid"] is True
    assert result["checks_passed"] == 15


def _spec_step(**overrides: Any) -> dict[str, Any]:
    step: dict[str, Any] = {
        "file": "src/agentplane/domain/talk.py",
        "action": "modify",
        "where": "after TalkService.ask",
        "what": "Record the order.",
        "how": "src/agentplane/services/talk.py:70-143",
        "check": "uv run pytest tests/domain/test_gates.py -q",
        "standards": ["docs/standards/python-style.md#1-runtime-and-typing"],
        "depends_on": [],
    }
    step.update(overrides)
    return step


def _spec_plan(**overrides: Any) -> dict[str, Any]:
    steps = [
        _spec_step(),
        _spec_step(
            file="tests/domain/test_gates.py",
            action="test",
            what="Cover the new refusal.",
            depends_on=[1],
        ),
    ]
    plan = _plan(
        steps=steps,
        files_to_touch=["src/agentplane/domain/talk.py", "tests/domain/test_gates.py"],
    )
    plan.update(overrides)
    return plan


def test_a_stored_require_spec_flag_is_what_the_check_reads() -> None:
    plan = _plan()
    plan["require_spec"] = True
    refused = validate_plan(plan)
    assert refused["valid"] is False
    plan["require_spec"] = False
    assert validate_plan(plan)["valid"] is True


def test_free_text_plan_stays_valid_when_require_spec_is_off() -> None:
    result = validate_plan(_plan())
    assert result["valid"] is True
    assert result["checks_passed"] == 14
    assert result["checks_total"] == 14


def test_require_spec_accepts_a_structured_plan() -> None:
    result = validate_plan(
        _spec_plan(),
        require_spec=True,
        executor_paths=["src/agentplane/**", "tests/**"],
    )
    assert result["valid"] is True
    assert result["errors"] == []
    assert result["checks_passed"] == 15
    assert result["checks_total"] == 15


def test_require_spec_refuses_free_text_steps() -> None:
    result = validate_plan(_plan(), require_spec=True)
    assert result["valid"] is False
    assert any("step must be an object" in error for error in result["errors"])


def test_require_spec_refuses_a_file_outside_files_to_touch() -> None:
    plan = _spec_plan(files_to_touch=["src/agentplane/domain/talk.py"])
    result = validate_plan(plan, require_spec=True)
    assert result["valid"] is False
    assert any("outside files_to_touch" in error for error in result["errors"])


def test_require_spec_refuses_a_file_outside_executor_paths() -> None:
    result = validate_plan(_spec_plan(), require_spec=True, executor_paths=["docs/**"])
    assert result["valid"] is False
    assert any("outside the executor's owned paths" in error for error in result["errors"])


def test_require_spec_refuses_a_missing_check() -> None:
    plan = _spec_plan(steps=[_spec_step(check="  "), _spec_step(action="test", file="tests/t.py")])
    plan["files_to_touch"] = ["src/agentplane/domain/talk.py", "tests/t.py"]
    result = validate_plan(plan, require_spec=True)
    assert result["valid"] is False
    assert any("check" in error for error in result["errors"])


def test_require_spec_refuses_a_plan_with_no_test_step() -> None:
    plan = _spec_plan(steps=[_spec_step(), _spec_step(file="src/agentplane/domain/gates.py")])
    plan["files_to_touch"] = ["src/agentplane/domain/talk.py", "src/agentplane/domain/gates.py"]
    result = validate_plan(plan, require_spec=True)
    assert result["valid"] is False
    assert any("action test" in error for error in result["errors"])


def test_require_spec_refuses_a_step_over_the_line_budget() -> None:
    sketch = "\n".join(f"line {number}" for number in range(81))
    plan = _spec_plan(
        steps=[
            _spec_step(sketch=sketch),
            _spec_step(file="tests/domain/test_gates.py", action="test", depends_on=[1]),
        ]
    )
    result = validate_plan(plan, require_spec=True)
    assert result["valid"] is False
    assert any("exceeds the limit of 80" in error for error in result["errors"])


def test_require_spec_refuses_a_diff_over_the_line_budget() -> None:
    result = validate_plan(
        _spec_plan(),
        require_spec=True,
        diff_lines={"src/agentplane/domain/talk.py": 81},
    )
    assert result["valid"] is False
    assert any(
        "diff for src/agentplane/domain/talk.py is 81 lines" in error for error in result["errors"]
    )


def test_require_spec_refuses_a_missing_where_anchor() -> None:
    plan = _spec_plan(
        steps=[
            _spec_step(where="after MissingThing.run"),
            _spec_step(file="tests/domain/test_gates.py", action="test", depends_on=[1]),
        ]
    )
    result = validate_plan(
        plan,
        require_spec=True,
        symbols=[
            {
                "path": "src/agentplane/domain/talk.py",
                "name": "reply",
                "parent": "Talk",
            }
        ],
        # where looks at the step file; MissingThing is not there.
    )
    assert result["valid"] is False
    assert any("where anchor not in the symbol map" in error for error in result["errors"])


def test_require_spec_accepts_a_where_anchor_in_the_symbol_map() -> None:
    plan = _spec_plan(
        steps=[
            _spec_step(where="after Talk.reply"),
            _spec_step(
                file="tests/domain/test_gates.py",
                action="test",
                where="new helper",
                depends_on=[1],
            ),
        ]
    )
    result = validate_plan(
        plan,
        require_spec=True,
        symbols=[
            {
                "path": "src/agentplane/domain/talk.py",
                "name": "reply",
                "parent": "Talk",
            }
        ],
        file_lines={"src/agentplane/services/talk.py": 200},
    )
    assert result["valid"] is True


def test_require_spec_refuses_a_how_range_past_the_file() -> None:
    plan = _spec_plan(
        steps=[
            _spec_step(how="src/agentplane/domain/workflow.py:11-99"),
            _spec_step(file="tests/domain/test_gates.py", action="test", depends_on=[1]),
        ]
    )
    result = validate_plan(
        plan,
        require_spec=True,
        file_lines={"src/agentplane/domain/workflow.py": 40},
    )
    assert result["valid"] is False
    assert any("how range" in error for error in result["errors"])


def test_require_spec_refuses_a_missing_standards_heading() -> None:
    plan = _spec_plan(
        steps=[
            _spec_step(standards=["docs/standards/python-style.md#no-such-heading"]),
            _spec_step(file="tests/domain/test_gates.py", action="test", depends_on=[1]),
        ]
    )
    result = validate_plan(
        plan,
        require_spec=True,
        standards_sections={
            "docs/standards/python-style.md": ("1-runtime-and-typing", "2-layering-and-imports")
        },
    )
    assert result["valid"] is False
    assert any("standards heading not found" in error for error in result["errors"])


def _anchor_errors(where: str, **kwargs: Any) -> list[str]:
    plan = _spec_plan(
        steps=[
            _spec_step(where=where),
            _spec_step(
                file="tests/domain/test_gates.py", action="test", where="new tests", depends_on=[1]
            ),
        ]
    )
    return list(validate_plan(plan, require_spec=True, **kwargs)["errors"])


@pytest.mark.parametrize(
    "where",
    [
        "After the imports",
        "top of file, e.g. near the docstring",
        "i.e. README.md and docs/design/cli.md",
        "`pyproject.toml` under src/my_pkg/thing",
        "the `task submit-plan` subcommand of the CLI",
    ],
)
def test_plain_words_and_file_names_name_no_symbol(where: str) -> None:
    assert _anchor_errors(where, symbols=[]) == []


@pytest.mark.parametrize(
    ("where", "name"),
    [
        ("after `main`", "main"),
        ("after `main()`", "main"),
        ("inside _handle_tasks", "_handle_tasks"),
        ("on WorkflowEngine", "WorkflowEngine"),
        ("after APIError", "APIError"),
        ("after Talk.reply.", "Talk.reply"),
        ("the `call of submit_plan` here", "submit_plan"),
    ],
)
def test_identifiers_are_checked_against_the_symbol_map(where: str, name: str) -> None:
    assert _anchor_errors(where, symbols=[]) == [
        f"step 1: where anchor not in the symbol map: {name}"
    ]


def test_the_symbol_check_skips_a_file_the_caller_did_not_map() -> None:
    assert _anchor_errors("after `main`", symbols=[], mapped_files=[]) == []
    assert _anchor_errors(
        "after `main`", symbols=[], mapped_files=["./src/agentplane/domain/talk.py"]
    )


def test_a_change_to_a_missing_file_is_refused() -> None:
    assert _anchor_errors("top of file", existing_files=[]) == [
        "step 1: modify needs an existing file: src/agentplane/domain/talk.py"
    ]
    # The test step of the same plan may create its file, unless it names a symbol.
    plan = _spec_plan(
        steps=[_spec_step(action="test", where="after `main`", file="tests/domain/test_gates.py")]
    )
    errors = validate_plan(plan, require_spec=True, existing_files=[])["errors"]
    assert errors == ["step 1: test needs an existing file: tests/domain/test_gates.py"]


def test_a_path_outside_the_repository_is_refused_once() -> None:
    errors = _anchor_errors(
        "after `main`",
        symbols=[],
        mapped_files=[],
        file_lines={},
        existing_files=["tests/domain/test_gates.py"],
        outside_root=["src/agentplane/domain/talk.py", "src/agentplane/services/talk.py"],
    )
    assert [error for error in errors if error.startswith("step 1:")] == [
        "step 1: src/agentplane/domain/talk.py resolves outside the repository",
        "step 1: src/agentplane/services/talk.py resolves outside the repository",
    ]


@pytest.mark.parametrize(
    ("a", "b", "expected"),
    [
        ("src/a", "src/a", True),
        ("src/a", "src/a/b", True),
        ("src/a/b", "src/a", True),
        ("src/ab", "src/a", False),
        ("./src/a/", "src/a", True),
        ("src/*.py", "src/x.py", True),
        ("src/x.py", "src/*.py", True),
        ("", "src", False),
    ],
)
def test_paths_overlap(a: str, b: str, expected: bool) -> None:
    assert _paths_overlap(a, b) is expected


@pytest.mark.parametrize(
    ("path", "glob", "expected"),
    [
        ("src/agentplane/domain/x.py", "src/agentplane/**", True),
        ("src/agentplane", "src/agentplane/**", True),
        ("src/other/x.py", "src/agentplane/**", False),
        ("src/x.py", "src/*.py", True),
        ("src/x.md", "src/*.py", False),
    ],
)
def test_matches_any_glob(path: str, glob: str, expected: bool) -> None:
    assert _matches_any_glob(path, [glob]) is expected


def test_plan_markdown_shows_title_and_pass_validation() -> None:
    task = {"title": "Port domain", "task_id": "task_1", "role": "coding", "module": "agentplane"}
    plan = _plan(
        version=1,
        author="ap-core",
        status="pending_approval",
        created_at="2026-12-06T19:20:25Z",
        validation={"valid": True, "checks_passed": 7, "checks_total": 7},
    )
    text = render_plan_markdown(task, plan)
    assert text.startswith("# Plan v1 — Port domain (`task_1`)")
    assert "**Validation:** PASS (7/7 checks)" in text
    assert "## Execution Steps" in text
    assert "1. read source" in text


def test_review_markdown_shows_kind_and_verdict() -> None:
    task = {"title": "Port domain", "task_id": "task_1", "assignee": "ap-core"}
    review = {
        "kind": "qa_test",
        "verdict": "pass",
        "review_id": "rev_1",
        "reviewer": "ap-qa",
        "created_at": "2026-12-06T20:00:00Z",
        "summary": "all green",
        "findings": [],
        "test_results": ["pytest: 12 passed"],
    }
    text = render_review_markdown(task, review)
    assert text.startswith("# QA_TEST (PASS) — Port domain (`task_1`)")
    assert "- pytest: 12 passed" in text


def test_heading_slugs_match_github_anchors_and_skip_code_fences() -> None:
    markdown = "\n".join(
        [
            "# Errors and logging standard",
            "## 2. Public repository hygiene (K10) ##",
            "```bash",
            "# not a heading",
            "~~~",
            "```",
            "#also-not-a-heading",
            "### `validate_plan` rules",
        ]
    )
    assert heading_slugs(markdown) == [
        "errors-and-logging-standard",
        "2-public-repository-hygiene-k10",
        "validate_plan-rules",
    ]


def test_a_file_of_another_open_plan_warns_and_refuses_nothing() -> None:
    others = [
        {"task_id": "task_2", "title": "Add export", "files": ["src/agentplane/domain"]},
        {"task_id": "task_3", "title": "Other", "files": ["docs/x.md"]},
    ]
    result = validate_plan(_plan(), open_plans=others)
    assert result["valid"]
    assert result["checks_passed"] == result["checks_total"]
    assert result["warnings"] == [
        "also in the open plan of task_2 (Add export): src/agentplane/domain/talk.py"
    ]


def test_joined_file_entries_fail_the_files_check() -> None:
    result = validate_plan(_plan(), joined_entries=["a.py b.py"])
    assert not result["valid"]
    assert result["checks_passed"] == result["checks_total"] - 1
    assert result["errors"] == [
        "files_to_touch entry is several paths in one: 'a.py b.py'; pass each path as its "
        "own entry, or list the folder if it is one name"
    ]


@pytest.mark.parametrize(
    "files",
    [["changes/task_1.md"], ["docs/design/cli.md", "./changes/x.md"], ["README.md"]],
)
def test_a_code_plan_that_names_only_notes_or_docs_is_refused(files: list[str]) -> None:
    plan = _plan(files_to_touch=files)
    refused = validate_plan(plan, code_task=True)
    assert not refused["valid"]
    assert any("only change notes or docs" in error for error in refused["errors"])
    assert validate_plan(plan)["valid"]
    assert validate_plan({**plan, "no_code_changes": True}, code_task=True)["valid"]


def test_a_code_plan_with_one_code_file_passes() -> None:
    plan = _plan(files_to_touch=["changes/x.md", "src/agentplane/roles/worker.md"])
    assert validate_plan(plan, code_task=True)["valid"]


@pytest.mark.parametrize("key", ["for_you", "notice", "risk_and_undo", "proof", "not_included"])
def test_a_plan_missing_one_plain_part_is_refused_and_the_part_is_named(key: str) -> None:
    parts = plain_parts()
    del parts[key]
    result = validate_plan(_plan(parts=parts))
    assert result["valid"] is False
    assert any(f"plan part missing: {key}" in error for error in result["errors"])
    assert result["checks_passed"] == 14 - 1


def test_a_blank_plain_part_counts_as_missing() -> None:
    result = validate_plan(_plan(parts=plain_parts(notice="   ")))
    assert result["valid"] is False
    assert any("plan part missing: notice" in error for error in result["errors"])


def test_a_plan_with_no_risk_is_refused() -> None:
    result = validate_plan(_plan(risks=[]))
    assert result["valid"] is False
    assert any("risks must name at least one risk" in error for error in result["errors"])


def test_rendered_plan_shows_the_five_parts_before_the_summary() -> None:
    task = {"title": "Plans in five parts", "task_id": "task_18afcd8d70", "role": "coding"}
    result = validate_plan(_plan())
    plan = {
        "version": 1,
        "author": "ap-core",
        "status": "pending_approval",
        "created_at": "2026-12-24T10:00:00Z",
        "summary": "Port the talk service to the new layout",
        "steps": ["read source"],
        "inputs": ["talk module source"],
        "outputs": ["src/agentplane/domain/talk.py"],
        "test_plan": ["pytest tests/domain"],
        "files_to_touch": ["src/agentplane/domain/talk.py"],
        "risks": ["the talk service may drop a message"],
        "parts": plain_parts(),
        "validation": result,
    }
    text = render_plan_markdown(task, plan)
    headings = ["## For you", "## What you will notice", "## Risk and undo", "## How we prove it"]
    positions = [text.index(heading) for heading in headings]
    assert positions == sorted(positions)
    assert text.index("## What is not included") < text.index("## Summary")
    assert "Validation:** PASS (14/14 checks)" in text


def test_the_printed_template_pasted_as_it_is_is_refused() -> None:
    parts = {
        "for_you": "<for you>",
        "notice": "<notice>",
        "risk_and_undo": "<risk and undo>",
        "proof": "<proof>",
        "not_included": "<not included>",
    }
    result = validate_plan(_plan(parts=parts, risks=["<risk and undo>"]))
    assert not result["valid"]
    for key in parts:
        assert any(f"plan part missing: {key} " in error for error in result["errors"])
    assert any(error.startswith("risks must name") for error in result["errors"])


@pytest.mark.parametrize("value", [{"a": 1}, ["a sentence"], 7, True, None, "   "])
def test_a_part_or_risk_that_is_not_text_is_refused(value: object) -> None:
    part = validate_plan(_plan(parts={**plain_parts(), "notice": value}))
    assert not part["valid"]
    assert any("plan part missing: notice " in error for error in part["errors"])
    assert not validate_plan(_plan(risks=["a real risk; revert", value]))["valid"]


def test_every_template_of_the_submit_command_is_refused() -> None:
    skill = Path("src/agentplane/skills/start-task/SKILL.md").read_text(encoding="utf-8")
    for text in (plan_command("dev", "task_1"), skill):
        parts = json.loads(re.findall(r"--parts-json '([^']*)'", text)[0])
        risks = json.loads(re.findall(r"--risks-json '([^']*)'", text)[0])
        errors = validate_plan(_plan(parts=parts, risks=risks))["errors"]
        assert sum(error.startswith("plan part missing") for error in errors) == 5
        assert "try check 1 needs do: one written sentence" in errors
        assert "try check 1 needs expect: one written sentence" in errors
        assert any(error.startswith("risks must name") for error in errors)


def test_a_less_than_sign_in_a_real_sentence_passes() -> None:
    text = "Waits under <5 seconds> stay hidden; a < b is unchanged."
    assert validate_plan(_plan(parts={**plain_parts(), "notice": text}, risks=[text]))["valid"]


@pytest.mark.parametrize(
    ("field", "word"),
    [
        ("summary", "<summary>"),
        ("steps", "<step>"),
        ("inputs", "<file>"),
        ("outputs", "<file>"),
        ("test_plan", "<check>"),
        ("files_to_touch", "<file2>"),
    ],
)
def test_a_word_of_the_template_left_in_a_plan_is_refused(field: str, word: str) -> None:
    value: object = word if field == "summary" else [word]
    refused = validate_plan({field: value})
    assert any(error.startswith(f"{field} still holds") for error in refused["errors"])


def test_a_step_that_talks_about_a_file_option_is_not_a_template() -> None:
    result = validate_plan({"steps": ["add --input <file> to the export command"]})
    assert not any("still holds" in error for error in result["errors"])


_WRITTEN_STEP = {
    "file": "src/a.py",
    "action": "modify",
    "where": "export",
    "what": "add a --format <what> option",
    "how": "read <how> many rows there are first",
    "check": "uv run pytest tests/test_a.py",
    "standards": ["docs/standards/python-style.md#1-runtime-and-typing"],
    "depends_on": [],
}


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("file", "<file>"),
        ("action", "<action>"),
        ("where", "<where>"),
        ("what", " <what> "),
        ("how", "<how>"),
        ("check", "<check>"),
        ("standards", ["<file>"]),
    ],
)
def test_a_blank_word_left_in_a_step_object_is_refused(field: str, value: object) -> None:
    refused = validate_plan(_plan(steps=[{**_WRITTEN_STEP, field: value}]))
    assert not refused["valid"]
    assert "steps still holds a word of the template; write what it stands for" in refused["errors"]


@pytest.mark.parametrize("word", ["<where>", "<what>", "<how>", "<action>"])
def test_a_blank_step_word_left_as_a_text_step_is_refused(word: str) -> None:
    refused = validate_plan(_plan(steps=[word]))
    assert any(error.startswith("steps still holds") for error in refused["errors"])


def test_a_written_step_object_that_mentions_the_words_passes() -> None:
    assert validate_plan(_plan(steps=[_WRITTEN_STEP]))["valid"]


@pytest.mark.parametrize("field", ["inputs", "outputs", "test_plan"])
def test_a_blank_word_inside_an_object_in_any_list_is_refused(field: str) -> None:
    refused = validate_plan(_plan(**{field: [{"name": "<what>"}]}))
    assert any(error.startswith(f"{field} still holds") for error in refused["errors"])


_CHECK = {"do": "Export with no rows.", "expect": "A header only.", "input": "wrong"}


def _tried(**try_parts: object) -> dict[str, Any]:
    """The five plain parts with the given ``try`` and ``try_skip`` and no others."""
    parts = {key: value for key, value in plain_parts().items() if key != "try"}
    return {**parts, **try_parts}


@pytest.mark.parametrize(
    ("parts", "said"),
    [
        (_tried(), "not neither"),
        (_tried(**{"try": None}), "not neither"),
        (_tried(**{"try": [_CHECK], "try_skip": "Only a document changes."}), "not both"),
        (_tried(**{"try": []}), "try must be a list of 1 to 5 checks"),
        (_tried(**{"try": [_CHECK] * 6}), "try must be a list of 1 to 5 checks"),
        (_tried(**{"try": "run it"}), "try must be a list of 1 to 5 checks"),
        (_tried(**{"try": _CHECK}), "try must be a list of 1 to 5 checks"),
        (_tried(**{"try": [_CHECK, "run it"]}), "try check 2 is not an object"),
        (_tried(**{"try": [{**_CHECK, "do": "  "}]}), "try check 1 needs do"),
        (_tried(**{"try": [{**_CHECK, "do": 7}]}), "try check 1 needs do"),
        (_tried(**{"try": [{**_CHECK, "do": "<do this>"}]}), "try check 1 needs do"),
        (_tried(**{"try": [{**_CHECK, "do": "<what>"}]}), "try check 1 needs do"),
        (_tried(**{"try": [{**_CHECK, "expect": "<expect that>"}]}), "needs expect"),
        (_tried(**{"try": [{"do": "Export.", "input": "wrong"}]}), "needs expect"),
        (_tried(**{"try": [{**_CHECK, "input": "odd"}]}), "try check 1 needs input"),
        (_tried(**{"try": [{**_CHECK, "input": ["wrong"]}]}), "try check 1 needs input"),
        (_tried(**{"try": [{**_CHECK, "input": "normal"}]}), "one check with input wrong"),
    ],
)
def test_try_it_checks_that_are_missing_or_unfinished_are_refused(
    parts: dict[str, Any], said: str
) -> None:
    result = validate_plan(_plan(parts=parts))
    assert not result["valid"]
    assert any(said in error for error in result["errors"]), result["errors"]
    assert result["checks_passed"] == result["checks_total"] - 1


@pytest.mark.parametrize("count", [1, 5])
def test_one_to_five_checks_pass(count: int) -> None:
    checks = [{**_CHECK, "input": "normal"}] * (count - 1) + [_CHECK]
    assert validate_plan(_plan(parts=_tried(**{"try": checks})))["valid"]


@pytest.mark.parametrize(
    "over",
    [
        {"files_to_touch": ["docs/guide.md", "README.md", "changes/x.md"]},
        {"files_to_touch": [], "no_code_changes": True},
    ],
)
def test_a_plan_that_changes_documents_may_skip_with_a_reason(over: dict[str, Any]) -> None:
    parts = _tried(try_skip="Only words in a guide change.")
    assert validate_plan(_plan(parts=parts, **over))["valid"]


@pytest.mark.parametrize(
    ("skip", "files", "said"),
    [
        ("Only words in a guide change.", ["src/a.py"], "only for a plan that changes documents"),
        ("Only words in a guide change.", ["README.md", "src/a.py"], "only for a plan that"),
        ("short", ["docs/guide.md"], "10 characters or more"),
        ("<why nothing needs trying>", ["docs/guide.md"], "10 characters or more"),
        (["Only words change."], ["docs/guide.md"], "10 characters or more"),
    ],
)
def test_a_skip_on_code_or_without_a_reason_is_refused(
    skip: object, files: list[str], said: str
) -> None:
    result = validate_plan(_plan(parts=_tried(try_skip=skip), files_to_touch=files))
    assert not result["valid"]
    assert any(said in error for error in result["errors"]), result["errors"]


def _rendered(parts: dict[str, Any]) -> str:
    task = {"task_id": "task_1", "title": "Export"}
    plan = {
        "version": 1,
        "author": "dev",
        "status": "pending_approval",
        "created_at": "2026-12-27T00:00:00+00:00",
        "summary": "Add an export command",
        "parts": parts,
    }
    return render_plan_markdown(task, plan)


def test_the_plan_text_shows_the_skip_reason_or_nothing_for_an_older_plan() -> None:
    skipped = _rendered(_tried(try_skip="Only words in a guide change."))
    assert "## How a user will try it\nNo check: Only words in a guide change." in skipped
    assert "How a user will try it" not in _rendered(_tried())
    # A refused plan is still written down, whatever it holds.
    assert "## How a user will try it\n1. Do: \n" in _rendered(_tried(**{"try": [7]}))
    assert "How a user will try it" not in _rendered(_tried(**{"try": "run it"}))
