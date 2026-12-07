"""Repository queries used by controller policy checks."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from agentplane.services import bus
from agentplane.storage.db import write_connection
from agentplane.storage.repositories import controller as repo
from agentplane.storage.repositories import workflow as wf_repo

NOW = datetime(2026, 12, 6, 10, 0, tzinfo=UTC).isoformat()


def test_changed_files_and_passed_qa_queries(tmp_path: Path) -> None:
    with write_connection(tmp_path) as conn:
        bus.publish(
            conn,
            channel="review",
            from_agent="ap-core",
            to_agent="ap-qa",
            kind="task.ready_for_review",
            summary="ready",
            now=NOW,
            payload={"changed_files": ["src/a.py"]},
        )
        bus.publish(
            conn,
            channel="review",
            from_agent="ap-core",
            to_agent="ap-qa",
            kind="task.ready_for_review",
            summary="ready again",
            now=NOW,
            payload={"changed_files": "not-a-list"},
        )
        bus.publish(
            conn,
            channel="review",
            from_agent="ap-core",
            to_agent="ap-qa",
            kind="task.ready_for_review",
            summary="latest",
            now=NOW,
            payload={"changed_files": ["src/b.py"]},
        )
        wf_repo.insert_review(
            conn,
            review_id="rev_1",
            task_id="task_1",
            reviewer="ap-qa",
            kind="qa_test",
            verdict="pass",
            summary="ok",
            findings_json="[]",
            test_results_json="[]",
            now=NOW,
        )
        assert repo.changed_files_by_agent(conn) == {"ap-core": ["src/b.py"]}
        assert repo.passed_qa_task_ids(conn) == {"task_1"}
