"""Plan validation and Markdown rendering for human-in-the-loop gates.

Ported from the origin plane (provenance in docs/migration.md). Only the pure parts are here;
writing the rendered text to disk is a service concern (``services/artifacts.py``).
"""

from __future__ import annotations

import fnmatch
from collections.abc import Mapping, Sequence
from typing import Any

from agentplane.domain.work_spec import MAX_CHANGED_LINES, validate_steps

__all__ = [
    "render_plan_markdown",
    "render_review_markdown",
    "validate_plan",
]

_MIN_SUMMARY_CHARS = 10
_BASE_CHECKS = 7


def _norm_path(p: str) -> str:
    s = str(p).strip().replace("\\", "/")
    while s.startswith("./"):
        s = s[2:]
    return s.rstrip("/")


def _paths_overlap(a: str, b: str) -> bool:
    na = _norm_path(a)
    nb = _norm_path(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    if na.startswith(nb + "/") or nb.startswith(na + "/"):
        return True
    if any(ch in na for ch in "*?[") and fnmatch.fnmatch(nb, na):
        return True
    return any(ch in nb for ch in "*?[") and fnmatch.fnmatch(na, nb)


def _matches_any_glob(path: str, globs: Sequence[str]) -> bool:
    np = _norm_path(path)
    for g in globs:
        ng = _norm_path(g)
        if not ng:
            continue
        if ng.endswith("/**"):
            prefix = ng[:-3].rstrip("/")
            if np == prefix or np.startswith(prefix + "/"):
                return True
        if fnmatch.fnmatch(np, ng):
            return True
        if np == ng or np.startswith(ng + "/"):
            return True
    return False


def _as_nonempty_items(val: Any) -> list[Any]:
    if not isinstance(val, list):
        return []
    out: list[Any] = []
    for item in val:
        if isinstance(item, str) and item.strip():
            out.append(item.strip())
        elif isinstance(item, dict) and item:
            out.append(item)
    return out


def _spec_step_file(raw: Mapping[str, Any]) -> str | None:
    file_name = raw.get("file")
    if not isinstance(file_name, str) or not file_name.strip():
        return None
    return file_name.strip()


def _spec_line_count(raw: Mapping[str, Any]) -> int | None:
    """Lines of ``sketch`` when it is set, otherwise lines of ``what`` (ADR-0007)."""
    sketch = raw.get("sketch")
    if isinstance(sketch, str) and sketch.strip():
        return len(sketch.splitlines())
    what = raw.get("what")
    if isinstance(what, str) and what.strip():
        return len(what.splitlines())
    return None


def _spec_errors(
    plan: Mapping[str, Any],
    *,
    executor_paths: Sequence[str] | None,
    diff_lines: Mapping[str, int] | None,
) -> list[str]:
    """Refusals for a plan that set ``require_spec``. Shape comes from ``validate_steps``."""
    errors: list[str] = []
    raw_steps = plan.get("steps")
    steps = raw_steps if isinstance(raw_steps, list) else []
    shape = validate_steps(steps)
    errors.extend(shape.errors)

    allowed = {_norm_path(str(path)) for path in _as_nonempty_items(plan.get("files_to_touch"))}
    for index, raw in enumerate(steps, start=1):
        if not isinstance(raw, Mapping):
            continue
        file_name = _spec_step_file(raw)
        if file_name is not None and _norm_path(file_name) not in allowed:
            errors.append(f"step {index}: file {file_name} is outside files_to_touch")
        if (
            file_name is not None
            and executor_paths is not None
            and not _matches_any_glob(file_name, executor_paths)
        ):
            errors.append(f"step {index}: file {file_name} is outside the executor's owned paths")
        line_count = _spec_line_count(raw)
        if line_count is not None and line_count > MAX_CHANGED_LINES:
            errors.append(
                f"step {index}: {line_count} lines exceeds the limit of {MAX_CHANGED_LINES}"
            )
    if shape.ok and not any(step.action == "test" for step in shape.steps):
        errors.append("require_spec plans need a step with action test")

    for path, count in (diff_lines or {}).items():
        if count > MAX_CHANGED_LINES:
            errors.append(
                f"diff for {path} is {count} lines, over the limit of {MAX_CHANGED_LINES}"
            )
    return errors


def validate_plan(
    plan: Mapping[str, Any],
    *,
    locked_paths: Sequence[str] | None = None,
    allowed_paths: Sequence[str] | None = None,
    strict_scope: bool = False,
    require_spec: bool = False,
    executor_paths: Sequence[str] | None = None,
    diff_lines: Mapping[str, int] | None = None,
) -> dict[str, Any]:
    """Check a submitted plan: concrete steps, I/O contract, test plan and clean paths.

    When ``require_spec`` is false, free-text steps stay valid. When it is true, steps
    must pass ``validate_steps`` and the work-spec rules in ADR-0007. A plan that
    already carries ``require_spec`` is checked from that field, so a later read cannot
    drop the flag. Anchor, ``how`` range and standards-heading checks are not done here.
    """
    errors: list[str] = []
    warnings: list[str] = []
    scope_violations: list[str] = []
    checks_passed = 0
    checks_total = _BASE_CHECKS

    summary = str(plan.get("summary") or "").strip()
    if len(summary) >= _MIN_SUMMARY_CHARS:
        checks_passed += 1
    else:
        errors.append("summary must be at least 10 characters describing what will change")

    steps = _as_nonempty_items(plan.get("steps"))
    if steps:
        checks_passed += 1
    else:
        errors.append("steps must be a non-empty list of implementation steps")

    inputs = _as_nonempty_items(plan.get("inputs"))
    if inputs:
        checks_passed += 1
    else:
        errors.append("inputs must be a non-empty list of consumed files, APIs, or schemas")

    outputs = _as_nonempty_items(plan.get("outputs"))
    if outputs:
        checks_passed += 1
    else:
        errors.append("outputs must be a non-empty list of produced files, APIs, or artifacts")

    test_plan = _as_nonempty_items(plan.get("test_plan"))
    if test_plan:
        checks_passed += 1
    else:
        errors.append("test_plan must be a non-empty list of automated test cases or commands")

    no_code_changes = bool(plan.get("no_code_changes", False))
    files_to_touch = _as_nonempty_items(plan.get("files_to_touch"))
    if files_to_touch or no_code_changes:
        checks_passed += 1
    else:
        errors.append("files_to_touch must list target paths (or set no_code_changes=true)")

    lock_conflicts: list[dict[str, str]] = []
    for fpath in files_to_touch:
        fstr = str(fpath)
        for locked in locked_paths or []:
            if _paths_overlap(fstr, locked):
                lock_conflicts.append({"file": fstr, "locked_path": locked})
    if lock_conflicts:
        desc = ", ".join(f"{c['file']} overlaps {c['locked_path']}" for c in lock_conflicts)
        errors.append(f"path lock overlap: {desc}")
    else:
        checks_passed += 1

    if allowed_paths:
        checks_total += 1
        for fpath in files_to_touch:
            fstr = str(fpath)
            if not _matches_any_glob(fstr, allowed_paths):
                scope_violations.append(fstr)
        if scope_violations:
            msg = f"files outside allowed module scope: {', '.join(scope_violations)}"
            if strict_scope:
                errors.append(msg)
            else:
                warnings.append(msg)
        else:
            checks_passed += 1

    spec_required = bool(plan["require_spec"]) if "require_spec" in plan else require_spec
    if spec_required:
        checks_total += 1
        spec_errors = _spec_errors(plan, executor_paths=executor_paths, diff_lines=diff_lines)
        if spec_errors:
            errors.extend(spec_errors)
        else:
            checks_passed += 1

    return {
        "valid": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "scope_violations": scope_violations,
        "lock_conflicts": lock_conflicts,
        "checks_passed": checks_passed,
        "checks_total": checks_total,
    }


def _fmt_list(items: Sequence[Any], *, numbered: bool = False) -> list[str]:
    if not items:
        return ["- _none_"]
    lines: list[str] = []
    for idx, item in enumerate(items, start=1):
        prefix = f"{idx}." if numbered else "-"
        if isinstance(item, dict):
            parts = [f"{k}={v}" for k, v in item.items()]
            lines.append(f"{prefix} " + ", ".join(parts))
        else:
            lines.append(f"{prefix} {item}")
    return lines


def render_plan_markdown(task: Mapping[str, Any], plan: Mapping[str, Any]) -> str:
    """Render a task execution plan, its I/O contract and its test contract as Markdown."""
    val = plan.get("validation") or {}
    lines = [
        f"# Plan v{plan['version']} — {task['title']} (`{task['task_id']}`)",
        "",
        f"- **Author:** `{plan['author']}`",
        f"- **Role:** `{task.get('role', 'coding')}`",
        f"- **Module:** `{task.get('module') or '—'}`",
        f"- **Status:** `{plan['status']}`",
        f"- **Validation:** {'PASS' if val.get('valid') else 'FAIL'} "
        f"({val.get('checks_passed', 0)}/{val.get('checks_total', 0)} checks)",
        f"- **Created:** {plan['created_at']}",
        "",
        "## Summary",
        plan["summary"],
        "",
        "## Execution Steps",
        *_fmt_list(plan.get("steps") or [], numbered=True),
        "",
        "## Inputs Contract",
        *_fmt_list(plan.get("inputs") or []),
        "",
        "## Outputs Contract",
        *_fmt_list(plan.get("outputs") or []),
        "",
        "## Test & Verification Plan",
        *_fmt_list(plan.get("test_plan") or []),
        "",
        "## Files to Touch",
        *_fmt_list(plan.get("files_to_touch") or []),
        "",
        "## Risks & Mitigations",
        *_fmt_list(plan.get("risks") or []),
    ]
    if val.get("errors"):
        lines.extend(["", "## Validation Errors", *_fmt_list(val["errors"])])
    if val.get("warnings"):
        lines.extend(["", "## Validation Warnings", *_fmt_list(val["warnings"])])
    return "\n".join(lines) + "\n"


def render_review_markdown(task: Mapping[str, Any], review: Mapping[str, Any]) -> str:
    """Render a code review or QA report as Markdown."""
    lines = [
        f"# {review['kind'].upper()} ({review['verdict'].upper()}) — "
        f"{task['title']} (`{task['task_id']}`)",
        "",
        f"- **Review ID:** `{review['review_id']}`",
        f"- **Reviewer:** `{review['reviewer']}`",
        f"- **Assignee:** `{task.get('assignee') or '—'}`",
        f"- **Created:** {review['created_at']}",
        "",
        "## Summary",
        review["summary"],
        "",
        "## Findings",
        *_fmt_list(review.get("findings") or []),
        "",
        "## Test Results",
        *_fmt_list(review.get("test_results") or []),
    ]
    return "\n".join(lines) + "\n"
