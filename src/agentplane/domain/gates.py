"""Plan validation and Markdown rendering for human-in-the-loop gates.

Ported from the origin plane (provenance in docs/migration.md). Only the pure parts are here;
writing the rendered text to disk is a service concern (``services/artifacts.py``).
"""

from __future__ import annotations

import fnmatch
import re
from collections.abc import Iterator, Mapping, Sequence
from typing import Any

from agentplane.domain.work_spec import MAX_CHANGED_LINES, validate_steps

__all__ = [
    "SHARED_FILES",
    "heading_slugs",
    "render_plan_markdown",
    "render_review_markdown",
    "step_paths",
    "validate_plan",
]

_MIN_SUMMARY_CHARS = 10
# The seven checks every plan has, plus one per plain part, one for the risk list and one for
# the try-it checks.
_BASE_CHECKS = 14
# Try-it checks: how a user would try the change. A plan carries some, or says why none.
_MAX_TRY_CHECKS = 5
_MIN_SKIP_CHARS = 10
_TRY_INPUTS = ("normal", "wrong")
_TRY_SHAPE = (
    'next: in --parts-json give "try": [{"do": "...", "expect": "...", "input": "wrong"}], '
    "1 to 5 checks with input normal or wrong"
)
# The five plain parts every plan opens with: key in the plan's "parts", and the label.
PLAIN_PARTS: tuple[tuple[str, str], ...] = (
    ("for_you", "what changes for you and why"),
    ("notice", "what you will notice"),
    ("risk_and_undo", "the risk and how to undo it"),
    ("proof", "how we prove it"),
    ("not_included", "what is not included"),
)
# The words still to be written in the submit-plan command, as printed and as the
# start-task skill shows it.
_UNFILLED = (
    "<for you>",
    "<notice>",
    "<risk and undo>",
    "<proof>",
    "<not included>",
    "<what changes for you>",
    "<what you will notice>",
    "<the risk and how to undo it>",
    "<how we prove it>",
    "<what is not included>",
    "<risk, and how to undo it>",
    "<do this>",
    "<expect that>",
    "<why nothing needs trying>",
)
# A summary, a list item or a field of a step object that is only one of these was never filled in.
_UNFILLED_ITEMS = frozenset(
    {
        "<step>",
        "<file>",
        "<file2>",
        "<check>",
        "<summary>",
        "<where>",
        "<what>",
        "<how>",
        "<action>",
    }
)
# Roles whose work may be documents only; every other role builds.
NON_BUILDING_ROLES = frozenset({"master", "qa", "review", "research", "coordination", "docs"})
# How the warning about a file of another open plan begins.
SHARED_FILES = "also in the open plan of"
_HOW_RANGE = re.compile(r"^(?P<path>.+?):(?P<start>[1-9]\d*)-(?P<end>[1-9]\d*)$")
_WHERE_TOKEN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*")
_BACKTICKED = re.compile(r"`([^`]*)`")
_PATH_WORD = re.compile(r"[^\s`]*/[^\s`]*")
_CAMEL = re.compile(r"^(?:[A-Z][a-z0-9]+[A-Z]|[A-Z]{2,}[a-z]{2,})")
# A dotted token with one of these last parts is a file name, not a symbol.
_FILE_SUFFIXES = frozenset(
    {
        "cfg",
        "css",
        "csv",
        "db",
        "html",
        "ini",
        "js",
        "json",
        "jsx",
        "lock",
        "md",
        "py",
        "rst",
        "sh",
        "sql",
        "toml",
        "ts",
        "tsx",
        "txt",
        "yaml",
        "yml",
    }
)
_HEADING = re.compile(r"^ {0,3}#{1,6}[ \t]+(?P<title>.+?)(?:[ \t]+#+)?[ \t]*$")
_FENCE = re.compile(r"^ {0,3}(?P<mark>```|~~~)")
_SLUG_DROP = re.compile(r"[^\w\- ]")


