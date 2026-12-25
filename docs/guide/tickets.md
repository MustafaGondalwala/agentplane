# Tickets

Tickets track defects, with a separate step where QA verifies the fix.

`reported` → `triaged` → `assigned` → `fixing` → `fixed` → `verified` → `closed`

A ticket can also be `deferred` (parked until a later release) and can return to `triaged` with no owner.

## Set the QA agent

```sh
agentplane agent register --id qa-1 --role qa
agentplane settings set qa_agent qa-1
```

Only the human can set `qa_agent`: run that command at an interactive terminal, or use a dashboard session.
Any agent with role `qa`, any `master`, the `qa_agent` or a human can report a ticket or accept a concern.
Only the `qa_agent` or a human can verify or decline. Only a `master` or a human can triage and assign.

## Concerns

Any agent can raise a concern:

```sh
agentplane --as core-1 ticket raise-concern --title "Parser drops the last line" --body "Seen with no final newline"
```

It shows up in the QA agent's `sync` output and on the dashboard's Tickets page. Accepting it files a
ticket:

```sh
agentplane --as qa-1 ticket concerns
agentplane --as qa-1 ticket accept-concern --id <concern_id> --severity minor
```

`ticket decline-concern --id <concern_id> --reason "..."` closes it without a ticket.

## A ticket with a task

`ticket promote --id <ticket_id> --for-you "<at most three short sentences for the human>"` opens the task.
After `ticket promote`, the ticket follows its task and you work on the task, not on the ticket:

| Task | Ticket |
|---|---|
| assigned or waiting at Gate 1 | `assigned`, owned by the task's assignee |
| in progress, in review or waiting at Gate 2 | `fixing` |
| Gate 2 approved | `fixed`; QA is woken to verify it on `main` |
| cancelled or rejected | `triaged` again, with no owner and no task |

While the task is open the ticket sends no reminders, and `assign`, `start`, `eta` and `fixed` are refused.
QA still verifies and the master still closes. If QA fails the fix, the owner repairs it on the ticket.

## The ticket lifecycle

An owned ticket stays in `sync` until it is finished. It ends a `listen` only while the owner has not acted on it, after its ETA passes, or after someone else acts on it.

Only listing and showing have commands:

```sh
agentplane ticket list
agentplane ticket show --id <ticket_id>
```

The other steps use the daemon's HTTP API. Define this helper in the shell (the project id is shown by
`agentplane project list`):

```sh
TOKEN=$(sed -n 's/^bearer_token = "\(.*\)"/\1/p' ~/.config/agentplane/config.toml)
API=http://127.0.0.1:8766/v1/projects/<project_id>
post() { curl -sS -X POST "$API$1" -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' -d "$2"; echo; }
```

```sh
# QA reports; evidence is required. Severity: blocker, major, minor or trivial.
post /tickets '{"actor":"qa-1","title":"Parser drops the last line","severity":"major","evidence":["src/parser.py: the loop stops one line early"]}'

# master triages and assigns
post /tickets/<ticket_id>/actions/triage '{"actor":"master","root_cause":"off by one","acceptance":["last line is kept"]}'
post /tickets/<ticket_id>/actions/assign '{"actor":"master","owner":"core-1"}'

# the owner starts with an ETA in minutes, then reports the fix
post /tickets/<ticket_id>/actions/start '{"actor":"core-1","eta_minutes":15}'
post /tickets/<ticket_id>/actions/fixed '{"actor":"core-1","note":"Fixed the bound, ran the tests","knowledge":{"candidates":[],"none_reason":"small fix","used":[]}}'

# QA verifies; "passed": false sends it back to the owner
post /tickets/<ticket_id>/actions/verify '{"actor":"qa-1","passed":true,"note":"Re-ran the failing case"}'

post /tickets/<ticket_id>/actions/close '{"actor":"master"}'
```

The owner can post a new ETA with the `eta` action. `reject` takes a `reason`.

### Unassign and defer

A `master` or a human can take a ticket back from its owner with `unassign` (from `assigned` or `fixing`). The ticket returns to `triaged` with no owner, so no one is shown as working on it.

`defer` parks a ticket until a later release. It needs a `reason`, which is kept in the ticket's history. A deferred ticket has no owner, sends no reminders, and is counted apart from open tickets on Home (`tickets_deferred`). A deferred ticket that is linked to a task still follows its task. To bring it back, `triage` it again: it returns to `triaged`.

Both actions are refused while the ticket follows a task that is still open; work on the task instead.

```sh
agentplane ticket unassign --id <ticket_id> --note "owner left"
agentplane ticket defer --id <ticket_id> --reason "after 1.1"
```

Over REST: `post /tickets/<ticket_id>/actions/unassign` and `post /tickets/<ticket_id>/actions/defer '{"actor":"master","reason":"..."}'`.
