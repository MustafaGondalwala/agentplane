import { render } from "preact";
import { LocationProvider } from "preact-iso";
import { afterEach, describe, expect, it } from "vitest";
import { normalizeTaskDetail } from "../api/normalize";
import { TaskView } from "./TaskPage";

function mount(warnings: string[]): HTMLDivElement {
  const container = document.body.appendChild(document.createElement("div"));
  const noop = () => Promise.resolve();
  const detail = normalizeTaskDetail({
    task: { task_id: "task_1", state: "plan_review" },
    plans: [{ plan_id: "plan_1", version: 1, validation: { warnings } }],
  });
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

describe("TaskView plan warnings", () => {
  afterEach(() => {
    document.body.innerHTML = "";
  });

  it("shows a file shared with another open plan", () => {
    const view = mount(["also in the open plan of task_2 (Add export): src/a.py"]);
    const shown = view.querySelector(".banner--warn");
    expect(shown?.textContent).toBe("Warning: also in the open plan of task_2 (Add export): src/a.py");
  });

  it("does not repeat the scope warning", () => {
    const view = mount(["files outside allowed module scope: src/b.py"]);
    expect(view.textContent).not.toContain("Warning:");
  });
});
