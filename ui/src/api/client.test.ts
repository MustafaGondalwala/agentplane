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
});