def heading_slugs(markdown: str) -> list[str]:
    """GitHub-style anchors of the ``#`` headings in ``markdown``, outside code fences."""
    slugs: list[str] = []
    fence: str | None = None
    for line in markdown.splitlines():
        marker = _FENCE.match(line)
        if marker is not None:
            if fence is None:
                fence = marker.group("mark")
            elif marker.group("mark") == fence:
                fence = None
            continue
        heading = None if fence is not None else _HEADING.match(line)
        if heading is not None:
            title = heading.group("title").lower()
            slugs.append(_SLUG_DROP.sub("", title).replace(" ", "-"))
    return slugs


def _norm_path(p: str) -> str:
    s = str(p).strip().replace("\\", "/")
    while s.startswith("./"):
        s = s[2:]
    return s.rstrip("/")


def step_paths(raw: Mapping[str, Any]) -> tuple[str | None, str | None]:
    """The repository paths a step names: its ``file`` and the file in its ``how``."""
    file_name = _spec_step_file(raw)
    how = raw.get("how")
    match = _HOW_RANGE.fullmatch(how.strip().replace("\\", "/")) if isinstance(how, str) else None
    return (
        _norm_path(file_name) if file_name is not None else None,
        _norm_path(match.group("path")) if match is not None else None,
    )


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


def _texts(value: object) -> Iterator[str]:
    """Every text in ``value``: itself, or what an object or a list holds at any depth."""
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, str):
            yield item
        elif isinstance(item, Mapping):
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)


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
    symbols: Sequence[Mapping[str, Any]] | None,
    file_lines: Mapping[str, int] | None,
    standards_sections: Mapping[str, Sequence[str]] | None,
    mapped_files: Sequence[str] | None,
    existing_files: Sequence[str] | None,
    outside_root: Sequence[str] | None,
) -> list[str]:
    """Refusals for a plan that set ``require_spec``. Shape comes from ``validate_steps``."""
    errors: list[str] = []
    raw_steps = plan.get("steps")
    steps = raw_steps if isinstance(raw_steps, list) else []
    shape = validate_steps(steps)
    errors.extend(shape.errors)

    allowed = {_norm_path(str(path)) for path in _as_nonempty_items(plan.get("files_to_touch"))}
    mapped = None if mapped_files is None else {_norm_path(path) for path in mapped_files}
    present = None if existing_files is None else {_norm_path(path) for path in existing_files}
    outside = {_norm_path(path) for path in outside_root or ()}
    created: set[str] = set()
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
        target, pattern = step_paths(raw)
        for path in dict.fromkeys((target, pattern)):
            if path is not None and path in outside:
                errors.append(f"step {index}: {path} resolves outside the repository")
        if present is not None and target is not None and target not in outside:
            errors.extend(_missing_file_errors(index, raw, target, present | created))
        if raw.get("action") in ("create", "test") and target is not None:
            created.add(target)
        if symbols is not None and (mapped is None or target in mapped):
            errors.extend(_where_errors(index, raw, symbols))
        if file_lines is not None and pattern not in outside:
            errors.extend(_how_errors(index, raw, file_lines))
        if standards_sections is not None:
            errors.extend(_standards_errors(index, raw, standards_sections))
    if shape.ok and not any(step.action == "test" for step in shape.steps):
        errors.append("require_spec plans need a step with action test")

    for path, count in (diff_lines or {}).items():
        if count > MAX_CHANGED_LINES:
            errors.append(
                f"diff for {path} is {count} lines, over the limit of {MAX_CHANGED_LINES}"
            )
    return errors


def _missing_file_errors(
    index: int,
    raw: Mapping[str, Any],
    target: str,
    available: set[str],
) -> list[str]:
    """Refuse a change to a file that neither exists nor is made by an earlier step.

    A ``test`` step may create its file, so it is refused only when ``where`` names
    a symbol that would have to exist already.
    """
    if target in available:
        return []
    action = raw.get("action")
    where = raw.get("where")
    anchored = isinstance(where, str) and bool(_where_names(where))
    if action in ("modify", "delete") or (action == "test" and anchored):
        return [f"step {index}: {action} needs an existing file: {target}"]
    return []


