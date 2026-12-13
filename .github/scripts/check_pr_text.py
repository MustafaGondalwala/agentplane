"""Refuse PR text and commit messages that name an agent or model, or carry AI attribution.

Run by the ``pr-text`` job in CI on pull requests (ADR-0010). Standard library only.
The text reaches this script through environment variables and a file, never through
a shell line: PR text is written by strangers because the repository is public.

Exit status: 0 when clean, 1 when a problem was found, 2 when the input is missing.
"""

from __future__ import annotations

import os
import re
import sys
from collections.abc import Mapping

__all__ = ["RULES", "check", "main"]

# Our role words: an agent id is ap- followed by one of these, then an optional suffix.
# A plain word such as ap-southeast-1 is not a role, so it passes.
ROLE_WORDS = (
    "master",
    "architect",
    "product",
    "ux",
    "core",
    "qa",
    "ci",
    "docs",
    "e2e",
    "knowledge",
    "context",
    "index",
    "dispatch",
    "security",
    "integrator",
    "outsider",
    "fix",
)
_ROLE = "|".join(ROLE_WORDS)
_MODEL = "opus|sonnet|haiku|fable"
_AI_VENDOR = "claude|anthropic|openai|gpt|gemini|copilot|cursor|codex"

# (kind, pattern). Claude Code and Cursor on their own are product words and pass.
RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("agent id", re.compile(rf"\bap-(?:{_ROLE})(?:-[a-z0-9]+)*\b", re.IGNORECASE)),
    # join makes <role>-<number> ids by default, so every such role is refused.
    (
        "agent id",
        re.compile(r"\b(?:worker|qa|knowledge|research|coding|master)-\d+\b", re.IGNORECASE),
    ),
    ("agent id", re.compile(r"\bagy-[a-z0-9]+(?:-[a-z0-9]+)*\b", re.IGNORECASE)),
    ("agent id", re.compile(r"\bdev-mcp-agent-\d+\b", re.IGNORECASE)),
    # vendor and family, or vendor, version and family: Claude Sonnet, Claude 5.5 Sonnet.
    (
        "model name",
        re.compile(
            rf"\b(?:claude|anthropic)[ -]?(?:\d+(?:[.-]\d+)*[ -]?)?(?:{_MODEL})\b", re.IGNORECASE
        ),
    ),
    ("model name", re.compile(rf"\b(?:{_MODEL})[ -]\d", re.IGNORECASE)),
    ("model name", re.compile(r"\b(?:gpt|gemini)-\d", re.IGNORECASE)),
    (
        "AI co-author trailer",
        re.compile(rf"^\s*co-authored-by:.*\b(?:{_AI_VENDOR})\b", re.IGNORECASE | re.MULTILINE),
    ),
    (
        "Generated-with line",
        # At the start of a line, after an optional symbol such as the robot emoji. A sentence
        # about a tool, mid-line, is not a trailer.
        re.compile(
            r"^\s*(?:\W\s*)?generated (?:with|by)\s+"
            r"\[?(?:claude|anthropic|chatgpt|gpt|copilot|cursor)\b",
            re.IGNORECASE | re.MULTILINE,
        ),
    ),
)

_FIX = (
    "Remove it. PR text and commits name no agent or model and carry no AI attribution (ADR-0010)."
)


def check(texts: Mapping[str, str]) -> list[str]:
    """Return one line per problem: the field, the text found, what it is, and the fix."""
    problems: list[str] = []
    for field, text in texts.items():
        for kind, pattern in RULES:
            for found in pattern.finditer(text):
                shown = " ".join(found.group(0).split())
                problems.append(f"{field}: {kind} '{shown}' is not allowed. {_FIX}")
    return problems


def _read_commits(path: str | None) -> str | None:
    if not path:
        return None
    try:
        with open(path, encoding="utf-8") as handle:
            return handle.read()
    except OSError:
        return None


def main(environ: Mapping[str, str] | None = None) -> int:
    """Check the PR fields from the environment and the commit messages from COMMITS_FILE."""
    env = os.environ if environ is None else environ
    commits = _read_commits(env.get("COMMITS_FILE"))
    if commits is None:
        sys.stderr.write("check_pr_text: COMMITS_FILE is missing or unreadable; cannot check.\n")
        return 2
    problems = check(
        {
            "PR title": env.get("PR_TITLE", ""),
            "PR body": env.get("PR_BODY", ""),
            "branch name": env.get("PR_BRANCH", ""),
            "commit messages": commits,
        }
    )
    for line in problems:
        sys.stdout.write(f"::error::{line}\n")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
