import { afterEach, describe, expect, it, vi } from "vitest";
import { loadConcerns, loadKnowledge, loadTasks, loadThreads, loadTickets } from "./client";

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
    const fetch = vi.fn().mockImplementation(() => Promise.resolve(new Response("{}")));
    vi.stubGlobal("fetch", fetch);
    await loadTasks("core");
    await loadTickets("core");
    await loadThreads("core", "open");
    for (const [path] of fetch.mock.calls) expect(path).toContain("limit=200");
  });
});
