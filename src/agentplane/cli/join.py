"""``agentplane join`` — one paste prompt for a new chat (A4)."""

from __future__ import annotations

import re
import shlex
from collections.abc import Iterable
from importlib import resources
from pathlib import Path
from typing import Any

from agentplane.cli.listen import FileListenerHealth
from agentplane.cli.next_step import plan_command, work_command
from agentplane.cli.skill_verbs import skill_lines
from agentplane.domain.agents import validate_agent_id
from agentplane.storage.db import database_file, read_connection
from agentplane.storage.repositories import agents as agents_repo

__all__ = ["build_join_prompt", "join_payload", "suggested_agent_id"]

_ROLE_FILES: frozenset[str] = frozenset({"master", "worker", "qa", "research"})
_NO_SKILLS: frozenset[str] = frozenset({"master", "qa", "research"})


def suggested_agent_id(role: str, registered: Iterable[str]) -> str:
    """The lowest ``<role>-N`` (N from 1) that no registered agent uses.

    A name that is registered is taken even when its chat stopped: its listener is
    gone, but reusing the name would still take over its messages.
    """
    pattern = re.compile(rf"{re.escape(role)}-([1-9][0-9]*)")
    taken = {int(m.group(1)) for aid in registered if (m := pattern.fullmatch(aid))}
    number = 1
    while number in taken:
        number += 1
    return f"{role}-{number}"


def _taken_warning(agent_id: str, listening: bool) -> str:
    """Text for a person who gave a name that is already registered. It never refuses."""
    if listening:
        return (
            f"{agent_id} is already used by a listening chat. Two chats on one name: the first "
            "one stops getting its messages. Pick another id, or go on to take over the name."
        )
    return f"{agent_id} is already registered. Going on takes over its name."


def build_join_prompt(
    *,
    project_id: str,
    role: str,
    agent_id: str | None = None,
    module: str | None = None,
    allow_existing: bool = False,
) -> str:
    """Return the text a human pastes into a new chat so it can join the plane.

    The prompt is enough for the chat to register, listen, and acknowledge asks
    without hand-written instructions. A common head is followed by the text of the
    role in ``agentplane/roles``; an unknown role gets the worker text. Sentences are
    short so a small model follows them.
    """
    given = agent_id or f"{role}-1"
    aid = given if allow_existing else validate_agent_id(given)
    quoted = shlex.quote(aid)
    plane = f"agentplane --as {quoted}"
    register = f"{plane} agent register --id {quoted} --role {shlex.quote(role)}"
    if module:
        register = f"{register} --module {shlex.quote(module)}"
    module_line = (
        f"- Module for this chat: `{module}` (register returns the context pack for that module).\n"
        if module
        else ""
    )
    master = role == "master"
    skills = "" if role in _NO_SKILLS else _skills_block()
    return (
        f"You are joining agentplane project `{project_id}` as agent `{aid}` "
        f"(role `{role}`).\n"
        "\n"
        "Setup, in order:\n"
        f"1. `{register}` (the JSON result includes the context pack).\n"
        f"{module_line}"
        + (_master_setup(plane, quoted) if master else "")
        + f"{4 if master else 2}. Run `{plane} listen` as a background task, "
        "so this chat stays free. Foreground only? Add `--timeout` under its time limit.\n"
        "\n"
        "ALWAYS do what a `next:` line says when it names you.\n"
        "Replace every <word> in a command. Use no apostrophes inside '...'.\n"
        "Talk to other agents only through agentplane. Ask and never guess. A command that "
        "fails twice: stop and tell the human.\n"
        "\n"
        f"{_role_text(role, plane, quoted, aid)}"
        f"{skills}"
        "\n"
        "Each time `listen` exits:\n"
        f"- Exit 0, something arrived: first run `{plane} sync --advance` (or the same "
        "events wake you again), follow its `next:` lines, then start `listen` again.\n"
        "- Exit 2, timeout: start it again. Exit 3: a newer listener took over; start none.\n"
        "- Back at once with `0 new`: an inbox item still waits; reply or close it. It stays? "
        "Ask the master how; do not loop.\n"
        "\n"
        "Messages:\n"
        f"- Acknowledge: `{plane} reply --thread <id> --status working --eta <minutes> "
        '--body "<plan>"`\n'
        f'- Answer: `{plane} reply --thread <id> --status answered --body "<answer>"`\n'
        f'- Ask: `{plane} ask --to <agent> --question "<question>"`\n'
        f"- Once you have the answer: `{plane} thread close --id <id>`\n"
        f"- See what waits for you: `{plane} sync`\n"
        "\n"
        "Lessons: something that would have saved you time goes to the master as one line: "
        "WHEN <what you meet> DO <what> BECAUSE <why>; PROOF <file:line or output>. "
        "None is fine. Earlier lessons: the context pack, or context --section knowledge.\n"
        + _sign_off(plane, skills)
        + "\n"
        + _closing(master, f" (module {module})" if module else "")
    )


