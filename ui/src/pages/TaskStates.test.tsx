import { render } from "preact";
import { LocationProvider } from "preact-iso";
import { afterEach, describe, expect, it } from "vitest";
import { normalizeTaskDetail } from "../api/normalize";
import type { LoadPhase, TaskDetail } from "../api/types";
import { TaskView } from "./TaskPage";

function mount(phase: LoadPhase, detail: TaskDetail | null): HTMLDivElement {
  const container = document.body.appendChild(document.createElement("div"));
  const noop = () => Promise.resolve();
  render(
    <LocationProvider>
      <TaskView
        projectId="core"
        projectName="Core"
        phase={phase}
        detail={detail}
        error={phase === "error" ? "unknown task: nope" : null}
        asOf={null}
        onRetry={() => {}}
        pullsPhase="ready"
        pulls={{ prs: [], gate2_ready: false, gate2_blockers: [] }}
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

describe("TaskView finished and missing tasks", () => {
  afterEach(() => {
    document.body.innerHTML = "";
  });

  it("shows no stepper or gate promise for a cancelled task", () => {
    const view = mount("ready", normalizeTaskDetail({ task: { task_id: "task_1", state: "cancelled" } }));
    expect(view.querySelector(".stepper")).toBeNull();
    expect(view.textContent).not.toContain("Gate 2 opens after QA verdict.");
  });

  it("shows only the error for a task that does not exist", () => {
    expect(mount("error", null).textContent).not.toContain("Pull requests");
  });
});
