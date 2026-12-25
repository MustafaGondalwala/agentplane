import { render } from "preact";
import { act } from "preact/test-utils";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AppShell } from "./AppShell";

afterEach(() => {
  vi.unstubAllGlobals();
  document.body.innerHTML = "";
  document.title = "";
});

function homeBody(attention: unknown[]): Record<string, unknown> {
  return {
    projects: [{ id: "demo", name: "Demo", open_tasks: 2, has_master: true }],
    attention,
    stuck: [],
    not_started: [],
    in_progress: [],
  };
}

async function show(attention: unknown[]): Promise<HTMLElement> {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo) => {
      const url = String(input);
      const body = url.includes("/v1/health")
        ? { status: "ok", version: "0", uptime_seconds: 1, projects: [] }
        : homeBody(attention);
      return {
        ok: true,
        status: 200,
        text: async () => JSON.stringify(body),
        json: async () => body,
        headers: new Headers(),
      };
    }),
  );
  const container = document.body.appendChild(document.createElement("div"));
  await act(async () => {
    render(
      <AppShell
        page="Home"
        section={null}
        projectId={null}
        projectName="All projects"
        namePending={false}
        projects={[{ id: "demo", name: "Demo" }]}
      >
        <p>Home</p>
      </AppShell>,
      container,
    );
  });
  for (let i = 0; i < 20 && !document.title.startsWith("(") && attention.length; i += 1) {
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 10));
    });
  }
  return container;
}

const gate = (id: string) => ({
  id,
  project: "demo",
  kind: "gate",
  severity: "warn",
  title: `Plan to approve: ${id}`,
  since: "2026-12-24T12:00:00Z",
  link: `/p/demo/tasks/${id}`,
});

describe("the waiting count", () => {
  it("puts the Home count in the tab title and beside Home", async () => {
    const view = await show([gate("one"), gate("two")]);

    expect(document.title.startsWith("(2) ")).toBe(true);
    expect(view.querySelector(".shell-nav-link")!.textContent).toContain("2");
    expect(view.querySelector(".shell-nav-link")!.getAttribute("aria-label")).toBe("Home, 2 waiting");
  });

  it("shows no number when nothing waits", async () => {
    const view = await show([]);

    expect(document.title.startsWith("(")).toBe(false);
    expect(view.querySelector(".shell-nav-link")!.textContent).toBe("Home");
    expect(view.querySelector(".shell-nav-link")!.getAttribute("aria-label")).toBeNull();
  });
});
