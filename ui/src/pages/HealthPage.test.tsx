import { render } from "preact";
import { afterEach, describe, expect, it } from "vitest";
import { normalizeProjectHealth } from "../api/normalize";
import { HealthView } from "./HealthPage";

const HEALTH = ["deaf", "mismatch", "escalated", "waiting_qa", "ok"];

describe("HealthView controller items", () => {
  afterEach(() => {
    document.body.innerHTML = "";
  });

  it("labels a pending gate as a gate", () => {
    const model = normalizeProjectHealth({
      items: [{ item_id: "gate_1", kind: "gate", health: "waiting_human", next_step: "human decide" }],
    });
    const container = document.body.appendChild(document.createElement("div"));
    render(
      <HealthView projectName="Core" phase="ready" model={model} error={null} asOf={null} onRetry={() => {}} />,
      container,
    );
    expect(container.querySelector('td[data-label="Kind"]')?.textContent).toBe("gate");
  });

  it("lists every item that is not ok with its next step", () => {
    const model = normalizeProjectHealth({
      items: HEALTH.map((health) => ({
        item_id: `item_${health}`,
        kind: "thread",
        owner: "ap-ux",
        health,
        next_step: `step for ${health}`,
      })),
    });
    const container = document.body.appendChild(document.createElement("div"));
    render(
      <HealthView projectName="Core" phase="ready" model={model} error={null} asOf={null} onRetry={() => {}} />,
      container,
    );
    for (const health of HEALTH.slice(0, -1)) expect(container.textContent).toContain(`step for ${health}`);
    expect(container.textContent).not.toContain("item_ok");
  });
});
