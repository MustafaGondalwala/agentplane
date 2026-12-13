---
name: hand-over-knowledge
description: Use when you stop before a task is done, or finish one and must record what the next agent should know.
---

# Hand over knowledge

## When to use

- You must stop before the task is done.
- You finished a task and learned something the next agent needs.

## Steps

1. Write a checkpoint for your module. Say what is done, where it stands, the next step, and any blocker:

```sh
agentplane --as <your-id> checkpoint --module <module> --done "<what is done>" --state "<where it stands>" --next "<next step>" --blockers "<blocker>" --files <file>
```

2. When you hand in finished work, put what you learned in --knowledge-json. List each thing the next agent should know as a candidate:

```sh
agentplane --as <your-id> task submit-work --id <task> --summary "<summary>" --files <file> --tests "<tests>" --knowledge-json '{"candidates": ["<what the next agent should know>"], "none_reason": "", "used": []}'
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
