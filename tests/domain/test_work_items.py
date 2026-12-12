"""Ready rule for work items derived from structured plan steps."""

from __future__ import annotations

import pytest

from agentplane.domain.work_items import items_from_steps, statuses_after


def _step(
    file: str,
    *,
    action: str = "modify",
    depends_on: list[int] | None = None,
) -> dict[str, object]:
    return {
        "file": file,
        "action": action,
        "where": "new module",
        "what": "Add the step.",
        "how": "src/agentplane/domain/workflow.py:11-26",
        "check": "uv run pytest tests/domain/test_work_items.py -q",
        "standards": [],
        "depends_on": depends_on or [],
    }


def _four_steps() -> list[dict[str, object]]:
    return [
        _step("src/alpha/a.py"),
        _step("src/alpha/b.py", depends_on=[1]),
        _step("src/beta/c.py"),
        _step("tests/beta/test_c.py", action="test", depends_on=[3]),
    ]


def _module_of(path: str) -> str | None:
    if "/alpha/" in path:
        return "alpha"
    if "/beta/" in path:
        return "beta"
    return None


def test_four_steps_span_two_modules_and_only_roots_are_ready() -> None:
    items = items_from_steps(_four_steps(), module_of=_module_of)
    assert len(items) == 4
    assert {item.module for item in items} == {"alpha", "beta"}
    ready = [item.step_index for item in items if item.status == "ready"]
    assert ready == [1, 3]
    assert items[1].acceptance.startswith("uv run pytest")


def test_finishing_a_dependency_readies_only_its_dependent() -> None:
    items = items_from_steps(_four_steps(), module_of=_module_of)
    updated = statuses_after(items, done={1})
    ready = [item.step_index for item in updated if item.status == "ready"]
    assert ready == [2, 3]
    assert updated[0].status == "done"
    assert updated[3].status == "blocked"


def test_module_stays_unset_without_a_resolver() -> None:
    items = items_from_steps(_four_steps())
    assert all(item.module is None for item in items)


def test_a_forward_dependency_is_refused() -> None:
    with pytest.raises(ValueError, match="earlier"):
        items_from_steps([_step("src/alpha/a.py", depends_on=[1])])
