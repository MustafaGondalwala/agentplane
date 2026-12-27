import axe from "axe-core";
import { render } from "preact";
import { act } from "preact/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";
import { ConnectionIndicator } from "./components/ConnectionIndicator";

beforeEach(() => {
  vi.stubGlobal(
    "fetch",
    vi.fn(() => new Promise(() => {})),
  );
});

afterEach(() => {
  vi.unstubAllGlobals();
  document.body.innerHTML = "";
  window.history.pushState({}, "", "/");
});

describe("HomePage", () => {
  it("renders the Home heading, project label, connection indicator, and no inline styles", () => {
    const container = document.createElement("div");
    document.body.appendChild(container);
    render(<App />, container);

    const h1 = container.querySelector("h1");
    expect(h1?.textContent).toBe("Home");
    expect(container.querySelector(".shell-brand")?.textContent).toBe("agentplane");
    expect(container.querySelector(".shell-project-name")?.textContent).toBe("All projects");
    expect(container.querySelector(".conn-pill")?.textContent).toContain("Connected");
    expect(container.querySelectorAll("[style]").length).toBe(0);
  });

  it("passes axe-core accessibility checks with 0 violations", async () => {
    const container = document.createElement("div");
    document.body.appendChild(container);
    render(<App />, container);

    const results = await axe.run(container, {
      rules: {
        // jsdom does not implement canvas getContext for color-contrast pixel sampling.
        "color-contrast": { enabled: false },
      },
    });
    expect(results.violations).toEqual([]);
  });
});

describe("ConnectionIndicator", () => {
  it("renders all five design-system connection states", () => {
    const container = document.createElement("div");
    document.body.appendChild(container);

    render(<ConnectionIndicator state="connected" />, container);
    expect(container.textContent).toContain("Connected");

    render(<ConnectionIndicator state="reconnecting" />, container);
    expect(container.textContent).toBe("Reconnecting…");

    render(<ConnectionIndicator state="offline" lastSeen="10:15" />, container);
    expect(container.textContent).toBe("Offline, data from 10:15");

    render(<ConnectionIndicator state="paused" bufferedCount={12} />, container);
    expect(container.textContent).toBe("Paused, 12 new");

    render(<ConnectionIndicator state="stale" />, container);
    expect(container.textContent).toBe("No updates for 60 s");
  });
});

describe("ProjectRoute when daemon is down", () => {
  it("renders a single error card and Retry button instead of duplicating with the page", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(() => Promise.reject(new TypeError("Failed to fetch"))),
    );
    window.history.pushState({}, "", "/p/demo/tasks");
    const container = document.createElement("div");
    document.body.appendChild(container);
    render(<App />, container);

    await vi.waitFor(() => {
      expect(container.querySelectorAll('[role="alert"]').length).toBe(1);
    });
    const retries = Array.from(container.querySelectorAll("button")).filter(
      (btn) => btn.textContent?.trim() === "Retry",
    );
    expect(retries.length).toBe(1);
  });
});

describe("ProjectRoute when the daemon stops after the page was read", () => {
  const answers = (path: string): unknown => {
    if (path.includes("/concerns")) return { concerns: [] };
    if (path.includes("/tickets")) return { tickets: [] };
    if (path.includes("/tasks")) return { tasks: [] };
    if (path.endsWith("/v1/projects/demo")) return { id: "demo", name: "Demo" };
    if (path.includes("/v1/health")) return { state: "ok" };
    return { projects: [{ id: "demo", name: "Demo" }] };
  };

  afterEach(() => vi.useRealTimers());

  for (const [tab, address, loaded] of [
    ["Tasks board", "/p/demo/tasks", "No tasks yet"],
    ["Problems tab", "/p/demo/tickets", "No problem is open."],
  ] as const) {
    it(`shows one card and one Retry on the ${tab}`, async () => {
      vi.useFakeTimers();
      vi.stubGlobal(
        "fetch",
        vi.fn(async (path: string) => new Response(JSON.stringify(answers(String(path))))),
      );
      window.history.pushState({}, "", address);
      const container = document.createElement("div");
      document.body.appendChild(container);
      render(<App />, container);
      // Effects and answers both wait on the clock.
      for (let step = 0; step < 5; step += 1) {
        await act(async () => {
          await vi.advanceTimersByTimeAsync(100);
        });
      }
      expect(container.querySelector("main")?.textContent).toContain(loaded);
      expect(container.querySelector(".shell-project-name")?.textContent).toBe("Demo");

      vi.stubGlobal(
        "fetch",
        vi.fn(() => Promise.reject(new TypeError("Failed to fetch"))),
      );
      for (let step = 0; step < 5; step += 1) {
        await act(async () => {
          await vi.advanceTimersByTimeAsync(step === 0 ? 15_000 : 100);
        });
      }

      expect(container.querySelectorAll('[role="alert"]').length).toBe(1);
      const retries = [...container.querySelectorAll("button")].filter((btn) => btn.textContent?.trim() === "Retry");
      expect(retries.length).toBe(1);
      render(null, container);
    });
  }
});

describe("ProjectRoute when signed out", () => {
  it("shows the signed-out box on the Search page too", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response("{}", { status: 401 })),
    );
    window.history.pushState({}, "", "/p/demo/search");
    const container = document.createElement("div");
    document.body.appendChild(container);
    render(<App />, container);

    await vi.waitFor(() => {
      expect(container.querySelectorAll(".page-header + .signed-out").length).toBe(1);
    });
  });
});
