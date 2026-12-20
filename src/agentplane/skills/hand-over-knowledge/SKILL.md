---
name: hand-over-knowledge
description: Use before you sign off or stop, and after a task.
---

# Hand over knowledge

## When to use

- You must stop before the task is done.
- You are about to sign off, whether or not work is left.
- You finished a task and learned something the next agent needs.

## Steps

1. Write a checkpoint for your module. Use the module name from `.agentplane/modules.toml`, or `general` when the project has no module map. Say what is done, where it stands, and the next step. Add --blockers only when there is a blocker:

```sh
agentplane --as <your-id> checkpoint --module <module> --done "<what is done>" --state "<where it stands>" --next "<next step>" --files <file>
```

2. When you hand in finished work, put what you learned in --knowledge-json. Say each lesson as: WHEN <file, command or error> DO <what> BECAUSE <why>, PROOF <file:line, PR or output>. The WHEN and DO are the title, BECAUSE is the summary, PROOF is the evidence. Each candidate is an object, not a string. It has:
- kind: one of gotcha, invariant, decision, contract, benchmark
- scopes: a list with at least one module or area
- title: one line
- summary: what the next agent should know
- evidence: at least one file that shows the point, as a list of paths

Add "open": ["<what is left>"] to the report when something is still to do, at most ten lines.

agentplane also writes a short handover itself after each accepted submit-work or verdict, and when a session ends with work open. It knows only what the board knows, so still write your own.

Send at most three candidates. List every changed file after --files, separated by spaces. Without candidates, send an empty list and a none_reason:

```sh
agentplane --as <your-id> task submit-work --id <task> --summary "<summary>" --files <file> <file2> --tests "<line per plan item>" --knowledge-json '{"candidates": [{"kind": "gotcha", "title": "<short title>", "summary": "<what to do and why>", "scopes": ["<module or general>"], "evidence": ["<file>:<first line>-<last line>"]}], "used": []}'
```

3. Check the latest checkpoint for your module:

```sh
agentplane --as <your-id> resume --module <module>
```

## Never do

- Do not stop without a checkpoint.
- Do not write a lesson anywhere else. No command publishes lessons yet.
- Do not say a task is done when it is not.

## Proof it is done

- The checkpoint command printed the checkpoint you wrote.
- resume shows it.

## If stuck

- Ask the master with the ask-master skill.
