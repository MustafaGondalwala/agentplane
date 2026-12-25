import { useState } from "preact/hooks";
import type { ComponentChildren } from "preact";
import type { AttentionItem, HomeModel, InProgressItem, ProjectSummary, StuckItem } from "../api/types";
import { waitingFor } from "../format";

/** A task listed as stuck or not started is not listed a second time as an alert. */
export function waitingItems(model: HomeModel): AttentionItem[] {
  const listed = new Set([...(model.stuck ?? []), ...(model.not_started ?? [])].map((item) => item.link));
  return (model.attention ?? []).filter((item) => !(item.kind === "alert" && listed.has(item.link)));
}

function plural(n: number, one: string, many: string): string {
  return n === 1 ? one : many;
}

export function Summary({ model, waiting, now }: { model: HomeModel; waiting: AttentionItem[]; now: number }) {
  const times = waiting.map((item) => Date.parse(item.since)).filter((time) => !Number.isNaN(time));
  const oldest = times.length ? waitingFor(new Date(Math.min(...times)).toISOString(), now) : null;
  const stuck = model.stuck?.length ?? 0;
  const free = model.not_started?.length ?? 0;
  const first =
    model.attention === null
      ? "What waits for you could not be loaded."
      : waiting.length === 0
        ? "Nothing waits for you."
        : `${waiting.length} ${plural(waiting.length, "decision waits", "decisions wait")} for you` +
          (oldest ? `; the oldest has waited ${oldest.replace("waiting ", "")}.` : ".");
  const rest = [
    stuck ? `${stuck} ${plural(stuck, "task is", "tasks are")} stuck` : "",
    free ? `${free} ${plural(free, "has", "have")} not started` : "",
  ].filter(Boolean);
  return (
    <div class="home-summary">
      <p class="home-summary-first">{first}</p>
      <p class="home-summary-rest">
        {rest.length ? `${rest.join(" and ")}. ` : ""}
        {waiting.length ? "Start with the oldest decision below." : ""}
      </p>
    </div>
  );
}

function Row({ project, size, children, action }: {
  project: string;
  size?: string | undefined;
  children: ComponentChildren;
  action?: ComponentChildren;
}) {
  return (
    <li class="home-row">
      <span class="home-row-project">
        <span>{project}</span>
        {size ? <span class={`home-size home-size--${size.toLowerCase()}`}>{size}</span> : null}
      </span>
      <span class="home-row-main">{children}</span>
      {action}
    </li>
  );
}

export function WaitingRow({ item, project, first, now, extra }: {
  item: AttentionItem;
  project: string;
  first: boolean;
  now: number;
  extra?: ComponentChildren;
}) {
  const waiting = waitingFor(item.since, now);
  const meta = [item.from ? `from ${item.from}` : "", waiting ?? "", item.held ? "not ready yet" : ""];
  const what = item.what === "plan" ? "Plan: " : item.what === "result" ? "Result: " : "";
  const title = item.task_title ?? item.title;
  return (
    <Row
      project={project}
      size={item.size}
      action={
        item.link ? (
          <a class={first ? "home-action home-action--first" : "home-action"} href={item.link}>
            {item.kind === "gate" || item.kind === "thread" ? "Read and decide" : "Open"}
          </a>
        ) : (
          extra
        )
      }
    >
      <span class="home-row-title">
        {what ? <span class="home-row-what">{what}</span> : null}
        {title}
      </span>
      <span class="home-row-meta">{meta.filter(Boolean).join(" · ")}</span>
    </Row>
  );
}

function names(projects: ProjectSummary[]): (id: string) => string {
  const byId = new Map(projects.map((project) => [project.id, project.name]));
  return (id) => byId.get(id) ?? id;
}

export function StuckList({ items, projects, now }: { items: StuckItem[]; projects: ProjectSummary[]; now: number }) {
  const name = names(projects);
  if (items.length === 0) return null;
  return (
    <section aria-labelledby="stuck-heading" class="home-block">
      <h2 id="stuck-heading">Stuck ({items.length})</h2>
      <p class="home-note">Open, not waiting for you, no change for 3 days or more. Each row says why.</p>
      <ul class="home-list">
        {items.map((item) => (
          <Row key={item.link} project={name(item.project)}>
            <a class="home-row-title" href={item.link}>
              {item.title}
            </a>
            <span class="home-row-meta">
              {[item.why, waitingFor(item.since, now)?.replace("waiting", "no change for")].filter(Boolean).join(" · ")}
            </span>
          </Row>
        ))}
      </ul>
    </section>
  );
}

export function NotStarted({ items, projects }: { items: InProgressItem[]; projects: ProjectSummary[] }) {
  const name = names(projects);
  if (items.length === 0) return null;
  return (
    <details class="home-fold">
      <summary>Not started ({items.length}): no owner yet</summary>
      <ul class="home-list">
        {items.map((item) => (
          <Row key={item.link} project={name(item.project)}>
            <a class="home-row-title" href={item.link}>
              {item.title}
            </a>
          </Row>
        ))}
      </ul>
    </details>
  );
}

/** One sentence for the projects whose code has no search index. */
export function NoIndex({ projects }: { projects: ProjectSummary[] }) {
  const without = projects.filter((project) => project.indexed === false).map((project) => project.name);
  if (without.length === 0) return null;
  return (
    <p class="home-index">
      No search index yet for {without.join(", ")}: run <code>agentplane index</code> in{" "}
      {without.length === 1 ? "its" : "each"} folder, so agents find code faster.
    </p>
  );
}

const JOIN_MASTER = "agentplane join --role master";

export function FirstRun() {
  const [copied, setCopied] = useState(false);
  async function copy() {
    await navigator.clipboard?.writeText(JOIN_MASTER);
    setCopied(true);
  }
  return (
    <>
      <div class="home-summary">
        <p class="home-summary-first">Nothing has started yet. Tell the master your first goal, in its chat.</p>
        <p class="home-summary-rest">
          The master is the chat that plans the work, asks other agents, and brings each plan and result back here for
          your yes.
        </p>
      </div>
      <section aria-labelledby="start-heading" class="home-card">
        <h2 id="start-heading">How to start</h2>
        <p>1. Open a new chat in this project and paste this line. That chat becomes the master.</p>
        <p class="home-command">
          <code>{JOIN_MASTER}</code>
          <button type="button" class="btn btn--primary" onClick={copy}>
            {copied ? "Copied" : "Copy"}
          </button>
        </p>
        <p>2. Tell it your goal in one sentence.</p>
        <p>3. Come back here: the first plan shows up under Waits for you.</p>
      </section>
    </>
  );
}
