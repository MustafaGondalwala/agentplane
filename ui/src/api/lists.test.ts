import { afterEach, describe, expect, it, vi } from "vitest";
import { loadConcerns, loadKnowledge, loadTasks, loadThreads, loadTickets } from "./client";

function json(body: unknown, status = 200): Promise<Response> {
  return Promise.resolve(
    new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } }),
  );
}

function task(id: string, state: string, updated = "2026-12-25T12:00:00Z") {
  return { task_id: id, title: id, state, updated_at: updated };
}

describe("list reads", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("reports a missing concerns route instead of an empty list", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("{}", { status: 404 })));
    await expect(loadConcerns("core")).rejects.toThrow("cannot list concerns");
  });

  it("shows no sample knowledge when the daemon cannot list it", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("{}", { status: 404 })));
    await expect(loadKnowledge("core")).rejects.toThrow("cannot list knowledge");
  });

  it("asks for the largest page the daemon allows", async () => {
    const fetch = vi.fn().mockImplementation(() => json({ tasks: [], truncated: false }));
    vi.stubGlobal("fetch", fetch);
    await loadTasks("core");
    await loadTickets("core");
    await loadThreads("core", "open");
    const paths = fetch.mock.calls.map(([path]) => String(path));
    expect(paths.some((path) => path.includes("/tasks?") && path.includes("limit=1000"))).toBe(true);
    for (const path of paths.filter((item) => item.includes("/tickets") || item.includes("/threads"))) {
      expect(path).toContain("limit=200");
    }
  });

  it("asks once per task state and keeps every open task past 200", async () => {
    const open = Array.from({ length: 201 }, (_, i) => task(`task_open_${i}`, "planning"));
    const fetch = vi.fn().mockImplementation((path: string) => {
      const url = String(path);
      if (url.includes("state=planning")) return json({ tasks: open, truncated: false });
      if (url.includes("/tasks?")) return json({ tasks: [], truncated: false });
      return json({});
    });
    vi.stubGlobal("fetch", fetch);
    const list = await loadTasks("core");
    const paths = fetch.mock.calls.map(([path]) => String(path));
    for (const state of [
      "intake",
      "assigned",
      "planning",
      "plan_review",
      "in_progress",
      "in_review",
      "final_gate",
      "blocked",
      "done",
      "cancelled",
    ]) {
      expect(paths.some((path) => path.includes(`state=${state}`) && path.includes("limit=1000"))).toBe(true);
    }
    expect(list.tasks).toHaveLength(201);
    expect(list.truncated).toBe(false);
  });

  it("keeps one card per task when a state change returns it twice", async () => {
    const fetch = vi.fn().mockImplementation((path: string) => {
      const url = String(path);
      if (url.includes("state=planning")) {
        return json({ tasks: [task("task_same", "planning", "2026-12-25T10:00:00Z")], truncated: false });
      }
      if (url.includes("state=in_progress")) {
        return json({ tasks: [task("task_same", "in_progress", "2026-12-25T11:00:00Z")], truncated: false });
      }
      if (url.includes("/tasks?")) return json({ tasks: [], truncated: false });
      return json({});
    });
    vi.stubGlobal("fetch", fetch);
    const list = await loadTasks("core");
    expect(list.tasks).toHaveLength(1);
    expect(list.tasks[0]?.state).toBe("in_progress");
    expect(list.tasks[0]?.updated_at).toBe("2026-12-25T11:00:00Z");
  });

  it("fails the whole list when one state request fails", async () => {
    const fetch = vi.fn().mockImplementation((path: string) => {
      const url = String(path);
      if (url.includes("state=blocked")) return json({ error: { message: "no" } }, 500);
      if (url.includes("/tasks?")) return json({ tasks: [task("task_ok", "planning")], truncated: false });
      return json({});
    });
    vi.stubGlobal("fetch", fetch);
    await expect(loadTasks("core")).rejects.toThrow();
  });

  it("says when finished tasks were cut", async () => {
    const fetch = vi.fn().mockImplementation((path: string) => {
      const url = String(path);
      if (url.includes("state=done")) return json({ tasks: [task("task_old", "done")], truncated: true });
      if (url.includes("/tasks?")) return json({ tasks: [], truncated: false });
      return json({});
    });
    vi.stubGlobal("fetch", fetch);
    const list = await loadTasks("core");
    expect(list.truncated).toBe(true);
  });

  it("does not say finished tasks were cut when an open read was cut", async () => {
    const fetch = vi.fn().mockImplementation((path: string) => {
      const url = String(path);
      if (url.includes("state=planning")) {
        return json({ tasks: [task("task_open", "planning")], truncated: true });
      }
      if (url.includes("/tasks?")) return json({ tasks: [], truncated: false });
      return json({});
    });
    vi.stubGlobal("fetch", fetch);
    const list = await loadTasks("core");
    expect(list.truncated).toBe(false);
    expect(list.tasks).toHaveLength(1);
  });
});
