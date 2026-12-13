# Design system

Status: draft for review · Owner: ap-ux · Reviewers: ap-qa (accessibility gates), ap-architect (stack), ap-product (copy and states)
Inputs: `inventory.md`, `information-architecture.md`, `wireframes.md`

Section numbers are referenced from `inventory.md` (§4 confirmation rules) and `information-architecture.md` (§5 realtime). Keep them stable.

## 1. Principles

1. **Text first.** Every status, state and mode has a text label. Colour and icons reinforce the text; they never carry it alone.
2. **Calm by default.** The dashboard is read most of the time. Strong colour is reserved for things that need a human now.
3. **Show the project.** The project name is in every header and page title. Confirm dialogs name the project.
4. **No surprises on update.** Live updates never move focus, reset a filter or discard typed text.
5. **Same meaning, same place.** A status pill always means the same thing, and actions sit in the same place on every page.

## 2. Tokens

Tokens are CSS custom properties on `:root`. Dark values replace light values under `prefers-color-scheme: dark`, and a manual `data-theme` attribute on `<html>` overrides the system setting (`light` or `dark`). The manual choice is a UI preference and may be kept in `localStorage`. The only other value stored there is the CSRF token (ADR-0002).

### 2.1 Colour

All text pairs were measured with the WCAG 2.x relative-luminance formula. Required: 4.5:1 for text, 3:1 for UI components and focus indicators.

| Token | Light | Dark | Use |
|---|---|---|---|
| `--bg` | `#F7F8FA` | `#0B0F14` | Page background |
| `--surface` | `#FFFFFF` | `#111827` | Cards, tables |
| `--surface-2` | `#EEF1F5` | `#1F2937` | Table header, hover, selected row |
| `--border` | `#7A8491` | `#6B7280` | Dividers, input borders (UI, 3:1) |
| `--text` | `#111827` | `#F3F4F6` | Body text |
| `--text-muted` | `#4B5563` | `#9CA3AF` | Secondary text, timestamps |
| `--accent` | `#1D4ED8` | `#60A5FA` | Primary actions, links, focus ring |
| `--ok` | `#166534` | `#4ADE80` | Passed, approved, up |
| `--warn` | `#92400E` | `#FBBF24` | Attention, deaf, stale, ETA passed |
| `--danger` | `#B91C1C` | `#F87171` | Failed, rejected, down, destructive |
| `--info` | `#075985` | `#7DD3FC` | Informational, live connection |
| `--focus` | `#1D4ED8` | `#93C5FD` | Focus ring (2 px outline, offset 2 px) |

Measured contrast (text on background):

| Pair | Light | Dark |
|---|---|---|
| `--text` on `--bg` | 16.7 | 17.5 |
| `--text` on `--surface-2` | 15.7 | 13.3 |
| `--text-muted` on `--surface` | 7.6 | 7.0 |
| `--text-muted` on `--surface-2` | 6.7 | 5.8 |
| `--accent` on `--surface` | 6.7 | 7.0 |
| `--ok` on `--surface` | 7.1 | 10.2 |
| `--warn` on `--surface` | 7.1 | 10.6 |
| `--danger` on `--surface` | 6.5 | 6.4 |
| `--info` on `--surface` | 7.6 | 10.6 |
| `--border` on `--surface` (UI) | 3.8 | 3.7 |
| `--focus` on `--surface` (UI) | 6.7 | 9.8 |

All pairs meet the requirement. Lowest text pair in light mode: `--danger` on `--surface-2` at 5.7 (checked). Status pills use text colour on `--surface-2` or on `--surface` only, never on a tinted fill, so these numbers apply.

Rules:
- No text below 4.5:1 on any background, including hover and selected states.
- Do not use `--danger` and `--ok` as the only difference between two states. Pair them with text or an icon.
- Charts (if any, later) use the same tokens plus a pattern or label. No colour-only legends.

### 2.2 Type

System font stack only (no network fonts; PRD M11). Scale:

