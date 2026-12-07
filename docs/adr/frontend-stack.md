# ADR: frontend stack and build

Status: Proposed (for review by ap-architect and ap-qa; the human approves through the PR) · Date: 2026-12-06 · Owner: ap-ux
Related: PRD M10, M11; K2, K4, K6, K7; `docs/ux/design-system.md` §8; `docs/ux/wireframes.md` §0 (sign-in). The browser authentication model (one-time link, session cookie) is proposed for ADR-0002 by ap-architect, not decided here.

## Context

agentplane serves a localhost dashboard (PRD M10) from the daemon as static files (K6, M9). The dashboard is multi-project, has about 20 components, a realtime store fed by the event stream, forms with required notes, dialogs, tables and a tree. The legacy dashboard is one 2,600-line file with inline JavaScript and whole-region re-rendering, and it is not reusable (`inventory.md` §3).

Constraints:
- **Runtime is Python standard library only (K2).** The UI adds no Python dependency. Its only runtime is the browser.
- **End users never need Node (K6).** Installing from a built wheel must not require Node. Building from source is allowed to need Node.
- **Typed (plan step 5, K7).** TypeScript in strict mode for all UI source.
- **Small footprint (plan step 5).** The Mac has about 12 GB free disk. `node_modules` must stay lean.
- **No network at runtime (M11).** No CDN, no web fonts, no analytics. The daemon sets a strict Content Security Policy.
- **Accessibility to WCAG 2.2 AA** (`design-system.md` §5), which favours plain DOM and well-known widget patterns.

## Options considered

| Option | Runtime size (min+gz, approx.) | Fit | Main cost |
|---|---|---|---|
| A. **Preact + TypeScript + Vite** | ~4 KB core, ~1–2 KB router | Small, React-compatible API, strict TS works well | Fewer components in the wider ecosystem than React; compat aliases needed for some libraries (we will not use any) |
| B. React + TypeScript + Vite | ~45 KB | Most familiar, largest ecosystem | Largest runtime and dependency tree for a 20-component app |
| C. Svelte + TypeScript + Vite | ~2–5 KB | Small output, compiled components | Less familiar to most contributors; compiler-specific test tooling |
| D. Lit (web components) + TypeScript + Vite | ~5 KB | Standards-based, no virtual DOM | Forms and keyed list updates need more hand-written code; fewer examples for the ARIA patterns we need |
| E. No framework: TypeScript + `tsc` only, hand-written DOM | 0 KB | No runtime dependency at all | We would write the diffing, routing and component model ourselves; highest risk of the same whole-page redraw problem |

## Decision

**Option A: Preact + TypeScript (strict) + Vite, with a committed static build.**

Concretely:
1. **Source** in `ui/` (TypeScript, JSX via Preact).
2. **Runtime dependencies:** `preact`, `preact-iso` (router only). No other runtime dependency without a note in this ADR.
3. **Dev dependencies:** `typescript`, `vite`, `@preact/preset-vite`, `vitest` with `jsdom`, and `axe-core` for accessibility tests. Any further dev dependency needs a line in this ADR's changelog.
4. **Package manager: pnpm**, with a lockfile committed. Its content-addressed store keeps `node_modules` small when several projects share a machine. CI uses `pnpm install --frozen-lockfile`.
5. **Build output:** `pnpm build` writes to `src/agentplane/web/`. The output is **committed**, so a checkout works without Node. A CI job `web-drift` rebuilds the UI and fails if the committed output differs. Source changes that do not change output are a review question for ap-architect.
6. **Serving:** the daemon serves `src/agentplane/web/` as static files with the CSP from `design-system.md` §8. The Python side has no UI code beyond the static handler.
7. **Routing:** `preact-iso` with the paths in `information-architecture.md` §2. No server-side rendering.
8. **State:** one store per project, fed by the event stream (`design-system.md` §6). Plain TypeScript objects plus Preact signals only if measurement shows a need; default is no state library.

## Budgets (checked in CI)

| Budget | Limit |
|---|---|
| Initial JS (gzip) | 60 KB |
| Initial CSS (gzip) | 15 KB |
| `ui/node_modules` on disk | 300 MB |
| Runtime dependencies | 2 (`preact`, `preact-iso`) |
| Lint, type-check | 0 errors; TypeScript `strict: true`, `noUncheckedIndexedAccess: true` |
| Unit tests | Coverage gate set by ap-qa for `ui/src` (not the K7 gate on `src/agentplane`) |
| Accessibility | `axe-core` run on every page state in `wireframes.md`; 0 serious or critical violations |

## Consequences

Positive:
- Runtime is small and the output is static; no Node at install or run time.
- Components and the store are testable in jsdom with Vitest; accessibility can be tested with axe.
- The API boundary (`/v1`) stays the contract, so the framework can be replaced later without changing the daemon.

Negative / accepted:
- **Committed build output makes diffs noisy.** Mitigation: the drift check; output files are kept stable by Vite's content hashing and sorted assets. ap-architect should confirm this is acceptable versus building only in release CI.
- Contributors need Node and pnpm to change the UI. This is documented in `ui/README.md` (to be written at implementation).
- Preact's React compatibility is not needed; if a React-only library is wanted later, it requires a new ADR.

## Alternatives rejected

- **React:** the runtime and dependency tree are larger than the app needs, and the budget above would be hard to keep.
- **Svelte:** attractive output, but the compiler and its test tooling add a second toolchain for a small team.
- **Lit:** a good fit for isolated components, but forms, keyed lists and the store would be written by hand, which is where the legacy dashboard's problems came from.
- **No framework:** lowest dependency count, but it recreates the hand-rolled rendering this rewrite exists to remove.

## Not decided here (open)

- Whether the built output is committed (decided above as yes) or built only in release CI: **for ap-architect**.
- Whether `pnpm` is acceptable on every contributor machine, or `npm` is preferred: **for ap-architect**.
- Minimum age for newly released dependency versions before adoption (a common supply-chain rule of about two weeks): **for ap-architect and the human**.

## Implementation plan (after approval)

1. Scaffold `ui/` with TypeScript strict, Vite build to `src/agentplane/web/`, one page ("Home" with the connection indicator) and the drift check. No feature work.
2. Token file generated from `design-system.md` §2; a test compares the table with the generated CSS.
3. Components from `design-system.md` §3, each with unit tests and an axe check.
4. Pages in the order of `information-architecture.md` §9: Home, Overview, Tasks & gates, Talk, Tickets, Agents, Activity, Audit, Settings.
5. Realtime store and connection states (`design-system.md` §6), tested with a fake event stream.

Each step is its own PR, opened as a draft (K15).
