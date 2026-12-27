"""Module map: parse ``.agentplane/modules.toml`` text and resolve a path to modules.

The caller reads the file. This module only parses text and matches globs (K3: no I/O).
Globs follow the origin module map: ``**`` crosses directories, ``*`` stays in one
segment, ``<token>`` is one segment, and a pattern that matches a path covers
everything under that path.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from typing import Any

__all__ = [
    "Module",
    "ModuleMap",
    "ModuleMapError",
    "parse_modules",
    "path_matches",
    "strip_line_suffix",
]

_LIST_FIELDS = ("paths", "docs", "tests", "entry", "outputs", "scopes", "depends_on")
_PROFILE_LIST_FIELDS = ("test_commands", "test_names", "test_fakes", "test_env")
_PATH_FIELDS = ("test_names", "test_fakes")
_TEXT_FIELDS = ("title", "role", "lead", "summary")
_KNOWN_KEYS = tuple(sorted((*_TEXT_FIELDS, *_LIST_FIELDS, *_PROFILE_LIST_FIELDS, "test_one")))
_ENV_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=.*", re.DOTALL)
_DRIVE_RE = re.compile(r"[A-Za-z]:")
_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]*$")
_TOKEN_RE = re.compile(r"<[^>]+>")
_LINE_SUFFIX_RE = re.compile(r":\d+(?:-\d+)?$")


class ModuleMapError(ValueError):
    """``modules.toml`` text does not match the module-map schema."""

    def __init__(self, errors: list[str]) -> None:
        self.errors: tuple[str, ...] = tuple(errors)
        super().__init__("; ".join(self.errors))


@dataclass(frozen=True, slots=True)
class Module:
    """One module in the map. ``name`` is the TOML table key.

    The ``test_*`` fields are its testing profile: how its tests run, what they are
    called, the shared fakes and the settings they need. Empty when the map says nothing.
    """

    name: str
    title: str
    role: str
    lead: str
    summary: str
    paths: tuple[str, ...]
    docs: tuple[str, ...]
    tests: tuple[str, ...]
    entry: tuple[str, ...]
    outputs: tuple[str, ...]
    scopes: tuple[str, ...]
    depends_on: tuple[str, ...]
    test_commands: tuple[str, ...] = ()
    test_one: str = ""
    test_names: tuple[str, ...] = ()
    test_fakes: tuple[str, ...] = ()
    test_env: tuple[str, ...] = ()

    @property
    def match_patterns(self) -> tuple[str, ...]:
        """Globs that count for path resolution: paths, docs, tests and outputs."""
        return self.paths + self.docs + self.tests + self.outputs


@dataclass(frozen=True, slots=True)
class ModuleMap:
    """Modules in source order."""

    modules: tuple[Module, ...]
    warnings: tuple[str, ...] = ()
    """What the text says that was ignored, one line each. The caller reports them."""

    def get(self, name: str) -> Module | None:
        """Return the module named ``name``, or ``None`` when it is absent."""
        for module in self.modules:
            if module.name == name:
                return module
        return None

    def resolve(self, rel_path: str) -> tuple[str, ...]:
        """Every module whose patterns match ``rel_path``, in source order."""
        rel = _norm(rel_path)
        if not rel:
            return ()
        return tuple(
            module.name
            for module in self.modules
            if any(path_matches(rel, pattern) for pattern in module.match_patterns)
        )

    def primary(self, rel_path: str) -> str | None:
        """The single owning module: longest matching pattern, then source order.

        Returns ``None`` when nothing matches. A caller with several evidence
        paths walks them in order and uses the first path whose ``primary`` is
        not ``None``. If every path misses, the module is ``general``. An
        explicit module must be a name from this map or ``general``.
        ``resolve`` is the full list.
        """
        rel = _norm(rel_path)
        if not rel:
            return None
        best_name: str | None = None
        best_len = -1
        best_index = 10**9
        for index, module in enumerate(self.modules):
            for pattern in module.match_patterns:
                if path_matches(rel, pattern) and (
                    len(pattern) > best_len or (len(pattern) == best_len and index < best_index)
                ):
                    best_len = len(pattern)
                    best_index = index
                    best_name = module.name
        return best_name


def parse_modules(text: str) -> ModuleMap:
    """Parse module-map TOML. Missing fields take the origin defaults.

    Defaults: ``title`` is the module name, ``role`` is ``coding``, ``lead`` and
    ``summary`` are empty, and every list field is empty. A list that is present
    must be an array of strings. ``depends_on`` may name only modules in this
    file. The testing profile keys are optional and checked when present. A key
    that is not known is ignored and named in :attr:`ModuleMap.warnings`.
    Raises :class:`ModuleMapError` with every problem when the text is not a valid
    map. An empty document is an empty map.
    """
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ModuleMapError([f"modules.toml is not valid TOML: {exc}"]) from exc
    raw_mods = data.get("modules", {})
    if not isinstance(raw_mods, dict):
        raise ModuleMapError(["modules must be a table of modules"])
    errors: list[str] = []
    warnings: list[str] = []
    modules: list[Module] = []
    names: list[str] = []
    for name, raw in raw_mods.items():
        if not isinstance(name, str) or _NAME_RE.fullmatch(name) is None:
            errors.append(f"module name {name!r} must match [A-Za-z_][A-Za-z0-9_-]*")
            continue
        names.append(name)
        if not isinstance(raw, dict):
            errors.append(f"{name}: module must be a table")
            continue
        lists, list_errors = _string_lists(name, raw, _LIST_FIELDS)
        errors.extend(list_errors)
        strings, string_errors = _strings(name, raw)
        errors.extend(string_errors)
        profile, profile_errors = _string_lists(name, raw, _PROFILE_LIST_FIELDS)
        errors.extend(profile_errors)
        errors.extend(_profile_errors(name, profile))
        test_one, test_one_errors = _test_one(name, raw)
        errors.extend(test_one_errors)
        warnings.extend(_unknown_keys(name, raw))
        modules.append(
            Module(
                name=name,
                title=strings["title"],
                role=strings["role"],
                lead=strings["lead"],
                summary=strings["summary"],
                paths=lists["paths"],
                docs=lists["docs"],
                tests=lists["tests"],
                entry=lists["entry"],
                outputs=lists["outputs"],
                scopes=lists["scopes"],
                depends_on=lists["depends_on"],
                test_commands=profile["test_commands"],
                test_one=test_one,
                test_names=profile["test_names"],
                test_fakes=profile["test_fakes"],
                test_env=profile["test_env"],
            )
        )
    known = set(names)
    for module in modules:
        for dep in module.depends_on:
            if dep not in known:
                errors.append(f"{module.name}.depends_on: unknown module {dep}")
    if errors:
        raise ModuleMapError(errors)
    return ModuleMap(tuple(modules), tuple(warnings))


def strip_line_suffix(path: str) -> str:
    """Return an evidence path without a trailing ``:line`` or ``:start-end`` suffix.

    ``src/x.py:5`` and ``src/x.py:5-9`` both become ``src/x.py``; a path with no such
    suffix is returned unchanged.
    """
    return _LINE_SUFFIX_RE.sub("", str(path).strip())


def path_matches(rel: str, pattern: str) -> bool:
    """Return whether repo-relative ``rel`` matches one module glob."""
    pattern = _TOKEN_RE.sub("*", pattern.strip().rstrip("/"))
    if not pattern:
        return False
    if rel == pattern or rel.startswith(pattern + "/"):
        return True
    rx = _glob_to_re(pattern)
    if rx.match(rel):
        return True
    parts = rel.split("/")
    return any(rx.match("/".join(parts[:i])) for i in range(1, len(parts)))


def _norm(path: str) -> str:
    text = str(path).strip().replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    return text.rstrip("/")


def _glob_to_re(pattern: str) -> re.Pattern[str]:
    """fnmatch-style glob: ``**`` crosses folders and ``*`` stays in one segment."""
    index = 0
    parts: list[str] = []
    while index < len(pattern):
        if pattern.startswith("**/", index):
            parts.append("(?:.*/)?")
            index += 3
        elif pattern.startswith("**", index):
            parts.append(".*")
            index += 2
        elif pattern[index] == "*":
            parts.append("[^/]*")
            index += 1
        elif pattern[index] == "?":
            parts.append("[^/]")
            index += 1
        else:
            parts.append(re.escape(pattern[index]))
            index += 1
    return re.compile("^" + "".join(parts) + "$")


def _string_lists(
    name: str, raw: dict[str, Any], keys: tuple[str, ...]
) -> tuple[dict[str, tuple[str, ...]], list[str]]:
    lists: dict[str, tuple[str, ...]] = {}
    errors: list[str] = []
    for key in keys:
        value = raw.get(key, [])
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
            errors.append(f"{name}.{key} must be an array of strings")
            lists[key] = ()
        else:
            lists[key] = tuple(value)
    return lists, errors


def _strings(name: str, raw: dict[str, Any]) -> tuple[dict[str, str], list[str]]:
    defaults = {"title": name, "role": "coding", "lead": "", "summary": ""}
    values: dict[str, str] = {}
    errors: list[str] = []
    for key, default in defaults.items():
        value = raw.get(key, default)
        if not isinstance(value, str):
            errors.append(f"{name}.{key} must be a string")
            values[key] = default
        else:
            values[key] = value
    return values, errors


def _profile_errors(name: str, lists: dict[str, tuple[str, ...]]) -> list[str]:
    """What is wrong with the profile entries. An entry is named by its number only.

    A value is never repeated: a ``test_env`` entry may hold a secret by mistake.
    """
    errors: list[str] = []
    for key, values in lists.items():
        for number, value in enumerate(values, start=1):
            where = f"{name}.{key} entry {number}"
            if not value.strip():
                errors.append(f"{where} must not be blank")
            elif key in _PATH_FIELDS and not _stays_inside(value):
                errors.append(f"{where} must stay inside the repository")
            elif key == "test_env" and _ENV_RE.fullmatch(value) is None:
                errors.append(f"{where} must be NAME=value")
    return errors


def _stays_inside(pattern: str) -> bool:
    """Whether a path or name pattern from the map cannot point out of the repository."""
    text = pattern.strip().replace("\\", "/")
    if text.startswith(("/", "~")) or _DRIVE_RE.match(text):
        return False
    return ".." not in text.split("/")


def _test_one(name: str, raw: dict[str, Any]) -> tuple[str, list[str]]:
    """The command that runs one test file; ``{file}`` marks where the file goes."""
    if "test_one" not in raw:
        return "", []
    value = raw["test_one"]
    if not isinstance(value, str):
        return "", [f"{name}.test_one must be a string"]
    if "{file}" not in value:
        return "", [f"{name}.test_one must hold {{file}}"]
    return value, []


def _unknown_keys(name: str, raw: dict[str, Any]) -> list[str]:
    """One warning for the keys of a module that are not read; none when all are known."""
    unknown = [key for key in raw if key not in _KNOWN_KEYS]
    if not unknown:
        return []
    # repr keeps a key that holds a line break on one line
    listed = ", ".join(repr(key) for key in unknown)
    word = "key" if len(unknown) == 1 else "keys"
    return [f"{name}: unknown {word} {listed} ignored; known keys: {', '.join(_KNOWN_KEYS)}"]
