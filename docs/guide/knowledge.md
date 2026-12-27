# Lessons set aside for review

A lesson cites files of the repository. When what it cites changes, the lesson is marked `needs_review` and
agents no longer get it. Lines that only moved up or down in their file do not set it aside. A lesson that
cites a whole file is set aside by any change to that file.

Whoever may decide a lesson (see "Who may decide" below) can confirm one again after checking that it is still
true:

```sh
agentplane knowledge needs-review
agentplane --as <agent-id> knowledge restore --id <entry-id> --evidence src/app.py:10-14
```

Without `--evidence` the lesson's own references are read again. Entries are never edited: `restore` adds a new
active entry, which has a new id, and marks the old one `superseded`.

## Keep, merge, drop and retire

```sh
agentplane --as <agent-id> knowledge queue
agentplane --as <agent-id> knowledge keep --id <id> --rule useful --reason "It stops a known mistake."
agentplane --as <agent-id> knowledge merge --id <id> --into <entry-id> --rule duplicate --reason "Same rule."
agentplane --as <agent-id> knowledge drop --id <id> --rule one-task --reason "It is about one task only."
agentplane --as <agent-id> knowledge retire --id <entry-id> --rule outdated --reason "The code changed."
agentplane --as <agent-id> knowledge log
agentplane --as <agent-id> knowledge undo --id <action-id> --reason "It was still true."
```

`queue` lists proposals nobody decided and lessons that need a new check. A kept lesson reads
`WHEN ... DO ... BECAUSE ...`, has at most 45 words and cites a file of the repository. For a proposal in
another form, give `--lesson` with the wording and `--at path:start-end` with the evidence. `merge` keeps the
wording of the kept lesson and the evidence of both.

| Action | Rules |
|---|---|
| keep | `useful` |
| merge | `duplicate` |
| drop | `automatic`, `no-evidence`, `one-task`, `outdated`, `no-use`, `contradicts` |
| retire | `evidence-gone`, `outdated`, `contradicts` |

Who may decide:

- A master, the knowledge agent or you. Nobody decides a lesson they wrote.
- A lesson a master wrote may also be decided by the tester of its task: keep, merge, drop, retire and undo.
- Only you, at a terminal without `--as`: a lesson you wrote or kept, and a lesson that touches the rules. That
  is one that cites a file [work size](tasks-and-gates.md) counts as protected, your own `protected.paths` list
  included; or `skill.md`, `.claude`, `.cursor`, `.agentplane`, `standards`, stored data, roles, gates, sign-in,
  secrets or tokens, tests of these too.

Every action is recorded in `.agentplane/knowledge/lesson-actions.jsonl` with who, when, the rule and the
reason. Nothing is rewritten.

## Shown with a plan

`task submit-plan` answers with at most three kept lessons that fit the plan, and the reviewer and the tester see
the same ones in their `next:` lines. A lesson fits when it is kept, cites a file the plan changes and shares two
less common words with the plan. Each line names the lesson and says whether an agent or you wrote it. They are
advice, not rules.

Lesson titles are not part of the start pack. `agentplane --as <agent-id> context --module <name> --section
knowledge` prints the lessons of a module.
