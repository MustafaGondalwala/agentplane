# Lessons set aside for review

A lesson cites files of the repository. When what it cites changes, the lesson is marked `needs_review` and
agents no longer get it. Lines that only moved up or down in their file do not set it aside. A lesson that
cites a whole file is set aside by any change to that file.

The master, the agent named by the `knowledge_agent` setting, or you can confirm one again after checking that it
is still true:

```sh
agentplane knowledge needs-review
agentplane --as <agent-id> knowledge restore --id <entry-id> --evidence src/app.py:10-14
```

Without `--evidence` the lesson's own references are read again. Entries are never edited: `restore` adds a new
active entry, which has a new id, and marks the old one `superseded`.
