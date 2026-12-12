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
    register = f"agentplane --as {aid} agent register --id {aid} --role {role}"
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
        f"2. Keep `agentplane --as {aid} listen` running (restart after every wake).\n"
        "3. Acknowledge every ask/order/ticket immediately with a status "
        "(`working` needs an ETA) or the answer.\n"
        "4. Prefer `agentplane sync` and the session-start context pack over "
        "reading the whole repo by hand.\n"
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
