"""Enforces the flaky-test quarantine rule (docs/testing.md section 12).

Every ``@pytest.mark.quarantine(issue="#<number>", until="YYYY-MM-DD")`` in ``tests/``
must name a GitHub issue and an expiry date at most 14 days ahead, not yet expired.
"""

from __future__ import annotations

import ast
import re
from datetime import date, timedelta
from pathlib import Path

import pytest

TESTS_DIR = Path(__file__).resolve().parent
FIXTURES_DIR = TESTS_DIR / "fixtures"
_ISSUE_RE = re.compile(r"^#[1-9]\d*$")
_MAX_QUARANTINE_DAYS = 14


def _is_quarantine_attr(node: ast.AST) -> bool:
    """True when ``node`` is ``pytest.mark.quarantine`` or ``mark.quarantine``."""
    return (
        isinstance(node, ast.Attribute)
        and node.attr == "quarantine"
        and isinstance(node.value, ast.Attribute)
        and node.value.attr == "mark"
    )


def _validate_quarantine_node(node: ast.AST, *, today: date, location: str) -> list[str]:
    """Return error messages for one ``pytest.mark.quarantine`` usage."""
    if not isinstance(node, ast.Call):
        return [f"{location}: quarantine marker must be called with issue= and until="]

    issue_node: ast.AST | None = node.args[0] if len(node.args) >= 1 else None
    until_node: ast.AST | None = node.args[1] if len(node.args) >= 2 else None
    for kw in node.keywords:
        if kw.arg == "issue":
            issue_node = kw.value
        elif kw.arg == "until":
            until_node = kw.value

    errors: list[str] = []
    if not (isinstance(issue_node, ast.Constant) and isinstance(issue_node.value, str)):
        errors.append(f"{location}: quarantine requires string issue='#<number>'")
    elif not _ISSUE_RE.match(issue_node.value):
        errors.append(f"{location}: quarantine issue {issue_node.value!r} must match '#<number>'")

    if not (isinstance(until_node, ast.Constant) and isinstance(until_node.value, str)):
        errors.append(f"{location}: quarantine requires string until='YYYY-MM-DD'")
    else:
        try:
            expiry = date.fromisoformat(until_node.value)
        except ValueError:
            errors.append(f"{location}: quarantine until {until_node.value!r} must be YYYY-MM-DD")
        else:
            if expiry < today:
                errors.append(
                    f"{location}: quarantine expired on {expiry.isoformat()} "
                    "(fix or delete the test)"
                )
            elif expiry > today + timedelta(days=_MAX_QUARANTINE_DAYS):
                errors.append(
                    f"{location}: quarantine until {expiry.isoformat()} exceeds "
                    f"{_MAX_QUARANTINE_DAYS} days"
                )
    return errors


def find_quarantine_violations(source: str, *, filename: str, today: date) -> list[str]:
    """Scan Python ``source`` for invalid ``pytest.mark.quarantine`` usages."""
    tree = ast.parse(source, filename=filename)
    errors: list[str] = []
    for node in ast.walk(tree):
        target: ast.AST | None = None
        if isinstance(node, ast.Call) and _is_quarantine_attr(node.func):
            target = node
        elif _is_quarantine_attr(node):
            # Catch bare ``@pytest.mark.quarantine`` without parentheses.
            parent_call = any(
                isinstance(other, ast.Call) and other.func is node for other in ast.walk(tree)
            )
            if not parent_call:
                target = node
        if target is not None:
            line = getattr(target, "lineno", 0)
            errors.extend(
                _validate_quarantine_node(target, today=today, location=f"{filename}:{line}")
            )
    return errors


def test_quarantine_markers_in_tests_are_valid_and_unexpired() -> None:
    today = date.today()
    violations: list[str] = []
    for path in sorted(TESTS_DIR.rglob("*.py")):
        if path.is_relative_to(FIXTURES_DIR) or path == Path(__file__).resolve():
            continue
        violations.extend(
            find_quarantine_violations(
                path.read_text(encoding="utf-8"),
                filename=str(path.relative_to(TESTS_DIR.parent)),
                today=today,
            )
        )
    assert not violations, "\n".join(violations)


def test_quarantine_validator_accepts_valid_and_rejects_invalid_entries() -> None:
    today = date(2026, 12, 13)
    valid = (
        "import pytest\n"
        '@pytest.mark.quarantine(issue="#123", until="2026-12-27")\n'
        "def test_ok(): pass\n"
    )
    assert find_quarantine_violations(valid, filename="sample.py", today=today) == []

    bare = "import pytest\n@pytest.mark.quarantine\ndef test_bad(): pass\n"
    assert find_quarantine_violations(bare, filename="sample.py", today=today)

    bad_issue = (
        "import pytest\n"
        '@pytest.mark.quarantine(issue="123", until="2026-12-20")\n'
        "def test_bad(): pass\n"
    )
    assert find_quarantine_violations(bad_issue, filename="sample.py", today=today)

    expired = (
        "import pytest\n"
        '@pytest.mark.quarantine(issue="#123", until="2026-12-12")\n'
        "def test_bad(): pass\n"
    )
    assert find_quarantine_violations(expired, filename="sample.py", today=today)

    too_long = (
        "import pytest\n"
        '@pytest.mark.quarantine(issue="#123", until="2026-12-28")\n'
        "def test_bad(): pass\n"
    )
    assert find_quarantine_violations(too_long, filename="sample.py", today=today)


def test_quarantine_marker_is_registered_in_pytest_config(pytestconfig: pytest.Config) -> None:
    markers = pytestconfig.getini("markers")
    assert any(line.startswith("quarantine") for line in markers)
