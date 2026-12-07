# agentplane UI

Frontend source for the `agentplane` localhost dashboard (`Preact` + strict `TypeScript` + `Vite`).

## Prerequisites (source checkouts)

End users installing from a built Python wheel do not need Node. When running from a source checkout, install dependencies and build the static bundle once:

```bash
cd ui
pnpm install --frozen-lockfile
pnpm build
```

This writes the static bundle to `src/agentplane/web/` (gitignored).

## Scripts

- `pnpm dev` — start the Vite dev server
- `pnpm build` — build production static assets into `src/agentplane/web/`
- `pnpm typecheck` — run TypeScript (`strict: true`, `noUncheckedIndexedAccess: true`)
- `pnpm test` — run unit and `axe-core` accessibility tests with Vitest

## Supply-chain policy

`pnpm-workspace.yaml` enforces `minimumReleaseAge: 20160` (14 days in minutes) per `docs/adr/frontend-stack.md`.
