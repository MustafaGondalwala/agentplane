"""What the Lessons page reads."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

from agentplane.services.lesson_page import lesson_page
from agentplane.services.lesson_queue import LessonQueue
from agentplane.storage.db import write_connection
from agentplane.storage.repositories import settings
from tests.services.test_lesson_queue import NOW, WHY, _project, _propose

LATER = datetime.fromisoformat(NOW) + timedelta(hours=1)


def test_it_lists_what_waits_what_was_done_and_what_is_kept(tmp_path: Path) -> None:
    repo, store = _project(tmp_path)
    kept = _propose(store)
    rules = _propose(store, title="WHEN you edit rules DO ask", evidence=[{"path": "AGENTS.md"}])
    queue = LessonQueue(store, repo)
    queue.keep(kept, by="boss", rule="useful", reason=WHY)

    page = lesson_page(store.state_dir, repo, store, now=datetime.now(LATER.tzinfo))

    assert page["master"] == "on"
    assert [(row["id"], row["yours"]) for row in page["waiting"]] == [(rules, True)]
    [done] = page["done"]
    assert (done["action"], done["rule"], done["reason"], done["undone"]) == (
        "keep",
        "useful",
        WHY,
        False,
    )
    assert done["title"] == "WHEN a is called DO expect one"
    assert [row["title"] for row in page["kept"]] == ["WHEN a is called DO expect one"]
    assert "outdated" in page["drop_rules"]


def test_a_file_on_the_projects_list_is_marked_as_yours(tmp_path: Path) -> None:
    repo, store = _project(tmp_path)
    lesson = _propose(store)

    def yours() -> list[tuple[str, bool]]:
        page = lesson_page(store.state_dir, repo, store, now=LATER)
        return [(row["id"], row["yours"]) for row in page["waiting"]]

    assert yours() == [(lesson, False)]
    with write_connection(store.state_dir) as conn:
        settings.set_setting(conn, "protected.paths", "app.py", now=NOW)
    assert yours() == [(lesson, True)]


def test_old_actions_leave_the_done_list_and_an_undone_one_says_so(tmp_path: Path) -> None:
    repo, store = _project(tmp_path)
    queue = LessonQueue(store, repo)
    action = queue.drop(_propose(store), by="boss", rule="no-use", reason=WHY)
    queue.undo(str(action["id"]), by="boss", reason=WHY)
    now = datetime.now(LATER.tzinfo)

    assert [
        row["undone"] for row in lesson_page(store.state_dir, repo, store, now=now)["done"]
    ] == [True]
    later = now + timedelta(days=8)
    assert lesson_page(store.state_dir, repo, store, now=later)["done"] == []


def test_a_project_without_a_database_reads_as_off(tmp_path: Path) -> None:
    repo, store = _project(tmp_path)
    (store.state_dir / "plane.db").unlink()

    assert lesson_page(store.state_dir, repo, store, now=LATER)["master"] == "off"
