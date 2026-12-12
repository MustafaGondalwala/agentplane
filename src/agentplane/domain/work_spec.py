"""Work-spec steps and the one-step dispatch packet.

Structural checks only. ``validate_plan`` keeps accepting free-text steps.
Anchor existence, standards headings, and the changed-line budget are applied
there when a plan sets ``require_spec`` (ADR-0007). This module does no I/O.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Final

ACTIONS: Final[tuple[str, ...]] = ("create", "modify", "delete", "test")
MAX_CHANGED_LINES: Final = 80

__all__ = [
    "ACTIONS",
    "MAX_CHANGED_LINES",
    "CitedStandard",
    "DispatchPacket",
    "PacketValidation",
    "StepValidation",
    "StepsValidation",
    "WorkStep",
    "validate_packet",
    "validate_step",
    "validate_steps",
]

_PLANE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")


@dataclass(frozen=True, slots=True)
class WorkStep:
    """One structured step. ``depends_on`` holds earlier 1-based step numbers."""

    file: str
    action: str
    where: str
    what: str
    how: str
    check: str
    standards: tuple[str, ...] = ()
    sketch: str | None = None
    depends_on: tuple[int, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        """JSON shape. ``sketch`` is omitted when the step has none."""
        body: dict[str, Any] = {
            "file": self.file,
            "action": self.action,
            "where": self.where,
            "what": self.what,
            "how": self.how,
            "standards": list(self.standards),
            "check": self.check,
            "depends_on": list(self.depends_on),
        }
        if self.sketch is not None:
            body["sketch"] = self.sketch
        return body


@dataclass(frozen=True, slots=True)
class CitedStandard:
    """A standards section the packet quotes. ``text`` may be empty until filled."""

    ref: str
    text: str

    def as_dict(self) -> dict[str, str]:
        """JSON shape ``{ref, text}``."""
        return {"ref": self.ref, "text": self.text}


@dataclass(frozen=True, slots=True)
class DispatchPacket:
    """The one step a chat pastes into its client's subagent tool.

    ``context_pack`` is an opaque object. Its shape belongs to the context lane.
    """

    plane_id: str
    objective: str
    files: tuple[str, ...]
    output_format: str
    stop_rules: tuple[str, ...]
    step: WorkStep
    standards: tuple[CitedStandard, ...] = ()
    context_pack: Mapping[str, Any] | None = None

    def as_dict(self) -> dict[str, Any]:
        """JSON shape of the packet. ``context_pack`` is null when absent."""
        pack = None if self.context_pack is None else dict(self.context_pack)
        return {
            "plane_id": self.plane_id,
            "objective": self.objective,
            "files": list(self.files),
            "output_format": self.output_format,
            "stop_rules": list(self.stop_rules),
            "context_pack": pack,
            "standards": [item.as_dict() for item in self.standards],
            "step": self.step.as_dict(),
        }


@dataclass(frozen=True, slots=True)
class StepValidation:
    """``step`` is set only when ``errors`` is empty."""

    step: WorkStep | None
    errors: tuple[str, ...]

    @property
    def ok(self) -> bool:
        """True when the step matches the schema."""
        return not self.errors and self.step is not None


@dataclass(frozen=True, slots=True)
class StepsValidation:
    """``steps`` is empty when ``errors`` is not."""

    steps: tuple[WorkStep, ...]
    errors: tuple[str, ...]

    @property
    def ok(self) -> bool:
        """True when every step matches the schema."""
        return not self.errors and bool(self.steps)


@dataclass(frozen=True, slots=True)
class PacketValidation:
    """``packet`` is set only when ``errors`` is empty."""

    packet: DispatchPacket | None
    errors: tuple[str, ...]

    @property
    def ok(self) -> bool:
        """True when the packet matches the schema."""
        return not self.errors and self.packet is not None


def validate_step(raw: Mapping[str, Any], *, index: int | None = None) -> StepValidation:
    """Check one step. When ``index`` is set, ``depends_on`` must be earlier steps.

    ``index`` is 1-based. A dispatch packet omits it, because the packet carries
    one step whose dependencies live in the rest of the plan.
    """
    if not isinstance(raw, Mapping):
        return StepValidation(None, ("step must be an object",))
    errors: list[str] = []
    file_name = _file(raw.get("file"), "file", errors)
    action = _action(raw.get("action"), errors)
    where = _text(raw.get("where"), "where", errors)
    what = _text(raw.get("what"), "what", errors)
    how = _text(raw.get("how"), "how", errors)
    check = _text(raw.get("check"), "check", errors)
    standards = _refs(raw.get("standards", []), errors)
    sketch = _sketch(raw, errors)
    depends_on = _depends(raw.get("depends_on", []), index, errors)
    if errors or file_name is None or action is None or where is None or what is None:
        return StepValidation(None, tuple(errors))
    if how is None or check is None:
        return StepValidation(None, tuple(errors))
    return StepValidation(
        WorkStep(
            file=file_name,
            action=action,
            where=where,
            what=what,
            how=how,
            check=check,
            standards=standards,
            sketch=sketch,
            depends_on=depends_on,
        ),
        (),
    )


def validate_steps(raw: object) -> StepsValidation:
    """Check a plan's steps. Numbers start at 1 and dependencies must be earlier."""
    if not isinstance(raw, list) or not raw:
        return StepsValidation((), ("steps must be a non-empty array",))
    errors: list[str] = []
    steps: list[WorkStep] = []
    for number, item in enumerate(raw, start=1):
        result = validate_step(item, index=number)
        errors.extend(f"step {number}: {error}" for error in result.errors)
        if result.step is not None:
            steps.append(result.step)
    if errors:
        return StepsValidation((), tuple(errors))
    return StepsValidation(tuple(steps), ())


