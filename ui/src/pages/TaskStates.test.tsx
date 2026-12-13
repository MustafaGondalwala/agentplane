import { render } from "preact";
import { LocationProvider } from "preact-iso";
import { afterEach, describe, expect, it } from "vitest";
import { normalizeTaskDetail } from "../api/normalize";
import type { PullRequestRecords, TaskDetail } from "../api/types";
import { TaskView } from "./TaskPage";

const NO_PULLS: PullRequestRecords = { prs: [], gate2_ready: false, gate2_blockers: [] };

function mount(detail: TaskDetail, pulls: PullRequestRecords = NO_PULLS): HTMLDivElement {
  const container = document.body.appendChild(document.createElement("div"));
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
        pulls={pulls}
        pullsError={null}
        pullsAsOf={null}
        onRetryPulls={() => {}}
        onDecide={noop}
        onLink={noop}
      />
    </LocationProvider>,
    container,
  );
  return container;
}

describe("TaskView finished tasks", () => {
  afterEach(() => {
    document.body.innerHTML = "";
  });

  it("shows no stepper or gate promise for a cancelled task", () => {
    const view = mount(normalizeTaskDetail({ task: { task_id: "task_1", state: "cancelled" } }));
    expect(view.querySelector(".stepper")).toBeNull();
    expect(view.textContent).not.toContain("Gate 2 opens after QA verdict.");
  });

  it("shows no gate promise for a done task", () => {
    const view = mount(normalizeTaskDetail({ task: { task_id: "task_1", state: "done" } }));
    expect(view.textContent).not.toContain("Gate 2 opens after QA verdict.");
  });

  it("prints a decision without underscores", () => {
    const view = mount(
      normalizeTaskDetail({
        task: { task_id: "task_1", state: "planning" },
        decisions: [{ gate: 1, decision: "changes_requested", decided_by: "human", at: "2026-12-07T09:00:00Z" }],
      }),
    );
    expect(view.textContent).toContain("Gate 1 changes requested by human");
  });
});

describe("TaskView Gate 2 approval", () => {
  afterEach(() => {
    document.body.innerHTML = "";
  });

  const waiting = () => normalizeTaskDetail({ task: { task_id: "task_1", state: "final_gate" } });
  const approve = (view: HTMLDivElement) =>
    [...view.querySelectorAll("button")].find((button) => button.textContent === "Approve Gate 2")!;

  it("approves a task with no linked pull request and says none is linked", () => {
    const view = mount(waiting(), { prs: [], gate2_ready: true, gate2_blockers: [] });
    expect(approve(view).disabled).toBe(false);
    expect(view.textContent).toContain("No pull request is linked to this task.");
    expect(view.textContent).not.toContain("needs at least one");
  });

  it("refuses approval while a linked pull request is failing", () => {
    const view = mount(waiting(), {
      prs: [
        {
          number: 20,
          title: "Core",
          state: "ready",
          head_sha: "4bd7a10",
          ci: { status: "fail", checks: [] },
          reviews: [],
          qa: { verdict: "PASS", head_sha: "4bd7a10", at: "2026-12-07T12:00:00Z" },
          stale: false,
        },
      ],
      gate2_ready: false,
      gate2_blockers: ["#20 has failing CI"],
    });
    expect(approve(view).disabled).toBe(true);
    expect(view.textContent).toContain("#20 has failing CI");
    expect(view.textContent).not.toContain("No pull request is linked to this task.");
  });
});
