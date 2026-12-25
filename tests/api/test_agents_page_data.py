"""What the Agents page needs beyond what the daemon already sent."""

from __future__ import annotations

from pathlib import Path

from agentplane.api.routes import ApiRouter
from agentplane.cli.project import add_project
from agentplane.domain.protected import BUILT_IN_KINDS, protected_reason
from agentplane.services.clock import iso, utc_now
from agentplane.services.ports import ListenerHealth
from agentplane.storage.db import write_connection
from agentplane.storage.repositories import agents as agents_repo
from agentplane.storage.repositories import settings as settings_repo


class _Listening:
    def state(self, agent_id: str) -> dict[str, object]:
        return {"health": "up", "down_since": None}


def _router(tmp_path: Path) -> ApiRouter:
    cfg = tmp_path / "config.toml"
    state = tmp_path / "demo" / ".agentplane"
    state.mkdir(parents=True)
    now = iso(utc_now())
    with write_connection(state) as conn:
        agents_repo.upsert_agent(
            conn,
            agent_id="dev-1",
            role="coding",
            tier="worker",
            parent_agent=None,
            runtime="claude",
            session_ref=None,
            status="idle",
            owned_paths=[],
            metadata={},
            now=now,
        )
        settings_repo.set_setting(conn, "agents.name_clash.dev-1", now, now=now)
    add_project(tmp_path / "demo", project_id="demo", config_path=cfg)

    def listeners(_state_dir: Path) -> ListenerHealth:
        return _Listening()

    return ApiRouter(config_path=cfg, listeners=listeners)


def test_the_agent_rows_carry_a_recent_name_clash(tmp_path: Path) -> None:
    router = _router(tmp_path)

    body = router.handle("GET", "/v1/projects/demo/controller", auth="session").body

    [row] = body["controller"]["agents"]
    assert row["agent_status"] and row["name_clash_at"]


def test_settings_name_the_built_in_protected_kinds(tmp_path: Path) -> None:
    router = _router(tmp_path)

    body = router.handle("GET", "/v1/projects/demo/settings", auth="session").body

    assert body["protected_built_in"] == list(BUILT_IN_KINDS)


def test_every_built_in_reason_is_one_of_the_named_kinds() -> None:
    paths = [
        "AGENTS.md",
        ".github/workflows/ci.yml",
        ".env",
        "db/schema.sql",
        "main.tf",
        "go.sum",
        ".gitignore",
        "src/auth.py",
    ]

    assert [protected_reason(path) for path in paths] == list(BUILT_IN_KINDS)