| Token | Size / line height | Weight | Use |
|---|---|---|---|
| `--t-xs` | 12 / 16 px | 400 | Timestamps, ids (monospace variant for ids) |
| `--t-sm` | 14 / 20 px | 400 | Table cells, secondary text |
| `--t-md` | 16 / 24 px | 400 | Body (default) |
| `--t-lg` | 18 / 26 px | 600 | Section headings (h3) |
| `--t-xl` | 22 / 30 px | 600 | Page titles (h2) |
| `--t-2xl` | 28 / 36 px | 700 | Home title only (h1) |

Monospace stack for ids, hashes and code (`ui-monospace, SFMono-Regular, Menlo, Consolas, monospace`). Body text is never below 14 px. Minimum zoom: layouts work at 200 % zoom (WCAG 1.4.4).

### 2.3 Spacing, radius, elevation, motion

- Spacing scale (px): 4, 8, 12, 16, 24, 32, 48. Nothing else is used.
- Radius: 6 px (controls), 8 px (cards). No radius above 8 px.
- Elevation: one level only, a 1 px `--border` line. No shadows. Dialogs use a backdrop of `rgba(0,0,0,0.5)` in light mode and `rgba(0,0,0,0.7)` in dark mode, with the text still at full contrast.
- Motion: 120 ms for hover and focus, 200 ms for drawers and dialogs. Under `prefers-reduced-motion: reduce` all transitions are off (WCAG 2.3.3). No looping animations. The "live" dot does not pulse.

### 2.4 Layout

- Max content width 1200 px. Sidebar 220 px (desktop), collapsed to 56 px icons between 768 and 1024 px, and a top menu below 768 px.
- Breakpoints: 480, 768, 1024, 1280 px. Phone (≤480 px) shows tables as stacked cards with the same fields.
- No horizontal page scroll at any width from 320 px. Wide tables scroll inside their own container and the first column stays visible.

### 2.5 Icons

- One icon set, stroke 1.5–2 px, 16 px and 20 px sizes. Icons are decorative when a text label is next to them (`aria-hidden="true"`). An icon-only button has an accessible name and a tooltip.

## 3. Components

Each component lists its states. Every interactive component has: default, hover, focus-visible, active, disabled, and (where relevant) loading and error.

| Component | Purpose | Notes |
|---|---|---|
| `AppShell` | Header, sidebar, main | Header holds the project switcher, live indicator, search, settings |
| `ProjectSwitcher` | Choose project | Button with the project name and id. Listbox with type-ahead. Shows an alert dot with text "1 gate" |
| `ProjectBadge` | Shows which project a page belongs to | Name, id in monospace. Used in page titles and confirm dialogs |
| `StatusPill` | Status with text | Variants: ok, warn, danger, info, neutral. Always text + optional icon. Never colour alone |
| `ConnectionIndicator` | Realtime state | Text: "Connected", "Reconnecting…", "Offline, data from HH:MM", "Paused, N new" |
| `DataTable` | Lists | Header row sticky. Sort by button in header (`aria-sort`). Row is focusable. Empty row slot with text |
| `CardList` | Phone equivalent of a table | Same fields, same order |
| `Tabs` | Switch views on one object | Arrow keys move, Enter/Space activates. `role="tablist"` |
| `FilterChips` | Toggle filters | Real `button` with `aria-pressed`. Count shown |
| `Drawer` | Detail beside a list | Traps focus while open, Escape closes, returns focus to the trigger |
| `Dialog` | Confirm or form | Focus starts on the safe option (Cancel). Escape cancels |
| `Stepper` | SDLC stages | Visual dots plus a text line "Current stage: Dev" |
| `Feed` | Event list (EventBus) | `role="log"` with `aria-live="off"`; new events are announced through a separate status region (§6) |
| `Toast` | Short result | Also in a live region. Auto-dismiss only for success, 6 s. Errors stay until closed |
| `FormField` | Input with label, help and error | Error text linked with `aria-describedby`. Required fields marked in text, not colour |
| `TextArea` (note) | Required note for decisions | Counter only when a limit exists. Character limit shown in text |
| `CopyButton` | Copies a prompt or brief | Announces "Copied" through a live region. Falls back to selecting the text if the clipboard API is refused |
| `EmptyState` | Empty list or page | Text reason + next action button |
| `Skeleton` | Loading | Same height as the loaded row. Announced once as "Loading" |
| `ErrorState` | Page or card error | Text, retry button, last good data time |
| `ResourceStrip` | Memory, load, disk | Plain text values; no gauges in v0.1 |

