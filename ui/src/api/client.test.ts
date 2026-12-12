import { afterEach, describe, expect, it, vi } from "vitest";
import { requestJson } from "./client";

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
    sessionStorage.clear();
    vi.unstubAllGlobals();
  });

  it("sends the token the pair page stored on writes", async () => {
    sessionStorage.setItem("ap_csrf", "token-1");
    const fetch = stubFetch();
    await requestJson("/v1/projects/core/threads", { method: "POST", body: {} });
    expect(sentHeaders(fetch)["X-AgentPlane-CSRF"]).toBe("token-1");
  });

  it("does not send it on reads", async () => {
    sessionStorage.setItem("ap_csrf", "token-1");
    const fetch = stubFetch();
    await requestJson("/v1/projects");
    expect(sentHeaders(fetch)["X-AgentPlane-CSRF"]).toBeUndefined();
  });

  it("asks the daemon for the token in a tab that did not pair", async () => {
    const fetch = vi.fn().mockImplementation(async (path: string) => {
      return new Response(path === "/v1/auth/session" ? '{"csrf_token":"token-2"}' : "{}", { status: 200 });
    });
    vi.stubGlobal("fetch", fetch);
    await requestJson("/v1/projects/core/threads", { method: "POST", body: {} });
    expect(fetch.mock.calls.map((call) => call[0])).toEqual(["/v1/auth/session", "/v1/projects/core/threads"]);
    expect((fetch.mock.calls[1]?.[1] as { headers: Record<string, string> }).headers["X-AgentPlane-CSRF"]).toBe("token-2");
    expect(sessionStorage.getItem("ap_csrf")).toBe("token-2");
  });

  it("retries a refused write once with the current token", async () => {
    sessionStorage.setItem("ap_csrf", "stale");
    const fetch = vi.fn().mockImplementation(async (path: string, init: { headers?: Record<string, string> }) => {
      if (path === "/v1/auth/session") return new Response('{"csrf_token":"token-3"}', { status: 200 });
      return new Response("{}", { status: init.headers?.["X-AgentPlane-CSRF"] === "token-3" ? 200 : 403 });
    });
    vi.stubGlobal("fetch", fetch);
    await requestJson("/v1/projects/core/threads", { method: "POST", body: {} });
    expect(fetch).toHaveBeenCalledTimes(3);
  });
});
