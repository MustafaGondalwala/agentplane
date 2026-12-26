---
name: test-and-submit
description: Use when your planned changes are done, to run the checks and hand the work in.
---

# Test and submit

## When to use

- Every step of your plan is done.
- You are ready to hand the work in for review and QA.

## Steps

1. Check the task and your plan against what you changed:

```sh
agentplane --as <your-id> task show --id <task>
```

2. Run the check command from each step of your plan. Fix every failure. Then run the test command of this project. If you do not know that command, ask the master. Then try your change the way the user would: `agentplane skill show try-it`.

3. Hand the work in. List every changed file after --files, separated by spaces. After --tests give one value per test plan item, in the plan order: the command and what it showed. If you learned something, do not use this command: use the lesson command in hand-over-knowledge instead.

Only when you have no lesson, use the empty form below, and replace `<reason>` with one line saying why there is no lesson. The lesson report refuses `<reason>` left as it is. The other `<...>` values in the command are yours to fill in; submit-work does not check them. You can submit only once.

Empty form, for a task with no lesson only: `{"candidates": [], "none_reason": "<reason>", "used": []}`

The command, with that form in `--knowledge-json`:

```sh
agentplane --as <your-id> task submit-work --id <task> --summary "<summary>" --files <file> <file2> --tests "<command: result>" "<command: result>" --knowledge-json '{"candidates": [], "none_reason": "<reason>", "used": []}'
```

4. Report the result to the master:

```sh
agentplane --as <your-id> reply --thread <thread> --status answered --body "<result>"
```

5. Wait for the next order:

```sh
agentplane --as <your-id> listen
```

## Never do

- Do not hand in a file that is not in your plan.
- Do not skip a failing check.
- Do not say tests passed if they did not run.

## Proof it is done

- submit-work accepted the work.
- task show shows the new state.

## If stuck

- Ask the master with the ask-master skill. Do not guess the test command.
