# ADR: frontend stack and build

Status: Proposed, revision 2 (for review by ap-architect and ap-qa; the human approves through the PR) · Date: 2026-12-06 · Owner: ap-ux
Related: PRD M10, M11; K2, K4, K6, K7, K14; `docs/ux/design-system.md` §8; `docs/ux/wireframes.md` §0 (sign-in). The browser authentication model (one-time link, session cookie) is proposed for ADR-0002 by ap-architect, not decided here.

Revision 2 changes (ap-architect review, `ask_5f832eb9b6`): the build is no longer committed; the dependency-age rule is 14 days through pnpm; styles are class-only under CSP; the one-time link route is specified; stores and routes are keyed by project id. The accepted parts (Preact, strict TypeScript, Vite, pnpm, budgets, dependency list) are unchanged.

## Context

agentplane serves a localhost dashboard (PRD M10) from the daemon as static files (K6, M9). The dashboard is multi-project, has about 20 components, a realtime store fed by the event stream, forms with required notes, dialogs, tables and a tree. The legacy dashboard is one 2,600-line file with inline JavaScript and whole-region re-rendering, and it is not reusable (`inventory.md` §3).

Constraints:
- **Runtime is Python standard library only (K2).** The UI adds no Python dependency. Its only runtime is the browser.
- **End users never need Node (K6).** Installing a built wheel must not require Node. Building from a source checkout may need Node.
- **Typed (plan step 5, K7).** TypeScript in strict mode for all UI source.
- **Small footprint (plan step 5).** The Mac has about 12 GB free disk. `node_modules` must stay lean.
- **No network at runtime (M11).** No CDN, no web fonts, no analytics. The daemon sets a strict Content Security Policy.
- **Accessibility to WCAG 2.2 AA** (`design-system.md` §5), which favours plain DOM and well-known widget patterns.

## Options considered

| Option | Runtime size (min+gz, approx.) | Fit | Main cost |
|---|---|---|---|
| A. **Preact + TypeScript + Vite** | ~4 KB core, ~1–2 KB router | Small, React-compatible API, strict TS works well | Fewer components in the wider ecosystem than React |
| B. React + TypeScript + Vite | ~45 KB | Most familiar, largest ecosystem | Largest runtime and dependency tree for a 20-component app |
| C. Svelte + TypeScript + Vite | ~2–5 KB | Small output, compiled components | Less familiar to most contributors; compiler-specific test tooling |
| D. Lit (web components) + TypeScript + Vite | ~5 KB | Standards-based, no virtual DOM | Forms and keyed list updates need more hand-written code; fewer examples for the ARIA patterns we need |
| E. No framework: TypeScript + `tsc` only, hand-written DOM | 0 KB | No runtime dependency at all | We would write the diffing, routing and component model ourselves; highest risk of the same whole-page redraw problem |

## Decision

**Option A: Preact + TypeScript (strict) + Vite, pnpm, build in the wheel and in release CI.**

Concretely:
1. **Source** in `ui/` (TypeScript, JSX via Preact).
2. **Runtime dependencies:** `preact`, `preact-iso` (router only). No other runtime dependency without a note in this ADR's changelog.
3. **Dev dependencies:** `typescript`, `vite`, `@preact/preset-vite`, `vitest` with `jsdom`, and `axe-core` for accessibility tests. Any further dev dependency needs a changelog line here.
4. **Package manager: pnpm**, with a lockfile committed. CI uses `pnpm install --frozen-lockfile`. Its content-addressed store keeps `node_modules` small when several projects share a machine.
5. **Build output is not committed.** `src/agentplane/web/` is generated and listed in `.gitignore`.
   - **Wheels and release CI:** the release pipeline runs `pnpm build` before packaging, so the wheel contains `web/index.html` and its assets. End users install the wheel and never need Node.
   - **Wheel-content check (replaces the earlier drift job):** CI builds the wheel and fails if `web/index.html` is missing from it or if the UI build fails. There is no committed-output comparison.
   - **Source checkouts:** a developer runs `pnpm build` once in `ui/` (documented in `ui/README.md`) before the daemon can serve the dashboard. Without that step the daemon serves a plain "UI not built" page that names the command.
