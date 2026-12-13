# Change notes

Each pull request adds one file here, `changes/<name>.md`, and does not edit `CHANGELOG.md`.

```
kind: fixed
A new agent starts listening at once instead of reading the whole history.
```

- The first line is `kind:` with `added`, `changed`, `fixed`, `removed` or `none`.
- The lines below become one changelog entry.
- Use `none` when users see no difference, and say why on the next line.

Check: `python3 .github/scripts/changes.py check --base origin/main`
