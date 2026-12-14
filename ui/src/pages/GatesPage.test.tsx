import { render } from "preact";
import { LocationProvider } from "preact-iso";
import { afterEach, describe, expect, it } from "vitest";
import { normalizeGates } from "../api/normalize";
import { GatesView } from "./GatesPage";

const items = normalizeGates({
  gates: [
    { gate_id: "gate_plan", gate_type: "plan_approval", task_id: "task_p", title: "Plan it", blockers: [] },
    { gate_id: "gate_held", gate_type: "final_go_ahead", task_id: "task_h", title: "Held", blockers: ["#4 is a draft"] },
    { gate_id: "gate_ready", gate_type: "final_go_ahead", task_id: "task_r", title: "Ready", blockers: [] },
  ],
});

function mount(): HTMLDivElement {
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
        expandedId="gate_plan"
        onToggle={noop}
        pullsPhase="ready"
        pulls={null}
        pullsError={null}
        pullsAsOf={null}
        onRetryPulls={noop}
        onDecide={() => Promise.resolve()}
      />
    </LocationProvider>,
    view,
  );
  return view;
}

describe("GatesView", () => {
  afterEach(() => {
    document.body.innerHTML = "";
  });

  it("lists what is ready apart from what waits for someone else", () => {
    const [ready, held] = [...mount().querySelectorAll("section")];
    expect(ready!.textContent).toContain("Ready for you");
    expect(ready!.textContent).toContain("Plan it");
    expect(ready!.textContent).toContain("Ready");
    expect(held!.textContent).toContain("Waiting for someone else");
    expect(held!.textContent).toContain("#4 is a draft");
    expect(ready!.textContent).not.toContain("Held");
  });

  it("offers no decision on a plan from the list, only the way to read it", () => {
    const view = mount();
    expect(view.textContent).not.toContain("Approve Gate 1");
    const link = [...view.querySelectorAll("a")].find((a) => a.textContent === "Read the plan and decide")!;
    expect(link.getAttribute("href")).toContain("task_p");
    expect([...view.querySelectorAll("button")].map((b) => b.textContent)).toEqual([
      "Review and decide",
      "Review and decide",
    ]);
  });
});