6. **Serving:** the daemon serves `src/agentplane/web/` as static files with the CSP in `design-system.md` §8. The Python side has no UI code beyond the static handler.
7. **Routing:** `preact-iso`, with the paths in `information-architecture.md` §2. No server-side rendering.
   - **Project-keyed routes (K14):** every project route begins with the project id (`/p/{project}/…`). A page reads the id from the route only; it never uses a remembered or default project.
   - **One-time link route:** the route `/pair` (or the path that `agentplane serve` prints) reads the one-time code from the URL, sends it once to the daemon's exchange endpoint, then removes the code from the address bar with `history.replaceState` **before** the first render. If the exchange fails, the page shows the expired-link message (`wireframes.md` §0) and no code is kept in memory or storage.
   - **Referrer-Policy: no-referrer** on every response, so the code cannot leak in a Referer header to any other origin.
8. **State:** one store per project, keyed by the explicit project id, fed by the event stream (`design-system.md` §6). Every page header shows the project name from the store. Plain TypeScript objects plus Preact signals only if measurement shows a need; default is no state library.
9. **Styles and CSP:** no inline `style` attributes and no `style` props in templates. Styling uses classes from the token file. Dynamic values (for example a width) are mapped to a fixed set of classes, not set inline. This keeps `style-src 'self'` true without `'unsafe-inline'`.

## Budgets (checked in CI)

| Budget | Limit |
|---|---|
| Initial JS (gzip) | 60 KB |
| Initial CSS (gzip) | 15 KB |
| `ui/node_modules` on disk | 300 MB |
| Runtime dependencies | 2 (`preact`, `preact-iso`) |
| Lint, type-check | 0 errors; TypeScript `strict: true`, `noUncheckedIndexedAccess: true` |
| Wheel contains `web/index.html` | Required (CI check) |
| Unit tests | Coverage gate set by ap-qa for `ui/src` (not the K7 gate on `src/agentplane`) |
| Accessibility | `axe-core` run on every page state in `wireframes.md`; 0 serious or critical violations |

## Dependency age rule

- **New dependency versions must be at least 14 days old** before they are adopted. This is enforced with pnpm's minimum release age setting.
- **Verification:** the exact option name depends on the pnpm version. It is verified when pnpm is pinned, and the pinned version is recorded in `ui/package.json`. Until then this ADR does not claim a specific option name.
- **Exceptions:** each exception (a security fix newer than 14 days, for example) is listed in this ADR with the package, version, reason and approver.

## Consequences

Positive:
- Runtime is small and the output is static; no Node at install or run time for wheel users.
- No build artifacts in git: no noisy diffs and no drift to police.
- Components and the store are testable in jsdom with Vitest; accessibility can be tested with axe.
- The API boundary (`/v1`) stays the contract, so the framework can be replaced later without changing the daemon.

Negative / accepted:
- Contributors who run from a source checkout need Node and pnpm, and run `pnpm build` once (see `ui/README.md`).
- Release CI must have Node. This is a CI cost, not an end-user cost.
- Preact's React compatibility is not used; if a React-only library is wanted later, it requires a new ADR.

## Alternatives rejected

- **React:** the runtime and dependency tree are larger than the app needs, and the budget above would be hard to keep.
- **Svelte:** attractive output, but the compiler and its test tooling add a second toolchain for a small team.
- **Lit:** a good fit for isolated components, but forms, keyed lists and the store would be written by hand, which is where the legacy dashboard's problems came from.
- **No framework:** lowest dependency count, but it recreates the hand-rolled rendering this rewrite exists to remove.
- **Committed build output (revision 1):** rejected in revision 2 on ap-architect's review; diffs would be noisy and drift would need a separate check.

## Open items

- Pinned pnpm version and the exact minimum-release-age option name: verified at pin time (see Dependency age rule).
- Browser authentication details (one-time link, session cookie, CSRF): ADR-0002, owned by ap-architect.

## Implementation plan (after approval)

1. Scaffold `ui/` with TypeScript strict, Vite build to `src/agentplane/web/`, one page ("Home" with the connection indicator), the wheel-content check, and the "UI not built" fallback page. No feature work.
2. Token file generated from `design-system.md` §2; a test compares the table with the generated CSS.
3. Components from `design-system.md` §3, each with unit tests and an axe check.
4. Pages in the order of `information-architecture.md` §9: Home, Overview, Tasks & gates, Talk, Tickets, Agents, Activity, Audit, Settings.
5. Realtime store and connection states (`design-system.md` §6), tested with a fake event stream.

Each step is its own PR, opened as a draft (K15).
