"""Context packs carry only active knowledge.

Roadmap exit criterion "packs include only active entries". One entry of each
status is stored, then packs are read through the CLI and MCP.
"""

from __future__ import annotations

import json
from typing import Any

from agentplane.cli.project import knowledge_store
from tests.task_text import FOR_YOU

from .harness import Plane

AGENT = "ap-lead"
ACTIVE = "Keep-me active rule"
MASTER = "ap-master"
WITHDRAWN = ("Old superseded rule", "Doubted needs-review rule", "Unchecked proposed rule")
MODULES = """\
[modules.app]
title = "App"
role = "coding"
lead = "ap-lead"
summary = "The application"
paths = ["src/**"]
scopes = ["app"]
"""


def _entry(entry_id: str, title: str, **extra: Any) -> dict[str, Any]:
    return {
        "id": entry_id,
        "kind": "gotcha",
        "scopes": ["app"],
        "title": title,
        "summary": f"{title}: detail.",
        "evidence": [{"path": "src/a.py", "line_hash": "ab" * 32}],
        "author": AGENT,
        "status": "active",
        "verified_at": "2026-12-12T00:00:00+00:00",
        **extra,
    }


def _seed(plane: Plane) -> str:
    """One active, one superseded, one needs_review and one proposed entry."""
    project = plane.add_repo("app")
    repo = plane.repos[project]
    (repo / ".agentplane").mkdir()
    (repo / ".agentplane" / "modules.toml").write_text(MODULES, encoding="utf-8")
    plane.register(project, AGENT)
    store = knowledge_store(repo, repo / ".agentplane", clock=plane.clock)
    store.append_entry(_entry("know-old", WITHDRAWN[0]))
    store.supersede(
        _entry("know-active", ACTIVE, supersedes="know-old"), by=AGENT, reason="replaced"
    )
    store.append_entry(_entry("know-doubt", WITHDRAWN[1]))
    store.append_entry(_entry("know-new", WITHDRAWN[2], status="proposed"))

    plane.register(project, MASTER, tier="master")
    task = {"title": "t", "for_you": FOR_YOU, "description": "d", "created_by": MASTER}
    task_id = plane.api("POST", project, "tasks", task)["task"]["task_id"]
    assignment = {"assignee": AGENT, "assigned_by": MASTER}
    plane.api("POST", project, f"tasks/{task_id}/actions/assign", assignment)
    _doubt(plane, project, "know-doubt")
    return project


def _doubt(plane: Plane, project: str, entry_id: str) -> None:
    """Report an entry as wrong the way an agent does, with a closing report."""
    repo = plane.repos[project]
    store = knowledge_store(repo, repo / ".agentplane", clock=plane.clock)
    store.accept_report(
        None,
        actor=AGENT,
        source="task",
        ref_id="task-x",
        report={
            "candidates": [],
            "none_reason": "nothing new",
            "used": [{"id": entry_id, "verdict": "wrong"}],
        },
        parent_agent=None,
        now=plane.clock().isoformat(),
    )


def _packs(plane: Plane, project: str) -> list[str]:
    """The same module pack from the CLI and from MCP, plus the role pack."""
    repo = plane.repos[project]
    texts = []
    for selector in (("--module", "app"), ("--role", "coding")):
        rc, out = plane.cli("--as", AGENT, "context", *selector, cwd=repo)
        assert rc == 0, out
        texts.append(out["result"]["text"])
    status, rpc = plane.mcp(project, AGENT, "plane_context", module="app")
    assert status == 200, rpc
    texts.append(json.loads(rpc["result"]["content"][0]["text"])["result"]["text"])
    return texts


def _lessons(plane: Plane, project: str) -> str:
    """What ``context --section knowledge`` prints for the module."""
    argv = ("--as", AGENT, "context", "--module", "app", "--section", "knowledge")
    rc, out = plane.cli(*argv, cwd=plane.repos[project])
    assert rc == 0, out
    return str(out["result"]["text"])


def test_no_pack_carries_a_lesson_title(plane: Plane) -> None:
    project = _seed(plane)
    repo = plane.repos[project]
    store = knowledge_store(repo, repo / ".agentplane", clock=plane.clock)
    assert [row["record_id"] for row in store.active()] == ["know-active"]

    for text in _packs(plane, project):
        assert "## module" in text
        for title in (ACTIVE, *WITHDRAWN):
            assert title not in text


def test_the_section_prints_the_active_entry_until_it_is_doubted(plane: Plane) -> None:
    project = _seed(plane)
    before = _lessons(plane, project)
    assert ACTIVE in before
    for title in WITHDRAWN:
        assert title not in before

    _doubt(plane, project, "know-active")

    assert ACTIVE not in _lessons(plane, project)
