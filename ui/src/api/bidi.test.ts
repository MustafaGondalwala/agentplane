import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiClientError, requestJson } from "./client";

const OVERRIDE = "\u202e";

function answer(body: string, status = 200) {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(body, { status })));
}

describe("requestJson and bidi characters", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("removes them from titles and nested lists", async () => {
    answer(JSON.stringify({ title: `a${OVERRIDE}b\u2066c\u2069`, items: [{ tags: [`${OVERRIDE}d\u202c`] }] }));
    expect(await requestJson("/v1/projects")).toEqual({ title: "abc", items: [{ tags: ["d"] }] });
  });

  it("removes them from an error message, JSON or not", async () => {
    for (const body of [JSON.stringify({ error: { message: `no${OVERRIDE}pe` } }), `no${OVERRIDE}pe`]) {
      answer(body, 400);
      const error = await requestJson("/v1/projects").catch((caught: unknown) => caught);
      expect((error as ApiClientError).message).toBe("nope");
    }
  });

  it("keeps right-to-left text and joined emoji", async () => {
    const text = "שלום \u200f 👩\u200d💻";
    answer(JSON.stringify({ title: text }));
    expect(await requestJson("/v1/projects")).toEqual({ title: text });
  });
});
