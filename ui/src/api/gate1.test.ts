import { afterEach, describe, expect, it, vi } from "vitest";
import { loadGates } from "./client";
import { normalizeTaskDetail } from "./normalize";

describe("Gate 1 payloads from the daemon", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("shows lane G plan steps, the version and the validation counts", () => {
    const detail = normalizeTaskDetail({
      task: {
        task_id: "task_1",
        plans: [
          {
            plan_id: "plan_1",
            version: 1,
            steps: [{ file: "ui/src/api/client.ts", what: "flip" }, "run tests"],
            validation: { checks_passed: 6, checks_total: 7 },
          },
        ],
      },
    });
    const plan = detail.plans[0];
    expect(plan?.steps).toEqual(["ui/src/api/client.ts: flip", "run tests"]);
    expect(plan?.version).toBe("1");
    expect(plan?.validation).toMatchObject({ passed: 6, total: 7 });
  });

  it("titles a gate from the task list", async () => {
    const gates = { gates: [{ gate_id: "gate_1", task_id: "task_1", gate_type: "plan_approval" }] };
    const tasks = { tasks: [{ task_id: "task_1", title: "Wire health page" }] };
    vi.stubGlobal(
      "fetch",
      vi.fn((path: string) =>
        Promise.resolve(new Response(JSON.stringify(path.includes("/gates") ? gates : tasks))),
      ),
    );
    const items = await loadGates("core");
    expect(items[0]?.title).toBe("Wire health page");
  });
});