def validate_packet(raw: Mapping[str, Any]) -> PacketValidation:
    """Check one dispatch packet. The context pack is not interpreted."""
    if not isinstance(raw, Mapping):
        return PacketValidation(None, ("packet must be an object",))
    errors: list[str] = []
    plane_id = _plane_id(raw.get("plane_id"), errors)
    objective = _text(raw.get("objective"), "objective", errors)
    files = _files(raw.get("files"), errors)
    output_format = _text(raw.get("output_format"), "output_format", errors)
    stop_rules = _stop_rules(raw.get("stop_rules"), errors)
    standards = _cited(raw.get("standards", []), errors)
    pack, pack_error = _pack(raw)
    if pack_error:
        errors.append(pack_error)
    step_raw = raw.get("step")
    step_result = (
        validate_step(step_raw)
        if isinstance(step_raw, Mapping)
        else StepValidation(None, ("step must be an object",))
    )
    errors.extend(step_result.errors)
    if step_result.step is not None and step_result.step.file not in files:
        errors.append("step.file must be listed in files")
    if (
        errors
        or plane_id is None
        or objective is None
        or output_format is None
        or step_result.step is None
    ):
        return PacketValidation(None, tuple(errors))
    return PacketValidation(
        DispatchPacket(
            plane_id=plane_id,
            objective=objective,
            files=files,
            output_format=output_format,
            stop_rules=stop_rules,
            step=step_result.step,
            standards=standards,
            context_pack=pack,
        ),
        (),
    )


def _text(value: object, field: str, errors: list[str]) -> str | None:
    if not isinstance(value, str) or not value.strip():
        errors.append(f"{field} must be a non-empty string")
        return None
    return value.strip()


def _action(value: object, errors: list[str]) -> str | None:
    if not isinstance(value, str) or value not in ACTIONS:
        errors.append(f"action must be one of {', '.join(ACTIONS)}")
        return None
    return value


def _file(value: object, field: str, errors: list[str]) -> str | None:
    if not isinstance(value, str):
        errors.append(f"{field} must be a relative file path")
        return None
    text = value.strip().replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    bad = (
        not text
        or text.startswith("/")
        or text == ".."
        or text.startswith("../")
        or "/../" in text
        or text.endswith("/")
        or any(char in text for char in "*?[]")
    )
    if bad:
        errors.append(f"{field} must name one file inside the repository")
        return None
    return text


def _refs(value: object, errors: list[str]) -> tuple[str, ...]:
    if not isinstance(value, list):
        errors.append("standards must be an array of section refs")
        return ()
    if not all(isinstance(item, str) and item.strip() for item in value):
        errors.append("standards must be an array of section refs")
        return ()
    return tuple(item.strip() for item in value)


def _sketch(raw: Mapping[str, Any], errors: list[str]) -> str | None:
    if "sketch" not in raw or raw["sketch"] is None:
        return None
    value = raw["sketch"]
    if not isinstance(value, str) or not value.strip():
        errors.append("sketch must be a non-empty string when set")
        return None
    return value.strip()


def _depends(value: object, index: int | None, errors: list[str]) -> tuple[int, ...]:
    if not isinstance(value, list):
        errors.append("depends_on must be an array of earlier step numbers")
        return ()
    numbers: list[int] = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, int) or item < 1:
            errors.append("depends_on must be an array of earlier step numbers")
            return ()
        if index is not None and item >= index:
            errors.append(f"depends_on {item} is not an earlier step")
            return ()
        numbers.append(item)
    return tuple(numbers)


def _plane_id(value: object, errors: list[str]) -> str | None:
    if not isinstance(value, str) or _PLANE_ID_RE.fullmatch(value) is None:
        errors.append("plane_id must be an agent id")
        return None
    return value


def _files(value: object, errors: list[str]) -> tuple[str, ...]:
    if not isinstance(value, list) or not value:
        errors.append("files must list the files the step may write")
        return ()
    found: list[str] = []
    for item in value:
        path = _file(item, "files", errors)
        if path is not None:
            found.append(path)
    return tuple(found)


def _stop_rules(value: object, errors: list[str]) -> tuple[str, ...]:
    if not isinstance(value, list) or not value:
        errors.append("stop_rules must be a non-empty array of strings")
        return ()
    if not all(isinstance(item, str) and item.strip() for item in value):
        errors.append("stop_rules must be a non-empty array of strings")
        return ()
    return tuple(item.strip() for item in value)


def _cited(value: object, errors: list[str]) -> tuple[CitedStandard, ...]:
    if not isinstance(value, list):
        errors.append("standards must be an array of {ref, text}")
        return ()
    found: list[CitedStandard] = []
    for index, item in enumerate(value, start=1):
        if not isinstance(item, Mapping):
            errors.append(f"standards[{index}] must be an object")
            continue
        ref = item.get("ref")
        text = item.get("text")
        if not isinstance(ref, str) or not ref.strip():
            errors.append(f"standards[{index}].ref must be a non-empty string")
            continue
        if not isinstance(text, str):
            errors.append(f"standards[{index}].text must be a string")
            continue
        found.append(CitedStandard(ref=ref.strip(), text=text))
    return tuple(found)


def _pack(raw: Mapping[str, Any]) -> tuple[Mapping[str, Any] | None, str | None]:
    if "context_pack" not in raw or raw["context_pack"] is None:
        return None, None
    pack = raw["context_pack"]
    if not isinstance(pack, Mapping):
        return None, "context_pack must be an object or null"
    return MappingProxyType(dict(pack)), None
