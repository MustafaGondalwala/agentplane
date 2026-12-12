"""``agentplane join`` — one paste prompt for a new chat (A4)."""

from __future__ import annotations

from typing import Any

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
    without hand-written instructions. Register and session-start already attach
    the context pack; this string tells the chat to expect that.
    """
    aid = (agent_id or "").strip() or f"{role}-1"
    plane = f"agentplane --as {aid}"
    register = f"{plane} agent register --id {aid} --role {role}"
    if module:
        register = f"{register} --module {module}"
    module_line = (
        f"- Module for this chat: `{module}` (register returns the context pack for that module).\n"
        if module
        else ""
    )
    return (
        f"You are joining agentplane project `{project_id}` as agent `{aid}` "
        f"(role `{role}`).\n"
        "\n"
        "Do this first, in order:\n"
        f"1. `{register}` "
        "(the JSON result includes the context pack).\n"
        f"{module_line}"
        f"2. Run `{plane} listen` as a background task, so this chat stays free.\n"
        "\n"
        "Each time `listen` exits:\n"
        f"- Exit 0, something arrived: first run `{plane} sync --advance` (without it the same "
        "events wake you again), handle what arrived, then start `listen` again.\n"
        "- Exit 2, timeout: start it again. Exit 3: a newer listener took over; start none.\n"
        "- If it returns at once with `0 new`, an item in your inbox still waits: reply to it or "
        "close it.\n"
        "\n"
        "When an ask or order arrives, acknowledge it at once with an ETA, then answer it "
        "(or answer straight away):\n"
        f'- `{plane} reply --thread <id> --status working --eta <minutes> --body "<plan>"`\n'
        f'- `{plane} reply --thread <id> --status answered --body "<answer>"`\n'
        "\n"
        "When you ask another agent:\n"
        f'- `{plane} ask --to <agent> --question "<question>"`\n'
        f"- Once you have the answer, `{plane} thread close --id <id>` (an answered thread stays "
        "in your inbox until you close it).\n"
        "\n"
        "Prefer `agentplane sync` and the session-start context pack over reading the whole repo "
        "by hand.\n"
        "\n"
        "When you are ready, reply with one line: ready"
        + (f" (module {module})" if module else "")
        + ".\n"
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
