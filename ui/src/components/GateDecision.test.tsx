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

  it("uses plain words, keeps Reject folded away and shows the size", () => {
    const view = document.body.appendChild(document.createElement("div"));
    render(
      <GateDecision
        projectName="Core"
        taskTitle="T"
        gate={1}
        records={null}
        recordsPhase="unused"
        labels={{ approved: "Approve plan 2", changes_requested: "Ask for changes" }}
        size={{ size: "big", reason: "Big: 6 files outside tests and docs, over 5." }}
        onDecide={() => Promise.resolve()}
      />,
      view,
    );
    const names = [...view.querySelectorAll("button")].map((b) => b.textContent);
    expect(names).toEqual(["Approve plan 2", "Ask for changes", "Reject Gate 1"]);
    expect(view.querySelector("details button")?.textContent).toBe("Reject Gate 1");
    expect(view.textContent).toContain("Big: 6 files outside tests and docs, over 5.");
  });
});