Buttons: one primary per region at most. Destructive buttons are secondary style with the danger token and the verb in the label ("Quarantine ap-qa", not "OK").

## 4. Action confirmation rules

One rule set for all pages. The inventory found no consistent rule today, so this section defines it.

| Action class | Examples | Confirmation | Default focus | Note required |
|---|---|---|---|---|
| Read | Open, filter, copy brief | None | n/a | No |
| Reversible write | Add goal, add task, reply in thread | None; the result is shown in a toast | n/a | No |
| Gate decision | Approve, request changes, reject | Dialog naming the task, project and the decision | Cancel | Yes for "request changes" and "reject"; optional for "approve" |
| Destructive | Quarantine, release lock, reject ticket, close thread with no fix | Dialog stating the effect in one sentence | Cancel | Yes |
| Live execution | Wake worker, live tick, watcher in live mode | Dialog that shows the mode as the text "LIVE" or "DRY RUN" | Cancel | No, but the mode must be shown |
| Fan-out | Publish to all agents, reconcile for all | Dialog listing recipient count; user types the project name | Cancel | Message required |
| Identity-bound | Approve team blueprint | Dialog naming the approver (human only) | Cancel | No |

Rules:
- Escape always cancels a dialog. Enter on the default focus cancels, never confirms a destructive action.
- The confirm button's label is the verb plus the object ("Release lock local-ml"), never "Yes" or "OK".
- A failed action keeps the dialog open with the error text, and the note the user typed is kept.
- Browser `confirm()` and `prompt()` are not used. The current dashboard's uses are replaced by the dialogs above.
- Mode is always visible. A live action never defaults to live; dry run is the default in Settings.

## 5. Accessibility (WCAG 2.2 AA)

Checklist for review by ap-qa. Each item is a testable requirement.

| Criterion | Requirement in this design |
|---|---|
| 1.1.1 Non-text content | Icons decorative when text is adjacent; icon-only buttons have names |
| 1.3.1 Info and relationships | Tables use `th` with scope; trees use nested lists with `aria-level`; forms use `label` |
| 1.3.2 Meaningful sequence | DOM order matches the visual order of the header, sidebar, then main |
| 1.4.1 Use of colour | Every status has text; pills and dots carry words |
| 1.4.3 Contrast (minimum) | §2.1 table; re-checked when tokens change |
| 1.4.4 Resize text | Layout works at 200 % zoom with no clipped content |
| 1.4.10 Reflow | No horizontal scroll at 320 px except inside tables |
| 1.4.11 Non-text contrast | Borders and focus rings meet 3:1 |
| 1.4.12 Text spacing | No fixed heights on text containers |
| 2.1.1 Keyboard | Every function works with keyboard; no pointer-only action |
| 2.1.2 No keyboard trap | Dialogs and drawers trap focus by design and release it on close |
| 2.4.2 Page titled | Title includes the project name |
| 2.4.3 Focus order | Dialog focus moves in, returns to trigger on close |
| 2.4.6 Headings and labels | One h1 per page; headings reflect the structure |
| 2.4.7 Focus visible | 2 px focus ring, `--focus` token |
| 2.4.11 Focus not obscured (minimum) | Sticky header never covers a focused element; scroll-padding set |
| 2.5.7 Dragging movements | No drag interactions in v0.1 |
| 2.5.8 Target size (minimum) | Controls at least 24 × 24 CSS px |
| 3.2.2 On input | Filters apply on change of a button or on Enter, never on focus |
| 3.3.1 Error identification | Errors named in text next to the field |
| 3.3.2 Labels or instructions | Every field has a label; required marked in text |
| 3.3.7 Redundant entry | Form keeps values after an error |
| 3.3.8 Accessible authentication | Sign-in uses a link, no memory test (see `wireframes.md` §0) |
| 4.1.2 Name, role, value | Custom widgets use the ARIA pattern for their role |
| 4.1.3 Status messages | Live region for toasts, reconnect state, copy results |

