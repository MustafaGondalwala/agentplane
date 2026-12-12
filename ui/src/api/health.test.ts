import { afterEach, describe, expect, it, vi } from "vitest";
import { loadProjectHealth } from "./client";

describe("loadProjectHealth", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("reads the project health route and prints object details", async () => {
    const fetch = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          project: { id: "core", name: "Core" },
          health: {
            generated_at: "2026-12-12T06:00:00Z",
            lease: null,
            agents: [],
            items: [
              {
                item_id: "agent:ap-ux:paths",
                kind: "agent",
                owner: "ap-ux",
                health: "unowned_paths",
                details: { paths: ["a.py", "b.py"], rule: "owned_paths" },
              },
              { item_id: "ask_1", kind: "thread", health: "overdue_eta", details: {} },
            ],
            alerts: [{ id: 7, agent_id: "ap-qa", rule: "deaf", detail: "down", opened_at: "" }],
          },
        }),
      ),
    );
    vi.stubGlobal("fetch", fetch);
    const model = await loadProjectHealth("core", "Core");
    expect(fetch.mock.calls[0]?.[0]).toBe("/v1/projects/core/health");
    expect(model.items.map((item) => item.details)).toEqual(["paths: a.py, b.py", null]);
    expect(model.alerts[0]?.id).toBe("7");
  });
});
