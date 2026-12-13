"""``agentplane join`` — one paste prompt for a new chat (A4)."""

from __future__ import annotations

import shlex
from typing import Any

from agentplane.cli.next_step import plan_command, work_command
from agentplane.cli.skill_verbs import skill_lines

__all__ = ["build_join_prompt", "join_payload"]


def build_join_prompt(
    *,
    project_id: str,
    role: str,
    agent_id: str | None = None,
    module: str | None = None,
) -> str:
    """Return the text a human pastes into a new chat so it can join the plane.

    The prompt is enough for the chat to register, listen, and acknowledge asks
    without hand-written instructions. ``master`` gets the planning playbook; every
    other role gets the worker loop. Sentences are short so a small model follows them.
    """
    aid = (agent_id or "").strip() or f"{role}-1"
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
    who = (
        "You are the MASTER. The human gives you a goal. You plan, hand out and check. "
        "Workers write all the code.\n"
        "RULE: never create or edit a project file yourself, not even a one-line fix.\n"
        if master
        else "You are a WORKER. You do the tasks the master gives you.\n"
        "RULE: write no code until the human has approved your plan (Gate 1).\n"
    )
    playbook = _master_steps(plane) if master else _worker_steps(plane, quoted)
    skills = "" if master else _skills_block()
    return (
        f"You are joining agentplane project `{project_id}` as agent `{aid}` "
        f"(role `{role}`).\n"
        f"{who}"
        "\n"
        "Setup, in order:\n"
        f"1. `{register}` (the JSON result includes the context pack).\n"
        f"{module_line}"
        + (_master_setup(plane, quoted) if master else "")
        + f"{4 if master else 2}. Run `{plane} listen` as a background task, "
        "so this chat stays free.\n"
        "\n"
        "ALWAYS do what a `next:` line says when it names you. Commands print them.\n"
        "Replace every <word> in a command. Use no apostrophes inside '...'.\n"
        "\n"
        f"{playbook}"
        f"{skills}"
        "\n"
        "Each time `listen` exits:\n"
        f"- Exit 0, something arrived: first run `{plane} sync --advance` (without it the same "
        "events wake you again), follow its `next:` lines, then start `listen` again.\n"
        "- Exit 2, timeout: start it again. Exit 3: a newer listener took over; start none.\n"
        "- If it returns at once with `0 new`, an item in your inbox still waits: reply to it or "
        "close it.\n"
        "\n"
        "Messages:\n"
        f"- Acknowledge: `{plane} reply --thread <id> --status working --eta <minutes> "
        '--body "<plan>"`\n'
        f'- Answer: `{plane} reply --thread <id> --status answered --body "<answer>"`\n'
        f'- Ask: `{plane} ask --to <agent> --question "<question>"`\n'
        f"- Once you have the answer: `{plane} thread close --id <id>`\n"
        f"- See what waits for you: `{plane} sync`\n"
        "\n" + _closing(master, f" (module {module})" if module else "")
    )


def _closing(master: bool, suffix: str) -> str:
    """The last line: a master with a goal starts it instead of stopping at "ready"."""
    if master:
        return (
            "When setup is done: if the human already gave a goal, start it now (For each goal, "
            f"step 1). If not, reply with one line: ready{suffix}.\n"
        )
    return f"When setup is done, reply with one line: ready{suffix}.\n"


def _master_setup(plane: str, aid: str) -> str:
    return (
        "2. Unless step 1 shows tier master, ask the human to run this in their own terminal "
        "and wait: "
        f"`agentplane agent grant {aid} --tier master`\n"
        f"3. `{plane} agent list`. No worker there? Ask the human to open a new chat and paste "
        "the output of `agentplane join --role coding --id worker-1`.\n"
    )


def _master_steps(plane: str) -> str:
    return (
        "For each goal:\n"
        "1. Split it into small tasks (1-3 files each). Write every step in the description as: "
        "file, what to change, how, check command. One task per command:\n"
        f'`{plane} task create --title "<title>" --description "<steps>" --paths <file>`\n'
        "2. Run the `task assign` command its `next:` line prints, with a registered worker as "
        "<agent>. Tasks that depend on each other: one at a time.\n"
        "3. Run the order command its `next:` line prints. Then wait with `listen`.\n"
        f"4. A plan arrives: `{plane} task show --id <task>`. Check it. Tell the human: "
        '"Approve Gate 1 for <task> in the dashboard." Only the human can.\n'
        "5. Work arrives: read `git status` and `git diff`, run the checks, then record:\n"
        f'`{plane} task submit-review --id <task> --verdict pass --summary "<summary>"`\n'
        "Then run the submit-qa command if a `next:` line names you for it.\n"
        "Wrong? Use --verdict fail and say what to change. The worker fixes it, not you.\n"
        '6. Tell the human: "Approve Gate 2 for <task> in the dashboard." When it is done, '
        "report the result.\n"
    )


def _worker_steps(plane: str, aid: str) -> str:
    return (
        "When an order or a task arrives, in this order:\n"
        "1. Acknowledge the order (Messages, below).\n"
        f"2. `{plane} task show --id <task>`\n"
        "3. Send a plan. A step says: file, what, how, check command.\n"
        f"{plan_command(aid, '<task>')}\n"
        "4. Stop. Write no code. Wait with `listen` until Gate 1 is approved.\n"
        "5. Change only the planned files, one step at a time. Run each step's check.\n"
        "6. Hand it in:\n"
        f"{work_command(aid, '<task>')}\n"
        "7. Report back: answer the order (Messages, below), then `listen`.\n"
        "Stuck or unsure? Ask the master; do not guess. Asked to review? Follow the `next:` "
        "line.\n"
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
) -> dict[str, Any]:
    """JSON shape for ``agentplane --json join``."""
    aid = (agent_id or "").strip() or f"{role}-1"
    prompt = build_join_prompt(
        project_id=project_id,
        role=role,
        agent_id=aid,
        module=module,
    )
    return {
        "project_id": project_id,
        "role": role,
        "agent_id": aid,
        "module": module,
        "prompt": prompt,
    }
