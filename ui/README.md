# agentplane UI

Frontend source for the `agentplane` localhost dashboard (`Preact` + strict `TypeScript` + `Vite`).

## Build

End users do not need Node: the built bundle is committed in `src/agentplane/web/`. **A PR that changes
anything the build reads in `ui/` must rebuild it and commit the result in the same PR**, or the `check`
job fails:

```bash
cd ui
pnpm install --frozen-lockfile
pnpm build
```

This writes the static bundle to `src/agentplane/web/`; run `git add -A ../src/agentplane/web`. Do not edit
those files by hand. On a conflict in them, merge `origin/main`, run `pnpm build` again and commit that.

## Scripts

- `pnpm dev` — start the Vite dev server
- `pnpm build` — build production static assets into `src/agentplane/web/`
- `pnpm typecheck` — run TypeScript (`strict: true`, `noUncheckedIndexedAccess: true`)
- `pnpm test` — run unit and `axe-core` accessibility tests with Vitest

## Supply-chain policy

`pnpm-workspace.yaml` enforces `minimumReleaseAge: 20160` (14 days in minutes) per `docs/adr/frontend-stack.md`.