def _role_text(role: str, plane: str, aid: str, agent: str) -> str:
    """The text of ``role``; a role with no file of its own is a worker."""
    name = role if role in _ROLE_FILES else "worker"
    text = (resources.files("agentplane.roles") / f"{name}.md").read_text(encoding="utf-8")
    fills = {
        "{plane}": plane,
        "{agent}": aid,
        # An id of only dots would name the worktree folder itself or its parent.
        "{folder}": re.sub(r"[^A-Za-z0-9._-]+|^\.+$", "-", agent),
        "{submit_plan}": plan_command(aid, "<task>"),
        "{submit_work}": work_command(aid, "<task>"),
    }
    for mark, value in fills.items():
        text = text.replace(mark, value)
    return text


def _sign_off(plane: str, skills: str) -> str:
    """Ask for a handover before the chat ends. A worker has the skill that says how."""
    if skills:
        return "Before you sign off: skill hand-over-knowledge.\n"
    return (
        "Before you sign off or stop, hand over so the next chat can continue: "
        f"{plane} checkpoint --module general --done '<what is done>' --next '<what is open>'\n"
    )


def _closing(master: bool, suffix: str) -> str:
    """The last line: a master with a goal starts it instead of stopping at "ready"."""
    if master:
        return (
            "When setup is done: if the human already gave a goal, start it now (For each goal, "
            f"step 1). If not, reply with one line: ready{suffix}.\n"
        )
    return (
        "When setup is done, tell the master you are ready (Ask, --to master), "
        f"then reply with one line: ready{suffix}.\n"
    )


def _master_setup(plane: str, aid: str) -> str:
    return (
        "2. Unless step 1 shows tier master, ask the human to run this in their own terminal "
        "and wait: "
        f"`agentplane agent grant {aid} --tier master` (or click Allow on the dashboard Home)\n"
        f"3. `{plane} agent list`. No worker there? Ask the human to open a new chat and paste "
        "the output of `agentplane join --role coding`, which picks a free name.\n"
    )


def _skills_block() -> str:
    """Workers only: the team skills, one line each, taken from the skill headers."""
    lines = "".join(f"- {name}: {when}\n" for name, when in skill_lines())
    return (
        "\nTeam skills: short guides for common jobs. Before you do one of these, run "
        "agentplane skill show NAME, using the skill name below.\n" + lines
    )


def join_payload(
    *,
    project_id: str,
    role: str,
    agent_id: str | None = None,
    module: str | None = None,
    state_dir: Path | None = None,
) -> dict[str, Any]:
    """JSON shape for ``agentplane --json join``.

    Without an id the suggestion is the lowest free ``<role>-N``. With an id that is
    already registered, the chat is still accepted and ``warning`` says so; nothing is
    refused.
    """
    explicit = agent_id is not None and agent_id != ""
    registered: list[str] = []
    if state_dir is not None and database_file(state_dir).exists():
        with read_connection(state_dir) as conn:
            registered = [str(row["agent_id"]) for row in agents_repo.list_agents(conn)]
    raw_id = agent_id if explicit and agent_id is not None else suggested_agent_id(role, registered)
    taken = raw_id in registered
    warning: str | None = None
    if explicit and taken and state_dir is not None:
        listening = FileListenerHealth(state_dir).state(raw_id).get("health") == "up"
        warning = _taken_warning(raw_id, listening)
    aid = raw_id if taken else validate_agent_id(raw_id)
    prompt = build_join_prompt(
        project_id=project_id,
        role=role,
        agent_id=aid,
        module=module,
        allow_existing=taken,
    )
    return {
        "project_id": project_id,
        "role": role,
        "agent_id": aid,
        "module": module,
        "prompt": prompt,
        "warning": warning,
    }