def _where_errors(
    index: int,
    raw: Mapping[str, Any],
    symbols: Sequence[Mapping[str, Any]],
) -> list[str]:
    """Refuse a ``where`` whose named symbols are missing from the map for that file."""
    where = raw.get("where")
    file_name = _spec_step_file(raw)
    if not isinstance(where, str) or not where.strip() or file_name is None:
        return []
    names = _where_names(where.strip())
    if not names:
        return []
    known = _symbols_for_file(symbols, file_name)
    missing = [name for name in names if name not in known]
    if not missing:
        return []
    joined = ", ".join(missing)
    return [f"step {index}: where anchor not in the symbol map: {joined}"]


def _how_errors(
    index: int,
    raw: Mapping[str, Any],
    file_lines: Mapping[str, int],
) -> list[str]:
    """Refuse a ``how`` that is not ``path:start-end`` inside a known file."""
    how = raw.get("how")
    if not isinstance(how, str) or not how.strip():
        return []
    match = _HOW_RANGE.fullmatch(how.strip().replace("\\", "/"))
    if match is None:
        return [f"step {index}: how must be path:start-end with existing lines"]
    path = _norm_path(match.group("path"))
    start = int(match.group("start"))
    end = int(match.group("end"))
    total = file_lines.get(path)
    if total is None:
        return [f"step {index}: how file {path} is not in the line map"]
    if start > end or end > total:
        return [f"step {index}: how range {start}-{end} is outside {path} ({total} lines)"]
    return []


def _standards_errors(
    index: int,
    raw: Mapping[str, Any],
    sections: Mapping[str, Sequence[str]],
) -> list[str]:
    """Refuse a standards ref whose path or heading is missing."""
    refs = raw.get("standards", [])
    if not isinstance(refs, list):
        return []
    errors: list[str] = []
    for ref in refs:
        if not isinstance(ref, str) or not ref.strip():
            continue
        path, _, fragment = ref.strip().partition("#")
        path = _norm_path(path)
        known = sections.get(path)
        if known is None:
            errors.append(f"step {index}: standards path not found: {path}")
            continue
        if not fragment:
            continue
        if fragment not in set(known):
            errors.append(f"step {index}: standards heading not found: {ref.strip()}")
    return errors


def _where_names(where: str) -> tuple[str, ...]:
    """Symbol names that a ``where`` string unambiguously refers to.

    A name is text in backticks that is one identifier, or a snake_case, two-hump
    CamelCase or dotted identifier. Plain words (``After``), abbreviations
    (``e.g.``), paths and file names name no symbol.
    """
    found: dict[str, None] = {}

    def quoted(match: re.Match[str]) -> str:
        inner = match.group(1).strip().removesuffix("()")
        if _WHERE_TOKEN.fullmatch(inner) is None:
            return f" {match.group(1)} "
        if not _is_file_name(inner):
            found[inner] = None
        return " "

    prose = _PATH_WORD.sub(" ", _BACKTICKED.sub(quoted, where))
    for match in _WHERE_TOKEN.finditer(prose):
        token = match.group(0)
        if _is_identifier_shaped(token):
            found[token] = None
    return tuple(found)


def _is_file_name(token: str) -> bool:
    _, dot, suffix = token.rpartition(".")
    return bool(dot) and suffix.lower() in _FILE_SUFFIXES


def _is_identifier_shaped(token: str) -> bool:
    if "." in token:
        return not _is_file_name(token) and all(len(part) > 1 for part in token.split("."))
    snake = "_" in token and bool(token.strip("_"))
    return snake or _CAMEL.match(token) is not None


def _symbols_for_file(symbols: Sequence[Mapping[str, Any]], file_name: str) -> set[str]:
    path = _norm_path(file_name)
    names: set[str] = set()
    for item in symbols:
        item_path = _norm_path(str(item.get("path") or ""))
        if item_path != path:
            continue
        name = str(item.get("name") or "").strip()
        parent = str(item.get("parent") or "").strip()
        if name:
            names.add(name)
        if parent and name:
            names.add(f"{parent}.{name}")
    return names


