"""``init`` and ``uninstall`` never print a value the user put in a client file."""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pytest

from agentplane.cli.main import main
from agentplane.runtimes.client_config import PlannedFile, render_diff

SECRETS = ("tok-header", "tok-env", "tok-url", "tok-args", "tok-settings", "tok-notes", "tok-old")
MCP = {
    "mcpServers": {
        "other": {
            "type": "http",
            "url": "https://user:tok-url@example.invalid/mcp?key=tok-url",
            "headers": {"Authorization": "Bearer tok-header"},
            "env": {"API_KEY": "tok-env"},
            "args": ["--token", "tok-args"],
        },
        "agentplane": {"type": "http", "headers": {"Authorization": "Bearer tok-old"}},
    }
}


@pytest.fixture(autouse=True)
def _no_daemon(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "agentplane.cli.main.start_detached",
        lambda **_kwargs: {"ok": True, "already": False, "pid": None, "detail": "", "next": None},
    )
    monkeypatch.setattr("agentplane.cli.main.port_blocked", lambda _port, _config: None)
    monkeypatch.setattr(
        "agentplane.cli.main.install_autostart", lambda **_k: {"ok": True, "skipped": True}
    )


def _project(tmp_path: Path) -> Path:
    repo = tmp_path / "app"
    (repo / ".claude").mkdir(parents=True)
    (repo / ".mcp.json").write_text(json.dumps(MCP), encoding="utf-8")
    settings = {"env": {"KEY": "tok-settings", "PIN": 1234567}}
    (repo / ".claude" / "settings.json").write_text(json.dumps(settings), encoding="utf-8")
    (repo / "AGENTS.md").write_text("# Notes\n\nkey: tok-notes\n", encoding="utf-8")
    return repo


@pytest.mark.parametrize("yes", [True, False], ids=["yes", "no terminal"])
def test_init_and_uninstall_print_no_secret(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    yes: bool,
) -> None:
    monkeypatch.setattr(sys, "stdin", io.StringIO())
    repo = _project(tmp_path)
    original = (repo / ".mcp.json").read_text(encoding="utf-8")
    config = ["--config", str(tmp_path / "c.toml")]
    flags = ["--yes"] if yes else []

    # With no terminal and no --yes nothing is set up, and still nothing secret is printed.
    expected = 0 if yes else 1
    assert main([*config, "init", *flags, "--id", "app", str(repo)], env={}, cwd=repo) == expected
    init = capsys.readouterr()

    shown = init.out + init.err
    assert not [secret for secret in (*SECRETS, "1234567") if secret in shown]
    assert '"Authorization": "***"' in init.err  # the old static header being removed
    if not yes:
        assert (repo / ".mcp.json").read_text(encoding="utf-8") == original
        return
    assert "agentplane mcp-headers" in init.err and "/mcp/app" in init.err
    written = json.loads((repo / ".mcp.json").read_text(encoding="utf-8"))
    assert written["mcpServers"]["other"] == MCP["mcpServers"]["other"]
    assert "tok-settings" in (repo / ".claude" / "settings.json").read_text(encoding="utf-8")
    assert "tok-notes" in (repo / "AGENTS.md").read_text(encoding="utf-8")
    (backup,) = (repo / ".agentplane" / "backups").glob("*/.mcp.json")
    assert backup.read_text(encoding="utf-8") == original

    assert main([*config, "uninstall"], env={}, cwd=repo) == 0
    gone = capsys.readouterr()
    assert not [secret for secret in SECRETS if secret in gone.out + gone.err]


@pytest.mark.parametrize(
    ("kind", "before"),
    [
        ("mcp", "not json tok-env"),
        ("agents", "<!-- agentplane:start -->\ntok-env\n<!-- agentplane:end -->\n"),
    ],
)
def test_content_that_cannot_be_masked_is_not_printed(kind: str, before: str) -> None:
    after = "{}" if kind == "mcp" else "<!-- agentplane:start -->\nnew\n<!-- agentplane:end -->\n"
    planned = PlannedFile(relative="f", before=before, after=after, kind=kind, created=False)
    text = render_diff([planned])
    assert "tok-env" not in text
    assert "not shown" in text


@pytest.mark.parametrize(
    "notes",
    [
        "agentplane writes <!-- agentplane:start --> markers.\n\nprod token: tok-notes\n",
        "<!-- agentplane:start -->\ntok-notes\n",
        "<!-- agentplane:end -->\ntok-notes\n<!-- agentplane:start -->\n",
    ],
    ids=["in a sentence", "own line", "end before start"],
)
def test_a_lone_marker_does_not_print_the_users_text(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], notes: str
) -> None:
    repo = _project(tmp_path)
    (repo / "AGENTS.md").write_text(notes, encoding="utf-8")
    config = ["--config", str(tmp_path / "c.toml")]

    assert main([*config, "init", "--yes", "--id", "app", str(repo)], env={}, cwd=repo) == 0

    shown = capsys.readouterr()
    assert "tok-notes" not in shown.out + shown.err
    # Only a marker inside a sentence is user text; a lone marker line leaves the file alone.
    assert ("+## agentplane" in shown.err) is notes.startswith("agentplane writes")
