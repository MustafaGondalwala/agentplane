#!/usr/bin/env python3
"""Report which worktrees and branches can be removed, and which must be kept. Read-only.

A worktree or branch is removable only when its work is merged into the base branch, nothing
is uncommitted, and every commit is on a remote. Anything else is kept, with the reason. This
script never deletes: an owner confirms each removal, and removes it by hand. Standard library
only.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any


def _git(repo: Path, *args: str) -> tuple[int, str]:
    done = subprocess.run(  # noqa: S603
        ["git", "-C", str(repo), *args],  # noqa: S607
        capture_output=True,
        text=True,
        check=False,
    )
    return done.returncode, done.stdout


def _worktrees(repo: Path) -> list[dict[str, str]]:
    _rc, text = _git(repo, "worktree", "list", "--porcelain")
    entries: list[dict[str, str]] = []
    current: dict[str, str] = {}
    for line in text.splitlines():
        if not line:
            if current:
                entries.append(current)
            current = {}
            continue
        key, _sep, value = line.partition(" ")
        current[key] = value
    if current:
        entries.append(current)
    return entries


def _unsaved_reasons(repo: Path, base: str, ref: str) -> list[str]:
    """Why the commits at ``ref`` must be kept; empty when they are merged and all on a remote."""
    reasons: list[str] = []
    _rc, unpushed = _git(repo, "rev-list", "--count", ref, "--not", "--remotes")
    if unpushed.strip() not in ("", "0"):
        reasons.append("unpushed commits")
    rc, _out = _git(repo, "merge-base", "--is-ancestor", ref, base)
    if rc != 0:
        reasons.append(f"not merged into {base}")
    return reasons


def report(repo: Path, base: str) -> dict[str, Any]:
    """The removable and the kept items of ``repo`` against ``base``."""
    rows: list[dict[str, Any]] = []
    checked_out: set[str] = set()
    main_path = repo.resolve()
    for index, entry in enumerate(_worktrees(repo)):
        path = Path(entry.get("worktree", ""))
        branch = entry.get("branch", "").removeprefix("refs/heads/") or None
        if branch:
            checked_out.add(branch)
        if index == 0 or path.resolve() == main_path:
            continue
        reasons: list[str] = []
        if "locked" in entry:
            # git refuses to remove a locked worktree without --force; the report keeps it.
            reasons.append("locked worktree")
        rc, status = _git(path, "status", "--porcelain", "--ignored", "--untracked-files=all")
        if rc != 0:
            reasons.append("folder cannot be read")
        else:
            lines = [line for line in status.splitlines() if line.strip()]
            if any(not line.startswith("!!") for line in lines):
                reasons.append("uncommitted changes")
            if any(line.startswith("!!") for line in lines):
                reasons.append("ignored files present")
        # git status hides a file marked assume-unchanged or skip-worktree, even when it was edited.
        _rc, tagged = _git(path, "ls-files", "-v")
        if any(line[:1] not in ("H", "") for line in tagged.splitlines()):
            reasons.append("assume-unchanged or skip-worktree files present")
        reasons += _unsaved_reasons(path, base, "HEAD")
        rows.append(
            {
                "kind": "worktree",
                "path": str(path),
                "branch": branch or "(detached)",
                "removable": not reasons,
                "keep_reasons": reasons,
            }
        )
    _rc, names = _git(repo, "for-each-ref", "--format=%(refname:short)", "refs/heads")
    for branch in [name for name in names.splitlines() if name and name not in checked_out]:
        reasons = _unsaved_reasons(repo, base, branch)
        rows.append(
            {
                "kind": "branch",
                "path": "",
                "branch": branch,
                "removable": not reasons,
                "keep_reasons": reasons,
            }
        )
    return {
        "base": base,
        "removable": [row for row in rows if row["removable"]],
        "keep": [row for row in rows if not row["removable"]],
    }


def _text(result: dict[str, Any]) -> str:
    lines = [f"Base: {result['base']}", "", "Removable (owner confirms, then removes by hand):"]
    for row in result["removable"]:
        lines.append(f"  {row['kind']:8} {row['branch']}  {row['path']}".rstrip())
    lines += ["", "Keep (unsaved work or not merged):"]
    for row in result["keep"]:
        lines.append(f"  {row['kind']:8} {row['branch']}  {row['path']}".rstrip())
        lines.append(f"           why: {', '.join(row['keep_reasons'])}")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Report worktrees and branches; deletes nothing.")
    parser.add_argument("--repo", default=".", help="the repository (default: here)")
    parser.add_argument("--base", default="origin/main", help="the branch work must be merged into")
    parser.add_argument("--json", action="store_true", help="print JSON")
    args = parser.parse_args(argv)
    result = report(Path(args.repo), args.base)
    sys.stdout.write((json.dumps(result, indent=2) if args.json else _text(result)) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
