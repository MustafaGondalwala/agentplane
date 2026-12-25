"""Protected files: a change to one is never small work.

Two layers. The built-in patterns hold for every project. Each project adds its own list,
which only the human sets (``protected.paths``). Matching errs on the protected side: a
wrong match makes work big, never small. This module says whether a path is protected;
it blocks nothing.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from typing import Final

from agentplane.domain.modules import path_matches

__all__ = [
    "BUILT_IN_KINDS",
    "SETTING",
    "is_test_path",
    "parse_protected_list",
    "propose_protected",
    "protected_reason",
]

SETTING: Final = "protected.paths"

# What the built-in patterns protect, in the words ``protected_reason`` gives.
BUILT_IN_KINDS: Final = (
    "an agent or team rule file",
    "a CI or release file",
    "a secrets or key file",
    "a database migration or schema",
    "an infrastructure file",
    "a dependency or build file",
    "a git ignore file",
    "login or permission code",
)

_TEST_FOLDERS: Final = frozenset({"test", "tests", "__tests__"})
_RULE_FILES: Final = frozenset({"agents.md", "claude.md"})
_CI_FILES: Final = frozenset({".gitlab-ci.yml", "jenkinsfile"})
_SCRIPT_SUFFIXES: Final = (".sh", ".bash", ".zsh", ".ps1")
# A script at the top of .agentplane/ runs the project's gates and merges.
_PLANE_SUFFIXES: Final = (*_SCRIPT_SUFFIXES, ".py", ".js", ".ts", ".rb", ".toml", ".json")
_DEPENDENCY_FILES: Final = frozenset(
    {
        "package.json",
        "package-lock.json",
        "pnpm-lock.yaml",
        "yarn.lock",
        "pyproject.toml",
        "uv.lock",
        "poetry.lock",
        "bun.lockb",
        "go.mod",
        "cargo.toml",
        "gemfile.lock",
        "pom.xml",
        "build.gradle",
        "makefile",
    }
)
_ACCESS_WORDS: Final = ("auth", "permission", "security")
# Words in a file name that suggest it decides who may do what. A proposal only.
_DECIDER_WORDS: Final = frozenset(
    {
        "access",
        "acl",
        "gate",
        "gates",
        "guard",
        "guards",
        "permission",
        "permissions",
        "policies",
        "policy",
        "rbac",
        "role",
        "roles",
        "workflow",
        "workflows",
    }
)
_CODE_SUFFIXES: Final = (
    ".py",
    ".js",
    ".jsx",
    ".ts",
    ".tsx",
    ".go",
    ".rs",
    ".rb",
    ".java",
    ".kt",
    ".cs",
    ".php",
    ".swift",
    ".c",
    ".cc",
    ".cpp",
)
_PROPOSED_AT_MOST: Final = 30


def _normal(path: str) -> str:
    text = str(path).strip().replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    return text.strip("/")


def is_test_path(path: str) -> bool:
    """A test file by its folder or its name."""
    *folders, name = _normal(path).lower().split("/")
    stem = name.rsplit(".", 1)[0]
    return (
        any(folder in _TEST_FOLDERS for folder in folders)
        or name.startswith("test_")
        or name == "conftest.py"
        or stem.endswith(("_test", ".test", ".spec"))
    )


def _built_in(path: str) -> str | None:
    """What the path is, when a built-in pattern protects it."""
    lowered = path.lower()
    *folders, name = lowered.split("/")
    inside = set(folders)
    if (
        name in _RULE_FILES
        or ".claude" in inside
        or "/.cursor/rules" in f"/{lowered}"
        or _is_plane_setting(folders, name)
    ):
        return "an agent or team rule file"
    if (
        inside & {".github", ".circleci", "deploy"}
        or name in _CI_FILES
        or (
            ("deploy" in name or "release" in name)
            and (name.endswith(_SCRIPT_SUFFIXES) or inside & {"bin", "scripts"})
        )
    ):
        return "a CI or release file"
    if (
        name.startswith((".env", "id_"))
        or name.endswith((".pem", ".key"))
        or any(part.startswith(("secrets", "credentials")) for part in (*folders, name))
    ):
        return "a secrets or key file"
    test = is_test_path(path)
    if (
        name.endswith(".sql")
        or name.startswith("schema.")
        or (not test and ("migrations" in inside or "migration" in name))
    ):
        return "a database migration or schema"
    if (
        inside & {"terraform", "k8s", "helm"}
        or name.endswith(".tf")
        or name.startswith(("docker-compose", "dockerfile"))
        or name.endswith(".dockerfile")
    ):
        return "an infrastructure file"
    if (
        name in _DEPENDENCY_FILES
        or name.endswith(".lock")
        or name == "go.sum"
        or (name.startswith("requirements") and name.endswith(".txt"))
    ):
        return "a dependency or build file"
    if name == ".gitignore":
        return "a git ignore file"
    if not test and any(word in lowered for word in _ACCESS_WORDS):
        return "login or permission code"
    return None


def _is_plane_setting(folders: Sequence[str], name: str) -> bool:
    """The project's agentplane settings: not its knowledge or artifacts."""
    if ".agentplane" not in folders:
        return False
    below = folders[list(folders).index(".agentplane") + 1 :]
    return "scripts" in below or (not below and name.endswith(_PLANE_SUFFIXES))


def protected_reason(path: str, extra: Sequence[str] = ()) -> str | None:
    """Why ``path`` (repo-relative) is protected, in words, or ``None`` when it is not.

    ``extra`` is the project's own list of paths and globs.
    """
    normal = _normal(path)
    if not normal:
        return None
    reason = _built_in(normal)
    if reason is None and any(path_matches(normal, pattern) for pattern in extra):
        reason = "a file on this project's protected list"
    return reason


def parse_protected_list(text: str) -> tuple[str, ...]:
    """The paths of a comma or line separated list. Raise ``ValueError`` for a bad one."""
    found: list[str] = []
    for item in re.split(r"[,\n]", text):
        raw = item.strip().replace("\\", "/")
        if not raw:
            continue
        path = _normal(raw)
        if (
            raw.startswith(("/", "~"))
            or re.match(r"[A-Za-z]:", raw)
            or ".." in path.split("/")
            or not raw.isprintable()
            or path in ("", ".")
        ):
            raise ValueError(f"not a path inside the repository: {raw!r}")
        if path not in found:
            found.append(path)
    return tuple(found)


def propose_protected(paths: Iterable[str]) -> list[str]:
    """Source files whose name suggests they decide who may do what.

    Built-in matches are left out: they are protected already.
    """
    found = []
    for path in paths:
        stem, _, suffix = path.rsplit("/", 1)[-1].lower().rpartition(".")
        if (
            f".{suffix}" in _CODE_SUFFIXES
            and _DECIDER_WORDS & set(re.split(r"[-_.]", stem))
            and not is_test_path(path)
            and protected_reason(path) is None
        ):
            found.append(path)
    return sorted(found)[:_PROPOSED_AT_MOST]