def _only_docs(files: Sequence[object]) -> bool:
    """True when ``files`` names change notes, ``docs/`` and top-level ``.md`` files only."""
    paths = [str(path).strip().removeprefix("./") for path in files]
    return bool(paths) and all(
        path.startswith(("changes/", "docs/")) or ("/" not in path and path.endswith(".md"))
        for path in paths
    )


def _is_written(value: object) -> bool:
    """A sentence someone wrote: text, not blank, no word of the template left in it."""
    if not isinstance(value, str) or not value.strip():
        return False
    return not any(word in value for word in _UNFILLED)


def _try_errors(plan: Mapping[str, Any], parts: Mapping[str, Any]) -> list[str]:
    """Why the try-it checks are refused: 1 to 5 of them, or one reason for having none."""
    checks = parts.get("try")
    skip = parts.get("try_skip")
    if (checks is None) == (skip is None):
        found = "neither" if checks is None else "both"
        return [f"plan needs try-it checks or try_skip, not {found}. {_TRY_SHAPE}"]
    if skip is not None:
        errors = []
        if not _is_tried(skip) or len(str(skip).strip()) < _MIN_SKIP_CHARS:
            errors.append(
                f"try_skip must say in {_MIN_SKIP_CHARS} characters or more why nothing "
                "needs trying"
            )
        files = _as_nonempty_items(plan.get("files_to_touch"))
        if not (bool(plan.get("no_code_changes", False)) or _only_docs(files)):
            errors.append(f"try_skip is only for a plan that changes documents. {_TRY_SHAPE}")
        return errors
    if not isinstance(checks, list) or not 1 <= len(checks) <= _MAX_TRY_CHECKS:
        return [f"try must be a list of 1 to {_MAX_TRY_CHECKS} checks. {_TRY_SHAPE}"]
    errors = []
    for number, check in enumerate(checks, start=1):
        if not isinstance(check, Mapping):
            errors.append(f"try check {number} is not an object. {_TRY_SHAPE}")
            continue
        for key in ("do", "expect"):
            if not _is_tried(check.get(key)):
                errors.append(f"try check {number} needs {key}: one written sentence")
        if check.get("input") not in _TRY_INPUTS:
            errors.append(f"try check {number} needs input: normal or wrong")
    if not any(isinstance(check, Mapping) and check.get("input") == "wrong" for check in checks):
        errors.append("try needs one check with input wrong: wrong, empty or repeated input")
    return errors


def _is_tried(value: object) -> bool:
    """A written sentence that is not one of the blank words of the template."""
    return _is_written(value) and str(value).strip() not in _UNFILLED_ITEMS


