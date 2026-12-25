"""Desktop notifications for a new approval or question (task_068c384d20)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from agentplane.services.notify import DesktopNotify, clean_text, desktop_allowed
from agentplane.services.talk import Talk
from agentplane.storage.db import write_connection
from agentplane.storage.repositories import agents as agents_repo

START = datetime(2026, 12, 6, 10, 0, tzinfo=UTC)


class _NullKnowledge:
    def note_changed(self, conn: object, **kwargs: object) -> None:
        return None

    def propose(self, conn: object, **kwargs: object) -> None:
        return None

    def accept_report(self, conn: object, **kwargs: object) -> None:
        return None


def _project(tmp_path: Path) -> Path:
    state = tmp_path / "state"
    state.mkdir()
    with write_connection(state) as conn:
        for aid, tier in (("master", "master"), ("dev", "lead")):
            agents_repo.upsert_agent(
                conn,
                agent_id=aid,
                role="coding",
                tier=tier,
                parent_agent=None,
                runtime="cli",
                session_ref=None,
                status="idle",
                owned_paths=[],
                metadata={},
                now=START.isoformat(),
            )
    return state


def test_clean_text_strips_control_characters_and_cuts_length() -> None:
    assert clean_text('Say "hi"\nand more') == 'Say "hi" and more'
    assert clean_text("x" * 200).endswith("…")
    assert len(clean_text("x" * 200)) == 120


def test_what_waited_at_start_is_not_announced_and_a_new_item_is(tmp_path: Path) -> None:
    state = _project(tmp_path)
    talk = Talk(state, knowledge=_NullKnowledge(), clock=lambda: START)
    talk.ask("dev", "human", "Need a decision?")
    sent: list[tuple[str, str]] = []
    notify = DesktopNotify(notify=lambda title, body: sent.append((title, body)))

    assert notify.tick([("demo", state)]) == []
    assert sent == []

    talk.ask("dev", "human", "And this one?")
    announced = notify.tick([("demo", state)])

    assert len(announced) == 1
    assert sent[0][0] == "agentplane"
    assert "Question for you" in sent[0][1]


def test_notify_desktop_off_sends_nothing(tmp_path: Path) -> None:
    state = _project(tmp_path)
    with write_connection(state) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO settings (key, value, updated_at) VALUES (?, ?, ?)",
            ("notify.desktop", "off", START.isoformat()),
        )
    sent: list[tuple[str, str]] = []
    notify = DesktopNotify(notify=lambda title, body: sent.append((title, body)))
    notify.tick([("demo", state)])
    Talk(state, knowledge=_NullKnowledge(), clock=lambda: START).ask("dev", "human", "Hello?")
    notify.tick([("demo", state)])
    assert sent == []


def test_desktop_allowed_only_for_the_user_own_macos_daemon(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    config = home / ".config" / "agentplane" / "config.toml"
    assert desktop_allowed(
        config_path=None,
        default_config=config,
        home=home,
        real_home=home,
        system="Darwin",
    )
    assert not desktop_allowed(
        config_path=tmp_path / "other.toml",
        default_config=config,
        home=home,
        real_home=home,
        system="Darwin",
    )
    assert not desktop_allowed(
        config_path=None,
        default_config=config,
        home=tmp_path / "scratch",
        real_home=home,
        system="Darwin",
    )
    assert not desktop_allowed(
        config_path=None,
        default_config=config,
        home=home,
        real_home=home,
        system="Linux",
    )