Keyboard map (global): `/` focuses search; `g` then `h` goes home, `g` then `t` goes to tasks (later shortcuts only if ap-qa agrees they do not conflict with screen-reader keys); `?` shows the key help dialog; Escape closes the top dialog or drawer.

Reduced motion and reduced transparency are respected. No information relies on a hover-only tooltip.

## 6. Realtime update behaviour

The daemon exposes an event stream (PRD M9, `/v1` events). The UI keeps one client store per project and applies events to it.

### 6.1 Rules

1. **Row-level updates.** An event changes one row or card, identified by its id. Nothing re-renders the whole page. The legacy dashboard's whole-region `innerHTML` redraw is not carried over.
2. **Focus and input survive.** A row update never moves focus, closes a dialog, clears a filter, or changes typed text. If the focused row is removed, focus moves to the next row, or to the table heading if none.
3. **Ordering.** Events are applied in sequence number order. A gap in sequence triggers a resync of that resource, not a full reload.
4. **Coalescing.** Updates to the same row within 250 ms are merged into one render.
5. **Announcements.** Important changes (new gate, deaf alert, ticket to verify) are announced once through a polite live region. Routine changes (a task moving stage) are not announced.
6. **Timestamps.** Each panel shows "updated HH:MM:SS" for its own data. Relative times ("12 s ago") refresh every 15 s, not on every event.

### 6.2 Connection states

| State | Header text | Behaviour |
|---|---|---|
| Connected | "Connected ●" (dot plus word). "Live ●" only once the page reads the event stream | Normal. Until then, data changes on reload |
| Reconnecting | "Reconnecting…" | Retries with backoff 1 s, 2 s, 4 s, max 30 s. Data stays on screen |
| Offline | "Offline, data from HH:MM" | Still retries. Actions that need the daemon are disabled with the text reason |
| Paused by user | "Paused, N new" | Events are buffered (max 500 per project); Resume applies them in order. Over 500, the oldest are dropped and the header says so |
| Stale | "No updates for 60 s" (text) | Shown when the stream is connected but silent; a heartbeat is expected |

The stream resumes from the last sequence number (`since_seq`), so no event is missed across a reconnect. If the daemon restarted and sequence numbers reset, the client drops its cache and reloads the project once, with a toast explaining why.

### 6.3 What "pause" means

- Pause stops visible changes only. The store keeps receiving events.
- Actions still work while paused. After an action, its own row updates even when paused, so the user sees the result of what they did.

### 6.4 Performance budget

- First useful render of Home within 1 s on a warm daemon with 5 projects and 50 agents.
- Applying one event under 16 ms (one frame).
- The UI sends no requests on a timer except the heartbeat check; polling is only the fallback when the stream is down (every 15 s).

## 7. Tone and copy

- Short, plain sentences. State the object, the state, and the next action.
- No jokes, no exclamation marks, no "Oops".
- Errors say what failed, what was kept, and what to do next.
- Agent names and ids are shown as written (for example `ap-qa`). Never shortened in confirmations.

## 8. Implementation notes for the ADR

- Tokens live in one CSS file generated from a single TypeScript token object, so the values exist once. Tests compare the table in §2.1 with the generated file.
- Components are written once and reused across pages. No page-local styles except layout.
- No icon font and no web font files; icons are inline SVG.
- Build output is static HTML, CSS and JS in `src/agentplane/web/`, generated at release (not committed) and packaged in the wheel. No external requests at runtime (PRD M11). See the ADR, Decision §5.
- A Content Security Policy is set by the daemon: `default-src 'self'; connect-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'`. Every response also sends `Referrer-Policy: no-referrer`.
- **No inline styles.** No `style` attributes and no `style` props in templates; styling uses classes from the token file, and dynamic values map to a fixed set of classes. This keeps `style-src 'self'` true without `'unsafe-inline'`. Any design that needs an inline style is a change to this section first.
- **One-time link:** the pair route reads the code from the URL, exchanges it once, and removes it from the address bar with `history.replaceState` before the first render. The sign-in states are in `wireframes.md` §0.
- **Project in every header:** the store and routes are keyed by the explicit project id (K14); every page header and page title shows the project name.
