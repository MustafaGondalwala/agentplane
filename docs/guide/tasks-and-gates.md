# Tasks and gates

A task moves through these states:

`intake` → `planning` → `plan_review` (**Gate 1**) → `in_progress` → `in_review` → `final_gate`
(**Gate 2**) → `done`

You, the human, decide both gates, unless you let [the master approve small work](#when-the-master-may-approve). Gate 1 approves the plan before any code is written. Gate 2 approves
the finished work after a code review and a QA test have both passed (recording `submit-qa` also sets
the QA verdict on linked pull requests, and Gate 2 is held back with `next:` instructions while any
linked pull request is a draft, has failing CI, or lacks a current QA pass). Cancelling a task closes any
pending gates on it, and a gate decision is refused when the task is no longer in that gate's state.

## Commands

```sh
agentplane task list
agentplane task show --id <task_id>
agentplane task board
agentplane task pending-gates
```

`task list`, like `thread list`, `ticket concerns`, `knowledge queue` and `knowledge log`, prints one
line for each item and at most 50 of them, and says how many it left out. `--json` prints the whole rows.
`agent list` shows the agents at work; `agent list --all` shows every agent.

`task board` lists open tasks with the paths they hold; add `--json` for the whole board.

`create`, `assign`, `submit-plan`, `submit-work`, `submit-review` and `submit-qa` advance a task. They act
as the agent named by `--as`. Only a `master` or the human can assign a task. This command, like every
other, accepts `--as human` only at an interactive terminal.

There is no command to decide a gate: you do that on the [dashboard](dashboard.md).

The `next:` line for a worker on a task names the task and the check in the approved plan that proves it is done. When a review or QA sends the work back, the line says who sent it back and why.

## Take a task over

```sh
agentplane handover --task <task_id>
```

It prints the state, plan, verdicts, open threads, pull request and what git says about the work, in at
most 4000 characters (`--json` has everything). It changes nothing and works when the assignee is gone.
What the board never recorded prints as `unknown`: the branch and commit are recorded by `submit-work`.
A checkpoint of the assignee is shown apart, as a claim.

## One task from start to end

Register `master`, `core-1` and a QA agent `qa-1` as in [Run two chats](two-chats.md).

Create the task and assign it. The output of `create` contains `task_id`. `--for-you` is what you read: at
most three sentences on what the task gives you, why it matters and how you will know it works, in at most 400 characters and with no file
names or ids. `--description` holds the steps for the agent.

```sh
agentplane --as master task create --title "Add CSV export" --for-you "You can open your rows in a spreadsheet." \
  --description "Export the rows" --role core
agentplane --as master task assign --id <task_id> --assignee core-1 --reviewer qa-1 --qa qa-1
```

The assignee submits a plan. All of these options are needed. `try` says how a user would try the
change: 1 to 5 checks of what to do and what to expect, at least one with wrong, empty or repeated
input (`"input": "wrong"`). A plan that changes only documents may give `"try_skip": "why"`
instead. The checks are numbered in the plan file that Gate 1 is about.

```sh
agentplane --as core-1 task submit-plan --id <task_id> \
  --summary "Add an export command that writes CSV" \
  --steps-json '["Write the writer","Add a test"]' \
  --inputs-json '["rows"]' --outputs-json '["export.csv"]' \
  --test-plan-json '["unit test for quoting"]' \
  --risks-json '["A comma in a value could split a column"]' \
  --parts-json '{"for_you": "You can open your rows in a spreadsheet.",
    "notice": "A new export command.",
    "risk_and_undo": "A file could open wrong; revert the change.",
    "proof": "A test that reads the file back.",
    "not_included": "Other file formats.",
    "try": [{"do": "Export with no rows.", "expect": "A file with the header only.",
             "input": "wrong"}]}' \
  --files src/export.py tests/test_export.py
```

**Gate 1:** open the dashboard, go to the Gate centre and approve, request changes or reject. The task is
then `in_progress` if you approved it.

Work that was sent back needs a new commit before it can be handed in again. If nothing needs to change,
make an empty commit that says why (`git commit --allow-empty`).

The assignee submits the work. The knowledge report is required: send candidates, or say why there are
none.

```sh
agentplane --as core-1 task submit-work --id <task_id> --summary "Export is done" \
  --files src/export.py --tests "1 passed" \
  --knowledge-json '{"candidates":[],"none_reason":"routine change","used":[]}'
```

`submit-work` checks the checkout of the assignee with git: its registered worktree, else
`.worktrees/<agent>`, when that is the top of a git worktree of the repository; else the repository itself.
When the worktree has no changes and the repository has changes to files of the plan or of `--files`, the
work was done in the repository, and that is checked. Run it inside another worktree of the repository and
that one is checked as well, when it holds changes to files of the plan or of `--files`: a file outside the
plan is refused in either. What the assignee's checkout already held when the plan was approved does not
count. A refusal names each folder and branch with a file it refused. A checkout of the assignee that has lost its
`.git` file is refused, not skipped: `git worktree repair <folder>` restores the file. It looks at what was committed since the branch left main,
and at staged, unstaged and untracked files; ignored files do not count. It refuses the work when a changed
file is not in the approved plan, or is missing from `--files`, and lists those files. A plan entry may name
a directory, also as `dir/**`. A deleted file counts as changed, and a rename counts as both paths. A project without git
is not checked. A repository without a commit is compared with the hashes of all files recorded at Gate 1, or warns when
none were recorded. Untracked files that tools generate do not count: `__pycache__`, `node_modules`, `.venv`,
`dist`, `build`, `vendor` and the other folders `agentplane scan` leaves out, `.DS_Store`, `.coverage` and
`.pyc` files. A new source file in a folder named `build`, `dist` or `vendor` is therefore not checked until
git tracks it. Where no `origin/HEAD`, `main` or `master` branch
shares history with `HEAD`, the commit recorded at Gate 1 is used; without one, the result warns that
commits were not checked. An untracked `.claude/settings.local.json` never counts, and neither do the
`.agentplane/knowledge/*.jsonl` files, which the plane writes itself. A project that works on another
long-lived branch, such as `develop`, has the repository on it when Gate 1 is approved: a checkout on a
different branch is then compared with that one too. Work that is already merged is checked by the files of
its pull request: link it with `task link-pr` first. When `--files` is given and not one of those files
shows as changed, the work is refused: run `submit-work` inside the worktree that holds it. Undo only changes you made yourself; if you did not make one,
do not touch it, ask the master.
A project in a subfolder of a repository is checked within that folder only.

In a checkout on `main`, a commit that `git pull` or a merge brought in from origin does not count, so a
normal pull does not block a hand-in. This has a limit: an unplanned commit under another committer email,
or one that arrived through a merged branch, is not counted, also when the worker made it. Review and QA
still see it. A commit the reflog shows was made in that checkout counts, and so does one with the
checkout's `user.email` that sits straight on the origin branch, not merged into it. Without a reflog every
commit counts.

Some changes are not counted against the worker:

- A file that was already changed when Gate 1 was first approved, while its content stays the same. The
  approval records those files and the commit the checkout was at.
- A file outside the plan that the approved plan of another task covers, when that task was still being
  worked on after this task's first Gate 1 approval. A cancelled task never counts.

For work committed directly on `main` or `master`, the comparison starts at the recorded commit.

To widen a plan, the assignee runs `submit-plan` again while the task is `in_progress`. This opens a new
Gate 1. Approval puts the new plan in force, and the files of every approved plan stay allowed; a rejection or
a request for changes keeps the earlier one.

When a plan names a file that another unfinished task also plans, approved or waiting at Gate 1, the plan
carries a warning that names that task. It is not refused. You see it on the task page and in the plan file.
It is worked out when the plan is submitted, so of two plans the later one carries it.

Two reviews follow. Neither can come from the assignee, and the agent that records one must be
registered. The code review comes from the task's `--reviewer`; a task without one accepts any other
registered agent. The QA test comes from the task's `--qa` agent, or from the `qa_agent` setting when the
task names none. With neither, only the human can record it. `--verdict` is `pass`, `fail` or
`changes_requested`; anything but `pass` sends the task back to `in_progress`.

```sh
agentplane --as qa-1 task submit-review --id <task_id> --verdict pass --summary "Reviewed the diff"
agentplane --as qa-1 task submit-qa --id <task_id> --verdict pass --head <sha> --summary "Ran the tests"
```

A reviewer can propose one lesson with a pass, so that another task does not repeat the mistake. When the
task was sent back before, the reviewer's `next:` line shows why. Nothing is proposed without the option.

```sh
agentplane --as qa-1 task submit-review --id <task_id> --verdict pass --summary "Reviewed" \
  --lesson "WHEN you change a guard DO try the bypass BECAUSE QA tries it first" --at src/guard.py:10-14
```

The lesson becomes a proposal in `.agentplane/knowledge/candidates.jsonl`, not a kept lesson: no agent
sees it until the master keeps it after its checks. `--at` names lines of the reviewed commit, or of the
checkout when it has no such file there; the proposal carries the hash of those lines, so a later check sees
whether they changed. A lesson with the same `WHEN ... DO` as a kept lesson or a waiting proposal is not
added again; the verdict is still recorded.

When non-closed pull requests with a `head_sha` are linked, `submit-qa` requires `--head` to match the linked head (exact or unambiguous >=7-character prefix, which is stored as the full linked head).

A pull request can also be linked after the QA test. A pass recorded with `--head` for that commit is then
applied to it. If the pass named no commit or another one, `link-pr` says the head has no verdict and tells
the tester to record one with `task pr-verdict`. Pass `--head` to `submit-qa` even when nothing is linked yet.

A tester who finds a fault while the result waits at Gate 2 sends it back with `task submit-qa --verdict fail`,
or with `task pr-verdict --verdict FAIL` on the linked head. Either withdraws the waiting approval and returns
the task to `in_progress`. After `pr-verdict`, `submit-qa --verdict fail` may still follow, to say why. Before
Gate 2 is waiting, a FAIL on the pull request holds the gate back and does not move the task.

**Gate 2:** open the dashboard, go to the Gate centre and approve. A task with no linked pull request can be
approved. When pull requests are linked, the dashboard blocks approval until each open or merged one is a
ready (not draft) pull request with passing CI and a QA PASS on its current head (pending or unknown CI also
blocks unless the project setting `ci.enabled` is set to `false`; failing CI always blocks), and it blocks
approval when every linked pull request is closed; the reasons are listed next to the approve button.
When `--ci` is omitted, `task link-pr` reads CI status from GitHub via `gh` when it is installed.

## When the master may approve

The permission is off in every new project. You switch it on from the dashboard. When the permission is on,
the master may approve small work. The master then runs
`agentplane --as <master> task master-approve --id <task>` on a waiting gate. It approves only when every
check below passes. It never rejects. When the permission is approve and merge, the master then runs
`agentplane --as <master> task merge --id <task>`. Gate 2 stores the approved pull request head.
That command merges only the commit approved at Gate 2,
after a trial merge with main and `merge.check`. An older approval with no stored head is refused: merge the pull request on the host, then run this command again so it is recorded. The master may not merge big work or its own work. Without git or a pull request, or when the permission is
not approve and merge, the merge stays with you. Otherwise the command names each failed check, the gate
stays yours, and Home shows the first reason.

| Check | Plan (Gate 1) | Result (Gate 2) |
|---|---|---|
| The permission is on, and the caller is a registered agent of tier `master` | yes | yes |
| The master is not the worker of the task and wrote no plan of it | yes | yes |
| Small: at most 5 files outside tests and docs, no protected file | yes | yes |
| At most 300 changed lines, no unplanned file, nothing deleted | | yes |
| The plan check passed in full, and no other open plan names the same file | yes | |
| No changed plan still waits at Gate 1 | | yes |
| A code review and a test passed since the hand-in, by two agents who are not the worker; the test is not the master's | | yes |
| Exactly one open pull request, marked ready, its remote head equal to the commit both of them named (`--head`) | | yes |
| CI passed on that commit and was recorded by someone other than the worker and the master; `ci.enabled` is on | | yes |

The size of a result is measured from the tested commit and the main branch of `origin`, not from a checkout.
A file counts as a test when it is named like one and the plan names it, or when it is under `tests/` or
`test/` at the top of the repository. What cannot be measured counts as failed: no `origin`, a commit that is
not here, a remote that does not answer or does not publish `refs/pull/<n>/head` (GitHub does).

**Limits.** Verdicts and CI results are what agents recorded, and any process of your user can name itself
the master. The permission protects against mistakes, not against an agent that sets out to get around it.

**Send back.** Home lists what the master approved and merged in the last 7 days. Send back returns a plan to planning
or a result to its worker. On merged work, Send back opens a revert pull request for you to approve. Main is not rewritten. If the merge commit cannot be found with certainty, the send back is recorded and Home says that no revert pull request was opened. If main cannot be checked, the send back is recorded and Home says so, so you can revert by hand if the work was merged. If the work is in main but the revert pull request cannot be opened, nothing is recorded and Send back can be pressed again. That note stays on Home after a reload.

A moved head or a trial-merge conflict puts the done task back with its worker. The work is tested again. If the content changed, Gate 2 opens again and shows only the difference from the last approved commit. After a merge, `merge.check` runs on main. If it fails, a worker is ordered to open a revert pull request, you are told in one sentence, and the master's permission switches off.

Blocking, unblocking and cancelling a task have no command. They are the `block`, `unblock` and `cancel`
routes under `/tasks/<task_id>/actions/` in the daemon's HTTP API.

Reassigning a task to a different assignee records the previous owner's folder, branch, last commit and
uncommitted files on the `task.reassigned` event without moving or deleting the old folder.
`agentplane handover --task <task_id>` displays those details, and the new owner's `next:` line points
to them so work can continue where it left off. After more than one change of owner, `handover` shows
up to three earlier owners that have a folder or a branch, newest first; the `next:` line names the
newest and says how many more there are.

## Files and research on a task

Every task has a folder, `.agentplane/artifacts/<task>/`, with its plans and verdicts. Add to it with one command:

```
agentplane --as <id> task attach --id <task> --file notes.md
agentplane --as <id> task attach --id <task> --link <url> --title "Design" --snapshot design.png
```

A link gets a dated copy of the snapshot file, so the result stays readable when the page changes. Files stay on this machine and are ignored by git. Nothing is overwritten.

## When a task waits for a reviewer

The daemon sweeps every project every 10 seconds (`agentplane serve --interval`). When a task is in `in_review` and still lacks a code review or a QA test, the controller adds an item `<task>:code_review` or `<task>:qa_test` to its plan. It names the agent that may record that verdict, using the same rules as `task submit-review` and `task submit-qa`. QA by the code reviewer waits until the review has passed.

- After 5 minutes the controller wakes that agent. The wake message names the task, so the agent's `next:` line prints the exact command. Change the wait with the setting `controller_review_wait_min`.
- Repeats follow the usual cooldown (`controller_nudge_cooldown_min`) and escalation (`controller_max_nudges`). A master that is nudged this many times without acting is escalated to the human.
- A verdict that no agent may record is shown as `waiting_human` and nobody is nudged: the human runs the command in their own terminal.
- If the agent who must act has no listener, a nudge would wake nobody. The human gets an `alert.raised` alert instead.

A new submit or a new verdict starts a new wait with a fresh nudge and escalation count, so a reworked task is nudged again. The human is alerted about a dead listener at most `controller_max_nudges` times per wait, and again after the listener has come back and gone down once more.

A ready pull request without a QA PASS on its head brings its worker at most `controller_max_nudges`
reminders, each wait twice the one before, and one escalation. A new head or verdict starts them again.

The wait for QA starts again when the code review passes. The master is a registered master-tier agent (for example `master-1`), not the `master_address` alias. With
more than one, it is the master that created the task when that one is live (not offline, stale or
quarantined), else the live master active most recently. With none live, it is the one active most recently
that is not offline or quarantined, and the first registered one only when no activity is known. A verdict of the other
kind starts a new cycle for a still-pending item, so its nudge and escalation counts restart.

An agent counts as listening for 10 minutes after its listener ends, because a listener ends on every wake.
One that ran a command in the last 10 minutes is not shown as offline and is not flagged as deaf or stale.
So a listener that really died is noticed after 10 minutes.

Each agent shows one status: `working`, `waiting`, `not reachable` or `gone` (ADR 0004). A `deaf` or `stale` alarm wakes the master at once only when the quiet agent blocks someone: a question to it has no answer, or it owes a review or a test. The others arrive as one summary, at most every 30 minutes. A `gone` agent that blocks nobody raises none.

An agent with no open work (no unfinished task or ticket, no verdict owed) is not flagged as stale, even when its listener is down. An open thread does not count as work here; a thread whose receiver has no listener is still reported by the controller's inbox rule.
