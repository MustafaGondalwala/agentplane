# ADR-0007: work-spec step and dispatch packet

Status: proposed (owner: ap-architect). The human decides through the PR. · Date: 2026-12-12 · Plan: task_2f1e23958c

Related: roadmap v0.2 lanes F and G, ADR-0005 (context pack and knowledge report), `domain/work_spec.py`, `domain/gates.py` (`validate_plan`).

## Context

Small models follow a precise step better than they invent one. A planner writes a work spec. An executor carries out one step at a time. The same packet is what a chat pastes into its client's subagent tool. The product does not launch that process.

`validate_plan` today accepts any non-empty list of steps, including free text. Lane G needs a structured step, and lane F needs one JSON packet. Those shapes have to be agreed before either lane codes against them.

## Decision

The shapes live in `domain/work_spec.py`. They are pure checks. They do not read the repository.

### 1. Work step

| Field | Required | Meaning |
|---|---|---|
| `file` | yes | The one file this step changes. A relative path, not a glob. |
| `action` | yes | `create`, `modify`, `delete`, or `test`. |
| `where` | yes | An anchor: a symbol, or text such as "after symbol X". |
| `what` | yes | What to add or change, in plain words. |
| `how` | yes | The pattern to copy: a file and line range in this repository. |
| `sketch` | no | A signature or a short skeleton. |
| `standards` | yes, may be empty | Section refs, for example `docs/standards/python-style.md#typing`. |
| `check` | yes | The command that proves the step is done. |
| `depends_on` | yes, may be empty | Earlier step numbers, starting at 1. |

There is no `module` field and no `estimate_lines` field. The module that owns a step is `ModuleMap.primary(step.file)` from `domain/modules.py`.

`validate_steps` checks that list. `depends_on` may name only earlier steps.

### 2. What this module does not check

`ap-dispatch` extends `validate_plan` and calls `validate_steps` when the plan sets `require_spec`. The default of `require_spec` is false, so free-text plans stay valid. When it is true, `validate_plan` also checks:

- every `file` is in `files_to_touch` and inside the executor's owned paths;
- at least one step has action `test`;
- plan-time size: the line count of `sketch`, or of `what` when `sketch` is omitted, is at most `MAX_CHANGED_LINES` (80);
- after the edit, the diff for that file is at most the same budget.

Anchor existence, `how` line ranges, and standards headings wait on the symbol map. They are not part of this schema.

### 3. Dispatch packet

One packet, one step:

```json
{
  "plane_id": "worker-1",
  "objective": "Resolve the module that owns an evidence path.",
  "files": ["src/agentplane/services/tickets.py"],
  "output_format": "diff plus check output",
  "stop_rules": ["Run the step check.", "Send a knowledge report."],
  "context_pack": {},
  "standards": [{"ref": "docs/standards/python-style.md#typing", "text": ""}],
  "step": {"file": "src/agentplane/services/tickets.py", "action": "modify"}
}
```

`step.file` must be one of `files`. `context_pack` is null or an object. This schema does not interpret it. The context lane owns that shape. `standards[].text` is a string and may be empty until the dispatcher fills the cited section. `stop_rules` is non-empty.

The packet tells the executor to run the step's check, to send a knowledge report (ADR-0005), and to ask the planner when the anchor is missing. It does not start a process.

## Consequences

Positive:

- The executor and the dispatcher import one type. They do not each declare a step schema.
- Free-text plans keep working until a plan opts in with `require_spec`.
- The line budget is one constant, so the plan-time check and the diff check cannot drift.

Negative or accepted:

- A step can name an anchor that is not in the tree until the symbol map exists. Those packets are structurally valid and still fail later.
- `context_pack` is opaque here. A packet can carry a pack the context lane would reject. The context service checks the pack when it builds one.

## Alternatives rejected

- **Put the step fields on `validate_plan` now and reject free text.** Lane G says a strong agent may still take a task with plain steps. The flag keeps that choice on the plan.
- **A `module` field on the step.** The module map already answers that from the file. A second field can disagree with the map.
- **An `estimate_lines` field.** The size check counts `sketch` or `what`. A separate number would be a second source.

## Owners

- `ap-architect`: this ADR and `domain/work_spec.py`.
- `ap-dispatch`: `require_spec` inside `validate_plan`, the line budget, and the later anchor checks.
- `ap-context`: the object stored in `context_pack`.