def validate_plan(
    plan: Mapping[str, Any],
    *,
    locked_paths: Sequence[str] | None = None,
    allowed_paths: Sequence[str] | None = None,
    strict_scope: bool = False,
    require_spec: bool = False,
    executor_paths: Sequence[str] | None = None,
    diff_lines: Mapping[str, int] | None = None,
    symbols: Sequence[Mapping[str, Any]] | None = None,
    file_lines: Mapping[str, int] | None = None,
    standards_sections: Mapping[str, Sequence[str]] | None = None,
    mapped_files: Sequence[str] | None = None,
    existing_files: Sequence[str] | None = None,
    outside_root: Sequence[str] | None = None,
    open_plans: Sequence[Mapping[str, Any]] | None = None,
    joined_entries: Sequence[str] | None = None,
    code_task: bool = False,
) -> dict[str, Any]:
    """Check a submitted plan: concrete steps, I/O contract, test plan and clean paths.

    When ``require_spec`` is false, free-text steps stay valid. When it is true, steps
    must pass ``validate_steps`` and the work-spec rules in ADR-0007. A plan that
    already carries ``require_spec`` is checked from that field, so a later read cannot
    drop the flag. When ``symbols``, ``file_lines``, or ``standards_sections`` are
    passed, ``where``, ``how``, and standards refs are checked against them (G2).

    ``mapped_files`` limits the symbol check to the files the caller read symbols
    from. ``existing_files`` turns on the refusal of changes to missing files.
    ``outside_root`` lists paths that leave the repository; they are refused.
    ``open_plans`` are ``{task_id, title, files}`` of other unfinished tasks; a file
    they also name is a warning, never a refusal.
    ``joined_entries`` lists file entries that hold several paths; they are refused.
    ``code_task`` refuses a file list that names only change notes or documentation.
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

    raw_parts = plan.get("parts")
    parts: Mapping[str, Any] = raw_parts if isinstance(raw_parts, Mapping) else {}
    for key, label in PLAIN_PARTS:
        if _is_written(parts.get(key)):
            checks_passed += 1
        else:
            errors.append(f"plan part missing: {key} ({label}); give one plain sentence for it")

    try_errors = _try_errors(plan, parts)
    if try_errors:
        errors.extend(try_errors)
    else:
        checks_passed += 1

    risks = plan.get("risks")
    if isinstance(risks, list) and risks and all(_is_written(risk) for risk in risks):
        checks_passed += 1
    else:
        errors.append("risks must name at least one risk; risk_and_undo says how to undo it")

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
    if joined_entries:
        errors.extend(
            f"files_to_touch entry is several paths in one: '{entry}'; pass each path as its "
            "own entry, or list the folder if it is one name"
            for entry in joined_entries
        )
    elif code_task and not no_code_changes and _only_docs(files_to_touch):
        errors.append(
            "files_to_touch lists only change notes or docs; name every code and test file, "
            "or pass --no-code-changes for a documentation plan"
        )
    elif files_to_touch or no_code_changes:
        checks_passed += 1
    else:
        errors.append("files_to_touch must list target paths (or pass --no-code-changes)")

    for name in ("summary", "steps", "inputs", "outputs", "test_plan", "files_to_touch"):
        if any(text.strip() in _UNFILLED_ITEMS for text in _texts(plan.get(name))):
            errors.append(f"{name} still holds a word of the template; write what it stands for")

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

    for other in open_plans or []:
        theirs = [str(path) for path in other.get("files") or []]
        shared = [
            str(path)
            for path in files_to_touch
            if any(_paths_overlap(str(path), taken) for taken in theirs)
        ]
        if shared:
            warnings.append(
                f"{SHARED_FILES} {other['task_id']} ({other['title']}): {', '.join(shared)}"
            )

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
        spec_errors = _spec_errors(
            plan,
            executor_paths=executor_paths,
            diff_lines=diff_lines,
            symbols=symbols,
            file_lines=file_lines,
            standards_sections=standards_sections,
            mapped_files=mapped_files,
            existing_files=existing_files,
            outside_root=outside_root,
        )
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


def _try_lines(parts: Mapping[str, Any]) -> list[str]:
    """The try-it section of a plan, numbered; nothing for a plan written without one."""
    checks = parts.get("try")
    heading = ["", "## How a user will try it"]
    if isinstance(checks, list) and checks:
        for number, check in enumerate(checks, start=1):
            said = check if isinstance(check, Mapping) else {}
            mark = " _(wrong or edge input)_" if said.get("input") == "wrong" else ""
            do, expect = (" ".join(str(said.get(key, "")).split()) for key in ("do", "expect"))
            heading += [f"{number}. Do: {do}{mark}", f"   Expect: {expect}"]
        return heading
    skip = " ".join(str(parts.get("try_skip") or "").split())
    return [*heading, f"No check: {skip}"] if skip else []


def render_plan_markdown(task: Mapping[str, Any], plan: Mapping[str, Any]) -> str:
    """Render a task execution plan, its I/O contract and its test contract as Markdown."""
    val = plan.get("validation") or {}
    raw_parts = plan.get("parts")
    parts: Mapping[str, Any] = raw_parts if isinstance(raw_parts, Mapping) else {}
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
        "## For you",
        str(parts.get("for_you") or "_missing_"),
        "",
        "## What you will notice",
        str(parts.get("notice") or "_missing_"),
        "",
        "## Risk and undo",
        str(parts.get("risk_and_undo") or "_missing_"),
        "",
        "## How we prove it",
        str(parts.get("proof") or "_missing_"),
        *_try_lines(parts),
        "",
        "## What is not included",
        str(parts.get("not_included") or "_missing_"),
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
