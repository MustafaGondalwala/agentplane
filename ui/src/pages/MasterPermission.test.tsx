import { render } from "preact";
import { act } from "preact/test-utils";
import { afterEach, describe, expect, it, vi } from "vitest";
import { normalizeHome } from "../api/normalize";
import { HomeView } from "./HomePage";

function show(permission: unknown, onRetry: () => void = () => {}): HTMLElement {
  const model = normalizeHome(
    { attention: [], projects: [{ id: "demo", name: "Demo", master_permission: permission }] },
    null,
  );
  const container = document.body.appendChild(document.createElement("div"));
  render(<HomeView phase="ready" model={model} error={null} onRetry={onRetry} />, container);
  return container;
}

function button(view: HTMLElement, label: string): HTMLButtonElement | undefined {
  return [...view.querySelectorAll("button")].find((item) => item.textContent === label);
}

async function click(view: HTMLElement, label: string) {
  await act(async () => {
    button(view, label)!.click();
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
}

describe("Home master permission", () => {
  afterEach(() => {
    document.body.innerHTML = "";
    localStorage.clear();
    vi.unstubAllGlobals();
  });

  it("says what the master may do and switches it off", async () => {
    localStorage.setItem("ap_csrf", "token-1");
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({})));
    vi.stubGlobal("fetch", fetchMock);
    const onRetry = vi.fn();
    const view = show("approve_and_merge", onRetry);
    expect(view.textContent).toContain("The master may approve and merge small work in Demo.");
    expect(view.textContent).toContain("approves small work that passes every check");

    await click(view, "Switch off");

    const [path, init] = fetchMock.mock.calls[0]!;
    expect(path).toBe("/v1/projects/demo/settings");
    expect(JSON.parse(init.body)).toEqual({ key: "master.permission", value: "off" });
    expect(init.headers["X-AgentPlane-CSRF"]).toBe("token-1");
    expect(onRetry).toHaveBeenCalled();
  });

  it("offers approve when off, not merge, and says why one is refused", async () => {
    const body = JSON.stringify({ error: { code: "forbidden", message: "use a dashboard session" } });
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(body, { status: 403 })));
    const view = show("off");
    expect(button(view, "Let the master approve")).toBeDefined();
    expect(button(view, "Approve and merge")).toBeUndefined();
    expect(button(view, "Switch off")).toBeUndefined();

    await click(view, "Let the master approve");

    expect(view.querySelector('[role="alert"]')!.textContent).toContain("use a dashboard session");
  });

  it("shows nothing for a project whose permission is unknown", () => {
    expect(show(null).textContent).not.toContain("Master permission");
  });
});
