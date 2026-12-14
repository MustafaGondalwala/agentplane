import { render } from "preact";
import { afterEach, describe, expect, it } from "vitest";
import { GateDecision } from "./GateDecision";

describe("GateDecision blocked approval", () => {
  afterEach(() => {
    document.body.innerHTML = "";
  });

  it("ties the blocked Approve button to the reason it is blocked", () => {
    const view = document.body.appendChild(document.createElement("div"));
    render(
      <GateDecision
        projectName="Core"
        taskTitle="T"
        gate={2}
        records={{ prs: [], gate2_ready: false, gate2_blockers: ["#4 is a draft"] }}
        recordsPhase="ready"
        onDecide={() => Promise.resolve()}
      />,
      view,
    );
    const approve = [...view.querySelectorAll("button")].find((b) => b.textContent === "Approve Gate 2")!;
    expect(approve.disabled).toBe(true);
    expect(view.querySelector(`#${approve.getAttribute("aria-describedby")}`)?.textContent).toContain("#4 is a draft");
  });
});
