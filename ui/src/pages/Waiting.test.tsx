import { render } from "preact";
import { LocationProvider } from "preact-iso";
import { afterEach, describe, expect, it } from "vitest";
import { normalizeGates, normalizeHome, normalizeTaskDetail } from "../api/normalize";
import type { GateItem, TaskDetail } from "../api/types";
import { GatesView } from "./GatesPage";
import { HomeView } from "./HomePage";
import { TaskView } from "./TaskPage";

// Every decision says how long it has waited, oldest first (task_0f112d920a).
const NOW = Date.parse("2026-12-24T12:00:00Z");
const ago = (minutes: number) => new Date(NOW - minutes * 60_000).toISOString();
const THREE_MINUTES = ago(3);
const FIVE_HOURS = ago(5 * 60);
const FOUR_DAYS = ago(4 * 24 * 60);

function mountGates(items: GateItem[]): HTMLDivElement {
  const view = document.body.appendChild(document.createElement("div"));
  const noop = () => {};
  render(
    <LocationProvider>
      <GatesView
        projectId="core"
        projectName="Core"
        phase="ready"
        items={items}
        error={null}
        asOf={null}
        onRetry={noop}
        expandedId={null}
        onToggle={noop}
        pullsPhase="ready"
        pulls={null}
        pullsError={null}
        pullsAsOf={null}
        onRetryPulls={noop}
        onDecide={() => Promise.resolve()}
        now={NOW}
      />
    </LocationProvider>,
    view,
  );
  return view;
}

function mountTask(detail: TaskDetail): HTMLDivElement {
  const view = document.body.appendChild(document.createElement("div"));
  const noop = () => Promise.resolve();
  render(
    <LocationProvider>
      <TaskView
        projectId="core"
        projectName="Core"
        phase="ready"
        detail={detail}
        error={null}
        asOf={null}
        onRetry={() => {}}
        pullsPhase="ready"
        pulls={{ prs: [], gate2_ready: false, gate2_blockers: [] }}
        pullsError={null}
        pullsAsOf={null}
        onRetryPulls={() => {}}
        onDecide={noop}
        onLink={noop}
        now={NOW}
      />
    </LocationProvider>,
    view,
  );
  return view;
}

/** Text outside every Details disclosure: what the reader sees without opening anything. */
function shown(view: HTMLElement): string {
  const copy = view.cloneNode(true) as HTMLElement;
  copy.querySelectorAll("details").forEach((details) => details.remove());
  return copy.textContent ?? "";
}

function titles(section: Element): string[] {
  return [...section.querySelectorAll("h3")].map((heading) => heading.textContent ?? "");
}

afterEach(() => {
  document.body.innerHTML = "";
});

describe("Home attention", () => {
  it("says how long each item has waited, in the server's order", () => {
    const model = normalizeHome(
      {
        attention: [
          { id: "g1", project: "core", kind: "gate", severity: "warn", title: "Plan approval: old", since: FOUR_DAYS, link: "" },
          { id: "g2", project: "core", kind: "gate", severity: "warn", title: "Plan approval: newer", since: FIVE_HOURS, link: "" },
          { id: "t1", project: "core", kind: "thread", severity: "warn", title: "Question for you", since: THREE_MINUTES, link: "" },
          { id: "a1", project: "core", kind: "alert", severity: "warn", title: "No time", since: "", link: "" },
        ],
        projects: [],
      },
      null,
    );
    const view = document.body.appendChild(document.createElement("div"));
    render(<HomeView phase="ready" model={model} error={null} onRetry={() => {}} now={NOW} />, view);

    const items = [...view.querySelectorAll("#attention-heading + ul > li")].map((li) => li.textContent ?? "");
    expect(items).toHaveLength(4);
    expect(items[0]).toContain("Plan approval: old · project core · waiting 4 days");
    expect(items[1]).toContain("waiting 5 hours");
    expect(items[2]).toContain("waiting 3 minutes");
    expect(items[3]).not.toContain("waiting");
  });
});

describe("Gate centre", () => {
  const items = normalizeGates({
    gates: [
      { gate_id: "gate_new", gate_type: "plan_approval", task_id: "task_new", title: "New plan", created_at: THREE_MINUTES },
      { gate_id: "gate_old", gate_type: "plan_approval", task_id: "task_old", title: "Old plan", created_at: FOUR_DAYS },
      { gate_id: "gate_mid", gate_type: "final_go_ahead", task_id: "task_mid", title: "Mid final", created_at: FIVE_HOURS },
      { gate_id: "gate_held_new", gate_type: "final_go_ahead", task_id: "task_hn", title: "Held new", created_at: THREE_MINUTES, blockers: ["#4 is a draft"] },
      { gate_id: "gate_held_old", gate_type: "final_go_ahead", task_id: "task_ho", title: "Held old", created_at: FOUR_DAYS, blockers: ["#5 is a draft"] },
    ],
  }, NOW);

  it("says how long each decision has waited, in plain words", () => {
    const text = shown(mountGates(items));
    expect(text).toContain("Gate 1 · waiting 4 days");
    expect(text).toContain("Gate 2 · waiting 5 hours");
    expect(text).toContain("Gate 1 · waiting 3 minutes");
    expect(text).not.toContain("age ");
  });

  it("puts the oldest decision first in both groups", () => {
    const [ready, held] = [...mountGates(items).querySelectorAll("section")];
    expect(titles(ready!)).toEqual(["Old plan", "Mid final", "New plan"]);
    expect(titles(held!)).toEqual(["Held old", "Held new"]);
  });

  it("keeps the ids behind Details", () => {
    const view = mountGates(items);
    expect(shown(view)).not.toContain("gate_old");
    expect(shown(view)).not.toContain("task_old");
    const details = view.querySelector("article details")!;
    expect(details.querySelector("summary")!.textContent).toBe("Details");
    expect(details.textContent).toContain("gate gate_old · task task_old");
  });
});

describe("Task page", () => {
  const atGate = (state: string, gate: string, since: string) =>
    normalizeTaskDetail({
      task: {
        task_id: "task_1",
        title: "Show waiting times",
        state,
        gates: [{ gate_id: "gate_1", gate_type: gate, status: "pending", created_at: since }],
      },
    });

  it.each([
    ["plan_review", "plan_approval", FOUR_DAYS, "It has waited 4 days."],
    ["final_gate", "final_go_ahead", FIVE_HOURS, "It has waited 5 hours."],
    ["plan_review", "plan_approval", THREE_MINUTES, "It has waited 3 minutes."],
  ])("a task in %s says how long its gate has waited", (state, gate, since, words) => {
    expect(shown(mountTask(atGate(state, gate, since)))).toContain(words);
  });

  it("keeps the task and gate ids behind Details", () => {
    const view = mountTask(atGate("plan_review", "plan_approval", FOUR_DAYS));
    expect(shown(view)).not.toContain("task_1");
    expect(shown(view)).not.toContain("gate_1");
    const details = [...view.querySelectorAll("details")].pop()!;
    expect(details.querySelector("summary")!.textContent).toBe("Details");
    expect(details.textContent).toContain("task task_1 · gate gate_1");
  });

  it("shows no waiting time when no decision waits", () => {
    const view = mountTask(normalizeTaskDetail({ task: { task_id: "task_1", state: "in_progress" } }));
    expect(view.textContent).not.toContain("waiting");
  });
});
