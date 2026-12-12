# Tasks and gates

A task moves through these states:

`intake` → `planning` → `plan_review` (**Gate 1**) → `in_progress` → `in_review` → `final_gate`
(**Gate 2**) → `done`

You, the human, decide both gates. Gate 1 approves the plan before any code is written. Gate 2 approves
the finished work after a code review and a QA test have both passed.

## What has no command yet

The command line can only read tasks:

```sh
agentplane task list
agentplane task show --id <task_id>
agentplane task board
agentplane task pending-gates
```

Creating and advancing a task goes through the daemon's HTTP API. Define this helper in the shell (the
project id is shown by `agentplane project list`):

```sh
TOKEN=$(sed -n 's/^bearer_token = "\(.*\)"/\1/p' ~/.config/agentplane/config.toml)
API=http://127.0.0.1:8766/v1/projects/<project_id>
post() { curl -sS -X POST "$API$1" -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' -d "$2"; echo; }
```

The token can do everything, **including deciding gates**. The daemon takes `decided_by` on trust, and
the token is in `.mcp.json`, where your agents can read it. The gates are a process your agents agree to
follow, not a security boundary.

## One task from start to end

Register `master`, `core-1` and a QA agent `qa-1` as in [Run two chats](two-chats.md).

Create the task and assign it. The reply contains `task_id`.

```sh
post /tasks '{"title":"Add CSV export","description":"Export the rows","role":"core","created_by":"human"}'
post /tasks/<task_id>/actions/assign '{"assignee":"core-1","reviewer":"qa-1","qa_agent":"qa-1","assigned_by":"master"}'
```

The assignee submits a plan. All of these fields are needed.

```sh
post /tasks/<task_id>/actions/submit-plan '{"author":"core-1","summary":"Add an export command that writes CSV","steps":["Write the writer","Add a test"],"inputs":["rows"],"outputs":["export.csv"],"test_plan":["unit test for quoting"],"files_to_touch":["src/export.py","tests/test_export.py"]}'
```

**Gate 1:** open the [dashboard](dashboard.md), go to the Gate centre and approve, request changes or
reject. The task is then `in_progress` if you approved it.

The assignee submits the work. `knowledge` is required: send candidates, or say why there are none.

```sh
post /tasks/<task_id>/actions/submit-work '{"author":"core-1","summary":"Export is done","changed_files":["src/export.py"],"test_summary":"1 passed","knowledge":{"candidates":[],"none_reason":"routine change","used":[]}}'
```

Someone other than the assignee records both reviews. `verdict` is `pass`, `fail` or
`changes_requested`; anything but `pass` sends the task back to `in_progress`.

```sh
post /tasks/<task_id>/actions/submit-review '{"reviewer":"qa-1","kind":"code_review","verdict":"pass","summary":"Reviewed the diff"}'
post /tasks/<task_id>/actions/submit-review '{"reviewer":"qa-1","kind":"qa_test","verdict":"pass","summary":"Ran the tests"}'
```

**Gate 2:** the dashboard can request changes or reject, but its Approve button stays disabled with
`Gate 2 needs at least one pull request`, because the daemon does not serve pull request records yet.
Check the work and the pull request yourself, then approve from your own terminal:

```sh
agentplane task pending-gates          # shows the gate_id
post /gates/<gate_id>/actions/decide '{"decision":"approved","decided_by":"human","note":""}'
```

`decision` is `approved`, `changes_requested` or `rejected`. Approving Gate 2 marks the task `done`; it
does not merge anything.

Related routes under `/tasks/<task_id>/actions/`: `block`, `unblock` and `cancel`.
