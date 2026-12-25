import { afterEach, describe, expect, it, vi } from "vitest";
import { LOAD_NOT_ANSWERED, SAVE_NOT_ANSWERED, SIGNED_OUT, requestJson } from "./client";

function stubFetch() {
  const fetch = vi.fn().mockResolvedValue(new Response("{}", { status: 200 }));
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

function sentHeaders(fetch: ReturnType<typeof stubFetch>): Record<string, string> {
  return (fetch.mock.calls[0]?.[1] as { headers: Record<string, string> }).headers;
}

describe("requestJson CSRF header", () => {
  afterEach(() => {
    localStorage.clear();
    vi.unstubAllGlobals();
  });

  it("sends the token the pair page stored on writes", async () => {
    localStorage.setItem("ap_csrf", "token-1");
    const fetch = stubFetch();
    await requestJson("/v1/projects/core/threads", { method: "POST", body: {} });
    expect(sentHeaders(fetch)["X-AgentPlane-CSRF"]).toBe("token-1");
  });

  it("does not send it on reads", async () => {
    localStorage.setItem("ap_csrf", "token-1");
    const fetch = stubFetch();
    await requestJson("/v1/projects");
    expect(sentHeaders(fetch)["X-AgentPlane-CSRF"]).toBeUndefined();
  });

  it("uses the token another tab of this origin stored, without asking the daemon", async () => {
    const fetch = vi.fn().mockImplementation(async () => new Response("{}", { status: 200 }));
    vi.stubGlobal("fetch", fetch);
    await requestJson("/v1/projects/core/threads", { method: "POST", body: {} });
    localStorage.setItem("ap_csrf", "token-2");
    await requestJson("/v1/projects/core/threads", { method: "POST", body: {} });
    expect(fetch.mock.calls.map((call) => call[0])).toEqual([
      "/v1/projects/core/threads",
      "/v1/projects/core/threads",
    ]);
    expect((fetch.mock.calls[1]?.[1] as { headers: Record<string, string> }).headers["X-AgentPlane-CSRF"]).toBe("token-2");
  });
});

describe("messages a page shows when the daemon cannot answer", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("does not mention a decision when a page only fails to load", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
    for (const init of [{}, { method: "GET" }]) {
      await expect(requestJson("/v1/projects", init)).rejects.toMatchObject({
        message: LOAD_NOT_ANSWERED,
        code: "daemon_unavailable",
        status: 0,
      });
    }
    expect(LOAD_NOT_ANSWERED).toBe("The daemon is not answering. Start it again, then press Retry.");
  });

  it("says a decision may not have been saved when sending it gets no answer", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
    await expect(
      requestJson("/v1/projects/core/gates/gate_1/actions/decide", { method: "POST", body: {} }),
    ).rejects.toMatchObject({ message: SAVE_NOT_ANSWERED, code: "daemon_unavailable", status: 0 });
    expect(SAVE_NOT_ANSWERED).toBe(
      "The daemon is not answering. Your decision may not have been saved. Reload to check.",
    );
  });

  it("tells a signed-out person how to get a new link, not the server's session text", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(JSON.stringify({ error: { code: "unauthorized", message: "invalid or expired session" } }), {
          status: 401,
        }),
      ),
    );
    await expect(requestJson("/v1/projects")).rejects.toMatchObject({
      message: SIGNED_OUT,
      status: 401,
    });
    expect(SIGNED_OUT).toContain("You are signed out.");
    expect(SIGNED_OUT).toContain("agentplane serve --detach --restart");
    expect(SIGNED_OUT).not.toMatch(/kill|daemon\.pid/);
    expect(SIGNED_OUT).not.toContain("\n");
  });

  it("never shows the raw authentication text of a 401 answer", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(JSON.stringify({ error: { code: "unauthorized", message: "authentication required" } }), {
          status: 401,
        }),
      ),
    );
    const err = await requestJson("/v1/projects").catch((caught: unknown) => caught);
    expect(err).toMatchObject({ message: SIGNED_OUT, status: 401 });
    expect((err as Error).message).not.toContain("authentication required");
    expect((err as Error).message).not.toContain("{");
  });
});

