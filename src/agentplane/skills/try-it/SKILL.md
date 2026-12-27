---
name: try-it
description: Use before you hand in, to try your change the way the user would.
---

# Try it

Work can pass every test and still fail when somebody uses it. This guide is advice: nothing is refused because of it.

## When to use

- You plan a change that somebody will use: write the checks before you build.
- Your change passes its tests: try it before you hand it in.
- You test the work of another agent: repeat their checks.
- Only documents changed: no check is needed. Write that, with the reason, in your test plan.

## Steps

1. Read only what the user was promised, not the worker's results, until your checks are written. From the `result` of this command read only `for_you` and `description`; skip `plans`, `reviews` and `delivered`, which hold the worker's results. To print just those two fields, pipe the output through `python3 -c 'import json,sys; r=json.load(sys.stdin)["result"]; print(r["for_you"]); print(r["description"])'`:

```sh
agentplane --as <your-id> task show --id <task> --json
```

2. Write 1 to 5 checks into your test plan. Each one says what to do and what you expect to see. Once the plan is approved, keep the checks as they are; if one is wrong, ask the master.
   - Start from what the user sees: a message, a page, a file, an exit code.
   - Use the real way in: the command, the page, the request. Not a function inside.
   - Have one normal case and one with wrong input. Add empty or repeated input, a limit or a dangerous action where the change has one.
   - Running the test suite is not a check.

3. Make a safe place outside the repository: a new folder with a made-up project or a copy of the work, its own settings folder and made-up values. Copy no passwords or keys. Use no network unless the human said yes.

4. Show that at least one check fails without your change: run it on the old version. Copy the old files out with `git show <commit>:<file>`, one file at a time, into the safe place; do not use `git stash`, which is shared between work folders. If none can fail, say why. A check that passes both ways protects what worked before.

5. Try every check the way the user would. If one fails, fix the change and run every check again from the start, not only the failed one:
   - Use as much data as the user has. Example: a page was fast with nothing recorded, and took 6 to 12 seconds with 100 real work folders.
   - Do what your change tells the user to do, exactly as printed. Example: a command printed advice that could not be followed.
   - A stand-in may replace an outside service, never the thing you changed.

6. For every check, write down what you did and what you saw. Say "passes", "fails", "not tried, because ...", "was already broken before this change" or "tried with stand-ins, not for real". Not tried is never a pass. Put it in your hand-in, one value for each test plan item:

```sh
agentplane skill show test-and-submit
```

7. To repeat the checks of another agent, use your own safe place. Write one check of your own before you read their results. Then repeat every check and try yours. Say what you saw, also where it differs from theirs.

8. Stop only what you started. Delete the safe place.

## Never do

- Do not report what you did not see.
- Do not try your change on real data, or from inside the repository.
- Do not bend your change to pass a check that is wrong. Say that the check is wrong, and why.

## Proof it is done

- Every check has what you did and what you saw, or why it was not tried.
- At least one check failed without your change, or you said why none can.

## If stuck

- No safe place, or a check needs the network or a real password? Do not go on. Ask with the ask-master skill.
- Trying a small change takes about 5 minutes. Much more than that: tell the master.
