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
_VENDOR_VERSION = "claude|anthropic|chatgpt|gpt|gemini|openai"

# (kind, pattern). Claude Code and Cursor on their own are product words and pass.
RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "agent id",
        re.compile(rf"(?<![A-Za-z0-9])ap-(?:{_ROLE})(?:-[a-z0-9]+)*(?![A-Za-z0-9])", re.IGNORECASE),
    ),
    # join makes <role>-<number> ids by default, so every such role is refused.
    (
        "agent id",
        re.compile(
            r"(?<![A-Za-z0-9])(?:worker|qa|knowledge|research|coding|master)-\d+(?![A-Za-z0-9])",
            re.IGNORECASE,
        ),
    ),
    (
        "agent id",
        re.compile(r"(?<![A-Za-z0-9])agy-[a-z0-9]+(?:-[a-z0-9]+)*(?![A-Za-z0-9])", re.IGNORECASE),
    ),
    ("agent id", re.compile(r"(?<![A-Za-z0-9])dev-mcp-agent-\d+(?![A-Za-z0-9])", re.IGNORECASE)),
    # Vendor and family, or vendor, version and family: Claude Sonnet, Claude 5.5 Sonnet.
    (
        "model name",
        re.compile(
            rf"(?<![A-Za-z0-9])(?:claude|anthropic)[ -]?"
            rf"(?:\d+(?:[.-]\d+)*[ -]?)?(?:{_MODEL})(?![A-Za-z0-9])",
            re.IGNORECASE,
        ),
    ),
    # Family and version, with a space, a hyphen or no separator: Sonnet 5.5, sonnet5.
    ("model name", re.compile(rf"(?<![A-Za-z0-9])(?:{_MODEL})[ _-]?\d", re.IGNORECASE)),
    # Vendor and version, with a space, a hyphen or no separator: Claude 5, GPT 4, gpt4.
    ("model name", re.compile(rf"(?<![A-Za-z0-9])(?:{_VENDOR_VERSION})[ _-]?v?\d", re.IGNORECASE)),
    (
        "AI co-author trailer",
        re.compile(
            rf"^[ \t]*co-authored-by:.*(?<![A-Za-z0-9])(?:{_AI_VENDOR})(?![A-Za-z0-9])",
            re.IGNORECASE | re.MULTILINE,
        ),
    ),
    (
        "Generated-with line",
        # At the start of a line, after any run of symbols or emphasis marks such as the robot
        # emoji, ** or _. A sentence about a tool, mid-line, is not a trailer. Spaces and tabs
        # only, so a long run of blank lines cannot make the match slow.
        re.compile(
            r"^[ \t]*(?:(?:[^\w\s]|_)[ \t]*)*generated (?:with|by)[ \t]+"
            r"\[?(?:claude|anthropic|chatgpt|gpt|copilot|cursor)(?![A-Za-z0-9])",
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
