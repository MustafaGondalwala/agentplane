import { render } from "preact";
import { LocationProvider } from "preact-iso";
import { afterEach, describe, expect, it } from "vitest";
import { normalizeTaskDetail } from "../api/normalize";
import type { TaskDetail } from "../api/types";
import { TaskView } from "./TaskPage";

function mount(detail: TaskDetail): HTMLDivElement {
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

describe("TaskView finished tasks", () => {
  afterEach(() => {
    document.body.innerHTML = "";
  });

  it("shows no stepper or gate promise for a cancelled task", () => {
    const view = mount(normalizeTaskDetail({ task: { task_id: "task_1", state: "cancelled" } }));
    expect(view.querySelector(".stepper")).toBeNull();
    expect(view.textContent).not.toContain("Gate 2 opens after QA verdict.");
  });
});
